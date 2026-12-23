// Règles du travail partagées par toutes les vues (Aujourd'hui, Todo, Tickets, pastilles, copie hors connexion de
// l'appli) et reprises telles quelles par le backend (backend/work.py : todo_bucket, ticket_blocked), pour que
// la pastille de l'icône, le résumé du matin et l'écran disent les mêmes nombres. Aucune dépendance : testable seul.

export type TodoBucket = 'retard' | 'aujourdhui' | 'bientot' | 'plustard' | 'fait';
/** `remind_ts` : instant du rappel (secondes depuis 1970) donné par le backend ; remind_at n'est que l'heure murale. */
type TodoDates = {
  due: string;
  remind_at: string;
  remind_ts?: number | null;
  done: boolean;
  recur?: string | null;
};

/** Quand une tâche « tombe » (affichage, tri) : son rappel s'il y en a un, sinon son échéance. */
export function todoWhen(t: { due: string; remind_at: string }): string {
  return t.remind_at || t.due;
}

/**
 * Ordre d'affichage des tâches : par jour (sans date à la fin), dans un jour les tâches sans heure d'abord, puis
 * par instant : celui du rappel quand on le connaît (`remind_ts`), sinon l'heure murale lue à l'heure locale.
 * À l'heure répétée d'automne, 02:45 du premier passage passe avant 02:15 du second. Ordre total (même clé pour
 * tous), donc stable quel que soit l'ordre d'arrivée.
 */
export function compareTodoWhen(
  a: { due: string; remind_at: string; remind_ts?: number | null },
  z: { due: string; remind_at: string; remind_ts?: number | null }
): number {
  const ka = whenKey(a);
  const kz = whenKey(z);
  return ka.day.localeCompare(kz.day) || ka.at - kz.at || ka.wall.localeCompare(kz.wall);
}

function whenKey(t: { due: string; remind_at: string; remind_ts?: number | null }) {
  const wall = todoWhen(t) || '9';
  const day = wall.slice(0, 10);
  if (wall.length <= 10) return { day, at: -Infinity, wall };
  if (t.remind_at && t.remind_ts && t.remind_ts > 0) return { day, at: t.remind_ts, wall };
  const parsed = Date.parse(wall) / 1000;
  return { day, at: Number.isFinite(parsed) ? parsed : Infinity, wall };
}

/**
 * Où tombe une tâche, à `now` (AAAA-MM-JJTHH:MM, heure du Mac). En retard : échéance passée, ou, sans
 * échéance, rappel passé (d'une tâche répétée : passé depuis un autre jour). Un rappel du jour (passé ou non) range la tâche dans « aujourd'hui », même si son
 * échéance est plus loin ; un rappel d'un jour passé ne compte plus quand il y a une échéance à venir.
 * « Rappel passé » compare des instants quand on les a (`remind_ts` et `nowTs`, secondes) : au changement d'heure
 * d'automne, le 02:15 du second passage n'est pas en retard au premier 02:45. Sinon, les heures murales.
 */
export function todoBucketAt(t: TodoDates, now: string, nowTs?: number): TodoBucket {
  if (t.done) return 'fait';
  const today = now.slice(0, 10);
  const due = (t.due || '').slice(0, 10);
  const rem = t.remind_at || '';
  const remPassed = t.remind_ts != null && nowTs !== undefined ? t.remind_ts <= nowTs : rem <= now;
  const remDay = rem.slice(0, 10);
  // Tâche répétée qui a sonné aujourd'hui : encore du jour ; elle ne tarde qu'à partir du lendemain, jusqu'à sa fois
  // suivante, où elle sonne de nouveau.
  const rangToday = Boolean(t.recur) && remDay === today;
  if (due ? due < today : rem !== '' && remPassed && !rangToday) return 'retard';
  if (due === today || remDay === today) return 'aujourdhui';
  const days = [due, remDay].filter((d) => d && d > today).sort();
  if (!days.length) return 'plustard';
  return days[0] <= addDaysIso(today, 7) ? 'bientot' : 'plustard';
}

/** À partir de cette heure, Aujourd'hui montre aussi ce qui attend demain (la journée est presque finie). */
export const EVENING_HOUR = 18;

