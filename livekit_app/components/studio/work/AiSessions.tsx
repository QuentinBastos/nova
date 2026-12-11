'use client';

// Sessions des IA de code (Claude Code, Gemini CLI), celles lancées par Nova comme celles ouvertes à la main sur
// la machine maison : reprendre dans Nova, relancer quand la limite d'utilisation est levée, ou passer la main à
// l'autre IA avec un résumé de l'état. La carte « limite atteinte » du chat partage les mêmes actions.
import { useCallback, useEffect, useState } from 'react';
import { ArrowRightLeft, ChevronRight, Clock, History, Menu, RefreshCw } from 'lucide-react';
import { toast } from 'sonner';
import { cx } from '../ui';
import { PageHeader } from './Workspace';

export type AiProvider = 'claude' | 'gemini';

export type AiLimit = {
  provider: AiProvider;
  message: string;
  resets_at: number | null;
};

export type AiSession = {
  provider: AiProvider;
  id: string;
  profile: string;
  profile_label: string;
  project: string;
  title: string;
  first: string;
  last: string;
  last_role: 'user' | 'assistant' | '';
  updated_at: number;
  limit: AiLimit | null;
  conversation_id: string | null;
  running: boolean;
  resume_at: number | null;
};

export const AI_NAMES: Record<AiProvider, string> = { claude: 'Claude', gemini: 'Gemini' };
export const otherAi = (p: AiProvider): AiProvider => (p === 'claude' ? 'gemini' : 'claude');

