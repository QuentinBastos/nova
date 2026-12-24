'use client';

import { memo, useEffect, useRef, useState } from 'react';
import { Bell, Check, ChevronRight, Play, Ticket } from 'lucide-react';
import { toast } from 'sonner';
import { PageHeader } from '../PageHeader';
import { useProfile } from '../profile';
import { SectionHeader, cx } from '../ui';
import { StepRing } from './Board';
import { StaleBanner } from './Workspace';
import {
  type Todo,
  type TodoBucket,
  UNDO_MS,
  type WorkData,
  call,
  compareTodoWhen,
  isEvening,
  nextDayTodos,
  requestTodoFocus,
  ticketBlocked,
  ticketRunning,
  todoBucket,
  todoWhenLabel,
} from './api';
import { macNow } from './clock';

// Page « Aujourd'hui » : une phrase dit la journée, avec le flash info ; dessous, au plus deux tâches (retards
// d'abord), le ticket en cours et sa prochaine étape, le soir ce qui attend demain, et la semaine au toucher. Le
// détail vit dans les vues Todo et Tickets.

/** Tâches montrées ici ; les autres sont comptées dans « Tout voir ». */
const SHOWN = 2;
const WORDS = ['', 'Une', 'Deux', 'Trois', 'Quatre', 'Cinq', 'Six', 'Sept', 'Huit', 'Neuf', 'Dix'];

/** Temps pendant lequel une tâche cochée reste visible, barrée, avant de quitter la liste. */
const LEAVE_MS = 1200;

const sectionTitle = 'text-footnote lg:text-caption font-semibold';
const row =
  'hover:bg-cell-hover flex min-h-11 w-full items-center gap-3 px-4 text-left transition-colors lg:min-h-10';

function todayLabel(): string {
  return macNow().toLocaleDateString('fr-FR', {
    weekday: 'long',
    day: 'numeric',
    month: 'long',
  });
}

/** Séparateur fin d'une liste groupée, décalé du bord gauche comme sur iOS. */
function Separator({ inset }: { inset: string }) {
  return (
    <span
      aria-hidden
      className={cx('bg-separator pointer-events-none absolute top-0 right-0 h-px', inset)}
    />
  );
}

function Skeleton({ rows }: { rows: number }) {
  return (
    <div aria-hidden className="space-y-2">
      {Array.from({ length: rows }, (_, i) => (
        <div
          key={i}
          className="bg-fill-2 rounded-card h-[60px] animate-pulse motion-reduce:animate-none"
        />
      ))}
    </div>
  );
}

/** La journée en une phrase : combien de choses à faire, et combien en retard. */
function DayLine({ data }: { data: WorkData }) {
  if (data.todos === null)
    return (
      <span
        aria-hidden
        className="bg-fill-2 block h-6 w-3/4 animate-pulse rounded-full motion-reduce:animate-none"
      />
    );
  const buckets = data.todos.map(todoBucket);
  const late = buckets.filter((b) => b === 'retard').length;
  const n = late + buckets.filter((b) => b === 'aujourdhui').length;
  const word = (WORDS[n] ?? String(n)) || '';
  return (
    <p className="text-label text-title2 lg:text-title3 font-semibold tracking-tight">
      {n === 0 ? 'Rien à faire aujourd’hui.' : `${word} chose${n > 1 ? 's' : ''} à faire`}
      {n > 0 && late === 0 && '.'}
      {late > 0 && (
        <span className="text-label-2">
          {late < n
            ? `, dont ${(WORDS[late] ?? String(late)).toLowerCase()} en retard.`
            : n > 1
              ? ', toutes en retard.'
              : ', en retard.'}
        </span>
      )}
    </p>
  );
}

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
      // aria-disabled et non disabled : un bouton désactivé sous le focus le jette sur <body>.
      // Case à cocher, comme dans la Todo : « Test, case à cocher, non cochée ».
      role="checkbox"
      aria-checked={done}
      onClick={() => !done && onClick()}
      aria-disabled={done}
      aria-label={label}
      className="group/check focus-visible:ring-sys-blue -m-3 flex shrink-0 items-center justify-center rounded-full p-3 outline-none focus-visible:ring-2"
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