/** Tâche à faire demain : rangée « bientôt » et son jour le plus proche (rappel ou échéance) est demain. Une tâche
 *  dont le rappel tombe aujourd'hui reste dans « aujourd'hui », même si son échéance est demain. */
export function isTomorrowAt(t: TodoDates, now: string, nowTs?: number): boolean {
  return (
    todoBucketAt(t, now, nowTs) === 'bientot' &&
    todoNextDay(t, now) === addDaysIso(now.slice(0, 10), 1)
  );
}

/** Jours regardés par le bloc du soir : demain, puis, s'il est vide, les deux suivants (le vendredi : lundi). */
export const NEXT_DAY_SPAN = 3;

/**
 * Prochain jour qui a des tâches à venir, de demain à NEXT_DAY_SPAN jours : son jour (AAAA-MM-JJ), son écart
 * avec aujourd'hui (1 = demain) et ses tâches ; null si aucun. Un vendredi soir sans rien le week-end donne lundi.
 */
export function nextDayWithTasks<T extends TodoDates>(
  todos: T[],
  now: string,
  nowTs?: number
): { day: string; offset: number; tasks: T[] } | null {
  const today = now.slice(0, 10);
  const coming = todos.filter((t) => todoBucketAt(t, now, nowTs) === 'bientot');
  for (let offset = 1; offset <= NEXT_DAY_SPAN; offset++) {
    const day = addDaysIso(today, offset);
    const tasks = coming.filter((t) => todoNextDay(t, now) === day);
    if (tasks.length) return { day, offset, tasks };
  }
  return null;
}

/** Le soir (dès EVENING_HOUR), heure murale de la machine maison. */
export function isEveningAt(now: string): boolean {
  return Number(now.slice(11, 13)) >= EVENING_HOUR;
}

/** Le jour qui range une tâche à venir (le plus proche, rappel ou échéance), vide sinon. */
export function todoNextDay(t: TodoDates, now: string): string {
  const today = now.slice(0, 10);
  const days = [(t.due || '').slice(0, 10), (t.remind_at || '').slice(0, 10)]
    .filter((d) => d && d >= today)
    .sort();
  return days[0] ?? '';
}

/** Jour + n, en date locale (et non UTC : entre minuit et 1 h à Paris, la limite reculerait d'un jour). */
export function addDaysIso(day: string, n: number): string {
  const [y, m, d] = day.split('-').map(Number);
  const x = new Date(y, m - 1, d + n);
  const p = (v: number) => String(v).padStart(2, '0');
  return `${x.getFullYear()}-${p(x.getMonth() + 1)}-${p(x.getDate())}`;
}

/**
 * Un ticket est bloqué s'il porte le statut « bloqué » ou s'il attend un ticket encore ouvert (`blocked_by` ne
 * garde que ceux-là). Un ticket fait ne l'est jamais. Un ticket en cours qui attend compte parmi les bloqués, pas
 * parmi les « en cours ».
 */
export function ticketBlocked(t: { status: string; blocked_by?: { status: string }[] }): boolean {
  if (t.status === 'fait') return false;
  return t.status === 'bloqué' || (t.blocked_by ?? []).some((b) => b.status !== 'fait');
}

export function ticketRunning(t: { status: string; blocked_by?: { status: string }[] }): boolean {
  return t.status === 'en cours' && !ticketBlocked(t);
}

/** Ticket lié, vu par la fiche et le tableau : `external` s'il vient d'un autre dépôt (backend/work.py `_rel`). */
export type LinkedRef = { number: number; external?: boolean; label?: string };

/** Nom d'un ticket lié : « #3 » ici, « autre/depot#3 » pour un ticket d'un autre dépôt. */
export function refLabel(r: LinkedRef): string {
  return r.external && r.label ? r.label : `#${r.number}`;
}

