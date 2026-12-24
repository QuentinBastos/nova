'use client';

// Sessions des IA de code (Claude Code, Codex, Antigravity, Gemini CLI), celles lancées par Nova comme celles ouvertes à la main
// sur la machine maison : reprendre dans Nova, relancer quand la limite d'utilisation est levée, ou passer la main
// à une autre IA avec un résumé de l'état. La carte « limite atteinte » du chat partage les mêmes actions.
// Chaque bouton montre tout de suite qu'il travaille (roue), sans attendre la réponse de Nova.
import { useCallback, useEffect, useState } from 'react';
import { Loader2, RefreshCw } from 'lucide-react';
import { toast } from 'sonner';
import { PageHeader } from '../PageHeader';
import { errorText, httpMessage } from '../http';
import { ContextMenu, IconButton, MenuItem, MenuLabel, Segmented, cx } from '../ui';

export type AiProvider = 'claude' | 'codex' | 'antigravity' | 'gemini';
export const AI_PROVIDERS: AiProvider[] = ['claude', 'codex', 'antigravity', 'gemini'];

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
  /** Claude : session continuée à la fois dans le terminal et dans Nova depuis la copie. */
  diverged?: boolean;
};

export const AI_NAMES: Record<AiProvider, string> = {
  claude: 'Claude',
  codex: 'Codex',
  antigravity: 'Antigravity',
  gemini: 'Gemini',
};