function TodoRows({
  data,
  onOpen,
  onShowTodo,
}: {
  data: WorkData;
  onOpen: (n: number) => void;
  onShowTodo: () => void;
}) {
  const { todos, setTodos, loadTodos } = data;
  // Tâches cochées ici : elles restent affichées, barrées, le temps de voir la coche.
  const [leaving, setLeaving] = useState<Map<number, TodoBucket>>(() => new Map());
  const timers = useRef(new Map<number, ReturnType<typeof setTimeout>>());

  useEffect(() => {
    const pending = timers.current;
    return () => {
      for (const t of pending.values()) clearTimeout(t);
      pending.clear();
    };
  }, []);

  if (todos === null && data.todosError)
    return (
      <p className="cell rounded-card text-sys-red text-subhead px-4 py-3.5">
        Todo injoignable : {data.todosError}
      </p>
    );
  if (todos === null) return <Skeleton rows={2} />;

  const rows = todos
    .map((t) => ({ t, bucket: leaving.get(t.id) ?? todoBucket(t) }))
    .filter(({ bucket }) => bucket === 'retard' || bucket === 'aujourdhui')
    .sort(
      (a, z) =>
        (a.bucket === 'retard' ? 0 : 1) - (z.bucket === 'retard' ? 0 : 1) ||
        compareTodoWhen(a.t, z.t)
    );

  const check = async (t: Todo, bucket: TodoBucket) => {
    setLeaving((prev) => new Map(prev).set(t.id, bucket));
    setTodos((prev) => prev?.map((x) => (x.id === t.id ? { ...x, done: true } : x)) ?? prev);
    const timer = setTimeout(() => {
      timers.current.delete(t.id);
      // Le focus clavier passe à la ligne voisine avant que celle-ci disparaisse.
      const li = document.querySelector(`[data-today-todo="${t.id}"]`);
      if (li?.contains(document.activeElement)) {
        const sib = li.nextElementSibling ?? li.previousElementSibling;
        sib?.querySelector<HTMLElement>('button')?.focus();
      }
      setLeaving((prev) => {
        const next = new Map(prev);
        next.delete(t.id);
        return next;
      });
    }, LEAVE_MS);
    timers.current.set(t.id, timer);
    try {
      await call(`/todos/${t.id}`, { method: 'PATCH', body: JSON.stringify({ done: true }) });
    } catch (e) {
      // Pas enregistrée : la tâche revient, décochée, au lieu de disparaître pour rien.
      clearTimeout(timers.current.get(t.id));
      timers.current.delete(t.id);
      setLeaving((prev) => {
        const next = new Map(prev);
        next.delete(t.id);
        return next;
      });
      setTodos((prev) => prev?.map((x) => (x.id === t.id ? { ...x, done: false } : x)) ?? prev);
      toast.error(`Tâche non enregistrée : ${(e as Error).message}`);
      return;
    }
    void loadTodos();
    toast.success(`Fait : ${t.title}`, {
      duration: UNDO_MS,
      action: {
        label: 'Annuler',
        onClick: () =>
          void call(`/todos/${t.id}`, { method: 'PATCH', body: JSON.stringify({ done: false }) })
            .catch((e) => toast.error(`Tâche non rouverte : ${(e as Error).message}`))
            .finally(() => void loadTodos()),
      },
    });
  };

  // Rien à faire : la phrase du haut le dit déjà.
  if (rows.length === 0) return null;
  const shown = rows.slice(0, SHOWN);
  const more = rows.slice(SHOWN).filter(({ t }) => !t.done).length;

  return (
    <section aria-labelledby="today-todos">
      <SectionHeader>
        <span id="today-todos" className={sectionTitle}>
          À faire
        </span>
      </SectionHeader>
      <ul className="cell rounded-card overflow-hidden">
        {shown.map(({ t, bucket }, i) => {
          const late = bucket === 'retard';
          const { text: when, byDue } = todoWhenLabel(t);
          return (
            <li key={t.id} data-today-todo={t.id} className="relative">
              {i > 0 && <Separator inset="left-[52px] lg:left-12" />}
              <div className="flex min-h-11 items-start gap-3 px-3.5 py-3 lg:py-2.5">
                <span className="pt-px">
                  <RoundCheck done={t.done} onClick={() => void check(t, bucket)} label={t.title} />
                </span>
                <div className="min-w-0 flex-1">
                  <button
                    type="button"
                    onClick={() => {
                      requestTodoFocus(t.id);
                      onShowTodo();
                    }}
                    className={cx(
                      'text-body lg:text-subhead block w-full rounded-[8px] text-left',
                      t.done ? 'text-label-3 line-through' : 'text-label'
                    )}
                  >
                    {t.title}
                  </button>
                  {(when || t.ticket) && (
                    <div className="text-footnote lg:text-caption mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 lg:mt-0.5">
                      {when && (
                        <span
                          className={cx(
                            'inline-flex items-center gap-1 whitespace-nowrap',
                            late ? 'text-sys-red' : 'text-label-2'
                          )}
                        >
                          {t.remind_at && !byDue && <Bell className="h-3 w-3" />}
                          {/* La couleur ne suffit pas : un lecteur d'écran entend « en retard ». */}
                          {late && <span className="sr-only">En retard, </span>}
                          {when}
                        </span>
                      )}
                      {t.ticket && (
                        <button
                          type="button"
                          onClick={() => onOpen(t.ticket!)}
                          aria-label={`Ouvrir le ticket ${t.ticket}`}
                          className="bg-fill-3 text-label-2 hover:bg-fill-2 hover:text-label relative inline-flex h-7 shrink-0 items-center gap-1 rounded-full px-2 tabular-nums transition-colors before:absolute before:inset-x-0 before:-inset-y-2 before:content-[''] lg:h-6"
                        >
                          <Ticket className="h-3.5 w-3.5 lg:h-3 lg:w-3" />#{t.ticket}
                        </button>
                      )}
                    </div>
                  )}
                </div>
              </div>
            </li>
          );
        })}
        <li className="relative">
          <Separator inset="left-[52px] lg:left-12" />
          <button type="button" onClick={onShowTodo} className={row}>
            <span className="text-sys-blue text-body lg:text-subhead flex-1">Tout voir</span>
            {more > 0 && (
              <span className="text-label-2 text-body lg:text-subhead tabular-nums">
                {more} autre{more > 1 ? 's' : ''}
              </span>
            )}
            <ChevronRight className="text-label-4 h-4 w-4 shrink-0" aria-hidden />
          </button>
        </li>
      </ul>
    </section>
  );
}