const REF =
  /^(?:https?:\/\/github\.com\/)?([A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+)(?:#|\/issues\/)(\d+)\/?$/;

/** Ticket tapé dans « Lier » : un numéro (« 12 », « #12 ») ou « propriétaire/dépôt#12 » (ou son adresse). */
export function parseLinkTarget(text: string): number | string | null {
  const t = text.trim();
  const n = /^#?(\d+)$/.exec(t);
  if (n) return Number(n[1]) > 0 ? Number(n[1]) : null;
  const m = REF.exec(t);
  return m && Number(m[2]) > 0 ? `${m[1]}#${Number(m[2])}` : null;
}

/**
 * Le blocage demandé ferait-il une boucle avec les liens directs de la fiche ? « Bloqué par #7 » alors que #7
 * attend déjà ce ticket (il est dans `blocking`), ou l'inverse. Les boucles plus longues sont refusées par le
 * backend, qui voit tout le tableau. Un ticket d'un autre dépôt n'est jamais comparé à un numéro d'ici.
 */
export function linkWouldCycle(
  sheet: { blocked_by_all: LinkedRef[]; blocking: LinkedRef[] },
  target: number | string,
  kind: string
): boolean {
  if (typeof target !== 'number') return false;
  const has = (list: LinkedRef[]) => list.some((r) => !r.external && r.number === target);
  if (kind === 'bloqué par') return has(sheet.blocking);
  if (kind === 'bloque') return has(sheet.blocked_by_all);
  return false;
}

/** Clé du tableau gardé sur l'appareil : propre au dépôt des tickets (un autre dépôt ne le relit pas). */
export function boardCacheKey(repo: string): string | null {
  const r = repo.trim().toLowerCase();
  return r ? `nova.cache.board:${r}` : null;
}

// Corps d'un ticket : la description (texte libre) et le plan (« ## Étapes », ses cases et leurs lignes de
// détail). Mêmes règles que le backend (backend/work.py : _STEP, _fence_step, _step_lines) : une case dans un bloc
// de code fait partie du texte ; un bloc se ferme par une ligne du même caractère, au moins aussi longue, sans rien
// après (CommonMark).
const STEP_LINE = /^\s*[-*] \[[ xX]\] /;
const STEPS_HEADING = /^##\s*Étapes\s*$/;
const FENCE_OPEN = /^\s*(`{3,}|~{3,})/;

/** Pour chaque ligne : vrai si elle est dans un bloc de code (lignes d'ouverture et de fermeture comprises). */
export function fencedLines(lines: string[]): boolean[] {
  const out: boolean[] = [];
  let fence = '';
  for (const line of lines) {
    if (fence) {
      out.push(true);
      const close = /^\s*(`{3,}|~{3,})\s*$/.exec(line);
      if (close && close[1][0] === fence[0] && close[1].length >= fence.length) fence = '';
      continue;
    }
    const open = FENCE_OPEN.exec(line);
    if (
      open &&
      !(open[1][0] === '`' && line.slice(line.indexOf(open[1]) + open[1].length).includes('`'))
    ) {
      fence = open[1];
      out.push(true);
    } else out.push(false);
  }
  return out;
}

/** Sépare la description (affichée et modifiable) du plan (géré par les cases du Studio). Le plan : le titre
 * « ## Étapes » ou une case, puis tout ce qui suit tant que ce sont des cases, des lignes vides ou des lignes en
 * retrait (détail d'une étape). */
export function splitTicketBody(body: string): { description: string; plan: string } {
  const lines = (body ?? '').replace(/\r\n/g, '\n').split('\n');
  const fenced = fencedLines(lines);
  const text: string[] = [];
  const plan: string[] = [];
  let inPlan = false;
  lines.forEach((line, k) => {
    const free = !fenced[k];
    if (free && (STEPS_HEADING.test(line) || STEP_LINE.test(line))) inPlan = true;
    else if (inPlan && !(free && (line.trim() === '' || /^\s+\S/.test(line)))) inPlan = false;
    (inPlan ? plan : text).push(line);
  });
  return { description: text.join('\n').trim(), plan: plan.join('\n').trim() };
}

/** Corps complet après modification de la description : le plan du corps d'origine est gardé tel quel, à la fin. */
export function withDescription(body: string, description: string): string {
  const { plan } = splitTicketBody(body);
  return [description.trim(), plan].filter(Boolean).join('\n\n');
}
