'use client';

import { useEffect, useMemo, useRef, useState } from 'react';
import {
  Bell,
  CalendarClock,
  Check,
  CloudOff,
  Loader2,
  Plus,
  Repeat,
  Ticket,
  Trash2,
  X,
} from 'lucide-react';
import { toast } from 'sonner';
import { SectionHeader, Segmented, cx } from '../ui';
import {
  HttpError,
  NovaOfflineError,
  type PendingTodo,
  type Todo,
  type TodoBucket,
  UNDO_MS,
  type WorkData,
  call,
  compareTodoWhen,
  localStamp,
  newClientId,
  pendingDeletes,
  pendingTodos,
  queueTodo,
  reminderPresets,
  shortDate,
  takeTodoFocus,
  todoBucket,
  todoWhenLabel,
} from './api';
import { macNow } from './clock';
import { LinkChip, PageLinkPicker, type PageLite, gotoConversation, gotoNote } from './links';
import { RECUR_LABELS, type Recur, parseWhen, stripWhen, whenInstant } from './when';

// Liste de todo et de rappels, en listes groupées façon Rappels d'iOS. Occupe une page entière
// (le parent pose le titre) : une colonne d'environ 720 px au bureau, toute la largeur sur téléphone.

const BUCKETS: { id: TodoBucket; label: string; tone: string }[] = [
  { id: 'retard', label: 'En retard', tone: 'text-sys-red' },
  { id: 'aujourdhui', label: "Aujourd'hui", tone: 'text-sys-orange' },
  { id: 'bientot', label: '7 prochains jours', tone: 'text-label-2' },
  { id: 'plustard', label: 'Plus tard', tone: 'text-label-2' },
  { id: 'fait', label: 'Fait', tone: 'text-label-2' },
];
const PRIO_DOT: Record<Todo['priority'], string> = {
  haute: 'bg-sys-red',
  normale: 'bg-sys-gray',
  basse: 'bg-label-3',
};
const PRIORITIES = (['haute', 'normale', 'basse'] as const).map((p) => ({ id: p, label: p }));
/** Délai pendant lequel une suppression reste annulable ; le DELETE ne part qu'ensuite. */

/** Case ronde façon Rappels : un cercle, plein et coché une fois fait. */
function RoundCheck({
  done,
  onClick,
  label,
}: {
  done: boolean;
  onClick: () => void;
  label: string;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      role="checkbox"
      aria-checked={done}
      aria-label={label}
      className="group/check -m-3 flex shrink-0 items-center justify-center p-3"
    >
      <span
        className={cx(
          'flex h-[22px] w-[22px] items-center justify-center rounded-full border-2 transition-[background,border-color,transform] duration-200 group-active/check:scale-90 lg:h-5 lg:w-5',
          done ? 'border-sys-green bg-sys-green' : 'border-label-3 group-hover/check:border-label-2'
        )}
      >
        {done && <Check className="h-3 w-3 text-black" strokeWidth={3.5} />}
      </span>
    </button>
  );
}

