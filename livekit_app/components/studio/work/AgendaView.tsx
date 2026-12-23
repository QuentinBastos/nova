'use client';

// Agenda de la Todo : les quatorze prochains jours, jour par jour, avec chaque fois d'une tâche répétée (le loyer
// du 5, le sport du lundi). Les tâches en retard d'abord ; une ligne touchée ouvre la fiche de la tâche.
import { useMemo } from 'react';
import { CalendarDays, Repeat } from 'lucide-react';
import { SectionHeader } from '../ui';
import { type Todo, todoBucket } from './api';
import { macNow } from './clock';
import { RECUR_LABELS, type Recur, isWorkingDay } from './when';

export const AGENDA_DAYS = 14;

type Entry = { todo: Todo; at: Date; timed: boolean; repeat: boolean };

const pad = (n: number) => String(n).padStart(2, '0');
const dayKey = (d: Date) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;

/** Date locale d'un « AAAA-MM-JJ » ou « AAAA-MM-JJTHH:MM ». */
function parseLocal(iso: string): Date | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})(?:T(\d{2}):(\d{2}))?/.exec(iso);
  if (!m) return null;
  return new Date(+m[1], +m[2] - 1, +m[3], m[4] ? +m[4] : 9, m[5] ? +m[5] : 0);
}

/** La k-ième fois d'une série partie de `base`, comptée depuis elle (le 31 redevient le 31 après février). */
export function occurrence(base: Date, recur: Recur, k: number): Date {
  const h = base.getHours();
  const mi = base.getMinutes();
  if (recur === 'jour')
    return new Date(base.getFullYear(), base.getMonth(), base.getDate() + k, h, mi);
  if (recur === 'semaine')
    return new Date(base.getFullYear(), base.getMonth(), base.getDate() + 7 * k, h, mi);
  if (recur === 'ouvres') {
    const d = new Date(base);
    let left = k;
    while (left > 0) {
      d.setDate(d.getDate() + 1);
      if (isWorkingDay(d)) left--; // ni samedi, ni dimanche, ni jour férié
    }
    return d;
  }
  const months = (recur === 'mois' ? 1 : 12) * k;
  const y = base.getFullYear() + Math.floor((base.getMonth() + months) / 12);
  const m = (base.getMonth() + months) % 12;
  const last = new Date(y, m + 1, 0).getDate();
  return new Date(y, m, Math.min(base.getDate(), last), h, mi);
}

/** Rang de départ, juste avant `base`, d'une série partie de `series` (une série ancienne, quotidienne depuis
 *  deux ans, ne s'épuise pas avant d'arriver à aujourd'hui). Compté par défaut : jamais au-delà de `base`. */
function firstNear(series: Date, base: Date, recur: Recur): number {
  const days = Math.floor((+base - +series) / 86_400_000);
  const months =
    (base.getFullYear() - series.getFullYear()) * 12 + base.getMonth() - series.getMonth();
  const k =
    recur === 'jour'
      ? days - 2
      : recur === 'semaine'
        ? Math.floor(days / 7) - 1
        : recur === 'ouvres'
          ? Math.floor((days * 5) / 7 - (days * 12) / 365) - 3 // moins les fériés (11 par an au plus)
          : recur === 'mois'
            ? months - 1
            : Math.floor(months / 12) - 1;
  return Math.max(1, k);
}

/** Les fois de chaque tâche à faire entre aujourd'hui et `days` jours, plus celles en retard (à part). */
export function agendaEntries(todos: Todo[], now: Date, days = AGENDA_DAYS) {
  const start = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  const end = new Date(start.getFullYear(), start.getMonth(), start.getDate() + days);
  const late: Todo[] = [];
  const byDay = new Map<string, Entry[]>();
  const add = (e: Entry) => {
    const k = dayKey(e.at);
    byDay.set(k, [...(byDay.get(k) ?? []), e]);
  };
  for (const t of todos) {
    if (t.done) continue;
    const recur = (t.recur || '') as Recur | '';
    const isLate = todoBucket(t) === 'retard';
    if (isLate) {
      late.push(t);
      // Une tâche répétée sonnera de nouveau même si on ne la coche pas : ses prochaines fois restent montrées.
      if (!recur || !t.remind_at) continue;
    }
    const base = parseLocal(t.remind_at || t.due);
    if (!base) continue;
    const timed = Boolean(t.remind_at);
    if (!recur || !t.remind_at) {
      if (base >= start && base < end) add({ todo: t, at: base, timed, repeat: false });
      continue;
    }
    // Le rappel actuel, puis les fois suivantes de la série, comptées depuis son début : un rappel reporté
    // (9 h repoussé à 10 h) ne décale pas les autres jours, comme côté backend.
    if (!isLate && base >= start && base < end) add({ todo: t, at: base, timed, repeat: false });
    const series = (t.series_start && parseLocal(t.series_start)) || base;
    const k0 = firstNear(series, base, recur);
    for (let k = k0; k < k0 + 400; k++) {
      const at = occurrence(series, recur, k);
      if (at >= end) break;
      if (at > base && at >= start) add({ todo: t, at, timed, repeat: true });
    }
  }
  const out = [...byDay.entries()]
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([key, list]) => ({ key, list: list.sort((a, b) => +a.at - +b.at) }));
  return { late, days: out };
}

