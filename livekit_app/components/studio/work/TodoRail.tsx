'use client';

import { useEffect, useMemo, useRef, useState } from 'react';
import {
  ArrowUp,
  Bell,
  CalendarClock,
  CalendarDays,
  Check,
  CloudOff,
  FileText,
  Loader2,
  MessageSquare,
  Plus,
  Repeat,
  Ticket,
  Trash2,
  X,
} from 'lucide-react';
import { toast } from 'sonner';
import { SwipeRow } from '../SwipeRow';
import { SectionHeader, cx, smoothScroll } from '../ui';
import { AgendaView } from './AgendaView';
import { TodoSheet } from './TodoSheet';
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
  newClientId,
  pendingDeletes,
  pendingTodos,
  queueTodo,
  shortDate,
  takeTodoFocus,
  todoBucket,
  todoWhenLabel,
} from './api';
import { macNow } from './clock';
import { PageLinkPicker, type PageLite, gotoConversation, gotoNote } from './links';
import { RECUR_LABELS, type Recur, parseWhen, stripWhen, whenInstant } from './when';

// Todo et rappels, en listes groupées façon Rappels d'iOS : la liste ou l'agenda, un champ toujours sous le pouce (en
// haut sur grand écran), et la fiche d'une tâche au toucher (TodoSheet.tsx). Une ligne ne montre que son échéance ;
// balayée, elle découvre « Supprimer ».