export function TodoRail({
  data,
  onOpenTicket,
}: {
  data: WorkData;
  onOpenTicket: (n: number) => void;
}) {
  const { todos, setTodos, loadTodos } = data;
  const [draft, setDraft] = useState('');
  const [when, setWhen] = useState('');
  const dateRef = useRef<HTMLInputElement | null>(null);
  const [page, setPage] = useState<PageLite | null>(null);
  const [ignored, setIgnored] = useState<string | null>(null);
  const [project, setProject] = useState('');
  const [open, setOpen] = useState<number | null>(() => takeTodoFocus());
  // Tâches ajoutées hors connexion, pas encore reçues par Nova (relues à chaque rechargement de la liste).
  const [pending, setPending] = useState<PendingTodo[]>([]);
  useEffect(() => setPending(pendingTodos()), [todos]);
  const focused = useRef(open);
  useEffect(() => {
    // Arrivée depuis Aujourd'hui : la tâche touchée est ouverte et montrée, une fois la liste chargée.
    if (focused.current === null || !todos) return;
    const id = focused.current;
    focused.current = null;
    if (!todos.some((t) => t.id === id)) {
      // Tâche faite depuis plus d'un jour (ouverte depuis une page ou une conversation) : la Todo ne la montre
      // plus, on le dit et on propose de la remettre à faire.
      void call<Todo[]>('/todos?include_done=true')
        .then((rows) => {
          const t = rows.find((r) => r.id === id);
          if (!t) toast.error('Cette tâche a été supprimée');
          else if (t.done)
            toast(`Déjà faite : ${t.title}`, {
              action: {
                label: 'Remettre à faire',
                onClick: () =>
                  void call(`/todos/${id}`, {
                    method: 'PATCH',
                    body: JSON.stringify({ done: false }),
                  })
                    .then(() => loadTodos())
                    .catch((e: Error) => toast.error(`Tâche non enregistrée : ${e.message}`)),
              },
            });
        })
        .catch(() => undefined);
      return;
    }
    requestAnimationFrame(() =>
      document
        .querySelector(`[data-todo="${id}"]`)
        ?.scrollIntoView({ block: 'center', behavior: 'smooth' })
    );
  }, [todos, loadTodos]);

  // Date repérée dans le titre (« demain 9h », « lundi »…). Le sélecteur manuel l'emporte.
  const detected = useMemo(() => {
    if (when || !draft.trim()) return null;
    const found = parseWhen(draft, macNow());
    return found && found.match !== ignored ? found : null;
  }, [draft, when, ignored]);

  const projects = useMemo(() => [...new Set((todos ?? []).map((t) => t.project))].sort(), [todos]);
  const shown = (todos ?? []).filter(
    (t) => !pendingDeletes.has(t.id) && (!project || t.project === project)
  );
  const groups = BUCKETS.map((b) => ({
    ...b,
    items: shown.filter((t) => todoBucket(t) === b.id).sort(compareTodoWhen),
  })).filter((g) => g.items.length);

  // Écritures en cours : la liste n'est relue qu'après la dernière (cocher vite deux tâches ne fait pas
  // revenir la seconde le temps d'un aller-retour).
  const inflight = useRef(0);
  const patch = async (id: number, body: Partial<Todo>): Promise<boolean> => {
    // Nouvelle heure murale sans instant : l'ancien instant ne vaut plus (le backend recalcule le sien).
    const local =
      'remind_at' in body && !('remind_ts' in body) ? { ...body, remind_ts: null } : body;
    // Valeurs d'avant, prises dans la liste la plus récente et seulement pour les champs modifiés : un retour en
    // arrière ne remet jamais une ligne entière d'un ancien rendu par-dessus des données plus neuves.
    const keys = Object.keys(local) as (keyof Todo)[];
    let before: Partial<Todo> | null = null;
    setTodos((prev) => {
      const cur = prev?.find((t) => t.id === id);
      if (cur) before = Object.fromEntries(keys.map((k) => [k, cur[k]])) as Partial<Todo>;
      return prev?.map((t) => (t.id === id ? { ...t, ...local } : t)) ?? prev;
    });
    let saved = true;
    inflight.current += 1;
    try {
      await call(`/todos/${id}`, { method: 'PATCH', body: JSON.stringify(body) });
    } catch (e) {
      saved = false;
      toast.error(`Tâche non enregistrée : ${(e as Error).message}`);
      // Rien d'enregistré : les champs modifiés reviennent à leur valeur d'avant (une case restait cochée hors
      // connexion), sauf s'ils ont changé de nouveau entre-temps.
      const back = before as Partial<Todo> | null;
      if (back)
        setTodos(
          (prev) =>
            prev?.map((t) =>
              t.id === id &&
              keys.every(
                (k) => (t as Record<string, unknown>)[k] === (local as Record<string, unknown>)[k]
              )
                ? { ...t, ...back }
                : t
            ) ?? prev
        );
    } finally {
      inflight.current -= 1;
    }
    if (inflight.current === 0) void loadTodos();
    return saved;
  };

  // Double clic sur une case : la tâche cochée quitte la liste et la suivante glisse sous le curseur, que le
  // second clic cochait aussi. Un second clic dans la foulée est ignoré.
  const lastToggle = useRef(0);
  const lastRemoveAt = useRef(0);
  // Cochée par erreur : « Annuler » la remet à faire, comme la suppression.
  const toggleDone = async (t: Todo) => {
    const clickedAt = Date.now();
    if (clickedAt - lastToggle.current < 450) return;
    lastToggle.current = clickedAt;
    if (!t.done && t.recur && t.remind_at) {
      // Tâche répétée : elle repart au rappel suivant au lieu d'aller dans « Fait ».
      try {
        const next = await call<Todo>(`/todos/${t.id}`, {
          method: 'PATCH',
          body: JSON.stringify({ done: true }),
        });
        setTodos((prev) => prev?.map((x) => (x.id === t.id ? { ...x, ...next } : x)) ?? prev);
        toast.success(`Fait. Prochaine fois : ${shortDate(next.remind_at)}`, {
          duration: UNDO_MS,
          // Le backend remet la fois d'avant (rappel déjà donné compris) : rien n'est renvoyé de l'appareil.
          action: {
            label: 'Annuler',
            onClick: () =>
              void call<Todo>(`/todos/${t.id}`, {
                method: 'PATCH',
                body: JSON.stringify({ done: false }),
              })
                .then((back) =>
                  setTodos(
                    (prev) => prev?.map((x) => (x.id === t.id ? { ...x, ...back } : x)) ?? prev
                  )
                )
                .catch((e: Error) => toast.error(`Annulation impossible : ${e.message}`)),
          },
        });
      } catch (e) {
        toast.error(`Tâche non enregistrée : ${(e as Error).message}`);
      }
      return;
    }
    const saved = await patch(t.id, { done: !t.done });
    if (saved && !t.done)
      toast.success(`Fait : ${t.title}`, {
        duration: UNDO_MS,
        action: { label: 'Annuler', onClick: () => void patch(t.id, { done: false }) },
      });
  };

  const add = async () => {
    const raw = draft.trim();
    if (!raw) return;
    const remindAt = when || detected?.remindAt || '';
    // « dans 30 min » : l'instant exact part avec l'heure murale (ambiguë au changement d'heure d'automne).
    const remindTs = when ? null : whenInstant(detected);
    // « tous les lundis 9h » : la répétition vient de la phrase (le sélecteur manuel n'en a pas).
    const recur = when ? '' : (detected?.recur ?? '');
    const recurAnchor = when ? '' : (detected?.recurAnchor ?? '');
    // Le titre perd l'expression de date ; s'il ne restait qu'elle, on garde la saisie telle quelle.
    const title = (detected && !when && stripWhen(raw, detected.match)) || raw;
    const pickedWhen = when;
    const pickedPage = page;
    const clientId = newClientId();
    setDraft('');
    setWhen('');
    // La page liée vaut pour cette tâche seulement : la suivante n'en hérite pas sans qu'on le voie.
    setPage(null);
    setIgnored(null);
    try {
      const item = await call<Todo>('/todos', {
        method: 'POST',
        body: JSON.stringify({
          title,
          project: project || 'perso',
          remind_at: remindAt,
          remind_ts: remindTs,
          note: pickedPage?.id ?? '',
          recur,
          recur_anchor: recurAnchor,
          client_id: clientId,
        }),
      });
      setTodos((prev) => [...(prev ?? []), item]);
      if (remindAt)
        toast.success(
          `Rappel posé : ${shortDate(item.remind_at)}${recur ? `, puis ${RECUR_LABELS[recur as Recur]}` : ''}`
        );
    } catch (e) {
      if (e instanceof NovaOfflineError) {
        // Nova injoignable : la tâche attend sur l'appareil et part toute seule quand il répond.
        queueTodo({
          client_id: clientId,
          title,
          project: project || 'perso',
          remind_at: remindAt,
          remind_ts: remindTs,
          note: pickedPage?.id ?? '',
          recur,
          recur_anchor: recurAnchor,
        });
        setPending(pendingTodos());
        toast('Hors connexion : la tâche sera ajoutée dès que Nova répond');
        return;
      }
      // La saisie revient dans le champ (sauf si on a déjà retapé autre chose) pour réessayer.
      setDraft((cur) => cur || raw);
      if (pickedWhen) setWhen((cur) => cur || pickedWhen);
      if (pickedPage) setPage((cur) => cur ?? pickedPage);
      toast.error(`Ajout impossible : ${(e as Error).message}`);
    }
  };

  // La suppression vit hors de la vue (`pendingDeletes` de ./api) : changer de vue pendant le
  // délai ne l'envoie plus d'office, et « Annuler » marche encore depuis une autre vue.
  const remove = (id: number) => {
    if (pendingDeletes.has(id)) return;
    // Double-clic sur la corbeille : la ligne suivante glisse sous le curseur, le second clic la supprimerait aussi.
    const now = Date.now();
    if (now - lastRemoveAt.current < 450) return;
    lastRemoveAt.current = now;
    const item = todos?.find((t) => t.id === id);
    setTodos((prev) => prev?.filter((t) => t.id !== id) ?? prev);
    if (open === id) setOpen(null);
    const timer = setTimeout(async () => {
      try {
        await call(`/todos/${id}`, { method: 'DELETE' });
      } catch (e) {
        // 404 : déjà supprimée ailleurs, c'est ce qu'on voulait.
        if (!(e instanceof HttpError && e.status === 404)) {
          toast.error(`Suppression impossible : ${(e as Error).message}`);
          // Pas supprimée : elle revient dans la liste (hors connexion, elle restait cachée jusqu'à la relecture).
          if (item)
            setTodos((prev) => (prev && !prev.some((x) => x.id === id) ? [...prev, item] : prev));
        }
      }
      pendingDeletes.delete(id);
      // Le message reste tant que la souris est dessus : son « Annuler » ne doit pas survivre à la suppression.
      toast.dismiss(toastId);
      void loadTodos();
    }, UNDO_MS);
    pendingDeletes.set(id, timer);
    const toastId = toast('Tâche supprimée', {
      duration: UNDO_MS,
      action: {
        label: 'Annuler',
        onClick: () => {
          const t = pendingDeletes.get(id);
          // Déjà partie (appli passée en arrière-plan pendant le délai).
          if (!t) return void toast('Tâche déjà supprimée');
          clearTimeout(t);
          pendingDeletes.delete(id);
          if (item)
            setTodos((prev) => (prev && !prev.some((x) => x.id === id) ? [...prev, item] : prev));
          void loadTodos();
        },
      },
    });
  };

  return (
    <div className="flex w-full flex-col">
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void add();
        }}
      >
        <div className="glass focus-within:ring-sys-blue/50 flex items-center gap-2 rounded-full py-1.5 pr-1.5 pl-4 transition-shadow focus-within:ring-2">
          <input
            value={draft}
            onChange={(e) => {
              setDraft(e.target.value);
              if (!e.target.value.trim()) setIgnored(null);
            }}
            placeholder={project ? `Ajouter à ${project}…` : 'Ajouter une tâche, un rappel…'}
            aria-label="Nouvelle tâche"
            data-new-todo
            className="text-label placeholder:text-label-3 text-body lg:text-subhead h-9 min-w-0 flex-1 bg-transparent outline-none"
          />
          <button
            type="submit"
            disabled={!draft.trim()}
            aria-label="Ajouter"
            className="btn-tint hit-44 relative flex h-9 w-9 shrink-0 items-center justify-center rounded-full"
          >
            <Plus className="h-[18px] w-[18px]" strokeWidth={2.5} />
          </button>
        </div>

        <div className="mt-2 ml-1 flex flex-wrap items-center gap-2">
          {detected && (
            <button
              type="button"
              onClick={(e) => {
                setIgnored(detected.match);
                e.currentTarget.closest('form')?.querySelector<HTMLInputElement>('input')?.focus();
              }}
              title="Ignorer cette date"
              aria-label={`Rappel détecté : ${shortDate(detected.remindAt)}. Toucher pour l'ignorer`}
              className="bg-sys-orange/15 text-sys-orange hover:bg-sys-orange/25 text-footnote lg:text-caption inline-flex h-9 items-center gap-1.5 rounded-full pr-2.5 pl-3 font-medium transition-colors lg:h-8"
            >
              <Bell className="h-3.5 w-3.5 shrink-0" />
              Rappel : {shortDate(detected.remindAt)}
              {detected.recur && `, puis ${RECUR_LABELS[detected.recur]}`}
              <X className="h-3.5 w-3.5 shrink-0 opacity-80" />
            </button>
          )}
          <PageLinkPicker value={page} onChange={setPage} />
          {/* Date choisie dans le sélecteur du système (roue sur iPhone, calendrier ailleurs) : la pastille
              montre la date en clair plutôt que le champ brut « jj/mm/aaaa --:-- ». */}
          <span
            className={cx(
              'text-footnote lg:text-caption relative inline-flex h-9 max-w-full items-center rounded-full transition-colors lg:h-8',
              when ? 'bg-sys-orange/15 text-sys-orange' : 'text-label-2 hover:bg-fill-3'
            )}
          >
            <button
              type="button"
              onClick={() => {
                const input = dateRef.current;
                if (!input) return;
                try {
                  input.showPicker();
                } catch {
                  input.focus();
                }
              }}
              className={cx('inline-flex h-full items-center gap-1.5 pl-3', when ? 'pr-1' : 'pr-3')}
            >
              <CalendarClock className="h-3.5 w-3.5 shrink-0" />
              {when ? `Rappel : ${shortDate(when)}` : 'Date précise'}
            </button>
            {when && (
              <button
                type="button"
                onClick={() => setWhen('')}
                aria-label="Retirer la date"
                className="flex h-full w-8 items-center justify-center"
              >
                <X className="h-3.5 w-3.5 opacity-80" />
              </button>
            )}
            <input
              ref={dateRef}
              type="datetime-local"
              lang="fr"
              value={when}
              onChange={(e) => setWhen(e.target.value)}
              aria-label="Date du rappel"
              tabIndex={-1}
              className="pointer-events-none absolute bottom-0 left-3 h-px w-px [color-scheme:dark] opacity-0"
            />
          </span>
        </div>
      </form>

      {projects.length > 1 && (
        <div className="mt-3 scrollbar-none overflow-x-auto">
          <Segmented
            label="Projet"
            size="sm"
            value={project}
            onChange={setProject}
            options={['', ...projects].map((p) => ({ id: p, label: p || 'Tout' }))}
            className="w-max"
          />
        </div>
      )}

      <div className="mt-5 space-y-6 pb-6">
        {pending.length > 0 && (
          <section>
            <SectionHeader>
              <span className="text-label-2 text-footnote lg:text-caption font-semibold">
                En attente d&apos;envoi
              </span>
            </SectionHeader>
            <ul className="cell rounded-card divide-separator divide-y overflow-hidden">
              {pending.map((p) => (
                <li key={p.client_id} className="flex items-start gap-3 px-3.5 py-3 lg:py-2.5">
                  <CloudOff className="text-label-3 mt-0.5 h-4 w-4 shrink-0" aria-hidden />
                  <div className="min-w-0 flex-1">
                    <p className="text-label-2 text-body lg:text-subhead">{p.title}</p>
                    <p className="text-label-3 text-footnote lg:text-caption">
                      Envoyée dès que Nova répond
                      {p.remind_at ? ` · rappel ${shortDate(p.remind_at)}` : ''}
                    </p>
                  </div>
                </li>
              ))}
            </ul>
          </section>
        )}
        {todos === null && pending.length === 0 && (
          // Premier chargement : rien en cache. Une erreur le dit (avec de quoi réessayer) au lieu d'une liste vide.
          <div className="pt-10 text-center">
            {data.todosError ? (
              <>
                <p className="text-sys-red text-subhead">Todo injoignable : {data.todosError}</p>
                <button
                  type="button"
                  onClick={() => void loadTodos()}
                  className="text-sys-blue text-subhead mt-2 min-h-11 font-semibold"
                >
                  Réessayer
                </button>
              </>
            ) : (
              <Loader2
                className="text-label-3 mx-auto h-6 w-6 animate-spin"
                aria-label="Chargement"
              />
            )}
          </div>
        )}
        {todos !== null && groups.length === 0 && pending.length === 0 && (
          <p className="text-label-2 text-subhead pt-10 text-center">Rien à faire. Profites-en.</p>
        )}
        {groups.map((g) => (
          <section key={g.id}>
            <SectionHeader
              aside={
                <span className="text-label-2 text-footnote lg:text-caption tabular-nums">
                  {g.items.length}
                </span>
              }
            >
              <span className={cx('text-footnote lg:text-caption font-semibold', g.tone)}>
                {g.label}
              </span>
            </SectionHeader>
            <ul className="cell rounded-card overflow-hidden">
              {g.items.map((t, i) => {
                const { text: whenTxt, byDue } = todoWhenLabel(t);
                return (
                  <li key={t.id} data-todo={t.id} className="group relative">
                    {i > 0 && (
                      <span className="bg-separator pointer-events-none absolute top-0 right-0 left-[52px] h-px lg:left-12" />
                    )}
                    <div className="cell-press hover:bg-cell-hover flex items-start gap-3 px-3.5 py-3 lg:py-2.5">
                      <span className="pt-px">
                        <RoundCheck
                          done={t.done}
                          onClick={() => void toggleDone(t)}
                          label={t.title}
                        />
                      </span>
                      {/* Le bouton du titre couvre toute la colonne (after:inset-0) : un tap
                          n'importe où sur la ligne la déplie, la pastille du ticket passe au-dessus. */}
                      <div className="relative min-w-0 flex-1">
                        <button
                          type="button"
                          onClick={() => setOpen(open === t.id ? null : t.id)}
                          aria-expanded={open === t.id}
                          className={cx(
                            'text-body lg:text-subhead focus-visible:after:ring-sys-blue/60 block w-full min-w-0 rounded-[8px] text-left [overflow-wrap:anywhere] outline-none after:absolute after:inset-0 focus-visible:after:rounded-[8px] focus-visible:after:ring-2',
                            t.done ? 'text-label-3 line-through' : 'text-label'
                          )}
                        >
                          {t.title}
                        </button>
                        <div className="text-label-2 text-footnote lg:text-caption mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 lg:mt-0.5">
                          <span className="inline-flex items-center gap-1.5 whitespace-nowrap">
                            <span
                              className={cx('h-1.5 w-1.5 rounded-full', PRIO_DOT[t.priority])}
                            />
                            {t.project}
                          </span>
                          {whenTxt && (
                            <span
                              className={cx(
                                'inline-flex items-center gap-1 whitespace-nowrap',
                                g.id === 'retard'
                                  ? 'text-sys-red'
                                  : t.remind_at
                                    ? 'text-sys-orange'
                                    : ''
                              )}
                            >
                              {t.remind_at && !byDue && <Bell className="h-3 w-3" />}
                              {whenTxt}
                            </span>
                          )}
                          {t.recur && t.recur in RECUR_LABELS && (
                            <span className="inline-flex items-center gap-1 whitespace-nowrap">
                              <Repeat className="h-3 w-3" aria-hidden />
                              {RECUR_LABELS[t.recur as Recur]}
                            </span>
                          )}
                          {t.notes && <span className="whitespace-nowrap">note</span>}
                          {t.note && t.note_title && (
                            <LinkChip
                              kind="note"
                              label={t.note_title}
                              icon={t.note_icon}
                              onOpen={() => gotoNote(t.note!)}
                            />
                          )}
                          {t.conversation && t.conversation_title && (
                            <LinkChip
                              kind="conversation"
                              label={t.conversation_title}
                              onOpen={() => gotoConversation(t.conversation!)}
                            />
                          )}
                          {t.ticket && (
                            <TicketChip
                              n={t.ticket}
                              onOpen={onOpenTicket}
                              className="inline-flex lg:hidden"
                            />
                          )}
                          {/* Ticket d'un autre dépôt (réglage changé) : affiché, jamais ouvert ici. */}
                          {!t.ticket && t.ticket_elsewhere && (
                            <span
                              className="text-label-3 text-footnote lg:text-caption tabular-nums"
                              title="Ticket d'un autre dépôt que celui des tickets actuel"
                            >
                              {t.ticket_elsewhere}
                            </span>
                          )}
                        </div>
                      </div>
                      {t.ticket && (
                        <TicketChip
                          n={t.ticket}
                          onOpen={onOpenTicket}
                          className="hidden lg:inline-flex"
                        />
                      )}
                      <button
                        type="button"
                        onClick={() => remove(t.id)}
                        className="text-label-2 hover:bg-sys-red/15 hover:text-sys-red hit-44 relative -mr-1.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-full opacity-0 transition group-hover:opacity-100 focus-visible:opacity-100 lg:mr-0 lg:h-6 lg:w-6 [@media(hover:none)]:opacity-100"
                        aria-label={`Supprimer ${t.title}`}
                      >
                        <Trash2 className="h-[15px] w-[15px] lg:h-3.5 lg:w-3.5" />
                      </button>
                    </div>
                    {open === t.id && (
                      <TodoEditor
                        todo={t}
                        onSave={(b) => patch(t.id, b)}
                        onClose={() => setOpen(null)}
                      />
                    )}
                  </li>
                );
              })}
            </ul>
          </section>
        ))}
      </div>
    </div>
  );
}