const post = async <T,>(path: string, body: unknown): Promise<T> => {
  const r = await fetch(`/backend/api/ai-sessions/${path}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  if (!r.ok) {
    const detail = await r.json().catch(() => null);
    throw new Error(detail?.detail || `erreur ${r.status}`);
  }
  return r.json();
};

/** « 19 h 40 », ou « 12 déc. à 9 h 00 » un autre jour. */
export function hourLabel(ts: number): string {
  const d = new Date(ts * 1000);
  const hm = `${d.getHours()} h ${String(d.getMinutes()).padStart(2, '0')}`;
  return d.toDateString() === new Date().toDateString()
    ? hm
    : `${d.toLocaleDateString('fr-FR', { day: 'numeric', month: 'short' })} à ${hm}`;
}

function ago(ts: number): string {
  const s = Math.max(0, Date.now() / 1000 - ts);
  if (s < 60) return "à l'instant";
  if (s < 3600) return `il y a ${Math.floor(s / 60)} min`;
  if (s < 86400) return `il y a ${Math.floor(s / 3600)} h`;
  return new Date(ts * 1000).toLocaleDateString('fr-FR', { day: 'numeric', month: 'short' });
}

const shortPath = (p: string) => p.replace(/^\/(Users|home)\/[^/]+/, '~');

export const openAiSession = (s: Pick<AiSession, 'provider' | 'id' | 'profile'>) =>
  post<{ conversation_id: string; mode: AiProvider }>('open', {
    provider: s.provider,
    id: s.id,
    profile: s.profile,
  });

export const handoffAiSession = (cid: string) =>
  post<{ prompt: string; project: string; to: AiProvider }>('handoff', { conversation_id: cid });

export const resumeAiSessionLater = (cid: string, cancel = false) =>
  post<{ resume_at: number | null }>('resume-later', { conversation_id: cid, cancel });

/** Actions communes : reprendre, relancer à l'heure dite, passer la main. */
export type SessionActions = {
  /** Ouvre la conversation de Nova (et passe le sélecteur sur l'IA de la session). */
  onOpen: (cid: string, provider: AiProvider) => Promise<void> | void;
  /** Envoie la consigne de relais dans la conversation, avec l'autre IA. */
  onHandoff: (cid: string, prompt: string, to: AiProvider) => Promise<void> | void;
  available: Record<AiProvider, boolean>;
};

/** Sous la dernière réponse : la session a atteint sa limite. */
export function LimitCard({
  cid,
  limit,
  resumeAt,
  onResumeAt,
  onHandoff,
  available,
}: {
  cid: string;
  limit: AiLimit;
  resumeAt: number | null;
  onResumeAt: (at: number | null) => void;
} & Pick<SessionActions, 'onHandoff' | 'available'>) {
  const [busy, setBusy] = useState(false);
  const name = AI_NAMES[limit.provider];
  const to = otherAi(limit.provider);
  const future = limit.resets_at && limit.resets_at * 1000 > Date.now() ? limit.resets_at : null;
  const run = async (fn: () => Promise<void>) => {
    setBusy(true);
    try {
      await fn();
    } catch (e) {
      toast.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="glass-thin rounded-card mb-2 px-4 py-3" role="status">
      <p className="text-subhead lg:text-footnote text-label font-semibold">
        {name} a atteint sa limite d&apos;utilisation
      </p>
      <p className="text-footnote text-label-2 mt-0.5">
        {resumeAt
          ? `Nova relancera la session vers ${hourLabel(resumeAt)}, et te préviendra.`
          : future
            ? `Retour prévu vers ${hourLabel(future)}.`
            : 'La limite est peut-être déjà levée.'}
      </p>
      <div className="mt-2.5 flex flex-wrap gap-2">
        {resumeAt ? (
          <button
            type="button"
            disabled={busy}
            onClick={() =>
              run(async () => {
                await resumeAiSessionLater(cid, true);
                onResumeAt(null);
              })
            }
            className="bg-fill-2 text-label h-9 rounded-full px-3.5 text-[14px] font-medium lg:h-8 lg:text-[13px]"
          >
            Annuler la relance
          </button>
        ) : (
          <button
            type="button"
            disabled={busy}
            onClick={() =>
              run(async () => {
                const r = await resumeAiSessionLater(cid);
                onResumeAt(r.resume_at);
                toast.success(
                  r.resume_at && r.resume_at * 1000 - Date.now() > 120000
                    ? `Relance prévue vers ${hourLabel(r.resume_at)}`
                    : 'Relance dans quelques secondes'
                );
              })
            }
            className="bg-sys-blue flex h-9 items-center gap-1.5 rounded-full px-3.5 text-[14px] font-semibold text-white lg:h-8 lg:text-[13px]"
          >
            <Clock className="h-4 w-4" aria-hidden />
            {future ? `Reprendre à ${hourLabel(future)}` : 'Reprendre maintenant'}
          </button>
        )}
        {available[to] && (
          <button
            type="button"
            disabled={busy}
            onClick={() =>
              run(async () => {
                const h = await handoffAiSession(cid);
                await onHandoff(cid, h.prompt, h.to);
              })
            }
            className="bg-fill-2 text-sys-blue flex h-9 items-center gap-1.5 rounded-full px-3.5 text-[14px] font-semibold lg:h-8 lg:text-[13px]"
          >
            <ArrowRightLeft className="h-4 w-4" aria-hidden />
            Continuer avec {AI_NAMES[to]}
          </button>
        )}
      </div>
    </div>
  );
}

function SessionRow({
  s,
  actions,
  reload,
}: {
  s: AiSession;
  actions: SessionActions;
  reload: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const to = otherAi(s.provider);
  const future =
    s.limit?.resets_at && s.limit.resets_at * 1000 > Date.now() ? s.limit.resets_at : null;
  const run = async (fn: () => Promise<void>) => {
    setBusy(true);
    try {
      await fn();
    } catch (e) {
      toast.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const open = () =>
    run(async () => {
      const r = s.conversation_id
        ? { conversation_id: s.conversation_id, mode: s.provider }
        : await openAiSession(s);
      await actions.onOpen(r.conversation_id, r.mode);
    });
  const status = s.running
    ? { text: 'En cours dans Nova', tone: 'text-sys-blue' }
    : s.resume_at
      ? { text: `Relance prévue vers ${hourLabel(s.resume_at)}`, tone: 'text-sys-blue' }
      : s.limit
        ? {
            text: future
              ? `Limite atteinte, retour vers ${hourLabel(future)}`
              : s.limit.resets_at
                ? 'Limite levée : la session peut reprendre'
                : 'Limite atteinte, heure de retour inconnue',
            tone: 'text-sys-orange',
          }
        : null;
  return (
    <li className="relative">
      <button
        type="button"
        disabled={busy}
        onClick={open}
        className="hover:bg-cell-hover active:bg-cell-2 flex min-h-11 w-full min-w-0 items-start gap-3 px-4 py-3 text-left transition-colors"
      >
        <span className="min-w-0 flex-1">
          <span className="text-body lg:text-subhead text-label block truncate font-medium">
            {s.title}
          </span>
          <span className="text-caption text-label-3 mt-0.5 block truncate">
            {shortPath(s.project)} · {s.profile_label} · {ago(s.updated_at)}
          </span>
          {status && (
            <span className={cx('text-footnote mt-1 block font-medium', status.tone)}>
              {status.text}
            </span>
          )}
          {s.last && (
            <span className="text-footnote text-label-2 mt-1 line-clamp-2 block">
              {s.last_role === 'user' ? 'Toi : ' : `${AI_NAMES[s.provider]} : `}
              {s.last}
            </span>
          )}
        </span>
        <ChevronRight className="text-label-3 mt-1 h-4 w-4 shrink-0" aria-hidden />
      </button>
      {s.limit && !s.running && (
        <div className="flex flex-wrap gap-2 px-4 pb-3">
          {!s.resume_at && (
            <button
              type="button"
              disabled={busy}
              onClick={() =>
                run(async () => {
                  const cid = s.conversation_id ?? (await openAiSession(s)).conversation_id;
                  const r = await resumeAiSessionLater(cid);
                  toast.success(
                    r.resume_at && r.resume_at * 1000 - Date.now() > 120000
                      ? `Relance prévue vers ${hourLabel(r.resume_at)}`
                      : 'Relance dans quelques secondes'
                  );
                  reload();
                })
              }
              className="bg-sys-blue flex h-8 items-center gap-1.5 rounded-full px-3 text-[13px] font-semibold text-white"
            >
              <Clock className="h-3.5 w-3.5" aria-hidden />
              {future ? `Reprendre à ${hourLabel(future)}` : 'Reprendre maintenant'}
            </button>
          )}
          {actions.available[to] && (
            <button
              type="button"
              disabled={busy}
              onClick={() =>
                run(async () => {
                  const cid = s.conversation_id ?? (await openAiSession(s)).conversation_id;
                  const h = await handoffAiSession(cid);
                  await actions.onHandoff(cid, h.prompt, h.to);
                })
              }
              className="bg-fill-2 text-sys-blue flex h-8 items-center gap-1.5 rounded-full px-3 text-[13px] font-semibold"
            >
              <ArrowRightLeft className="h-3.5 w-3.5" aria-hidden />
              Continuer avec {AI_NAMES[to]}
            </button>
          )}
        </div>
      )}
    </li>
  );
}

/** Vue « Sessions » : les sessions de l'IA choisie, les plus récentes d'abord. */
export function AiSessionsView({
  initial,
  onMenu,
  ...actions
}: SessionActions & {
  /** IA affichée d'abord (celle du sélecteur, si c'est Claude ou Gemini). */
  initial: AiProvider;
  /** Ouvre le tiroir (téléphone : la vue n'a pas d'onglet en bas). */
  onMenu?: () => void;
}) {
  const [provider, setProvider] = useState<AiProvider>(initial);
  const [items, setItems] = useState<AiSession[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [tick, setTick] = useState(0);
  const reload = useCallback(() => setTick((n) => n + 1), []);

  useEffect(() => setProvider(initial), [initial]);

  useEffect(() => {
    let gone = false;
    setFailed(false);
    fetch(`/backend/api/ai-sessions?provider=${provider}`)
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error(String(r.status)))))
      .then((list: AiSession[]) => !gone && setItems(list))
      .catch(() => !gone && setFailed(true));
    return () => {
      gone = true;
    };
  }, [provider, tick]);

  const shown = items?.filter((s) => s.provider === provider) ?? null;
  return (
    <div className="flex min-h-0 flex-1 flex-col overflow-y-auto px-4 pt-4 lg:px-7 lg:pt-6">
      <div className="mx-auto flex w-full max-w-3xl flex-col pb-[calc(env(safe-area-inset-bottom)+6rem)] lg:pb-8">
        <PageHeader
          title="Sessions"
          subtitle="Claude Code et Gemini, lancés par Nova ou à la main sur la machine maison"
          actions={
            <>
              {onMenu && (
                <button
                  type="button"
                  onClick={onMenu}
                  aria-label="Menu"
                  className="bg-fill-2 text-label-2 flex h-9 w-9 items-center justify-center rounded-full lg:hidden"
                >
                  <Menu className="h-4 w-4" />
                </button>
              )}
              <button
                type="button"
                onClick={reload}
                aria-label="Relire les sessions"
                className="bg-fill-2 text-label-2 flex h-9 w-9 items-center justify-center rounded-full"
              >
                <RefreshCw className="h-4 w-4" />
              </button>
            </>
          }
        />
        <div
          role="tablist"
          aria-label="IA"
          className="bg-fill-2 mb-4 flex w-fit gap-1 rounded-full p-1"
        >
          {(['claude', 'gemini'] as AiProvider[]).map((p) => (
            <button
              key={p}
              type="button"
              role="tab"
              aria-selected={provider === p}
              onClick={() => {
                setItems(null);
                setProvider(p);
              }}
              className={cx(
                'h-8 rounded-full px-4 text-[14px] font-semibold transition-colors lg:text-[13px]',
                provider === p ? 'glass-selected text-label' : 'text-label-2'
              )}
            >
              {AI_NAMES[p]}
            </button>
          ))}
        </div>
        {failed && (
          <p className="text-label-2 text-footnote px-1">
            Liste indisponible : Nova ne répond pas.
          </p>
        )}
        {!failed && shown === null && (
          <p className="text-label-2 text-footnote px-1">Chargement…</p>
        )}
        {shown && shown.length === 0 && (
          <div className="cell rounded-card flex flex-col items-center gap-2 px-6 py-8 text-center">
            <History className="text-label-3 h-6 w-6" aria-hidden />
            <p className="text-label-2 text-subhead">
              Aucune session de {AI_NAMES[provider]} pour l&apos;instant.
            </p>
          </div>
        )}
        {shown && shown.length > 0 && (
          <ul className="cell rounded-card divide-separator divide-y overflow-hidden">
            {shown.map((s) => (
              <SessionRow key={`${s.profile}-${s.id}`} s={s} actions={actions} reload={reload} />
            ))}
          </ul>
        )}
        <p className="text-caption text-label-3 mt-3 px-1">
          Une session de Claude Code ouverte à la main est copiée dans le profil de Nova pour être
          reprise : l&apos;original reste intact, la suite utilise le compte Claude de Nova.
        </p>
      </div>
    </div>
  );
}