function dayTitle(key: string, now: Date): string {
  const today = dayKey(now);
  const tomorrow = dayKey(new Date(now.getFullYear(), now.getMonth(), now.getDate() + 1));
  if (key === today) return 'Aujourd’hui';
  if (key === tomorrow) return 'Demain';
  const d = parseLocal(key)!;
  const text = d.toLocaleDateString('fr-FR', { weekday: 'long', day: 'numeric', month: 'long' });
  return text.charAt(0).toLocaleUpperCase('fr-FR') + text.slice(1);
}

export function AgendaView({ todos, onOpen }: { todos: Todo[]; onOpen: (id: number) => void }) {
  const now = macNow();
  const { late, days } = useMemo(() => agendaEntries(todos, now), [todos, now.toDateString()]); // eslint-disable-line react-hooks/exhaustive-deps

  if (!late.length && !days.length)
    return (
      <p className="text-label-2 text-subhead flex flex-col items-center gap-2 pt-10 text-center">
        <CalendarDays className="text-label-3 h-6 w-6" aria-hidden />
        Rien de prévu dans les {AGENDA_DAYS} prochains jours.
      </p>
    );

  const row = (key: string, todo: Todo, when: string) => (
    <li key={key}>
      <button
        type="button"
        onClick={() => onOpen(todo.id)}
        className="hover:bg-cell-hover flex min-h-11 w-full min-w-0 items-center gap-3 px-4 py-2 text-left transition-colors lg:min-h-10"
      >
        <span className="text-label-2 text-subhead lg:text-footnote w-14 shrink-0 tabular-nums">
          {when}
        </span>
        <span className="text-label text-body lg:text-subhead min-w-0 flex-1 truncate">
          {todo.title}
        </span>
        {todo.recur && (
          <Repeat
            className="text-label-3 h-3.5 w-3.5 shrink-0"
            aria-label={RECUR_LABELS[todo.recur as Recur]}
          />
        )}
        {todo.ticket && (
          <span className="text-label-2 text-footnote shrink-0 tabular-nums">#{todo.ticket}</span>
        )}
      </button>
    </li>
  );
  const hour = (d: Date) =>
    `${d.getHours()}\u00a0h${d.getMinutes() ? `\u00a0${pad(d.getMinutes())}` : ''}`;
  /** Jour d'une tâche en retard : « hier », sinon « 18 déc. ». */
  const lateDay = (t: Todo) => {
    const d = parseLocal(t.due && t.due < dayKey(now) ? t.due : t.remind_at || t.due);
    if (!d) return '';
    const yesterday = new Date(now.getFullYear(), now.getMonth(), now.getDate() - 1);
    if (dayKey(d) === dayKey(yesterday)) return 'hier';
    if (dayKey(d) === dayKey(now)) return hour(d);
    return d.toLocaleDateString('fr-FR', { day: 'numeric', month: 'short' });
  };

  return (
    <div className="space-y-6">
      {late.length > 0 && (
        <section aria-label="En retard">
          <SectionHeader>
            <span className="text-footnote lg:text-caption">En retard</span>
          </SectionHeader>
          <ul className="cell rounded-card divide-inset overflow-hidden">
            {late.map((t) => row(`late-${t.id}`, t, lateDay(t)))}
          </ul>
        </section>
      )}
      {days.map(({ key, list }) => (
        <section key={key} aria-label={dayTitle(key, now)}>
          <SectionHeader>
            <span className="text-footnote lg:text-caption">{dayTitle(key, now)}</span>
          </SectionHeader>
          <ul className="cell rounded-card divide-inset overflow-hidden">
            {list.map((e) => row(`${key}-${e.todo.id}`, e.todo, e.timed ? hour(e.at) : ''))}
          </ul>
        </section>
      ))}
    </div>
  );
}
