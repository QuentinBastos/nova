'use client';

import { memo, useEffect, useRef, useState } from 'react';
import { Bell, Check, ChevronRight, Lock, Menu, Radio, Ticket } from 'lucide-react';
import { toast } from 'sonner';
import { useProfile } from '../profile';
import { IconButton, SectionHeader, cx } from '../ui';
import { LabelChip, Progress } from './Board';
import { PageHeader, StaleBanner } from './Workspace';
import {
  type TicketCard,
  type Todo,
  type TodoBucket,
  UNDO_MS,
  type WorkData,
  call,
  compareTodoWhen,
  isEvening,
  nextDayTodos,
  refLabel,
  requestTodoFocus,
  ticketBlocked,
  ticketRunning,
  todoBucket,
  todoWhenLabel,
} from './api';
import { macNow } from './clock';

// Page « Aujourd'hui » : ce qui tombe aujourd'hui (rappels en retard puis du jour), les tickets
// en cours avec leur prochaine étape, et ce qui est bloqué. Listes groupées façon iOS, surfaces
// opaques ; le détail vit dans les vues Todo et Tickets.

/** Temps pendant lequel une tâche cochée reste visible, barrée, avant de quitter la liste. */
const LEAVE_MS = 1200;

const sectionTitle = 'text-footnote lg:text-caption font-semibold';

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
        <div key={i} className="bg-fill-2 rounded-card h-[60px] animate-pulse" />
      ))}
    </div>
  );
}