/** Le soir : ce qui attend demain (rappels et échéances), pour préparer la journée. Rien s'il n'y a rien. */
function TomorrowRows({ data, onShowTodo }: { data: WorkData; onShowTodo: () => void }) {
  const next = nextDayTodos(data.todos ?? []);
  if (!isEvening() || !next) return null;
  const rows = [...next.tasks].sort(compareTodoWhen);
  // « Demain », sinon le nom du jour : un vendredi soir sans rien le week-end, « Lundi ».
  const title =
    next.offset === 1
      ? 'Demain'
      : new Date(`${next.day}T12:00`)
          .toLocaleDateString('fr-FR', { weekday: 'long' })
          .replace(/^\p{L}/u, (c) => c.toUpperCase());
  // Heure du rappel dans sa colonne (« 9 h », « 9 h 30 ») ; pas de colonne si aucune tâche n'en a.
  const hour = (t: Todo) => {
    if (t.remind_at?.slice(0, 10) !== next.day || t.remind_at.length < 16) return '';
    const [h, m] = [Number(t.remind_at.slice(11, 13)), t.remind_at.slice(14, 16)];
    return `${h}\u00a0h${m === '00' ? '' : `\u00a0${m}`}`;
  };
  const timed = rows.some(hour);
  return (
    <section aria-labelledby="today-tomorrow">
      <SectionHeader>
        <span id="today-tomorrow" className={sectionTitle}>
          {title}
        </span>
      </SectionHeader>
      <ul className="cell rounded-card overflow-hidden">
        {rows.map((t, i) => {
          return (
            <li key={t.id} className="relative">
              {i > 0 && <Separator inset="left-4" />}
              <button
                type="button"
                onClick={() => {
                  requestTodoFocus(t.id);
                  onShowTodo();
                }}
                className={cx(row, 'py-2.5')}
              >
                {timed && (
                  <span className="text-label-2 text-subhead lg:text-footnote w-14 shrink-0 self-start pt-px tabular-nums">
                    {hour(t)}
                  </span>
                )}
                <span className="text-body lg:text-subhead text-label min-w-0 flex-1">
                  {t.title}
                </span>
              </button>
            </li>
          );
        })}
      </ul>
    </section>
  );
}