const BUCKETS: { id: TodoBucket; label: string }[] = [
  { id: 'retard', label: 'En retard' },
  { id: 'aujourdhui', label: "Aujourd'hui" },
  { id: 'bientot', label: '7 prochains jours' },
  { id: 'plustard', label: 'Plus tard' },
  { id: 'fait', label: 'Fait' },
];
/** Temps pendant lequel une tâche cochée reste à sa place, barrée, avant de rejoindre « Fait ». */
const LEAVE_MS = 1200;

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
  mode,
  project,
}: {
  data: WorkData;
  onOpenTicket: (n: number) => void;
  mode: 'liste' | 'agenda';
  /** Projet affiché (vide : tous) ; une tâche ajoutée y entre. */
  project: string;
}) {
  const { todos, setTodos, loadTodos } = data;
  const [draft, setDraft] = useState('');
  const [when, setWhen] = useState('');
  const dateRef = useRef<HTMLInputElement | null>(null);
  const [page, setPage] = useState<PageLite | null>(null);
  const [ignored, setIgnored] = useState<string | null>(null);
  const [showDone, setShowDone] = useState(false);
  // Tâches cochées ici : encore à leur place, le temps de voir la coche.
  const [leaving, setLeaving] = useState<Map<number, TodoBucket>>(() => new Map());
  const leave = (t: Todo) => {
    setLeaving((m) => new Map(m).set(t.id, todoBucket(t)));
    window.setTimeout(
      () =>
        setLeaving((m) => {
          const next = new Map(m);
          next.delete(t.id);
          return next;
        }),
      LEAVE_MS
    );
  };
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
        ?.scrollIntoView({ block: 'center', behavior: smoothScroll() })
    );
  }, [todos, loadTodos]);

  // Date repérée dans le titre (« demain 9h », « lundi »…). Le sélecteur manuel l'emporte.
  const detected = useMemo(() => {
    if (when || !draft.trim()) return null;
    const found = parseWhen(draft, macNow());
    return found && found.match !== ignored ? found : null;
  }, [draft, when, ignored]);

  const shown = (todos ?? []).filter(
    (t) => !pendingDeletes.has(t.id) && (!project || t.project === project)
  );
  const groups = BUCKETS.map((b) => ({
    ...b,
    items: shown.filter((t) => (leaving.get(t.id) ?? todoBucket(t)) === b.id).sort(compareTodoWhen),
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
    if (!t.done) leave(t);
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
      // L'agenda ne montre que ce qui a une date : sans ce mot, la tâche semblerait perdue.
      else if (mode === 'agenda') toast.success('Ajoutée à la liste, sans date');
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

  // Champ d'ajout : ses réglages (rappel reconnu, date, page) ne s'affichent que pendant qu'on écrit.
  const inputRef = useRef<HTMLInputElement | null>(null);
  const [writing, setWriting] = useState(false);
  const blurTimer = useRef<number | undefined>(undefined);
  const details = writing || Boolean(draft.trim() || when || page);
  const formRef = useRef<HTMLFormElement | null>(null);
  // Au téléphone, il flotte au-dessus des onglets : les messages passagers (« Annuler ») se posent plus haut que lui.
  useEffect(() => {
    const el = formRef.current;
    if (!el) return;
    const root = document.documentElement;
    const place = () => {
      if (getComputedStyle(el).position !== 'fixed') root.style.removeProperty('--toast-bottom');
      else
        root.style.setProperty(
          '--toast-bottom',
          `${Math.round(root.clientHeight - el.getBoundingClientRect().top) + 8}px`
        );
    };
    place();
    const watch = new ResizeObserver(place);
    watch.observe(el);
    // Le mini-lecteur ou le flash info arrive : le champ monte sans changer de taille, la marge de la page, si.
    const pageEl = el.closest('.todo-page');
    if (pageEl) watch.observe(pageEl, { box: 'border-box' });
    window.addEventListener('resize', place);
    return () => {
      watch.disconnect();
      window.removeEventListener('resize', place);
      root.style.removeProperty('--toast-bottom');
    };
  }, []);
  const chip =
    'glass-thick text-label text-footnote hit-44 relative inline-flex h-[34px] shrink-0 items-center gap-1.5 rounded-full px-3 font-medium whitespace-nowrap';

  const current = open === null ? undefined : (todos ?? []).find((t) => t.id === open);
  return (
    <div className="flex w-full flex-col">
      <form
        ref={formRef}
        onSubmit={(e) => {
          e.preventDefault();
          void add();
        }}
        onFocus={() => {
          window.clearTimeout(blurTimer.current);
          setWriting(true);
        }}
        // Un peu plus tard : toucher une pastille retire d'abord le focus au champ, elle ne doit pas partir avant.
        onBlur={() => {
          blurTimer.current = window.setTimeout(() => setWriting(false), 250);
        }}
        className="todo-add fixed inset-x-4 z-[18] flex flex-col-reverse gap-2.5 lg:static lg:mb-5 lg:flex-col"
      >
        <div className="glass-thick flex items-center gap-1 rounded-[26px] p-1.5 pl-4 transition-[border-color] focus-within:border-white/25">
          <input
            ref={inputRef}
            value={draft}
            onChange={(e) => {
              setDraft(e.target.value);
              if (!e.target.value.trim()) setIgnored(null);
            }}
            placeholder={project ? `Ajouter à ${project}…` : 'Une tâche, un rappel…'}
            aria-label="Nouvelle tâche"
            data-new-todo
            enterKeyHint="done"
            autoComplete="off"
            className="text-label placeholder:text-label-3 h-[38px] min-w-0 flex-1 bg-transparent text-[16px] outline-none lg:h-9 lg:text-[15px]"
          />
          {draft.trim() ? (
            <button
              type="submit"
              aria-label="Ajouter"
              className="btn-tint hit-44 relative flex h-[38px] w-[38px] shrink-0 items-center justify-center rounded-full lg:h-9 lg:w-9"
            >
              <ArrowUp className="h-[18px] w-[18px]" strokeWidth={2.5} aria-hidden />
            </button>
          ) : (
            <button
              type="button"
              aria-label="Écrire une tâche"
              onClick={() => inputRef.current?.focus()}
              className="text-label hit-44 relative flex h-[38px] w-[38px] shrink-0 items-center justify-center rounded-full lg:h-9 lg:w-9"
            >
              <Plus className="h-5 w-5" aria-hidden />
            </button>
          )}
        </div>

        {details && (
          <div className="flex flex-wrap items-center gap-2">
            {/* En premier : son menu, large, part du bord gauche et tient sur tous les téléphones. */}
            <PageLinkPicker
              value={page}
              onChange={setPage}
              side="auto"
              className="glass-thick !text-label font-medium"
            />
            {detected && (
              <button
                type="button"
                onClick={() => {
                  setIgnored(detected.match);
                  inputRef.current?.focus();
                }}
                title="Ignorer cette date"
                aria-label={`Rappel détecté : ${shortDate(detected.remindAt)}. Toucher pour l'ignorer`}
                className={chip}
              >
                <Bell className="text-sys-blue h-[15px] w-[15px] shrink-0" aria-hidden />
                {shortDate(detected.remindAt)}
                {detected.recur && `, puis ${RECUR_LABELS[detected.recur]}`}
                <X className="text-label-2 h-3.5 w-3.5 shrink-0" aria-hidden />
              </button>
            )}
            {/* Date choisie dans le sélecteur du système (roue sur iPhone, calendrier ailleurs) : la pastille
                montre la date en clair plutôt que le champ brut « jj/mm/aaaa --:-- ». */}
            <span className="relative">
              <button
                type="button"
                onClick={() => {
                  const input = dateRef.current;
                  if (!input) return;
                  // Safari ne donne pas le focus à un bouton touché : sans lui, ces pastilles s'en iraient, et le
                  // sélecteur avec elles.
                  input.focus();
                  try {
                    input.showPicker();
                  } catch {
                    /* pas de sélecteur : le champ a le focus */
                  }
                }}
                className={cx(chip, when && 'pr-9')}
              >
                <CalendarClock
                  className={cx('h-[15px] w-[15px] shrink-0', when && 'text-sys-blue')}
                  aria-hidden
                />
                {when ? shortDate(when) : 'Date'}
              </button>
              {when && (
                <button
                  type="button"
                  onClick={() => setWhen('')}
                  aria-label="Retirer la date"
                  className="text-label-2 absolute inset-y-0 right-0 flex w-9 items-center justify-center"
                >
                  <X className="h-3.5 w-3.5" aria-hidden />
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
        )}
      </form>

      <div className="space-y-6">
        {pending.length > 0 && (
          <section>
            <SectionHeader>En attente d&apos;envoi</SectionHeader>
            <ul className="cell rounded-card divide-inset overflow-hidden [--sep-inset:52px]">
              {pending.map((p) => (
                <li key={p.client_id} className="flex items-start gap-3 px-3.5 py-3 lg:py-2.5">
                  <CloudOff
                    className="text-label-3 mt-0.5 h-[22px] w-[22px] shrink-0 p-0.5"
                    aria-hidden
                  />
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
        {todos !== null && mode === 'agenda' && <AgendaView todos={shown} onOpen={setOpen} />}
        {todos !== null && mode === 'liste' && (
          <>
            {!groups.some((g) => g.id !== 'fait') && pending.length === 0 && (
              <p className="text-label-2 text-subhead py-10 text-center">
                Rien à faire{project ? ` dans ${project}` : ''}. Profites-en.
              </p>
            )}
            {groups.map((g) => {
              const folded = g.id === 'fait' && !showDone;
              return (
                <section key={g.id} aria-label={g.label}>
                  <SectionHeader
                    aside={
                      g.id === 'fait' ? (
                        <button
                          type="button"
                          onClick={() => setShowDone((v) => !v)}
                          aria-expanded={!folded}
                          className="text-sys-blue text-footnote lg:text-caption hit-44 relative"
                        >
                          {folded ? `Afficher ${g.items.length}` : 'Masquer'}
                        </button>
                      ) : (
                        <span className="text-label-2 text-footnote lg:text-caption tabular-nums">
                          {g.items.length}
                        </span>
                      )
                    }
                  >
                    <span className="text-footnote lg:text-caption">{g.label}</span>
                  </SectionHeader>
                  {!folded && (
                    <ul className="cell rounded-card divide-inset overflow-hidden [--sep-inset:52px] [&>li+li]:before:z-10">
                      {g.items.map((t) => (
                        <TodoRow
                          key={t.id}
                          t={t}
                          late={g.id === 'retard'}
                          onToggle={() => void toggleDone(t)}
                          onOpen={() => setOpen(t.id)}
                          onDelete={() => remove(t.id)}
                          onOpenTicket={onOpenTicket}
                        />
                      ))}
                    </ul>
                  )}
                </section>
              );
            })}
          </>
        )}
      </div>

      {current && (
        <TodoSheet
          key={current.id}
          todo={current}
          onSave={(b) => patch(current.id, b)}
          onToggle={() => void toggleDone(current)}
          onDelete={() => remove(current.id)}
          onClose={() => setOpen(null)}
          onOpenTicket={onOpenTicket}
          onOpenNote={gotoNote}
          onOpenConversation={gotoConversation}
        />
      )}
    </div>
  );
}

/** Une tâche : sa case, son titre, et dessous seulement son échéance (et le ticket lié, qui s'ouvre d'ici). */
function TodoRow({
  t,
  late,
  onToggle,
  onOpen,
  onDelete,
  onOpenTicket,
}: {
  t: Todo;
  late: boolean;
  onToggle: () => void;
  onOpen: () => void;
  onDelete: () => void;
  onOpenTicket: (n: number) => void;
}) {
  const { text: when, byDue } = todoWhenLabel(t);
  const recur = t.recur && t.recur in RECUR_LABELS ? RECUR_LABELS[t.recur as Recur] : '';
  const WhenIcon = recur ? Repeat : t.remind_at && !byDue ? Bell : CalendarDays;
  return (
    <li data-todo={t.id} className="group scroll-my-24">
      <SwipeRow label={`Supprimer ${t.title}`} onDelete={onDelete} className="cell">
        <div className="hover:bg-cell-hover flex items-start gap-3 px-3.5 py-3 transition-colors lg:py-2.5">
          <span className="pt-px">
            <RoundCheck done={t.done} onClick={onToggle} label={t.title} />
          </span>
          {/* Le bouton du titre couvre toute la colonne (after:inset-0) : un toucher n'importe où sur la ligne ouvre
              la tâche, la pastille du ticket passe au-dessus. */}
          <div className="relative min-w-0 flex-1">
            <button
              type="button"
              onClick={onOpen}
              aria-haspopup="dialog"
              className={cx(
                'text-body lg:text-subhead focus-visible:after:ring-sys-blue/60 block w-full min-w-0 rounded-[8px] text-left [overflow-wrap:anywhere] outline-none after:absolute after:inset-0 focus-visible:after:rounded-[8px] focus-visible:after:ring-2',
                t.done ? 'text-label-3 line-through' : 'text-label'
              )}
            >
              {t.title}
            </button>
            {(when ||
              recur ||
              t.ticket ||
              t.ticket_elsewhere ||
              t.note ||
              t.conversation ||
              t.priority === 'haute') && (
              <div className="text-label-2 text-footnote lg:text-caption mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 lg:mt-0.5">
                {(when || recur) && (
                  <span
                    className={cx(
                      'inline-flex items-center gap-1.5',
                      late && !t.done && 'text-sys-red'
                    )}
                  >
                    <WhenIcon className="h-3 w-3 shrink-0" aria-hidden />
                    {[when, recur].filter(Boolean).join(', ')}
                  </span>
                )}
                {t.priority === 'haute' && !t.done && <span>priorité haute</span>}
                {t.note && t.note_title && (
                  <FileText className="h-3 w-3" aria-label={`Page liée : ${t.note_title}`} />
                )}
                {t.conversation && t.conversation_title && (
                  <MessageSquare
                    className="h-3 w-3"
                    aria-label={`Conversation liée : ${t.conversation_title}`}
                  />
                )}
                {t.ticket && <TicketChip n={t.ticket} onOpen={onOpenTicket} />}
                {/* Ticket d'un autre dépôt (réglage changé) : affiché, jamais ouvert ici. */}
                {!t.ticket && t.ticket_elsewhere && (
                  <span
                    className="tabular-nums"
                    title="Ticket d'un autre dépôt que celui des tickets actuel"
                  >
                    {t.ticket_elsewhere}
                  </span>
                )}
              </div>
            )}
          </div>
          {/* À la souris : la corbeille au survol. Au doigt, la ligne se balaie (SwipeRow). */}
          <button
            type="button"
            onClick={onDelete}
            className="text-label-2 hover:bg-sys-red/15 hover:text-sys-red hit-44 relative hidden h-7 w-7 shrink-0 items-center justify-center rounded-full opacity-0 transition group-hover:opacity-100 focus-visible:opacity-100 [@media(hover:hover)]:flex"
            aria-label={`Supprimer ${t.title}`}
          >
            <Trash2 className="h-4 w-4" aria-hidden />
          </button>
        </div>
      </SwipeRow>
    </li>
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