/** Pastille du ticket lié : sous le titre au téléphone, à droite au bureau. */
function TicketChip({
  n,
  onOpen,
  className,
}: {
  n: number;
  onOpen: (n: number) => void;
  className?: string;
}) {
  return (
    <button
      type="button"
      onClick={() => onOpen(n)}
      aria-label={`Ouvrir le ticket ${n}`}
      className={cx(
        'bg-fill-3 text-label-2 hover:bg-fill-2 hover:text-label text-footnote lg:text-caption hit-44 relative z-10 h-7 shrink-0 items-center gap-1 rounded-full px-2 tabular-nums transition-colors lg:h-6',
        className ?? 'inline-flex'
      )}
    >
      <Ticket className="h-3.5 w-3.5 lg:h-3 lg:w-3" />#{n}
    </button>
  );
}

/**
 * Champ date ou date et heure enregistré quand on le quitte (ou sur Entrée), ou 1,5 s après le dernier
 * changement (sélecteurs du téléphone, qui gardent le champ actif), jamais à chaque frappe : en tapant l'année,
 * le navigateur passe par 0002, 0020, 0202… qui partaient chacune au serveur (et remettaient le rappel à « pas
 * encore donné »). Une valeur incomplète ou hors des années 2000 à 2100 est abandonnée. Non contrôlé, avec la
 * valeur du serveur pour clé : un changement venu d'ailleurs le remet à jour.
 */