/** Lien de pied de section, cible tactile de 44 px sans gonfler l'en-tête. */
function SeeAll({ label, onClick }: { label: string; onClick: () => void }) {
  return (
    <button
      type="button"
      onClick={onClick}
      className="text-sys-blue text-footnote lg:text-caption -my-3 -mr-2 flex h-11 items-center gap-0.5 rounded-full px-2 font-medium"
    >
      {label}
      <ChevronRight className="h-3.5 w-3.5" />
    </button>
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

  if (rows.length === 0) {
    return (
      <p className="cell rounded-card text-label-2 text-subhead px-4 py-3.5">
        Rien de prévu aujourd&apos;hui.
      </p>
    );
  }

  return (
    <ul className="cell rounded-card overflow-hidden">
      {rows.map(({ t, bucket }, i) => {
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
                          late ? 'text-sys-red' : t.remind_at ? 'text-sys-orange' : 'text-label-2'
                        )}
                      >
                        {t.remind_at && !byDue && <Bell className="h-3 w-3" />}
                        {late ? `En retard · ${when}` : when}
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
    </ul>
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
  return (
    <section aria-labelledby="today-tomorrow">
      <SectionHeader
        aside={
          <span className="text-label-2 text-footnote lg:text-caption tabular-nums">
            {rows.length}
          </span>
        }
      >
        <span id="today-tomorrow" className={sectionTitle}>
          {title}
        </span>
      </SectionHeader>
      <ul className="cell rounded-card overflow-hidden">
        {rows.map((t, i) => {
          const { text: when } = todoWhenLabel(t);
          return (
            <li key={t.id} className="relative">
              {i > 0 && <Separator inset="left-3.5" />}
              <button
                type="button"
                onClick={() => {
                  requestTodoFocus(t.id);
                  onShowTodo();
                }}
                className="flex min-h-11 w-full items-start gap-3 px-3.5 py-3 text-left lg:py-2.5"
              >
                <span className="min-w-0 flex-1">
                  <span className="text-body lg:text-subhead text-label block">{t.title}</span>
                  {when && (
                    <span
                      className={cx(
                        'text-footnote lg:text-caption mt-1 inline-flex items-center gap-1 lg:mt-0.5',
                        t.remind_at ? 'text-sys-orange' : 'text-label-2'
                      )}
                    >
                      {t.remind_at && <Bell className="h-3 w-3" />}
                      {when}
                    </span>
                  )}
                </span>
              </button>
            </li>
          );
        })}
      </ul>
    </section>
  );
}

function TicketRow({
  t,
  first,
  onOpen,
  blocked = false,
}: {
  t: TicketCard;
  first: boolean;
  onOpen: (n: number) => void;
  blocked?: boolean;
}) {
  return (
    <li className="relative">
      {!first && <Separator inset="left-4" />}
      <button
        type="button"
        onClick={() => onOpen(t.number)}
        className="cell-press hover:bg-cell-hover flex min-h-11 w-full items-center gap-3 px-4 py-3 text-left"
      >
        <span className="min-w-0 flex-1">
          <span className="text-label text-headline lg:text-subhead line-clamp-2 block font-semibold">
            {t.title}
          </span>
          <span className="text-footnote text-label-2 mt-1 flex flex-wrap items-center gap-x-3 gap-y-0.5">
            <span className="tabular-nums">#{t.number}</span>
            {t.labels.slice(0, 2).map((l) => (
              <LabelChip key={l} name={l} />
            ))}
            {blocked &&
              (t.blocked_by.length > 0 ? (
                <span
                  className="text-sys-red inline-flex items-center gap-1"
                  title={t.blocked_by.map((b) => `${refLabel(b)} ${b.title}`).join('\n')}
                >
                  <Lock className="h-3 w-3" />
                  attend {t.blocked_by.map(refLabel).join(', ')}
                </span>
              ) : (
                <span className="text-sys-red inline-flex items-center gap-1">
                  <Lock className="h-3 w-3" />
                  bloqué
                </span>
              ))}
          </span>
          {!blocked && t.next_step && (
            <span className="text-subhead lg:text-footnote text-label-2 mt-1.5 line-clamp-2 block">
              <span className="text-label font-medium">Prochaine étape : </span>
              {t.next_step}
            </span>
          )}
          {t.steps_total > 0 && (
            <span className="mt-2 block">
              <Progress done={t.steps_done} total={t.steps_total} wide />
            </span>
          )}
        </span>
        <ChevronRight className="text-label-4 h-4 w-4 shrink-0" />
      </button>
    </li>
  );
}

function TodayViewInner({
  data,
  onOpen,
  onShowTickets,
  onShowTodo,
  onMenu,
  onFlash,
  menuOpen = false,
}: {
  menuOpen?: boolean;
  /** Flash info parlé (météo, agenda, rappels, titres lus par Nova) ; absent sans la voix de Nova. */
  onFlash?: () => void;
  data: WorkData;
  onOpen: (n: number) => void;
  onShowTickets: () => void;
  onShowTodo: () => void;
  /** Téléphone : ouvre le tiroir (conversations et machines) sans passer par le Chat. */
  onMenu?: () => void;
}) {
  const { board, error } = data;
  const profile = useProfile();
  const ticketsOn = profile.tickets_enabled || !profile.known;

  const open = (board ?? []).filter((t) => t.status !== 'fait');
  // Règle commune (rules.ts, reprise par le backend) : un ticket en cours qui attend un autre ticket se range
  // dans Bloqués, pas deux fois.
  const blocked = open.filter(ticketBlocked);
  const running = open
    .filter(ticketRunning)
    .sort((a, z) => z.updated_at.localeCompare(a.updated_at));
  blocked.sort((a, z) => z.updated_at.localeCompare(a.updated_at));

  return (
    <div className="flex min-h-0 flex-1 flex-col overflow-y-auto px-4 pt-4 lg:px-7 lg:pt-6">
      <div className="mx-auto w-full max-w-3xl pb-28 lg:pb-8">
        <PageHeader
          title="Aujourd'hui"
          subtitle={<span suppressHydrationWarning>{todayLabel()}</span>}
          actions={
            onMenu && (
              <span className="lg:hidden">
                <IconButton
                  icon={Menu}
                  label="Conversations et machines"
                  onClick={onMenu}
                  expanded={menuOpen}
                />
              </span>
            )
          }
        />
        <StaleBanner data={data} source="both" />

        <div className="space-y-6">
          {onFlash && (
            <button
              type="button"
              onClick={onFlash}
              className="cell cell-press rounded-card text-label text-body lg:text-subhead flex min-h-11 w-full items-center gap-3 px-4 py-3 text-left"
            >
              <span className="bg-sys-orange/20 text-sys-orange flex h-7 w-7 shrink-0 items-center justify-center rounded-full">
                <Radio className="h-3.5 w-3.5" />
              </span>
              <span className="min-w-0 flex-1">
                <span className="block">Écouter le flash info</span>
                <span className="text-label-2 text-footnote block">
                  Météo, agenda, rappels et titres du jour, lus par Nova
                </span>
              </span>
              <ChevronRight className="text-label-4 h-4 w-4 shrink-0" />
            </button>
          )}
          <section aria-labelledby="today-todos">
            <SectionHeader aside={<SeeAll label="Tout voir" onClick={onShowTodo} />}>
              <span id="today-todos" className={sectionTitle}>
                Rappels et tâches
              </span>
            </SectionHeader>
            <TodoRows data={data} onOpen={onOpen} onShowTodo={onShowTodo} />
          </section>

          <TomorrowRows data={data} onShowTodo={onShowTodo} />

          {!ticketsOn ? null : error && !board ? (
            <p className="cell rounded-card text-sys-red text-subhead px-4 py-3.5">
              {data.boardOffline ? 'Hors connexion' : 'GitHub injoignable'} : {error}
            </p>
          ) : !board ? (
            <section aria-hidden>
              <div className="bg-fill-2 mb-2 ml-3 h-3 w-20 animate-pulse rounded-full" />
              <Skeleton rows={3} />
            </section>
          ) : (
            <>
              <section aria-labelledby="today-running">
                <SectionHeader
                  aside={
                    <span className="text-label-2 text-footnote lg:text-caption tabular-nums">
                      {running.length}
                    </span>
                  }
                >
                  <span id="today-running" className={cx(sectionTitle, 'text-sys-blue')}>
                    En cours
                  </span>
                </SectionHeader>
                {running.length === 0 ? (
                  <p className="cell rounded-card text-label-2 text-subhead px-4 py-3.5">
                    Aucun ticket en cours.
                  </p>
                ) : (
                  <ul className="cell rounded-card overflow-hidden">
                    {running.map((t, i) => (
                      <TicketRow key={t.number} t={t} first={i === 0} onOpen={onOpen} />
                    ))}
                  </ul>
                )}
              </section>

              {blocked.length > 0 && (
                <section aria-labelledby="today-blocked">
                  <SectionHeader
                    aside={
                      <span className="text-label-2 text-footnote lg:text-caption tabular-nums">
                        {blocked.length}
                      </span>
                    }
                  >
                    <span id="today-blocked" className={cx(sectionTitle, 'text-sys-red')}>
                      Bloqués
                    </span>
                  </SectionHeader>
                  <ul className="cell rounded-card overflow-hidden">
                    {blocked.map((t, i) => (
                      <TicketRow key={t.number} t={t} first={i === 0} onOpen={onOpen} blocked />
                    ))}
                  </ul>
                </section>
              )}
            </>
          )}

          {ticketsOn && (
            <button
              type="button"
              onClick={onShowTickets}
              className="cell cell-press rounded-card text-label text-body lg:text-subhead flex min-h-11 w-full items-center gap-3 px-4 py-3 text-left"
            >
              <span className="bg-sys-blue/20 text-sys-blue flex h-7 w-7 shrink-0 items-center justify-center rounded-full">
                <Ticket className="h-3.5 w-3.5" />
              </span>
              <span className="flex-1">Tous les tickets</span>
              <ChevronRight className="text-label-4 h-4 w-4 shrink-0" />
            </button>
          )}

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
    <section aria-label="Ta semaine">
      <SectionHeader>
        <span className="text-label-2 text-footnote lg:text-caption font-semibold">Ta semaine</span>
      </SectionHeader>
      <div className="cell rounded-card space-y-2 px-4 py-3">
        <p className="text-label text-subhead">Ces 7 derniers jours : {parts.join(' · ')}.</p>
        {week.done_titles.length > 0 && (
          <p className="text-label-2 text-footnote">
            Fait : {week.done_titles.join(', ')}
            {week.done > week.done_titles.length ? '…' : ''}
          </p>
        )}
        <p className="text-label-2 text-subhead lg:text-footnote">
          À venir dans les 7 jours : {plural(week.coming, 'tâche', 'tâches')}
          {week.late > 0 && (
            <span className="text-sys-red"> · {plural(week.late, 'en retard', 'en retard')}</span>
          )}
        </p>
        {week.stalled.length > 0 && (
          <div className="text-footnote">
            <p className="text-sys-orange">En cours sans mouvement depuis une semaine :</p>
            <ul className="mt-1 space-y-0.5">
              {week.stalled.map((t) => (
                <li key={t.number}>
                  <button
                    type="button"
                    onClick={() => onOpen(t.number)}
                    className="text-sys-blue text-left hover:underline"
                  >
                    #{t.number} {t.title}
                  </button>
                </li>
              ))}
            </ul>
          </div>
        )}
      </div>
    </section>
  );
}