const post = async <T,>(path: string, body: unknown): Promise<T> => {
  const r = await fetch(`/backend/api/ai-sessions/${path}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  if (!r.ok) {
    const detail = await r.json().catch(() => null);
    throw new Error(detail?.detail || httpMessage(r.status));
  }
  return r.json();
};

/** « à 19 h 40 », ou « le 25 déc. à 2 h 00 » un autre jour. */
const atLabel = (ts: number) =>
  `${new Date(ts * 1000).toDateString() === new Date().toDateString() ? 'à' : 'le'} ${hourLabel(ts)}`;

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
  const day = new Date(ts * 1000);
  const now = new Date();
  if (day.toDateString() === now.toDateString()) return `il y a ${Math.floor(s / 3600)} h`;
  const yesterday = new Date(now.getFullYear(), now.getMonth(), now.getDate() - 1);
  if (day.toDateString() === yesterday.toDateString()) return 'hier';
  return new Date(ts * 1000).toLocaleDateString('fr-FR', { day: 'numeric', month: 'short' });
}

const shortPath = (p: string) => p.replace(/^\/(Users|home)\/[^/]+/, '~');

export const openAiSession = (s: Pick<AiSession, 'provider' | 'id' | 'profile'>) =>
  post<{ conversation_id: string; mode: AiProvider }>('open', {
    provider: s.provider,
    id: s.id,
    profile: s.profile,
  });

export const handoffAiSession = (cid: string, to: AiProvider) =>
  post<{ prompt: string; project: string; to: AiProvider }>('handoff', {
    conversation_id: cid,
    to,
  });

export const resumeAiSessionLater = (cid: string, cancel = false) =>
  post<{ resume_at: number | null }>('resume-later', { conversation_id: cid, cancel });

/** Actions communes : reprendre, relancer à l'heure dite, passer la main. */
export type SessionActions = {
  /** Ouvre la conversation de Nova (et passe le sélecteur sur l'IA de la session). */
  onOpen: (cid: string, provider: AiProvider) => Promise<void> | void;
  /** Envoie la consigne de relais dans la conversation, avec l'IA choisie. */
  onHandoff: (cid: string, prompt: string, to: AiProvider) => Promise<void> | void;
  available: Record<AiProvider, boolean>;
};

/** Action en cours d'un groupe de boutons : une seule à la fois, et celle-là tourne. */
function useBusy() {
  const [busy, setBusy] = useState<string | null>(null);
  const run = useCallback(async (kind: string, fn: () => Promise<void>) => {
    setBusy(kind);
    try {
      await fn();
    } catch (e) {
      toast.error(errorText(e, true));
    } finally {
      setBusy(null);
    }
  }, []);
  return { busy, run };
}

const Spin = ({ small }: { small?: boolean }) => (
  <Loader2 className={cx(small ? 'h-3.5 w-3.5' : 'h-4 w-4', 'animate-spin')} aria-hidden />
);

function resumeToast(at: number | null) {
  toast.success(
    at && at * 1000 - Date.now() > 120000
      ? `Relance prévue vers ${hourLabel(at)}`
      : 'Relance dans quelques secondes'
  );
}

/** Boutons d'une session limitée : relancer à l'heure de retour, ou passer la main à une autre IA. */
function LimitActions({
  provider,
  limit,
  resumeAt,
  available,
  small,
  getCid,
  onResumeAt,
  onHandoff,
}: {
  provider: AiProvider;
  limit: AiLimit;
  resumeAt: number | null;
  available: Record<AiProvider, boolean>;
  small?: boolean;
  /** Conversation de Nova de la session (ouverte au besoin). */
  getCid: () => Promise<string>;
  onResumeAt: (at: number | null) => void;
  onHandoff: SessionActions['onHandoff'];
}) {
  const { busy, run } = useBusy();
  const future = limit.resets_at && limit.resets_at * 1000 > Date.now() ? limit.resets_at : null;
  const others = AI_PROVIDERS.filter((p) => p !== provider && available[p]);
  const [menu, setMenu] = useState<{ x: number; y: number; origin: HTMLElement } | null>(null);
  const handoff = (to: AiProvider) =>
    run('handoff', async () => {
      const cid = await getCid();
      const h = await handoffAiSession(cid, to);
      await onHandoff(cid, h.prompt, h.to);
    });
  const size = small
    ? 'hit-44 relative h-[34px] px-3.5 text-[14px] lg:h-8 lg:text-[13px]'
    : 'min-h-11 px-4 py-2 text-[15px] lg:min-h-8 lg:px-3.5 lg:py-1 lg:text-[13px]';
  return (
    <div className="flex flex-wrap gap-2">
      {resumeAt ? (
        <button
          type="button"
          disabled={busy !== null}
          onClick={() =>
            run('cancel', async () => {
              await resumeAiSessionLater(await getCid(), true);
              onResumeAt(null);
            })
          }
          className={cx(
            'bg-fill-2 text-label flex items-center gap-1.5 rounded-full font-medium',
            size
          )}
        >
          {busy === 'cancel' && <Spin small={small} />}
          Annuler la relance
        </button>
      ) : (
        <button
          type="button"
          disabled={busy !== null}
          onClick={() =>
            run('later', async () => {
              const r = await resumeAiSessionLater(await getCid());
              onResumeAt(r.resume_at);
              resumeToast(r.resume_at);
            })
          }
          className={cx(
            'bg-sys-blue-fill flex items-center gap-1.5 rounded-full font-semibold text-white',
            size
          )}
        >
          {busy === 'later' && <Spin small={small} />}
          {future ? `Reprendre ${atLabel(future)}` : 'Reprendre maintenant'}
        </button>
      )}
      {others.length > 0 && (
        <button
          type="button"
          disabled={busy !== null}
          aria-haspopup={others.length > 1 ? 'menu' : undefined}
          aria-expanded={others.length > 1 ? menu !== null : undefined}
          onClick={(e) => {
            if (menu) return setMenu(null);
            // Une seule autre IA : pas de menu pour un seul choix.
            if (others.length === 1) return void handoff(others[0]);
            const b = e.currentTarget.getBoundingClientRect();
            setMenu({ x: b.left, y: b.bottom + 6, origin: e.currentTarget });
          }}
          className={cx(
            'bg-fill-2 text-label flex items-center gap-1.5 rounded-full font-medium',
            size
          )}
        >
          {busy === 'handoff' && <Spin small={small} />}
          {others.length === 1 ? `Continuer avec ${AI_NAMES[others[0]]}` : 'Autre IA'}
        </button>
      )}
      {menu && (
        <ContextMenu
          x={menu.x}
          y={menu.y}
          label="Continuer avec"
          returnFocus={menu.origin}
          anchor={menu.origin}
          onClose={() => setMenu(null)}
        >
          {(close) => (
            <>
              <MenuLabel>Continuer avec</MenuLabel>
              {others.map((to) => (
                <MenuItem
                  key={to}
                  action
                  label={AI_NAMES[to]}
                  onClick={() => close(() => void handoff(to))}
                />
              ))}
            </>
          )}
        </ContextMenu>
      )}
    </div>
  );
}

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
  const future = limit.resets_at && limit.resets_at * 1000 > Date.now() ? limit.resets_at : null;
  return (
    <div className="cell rounded-card mb-2 px-4 py-3.5" role="status">
      <p className="text-subhead lg:text-footnote text-label font-semibold">
        {AI_NAMES[limit.provider] ?? 'L’IA'} a atteint sa limite d&apos;utilisation
      </p>
      <p className="text-footnote text-label-2 mt-1 mb-3">
        {resumeAt
          ? `Nova relancera la session vers ${hourLabel(resumeAt)}, et te préviendra.`
          : future
            ? `Retour prévu vers ${hourLabel(future)}.`
            : 'La limite est peut-être déjà levée.'}
      </p>
      <LimitActions
        provider={limit.provider}
        limit={limit}
        resumeAt={resumeAt}
        available={available}
        getCid={async () => cid}
        onResumeAt={onResumeAt}
        onHandoff={onHandoff}
      />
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
  const { busy, run } = useBusy();
  const future =
    s.limit?.resets_at && s.limit.resets_at * 1000 > Date.now() ? s.limit.resets_at : null;
  // Ouverte une seule fois même si deux actions la demandent : la première crée la conversation.
  const [cid, setCid] = useState(s.conversation_id);
  const getCid = async () => {
    if (cid) return cid;
    const r = await openAiSession(s);
    setCid(r.conversation_id);
    return r.conversation_id;
  };
  // Où et quand ; un chemin long se coupe, pas la date.
  const rest = [
    s.provider === 'claude' && s.profile !== 'nova' && 'terminal',
    !s.running && ago(s.updated_at),
  ]
    .filter(Boolean)
    .map((x) => `, ${x}`)
    .join('');
  const alert = s.running
    ? null
    : s.resume_at
      ? `Relance prévue vers ${hourLabel(s.resume_at)}`
      : s.limit
        ? future
          ? `Limite atteinte, retour ${atLabel(future)}`
          : s.limit.resets_at
            ? 'Limite levée, la session peut reprendre'
            : 'Limite atteinte, heure de retour inconnue'
        : null;
  return (
    <li>
      <button
        type="button"
        disabled={busy !== null}
        onClick={() =>
          run('open', async () => {
            await actions.onOpen(await getCid(), s.provider);
          })
        }
        className={cx(
          'hover:bg-cell-hover active:bg-cell-2 flex min-h-11 w-full min-w-0 items-start gap-3 px-4 py-3 text-left transition-colors',
          busy === 'open' && 'bg-cell-2'
        )}
      >
        <span className="min-w-0 flex-1">
          <span className="text-body lg:text-subhead text-label line-clamp-2 font-semibold">
            {s.title}
          </span>
          {s.last && (
            <span className="text-subhead lg:text-footnote text-label-2 mt-0.5 block truncate">
              {s.last_role === 'user' && 'Toi : '}
              {s.last}
            </span>
          )}
          <span className="text-footnote lg:text-caption text-label-2 mt-0.5 flex items-center gap-1.5">
            {s.running && (
              <span
                aria-hidden
                className="bg-sys-blue h-1.5 w-1.5 shrink-0 animate-pulse rounded-full motion-reduce:animate-none"
              />
            )}
            <span className="min-w-0 truncate">
              {s.running && 'En cours, '}
              {shortPath(s.project)}
            </span>
            {rest && <span className="-ml-1.5 shrink-0">{rest}</span>}
          </span>
          {alert && (
            <span
              className={cx(
                'text-footnote lg:text-caption mt-0.5 block',
                s.resume_at ? 'text-label' : 'text-sys-orange'
              )}
            >
              {alert}
            </span>
          )}
          {s.diverged && (
            <span className="text-footnote text-sys-orange mt-0.5 block">
              La session a continué aux deux endroits : Nova poursuit sa propre copie.
            </span>
          )}
        </span>
        {busy === 'open' && (
          <Loader2
            className="text-label-2 mt-1 h-4 w-4 shrink-0 animate-spin"
            aria-label="Ouverture"
          />
        )}
      </button>
      {s.limit && !s.running && (
        <div className="px-4 pb-3.5">
          <LimitActions
            provider={s.provider}
            limit={s.limit}
            resumeAt={s.resume_at}
            available={actions.available}
            small
            getCid={getCid}
            onResumeAt={() => reload()}
            onHandoff={actions.onHandoff}
          />
        </div>
      )}
    </li>
  );
}

/** Vue « Sessions » : les sessions de l'IA choisie, les plus récentes d'abord. */
export function AiSessionsView({
  initial,
  ...actions
}: SessionActions & {
  /** IA affichée d'abord (celle du sélecteur, si c'est une IA de code). */
  initial: AiProvider;
}) {
  const [provider, setProvider] = useState<AiProvider>(initial);
  // Gardée avec son IA : changer d'IA montre « Chargement », pas une liste vide.
  const [items, setItems] = useState<{ provider: AiProvider; list: AiSession[] } | null>(null);
  const [failed, setFailed] = useState(false);
  const [loading, setLoading] = useState(false);
  const [tick, setTick] = useState(0);
  const reload = useCallback(() => setTick((n) => n + 1), []);
  // Onglets : Claude toujours, les autres IA si elles sont actives sur la machine maison.
  const tabs = AI_PROVIDERS.filter((p) => p === 'claude' || actions.available[p] || p === initial);

  useEffect(() => setProvider(initial), [initial]);

  useEffect(() => {
    let gone = false;
    setFailed(false);
    setLoading(true);
    fetch(`/backend/api/ai-sessions?provider=${provider}`)
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error(String(r.status)))))
      .then((list: AiSession[]) => !gone && setItems({ provider, list }))
      .catch(() => !gone && setFailed(true))
      .finally(() => !gone && setLoading(false));
    return () => {
      gone = true;
    };
  }, [provider, tick]);

  const shown = items?.provider === provider ? items.list : null;
  return (
    <div className="flex min-h-0 flex-1 scroll-pt-16 flex-col overflow-y-auto px-4 lg:scroll-pt-0 lg:px-7 lg:pt-6">
      <div className="mx-auto flex w-full max-w-3xl flex-col pb-28 lg:pb-8">
        <PageHeader
          title="Sessions"
          actions={
            <IconButton
              icon={RefreshCw}
              label="Relire les sessions"
              onClick={reload}
              spin={loading}
            />
          }
        />
        {tabs.length > 1 && (
          <Segmented
            label="IA"
            value={provider}
            onChange={(p) => {
              setProvider(p);
            }}
            options={tabs.map((p) => ({ id: p, label: AI_NAMES[p] }))}
            stretch
            className="mb-6 lg:mb-4 lg:w-fit"
          />
        )}
        {failed && (
          <p className="text-label-2 text-subhead px-4">Liste indisponible : Nova ne répond pas.</p>
        )}
        {!failed && shown === null && (
          <p className="text-label-2 text-subhead flex items-center gap-2 px-4" role="status">
            <Spin small /> Chargement…
          </p>
        )}
        {shown && shown.length === 0 && (
          <p className="text-label-2 text-subhead py-14 text-center">
            Aucune session de {AI_NAMES[provider]} pour l&apos;instant.
          </p>
        )}
        {shown && shown.length > 0 && (
          <ul className="cell rounded-card divide-inset overflow-hidden">
            {shown.map((s) => (
              <SessionRow key={`${s.profile}-${s.id}`} s={s} actions={actions} reload={reload} />
            ))}
          </ul>
        )}
        {/* Dit seulement quand il y en a une : une session ouverte à la main n'est pas touchée. */}
        {provider === 'claude' && shown?.some((s) => s.profile !== 'nova') && (
          <p className="text-footnote text-label-2 mt-3 px-4">
            Une session ouverte au terminal est copiée avant d’être reprise : l’originale ne change
            pas, la suite utilise le compte Claude de Nova.
          </p>
        )}
      </div>
    </div>
  );
}