function DateField({
  type,
  value,
  onCommit,
  className,
}: {
  type: 'date' | 'datetime-local';
  value: string;
  onCommit: (v: string) => void;
  className: string;
}) {
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const sent = useRef(value);
  // Valeur changée d'ailleurs (raccourci « Ce soir 18h », autre appareil) : c'est elle qui est enregistrée
  // désormais, sinon revenir à l'ancienne ou vider le champ ne partirait jamais.
  useEffect(() => {
    sent.current = value;
  }, [value]);
  const ok = (el: HTMLInputElement) => {
    const year = Number(el.value.slice(0, 4));
    // Champ à moitié effacé : sa valeur est vide aussi, mais badInput le distingue d'un champ vidé exprès.
    if (el.value === '') return !el.validity.badInput;
    return el.validity.valid && year >= 2000 && year <= 2100;
  };
  const commit = (el: HTMLInputElement, final: boolean) => {
    if (timer.current) clearTimeout(timer.current);
    timer.current = null;
    if (!ok(el)) {
      if (final) el.value = value;
      return;
    }
    if (el.value === sent.current) return;
    sent.current = el.value;
    onCommit(el.value);
  };
  useEffect(
    () => () => {
      if (timer.current) clearTimeout(timer.current);
    },
    []
  );
  return (
    <input
      key={value}
      type={type}
      lang="fr"
      defaultValue={value}
      onChange={(e) => {
        const el = e.currentTarget;
        if (timer.current) clearTimeout(timer.current);
        timer.current = setTimeout(() => commit(el, false), 1500);
      }}
      onBlur={(e) => commit(e.currentTarget, true)}
      onKeyDown={(e) => e.key === 'Enter' && commit(e.currentTarget, true)}
      className={className}
    />
  );
}