/** Tickets : celui qui avance, avec sa prochaine étape, puis les comptes ; la liste est dans la vue Tickets. */
function TicketRows({
  data,
  onOpen,
  onShowTickets,
}: {
  data: WorkData;
  onOpen: (n: number) => void;
  onShowTickets: () => void;
}) {
  const { board, error } = data;
  if (error && !board)
    return (
      <p className="cell rounded-card text-sys-red text-subhead px-4 py-3.5">
        {data.boardOffline ? 'Hors connexion' : 'GitHub injoignable'} : {error}
      </p>
    );
  if (!board) return <Skeleton rows={2} />;
  // Règle commune (rules.ts, reprise par le backend) : un ticket en cours qui attend un autre ticket se range
  // dans Bloqués, pas deux fois.
  const blocked = board.filter(ticketBlocked).length;
  const running = board
    .filter(ticketRunning)
    .sort((a, z) => z.updated_at.localeCompare(a.updated_at));
  const first = running[0];
  const count = (label: string, n: number, red = false) => (
    <button type="button" onClick={onShowTickets} className={row}>
      <span className="text-label text-body lg:text-subhead flex-1">{label}</span>
      <span
        className={cx(
          'text-body lg:text-subhead tabular-nums',
          red ? 'text-sys-red' : 'text-label-2'
        )}
      >
        {n}
      </span>
      <ChevronRight className="text-label-4 h-4 w-4 shrink-0" aria-hidden />
    </button>
  );
  return (
    <section aria-labelledby="today-tickets">
      <SectionHeader>
        <span id="today-tickets" className={sectionTitle}>
          Tickets
        </span>
      </SectionHeader>
      <div className="cell rounded-card divide-inset overflow-hidden">
        {first && (
          <button
            type="button"
            onClick={() => onOpen(first.number)}
            title={`#${first.number}`}
            className={cx(row, 'py-2.5')}
          >
            <span className="min-w-0 flex-1">
              <span className="text-label text-body lg:text-subhead line-clamp-2">
                {first.title}
              </span>
              <span className="text-label-2 text-footnote mt-0.5 block truncate">
                {first.next_step ? `Ensuite\u00a0: ${first.next_step}` : `#${first.number}`}
              </span>
            </span>
            <StepRing done={first.steps_done} total={first.steps_total} />
          </button>
        )}
        {blocked > 0 && count(blocked > 1 ? 'Bloqués' : 'Bloqué', blocked, true)}
        {count('En cours', running.length)}
      </div>
    </section>
  );
}

function TodayViewInner({
  data,
  onOpen,
  onShowTickets,
  onShowTodo,
  onFlash,
  flashOpen,
  flashSlot,
}: {
  /** Le lecteur du flash info est ouvert : il se pose dans la carte du haut (`flashSlot`). */
  flashOpen: boolean;
  flashSlot: (el: HTMLElement | null) => void;
  /** Flash info parlé (météo, agenda, rappels, titres lus par Nova) ; absent sans la voix de Nova. */
  onFlash?: () => void;
  data: WorkData;
  onOpen: (n: number) => void;
  onShowTickets: () => void;
  onShowTodo: () => void;
}) {
  const profile = useProfile();
  const ticketsOn = profile.tickets_enabled || !profile.known;
  // Todo jamais lue sur cet appareil et injoignable : pas de phrase, l'erreur est dite dessous.
  const unread = data.todos === null && Boolean(data.todosError);

  return (
    <div className="flex min-h-0 flex-1 scroll-pt-16 flex-col overflow-y-auto px-4 lg:scroll-pt-0 lg:px-7 lg:pt-6">
      <div className="mx-auto w-full max-w-3xl pb-28 lg:pb-8">
        <PageHeader
          title="Aujourd'hui"
          subtitle={<span suppressHydrationWarning>{todayLabel()}</span>}
        />
        <StaleBanner data={data} source="both" />

        <div className="space-y-6">
          {(!unread || flashOpen || onFlash) && (
            <div className="cell rounded-card divide-inset">
              {!unread && (
                <div className="px-4 py-4">
                  <DayLine data={data} />
                </div>
              )}
              {flashOpen ? (
                <div ref={flashSlot} className="px-4 pt-3 pb-3.5" />
              ) : onFlash ? (
                <button
                  type="button"
                  onClick={onFlash}
                  className="hover:bg-cell-hover rounded-b-card flex w-full items-center gap-3.5 px-4 pt-3 pb-3.5 text-left transition-colors"
                >
                  <span className="bg-sys-blue-fill flex h-11 w-11 shrink-0 items-center justify-center rounded-full text-white">
                    <Play className="ml-0.5 h-5 w-5 fill-current" aria-hidden />
                  </span>
                  <span className="min-w-0 flex-1">
                    <span className="text-label text-body lg:text-subhead block">
                      Écouter le flash info
                    </span>
                    <span className="text-label-2 text-footnote block">
                      Météo, agenda et titres du jour
                    </span>
                  </span>
                </button>
              ) : null}
            </div>
          )}

          <TodoRows data={data} onOpen={onOpen} onShowTodo={onShowTodo} />
          {ticketsOn && <TicketRows data={data} onOpen={onOpen} onShowTickets={onShowTickets} />}
          <TomorrowRows data={data} onShowTodo={onShowTodo} />
          <WeekReview refresh={data.todos} onOpen={onOpen} />
        </div>
      </div>
    </div>
  );
}