// Reports en un geste, comme dans Rappels d'iOS : dans 1 h, puis les mêmes choix que le menu d'un ticket.
// « Dans 1 h » porte aussi l'instant exact (une heure réelle) : au changement d'heure, l'heure affichée seule
// désignerait parfois l'heure déjà passée et le rappel partirait aussitôt.
function quickTimes(): { label: string; value: string; ts?: number }[] {
  const now = macNow();
  return [
    {
      label: 'Dans 1 h',
      value: localStamp(new Date(now.getTime() + 3600_000)),
      ts: Math.floor(Date.now() / 1000) + 3600,
    },
    ...reminderPresets(now).map((p) => ({ label: p.label, value: p.at })),
  ];
}

function TodoEditor({
  todo,
  onSave,
  onClose,
}: {
  todo: Todo;
  /** Vrai une fois enregistré (un message de réussite ne part qu'à ce moment-là). */
  onSave: (b: Partial<Todo>) => Promise<boolean>;
  /** Échap : la tâche se replie (les champs s'enregistrent en perdant le focus). */
  onClose: () => void;
}) {
  const [notes, setNotes] = useState(todo.notes);
  // Enregistrées en tapant (après une courte pause) et à la sortie du champ : un rechargement ou une fermeture
  // de l'onglet sans clic ailleurs les perdait.
  const savedNotes = useRef(todo.notes);
  const saveNotes = (value: string) => {
    if (value === savedNotes.current) return;
    savedNotes.current = value;
    onSave({ notes: value });
  };
  const saveRef = useRef(saveNotes);
  saveRef.current = saveNotes;
  useEffect(() => {
    const timer = window.setTimeout(() => saveRef.current(notes), 700);
    return () => window.clearTimeout(timer);
  }, [notes]);
  const notesRef = useRef(notes);
  notesRef.current = notes;
  useEffect(() => {
    const flush = () => saveRef.current(notesRef.current);
    window.addEventListener('pagehide', flush);
    return () => {
      window.removeEventListener('pagehide', flush);
      flush();
    };
  }, []);
  // 16 px au téléphone : en dessous, iOS zoome sur le champ touché.
  const field =
    'bg-fill-3 text-label text-callout lg:text-footnote h-9 rounded-[10px] px-2.5 outline-none focus:ring-2 focus:ring-sys-blue/50 lg:h-7';
  const label = 'text-label-2 text-footnote lg:text-caption flex items-center gap-2';
  return (
    <div
      className="animate-rise space-y-2.5 pr-3.5 pb-3.5 pl-[52px] lg:pl-12"
      onKeyDown={(e) => {
        if (e.key !== 'Escape' || e.defaultPrevented || e.nativeEvent.isComposing) return;
        (document.activeElement as HTMLElement | null)?.blur(); // enregistre le champ en cours
        onClose();
      }}
    >
      <input
        // Titre modifiable ici (le titre de la ligne déplie la tâche) ; Entrée ou sortie du champ enregistre.
        key={`title-${todo.title}`}
        defaultValue={todo.title}
        aria-label="Titre de la tâche"
        maxLength={500}
        onKeyDown={(e) => {
          if (e.key === 'Enter') {
            e.preventDefault();
            e.currentTarget.blur();
          } else if (e.key === 'Escape') {
            // Titre changé : Échap l'annule seulement ; inchangé, Échap replie la tâche.
            if (e.currentTarget.value !== todo.title) e.preventDefault();
            e.currentTarget.value = todo.title;
            e.currentTarget.blur();
          }
        }}
        onBlur={(e) => {
          const v = e.target.value.trim();
          if (!v) e.target.value = todo.title;
          else if (v !== todo.title) onSave({ title: v });
        }}
        className="bg-fill-3 text-label focus:ring-sys-blue/50 text-callout lg:text-footnote h-10 w-full rounded-[12px] px-3 font-medium outline-none focus:ring-2 lg:h-8"
      />
      <textarea
        value={notes}
        onChange={(e) => setNotes(e.target.value)}
        onBlur={() => saveNotes(notes)}
        rows={2}
        placeholder="Notes…"
        aria-label="Notes"
        className="bg-fill-3 text-label placeholder:text-label-3 focus:ring-sys-blue/50 text-callout lg:text-footnote w-full resize-none rounded-[12px] px-3 py-2 outline-none focus:ring-2"
      />
      <Segmented
        label="Priorité"
        size="sm"
        value={todo.priority}
        onChange={(p) => onSave({ priority: p })}
        options={PRIORITIES}
        className="w-max"
      />
      {!todo.done && (
        <div
          className="flex flex-wrap items-center gap-1.5"
          role="group"
          aria-label="Reporter le rappel"
        >
          <span className={cx(label, 'mr-1')}>Me le rappeler</span>
          {quickTimes().map((q) => (
            <button
              key={q.label}
              type="button"
              onClick={() => {
                void onSave(
                  q.ts ? { remind_at: q.value, remind_ts: q.ts } : { remind_at: q.value }
                ).then((ok) => ok && toast.success(`Rappel : ${shortDate(q.value)}`));
              }}
              className="bg-fill-3 text-label hover:bg-fill-2 text-footnote lg:text-caption h-8 rounded-full px-3 font-medium lg:h-7"
            >
              {q.label}
            </button>
          ))}
        </div>
      )}
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <label className={label}>
          <Bell className="h-3.5 w-3.5 lg:h-3 lg:w-3" /> Rappel
          <DateField
            type="datetime-local"
            value={todo.remind_at}
            onCommit={(v) => onSave({ remind_at: v })}
            className={field + ' [color-scheme:dark]'}
          />
        </label>
        <label className={label}>
          <Repeat className="h-3.5 w-3.5 lg:h-3 lg:w-3" /> Répéter
          <select
            value={todo.recur ?? ''}
            onChange={(e) => {
              if (e.target.value && !todo.remind_at) {
                toast.error("Pose d'abord un rappel : c'est la première fois de la répétition");
                return;
              }
              onSave({ recur: e.target.value });
            }}
            className={field + ' [color-scheme:dark]'}
            aria-label="Répéter le rappel"
          >
            <option value="">Jamais</option>
            {(Object.keys(RECUR_LABELS) as Recur[]).map((r) => (
              <option key={r} value={r}>
                {RECUR_LABELS[r]}
              </option>
            ))}
          </select>
        </label>
        <label className={label}>
          Échéance
          <DateField
            type="date"
            value={todo.due}
            onCommit={(v) => onSave({ due: v })}
            className={field + ' [color-scheme:dark]'}
          />
        </label>
      </div>
      <div className={cx(label, 'flex-wrap')}>
        Projet
        <input
          key={`p-${todo.project}`}
          defaultValue={todo.project}
          onBlur={(e) =>
            e.target.value &&
            e.target.value !== todo.project &&
            onSave({ project: e.target.value.toLowerCase() })
          }
          className={field + ' w-28'}
          aria-label="Projet"
        />
        Ticket #
        <input
          // Valeur refusée (ticket introuvable) : le champ revient à celle enregistrée.
          key={`t-${todo.ticket ?? ''}`}
          defaultValue={todo.ticket ?? ''}
          inputMode="numeric"
          onBlur={(e) => {
            const n = Number(e.target.value.replace('#', '')) || 0;
            if (n !== (todo.ticket ?? 0)) onSave({ ticket: n });
          }}
          className={field + ' w-20'}
          aria-label="Ticket lié"
        />
      </div>
      <div className={label}>
        Page liée
        <PageLinkPicker
          value={
            todo.note
              ? {
                  id: todo.note,
                  title: todo.note_title ?? 'Page supprimée',
                  icon: todo.note_icon ?? '',
                  parent: null,
                }
              : null
          }
          onChange={(p) =>
            onSave({ note: p?.id ?? '', note_title: p?.title ?? null, note_icon: p?.icon ?? '' })
          }
          side="top"
        />
      </div>
    </div>
  );
}