/** Mémoïsée : ne se redessine pas à chaque morceau de réponse du chat. */
export const TodayView = memo(TodayViewInner);

type Week = {
  done: number;
  done_titles: string[];
  added: number;
  late: number;
  coming: number;
  tickets_done: number;
  stalled: { number: number; title: string }[];
};

/** Revue de la semaine : ce qui est fait, ajouté, en retard, à venir, et les tickets qui n'avancent plus. Relue
 *  quand la Todo change (une tâche cochée compte tout de suite). */
function WeekReview({ refresh, onOpen }: { refresh: unknown; onOpen: (n: number) => void }) {
  const [week, setWeek] = useState<Week | null>(null);
  const [open, setOpen] = useState(false);
  useEffect(() => {
    let gone = false;
    void call<Week>('/review/week')
      .then((w) => !gone && setWeek(w))
      .catch(() => undefined); // Nova injoignable : la bannière de la vue le dit déjà
    return () => {
      gone = true;
    };
  }, [refresh]);
  if (!week) return null;
  const plural = (n: number, one: string, many: string) => `${n} ${n > 1 ? many : one}`;
  const parts = [
    plural(week.done, 'tâche faite', 'tâches faites'),
    plural(week.added, 'ajoutée', 'ajoutées'),
    ...(week.tickets_done ? [plural(week.tickets_done, 'ticket fermé', 'tickets fermés')] : []),
  ];
  return (
    <section aria-label="Ta semaine" className="cell rounded-card overflow-hidden">
      <button type="button" onClick={() => setOpen((o) => !o)} aria-expanded={open} className={row}>
        <span className="text-label text-body lg:text-subhead flex-1">Ta semaine</span>
        <ChevronRight
          className={cx('text-label-4 h-4 w-4 shrink-0 transition-transform', open && 'rotate-90')}
          aria-hidden
        />
      </button>
      {open && (
        <div className="space-y-2.5 px-4 pb-4">
          <p className="text-label-2 text-subhead">
            {parts.join(', ')} en 7 jours.{' '}
            {week.coming
              ? `${plural(week.coming, 'tâche', 'tâches')} à venir d’ici une semaine`
              : 'Rien à venir d’ici une semaine'}
            {week.late > 0 && `, ${week.late} en retard`}.
          </p>
          {week.done_titles.length > 0 && (
            <p className="text-label-2 text-footnote">
              Fait{'\u00a0'}: {week.done_titles.join(', ')}
              {week.done > week.done_titles.length ? '…' : ''}
            </p>
          )}
          {week.stalled.length > 0 && (
            <div className="text-subhead">
              <p className="text-label">Sans mouvement depuis une semaine</p>
              <ul>
                {week.stalled.map((t) => (
                  <li key={t.number}>
                    <button
                      type="button"
                      onClick={() => onOpen(t.number)}
                      className="text-sys-blue min-h-9 py-1.5 text-left hover:underline"
                    >
                      {t.title}
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}
    </section>
  );
}
