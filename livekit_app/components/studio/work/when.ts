// Rappel en langage naturel : repère une date en français dans le titre d'une tâche.
// Aucune dépendance. `parseWhen` rend la date locale au format des rappels (AAAA-MM-JJTHH:MM)
// et le texte reconnu, tel qu'il est écrit dans le titre, pour pouvoir l'en retirer.

/** `inMs` : rappel relatif (« dans 30 min »), son délai depuis `now` ; l'instant exact s'en tire (whenInstant). */
export type WhenMatch = {
  remindAt: string;
  match: string;
  inMs?: number;
  recur?: Recur;
  /** Début de la série quand le premier rappel en diffère (« le 31 de chaque mois » tapé en avril : 30 avril,
   *  série du 31 mars) : le backend en repart, pour que les fois suivantes retombent le 31. */
  recurAnchor?: string;
};
/** Rappel répété (« tous les lundis », « chaque mois ») : la tâche cochée repart au suivant (backend/work.py). */
export type Recur = 'jour' | 'ouvres' | 'semaine' | 'mois' | 'an';
export const RECUR_LABELS: Record<Recur, string> = {
  jour: 'chaque jour',
  ouvres: 'en semaine',
  semaine: 'chaque semaine',
  mois: 'chaque mois',
  an: 'chaque année',
};

type Hm = [number, number];
type Span = { start: number; end: number };
/** Un jour (sans heure ou avec une heure par défaut) ou un instant complet (« dans 2 h »). */
/** `generic` : répétition sans jour à elle (« chaque mois », « tous les ans ») : le jour peut suivre (« le 5 »). */
/** `monthDay` : jour du mois demandé (« le 31 de chaque mois »), que `date` a pu raboter (30 avril). */
type DayHit = Span & {
  kind: 'day';
  date: Date;
  time: Hm | null;
  recur?: Recur;
  generic?: boolean;
  monthDay?: number;
};
type AtHit = Span & { kind: 'at'; at: Date };
/** `bare` : « 2h », « 14 h » sans « à » ni minutes, qui peut être une durée (« 2h de parking »). */
type TimeHit = Span & { kind: 'time'; time: Hm; bare?: boolean };
/** Date impossible (« le 30 février ») : retirée de la lecture, sans rappel. */
type VoidHit = Span & { kind: 'void' };
type Hit = DayHit | AtHit | TimeHit | VoidHit;

const DEFAULT_TIME: Hm = [9, 0];
// Bornes de mot qui connaissent les lettres accentuées (\b ne les connaît pas).
const L = '(?<![\\p{L}\\d])';
const R = '(?![\\p{L}\\d])';

const WEEKDAYS: Record<string, number> = {
  dimanche: 0,
  lundi: 1,
  mardi: 2,
  mercredi: 3,
  jeudi: 4,
  vendredi: 5,
  samedi: 6,
};
const MONTHS: [RegExp, number][] = [
  [/^janv/, 0],
  [/^f[ée]v/, 1],
  [/^mars/, 2],
  [/^avr/, 3],
  [/^mai/, 4],
  [/^juin/, 5],
  [/^juil/, 6],
  [/^ao[uû]/, 7],
  [/^sept/, 8],
  [/^oct/, 9],
  [/^nov/, 10],
  [/^d[ée]c/, 11],
];
const MONTH_RE =
  'janvier|janv\\.?|f[ée]vrier|f[ée]vr?\\.?|mars|avril|avr\\.?|mai|juin|juillet|juil\\.?|ao[uû]t|septembre|sept\\.?|octobre|oct\\.?|novembre|nov\\.?|d[ée]cembre|d[ée]c\\.?';
const PERIOD_RE = 'matin|midi|apr[èe]s[- ]midi|apr[èe]m|soir';

function periodTime(p: string | undefined): Hm | null {
  if (!p) return null;
  const s = p.toLowerCase();
  if (s === 'matin') return [9, 0];
  if (s === 'midi') return [12, 0];
  if (s === 'soir') return [20, 0];
  return [14, 0]; // après-midi, aprem
}

function startOfDay(d: Date): Date {
  return new Date(d.getFullYear(), d.getMonth(), d.getDate());
}
function addDays(d: Date, n: number): Date {
  return new Date(d.getFullYear(), d.getMonth(), d.getDate() + n);
}
function at(d: Date, [h, m]: Hm): Date {
  return new Date(d.getFullYear(), d.getMonth(), d.getDate(), h, m);
}
function validDate(y: number, m: number, d: number): Date | null {
  const x = new Date(y, m, d);
  return x.getFullYear() === y && x.getMonth() === m && x.getDate() === d ? x : null;
}
function pad(n: number): string {
  return String(n).padStart(2, '0');
}
export function toLocalIso(d: Date): string {
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}
function hm(h: string, m: string | undefined): Hm | null {
  const H = Number(h);
  const M = m ? Number(m) : 0;
  return H <= 23 && M <= 59 ? [H, M] : null;
}

type Rule = { re: RegExp; hit: (m: RegExpExecArray, now: Date) => Hit | null };

const WEEKDAY_RE = 'lundi|mardi|mercredi|jeudi|vendredi|samedi|dimanche';

// Jours fériés de France métropolitaine : les tâches répétées les jours ouvrés les sautent. Même règle côté
// backend : backend/feries.py.
// Mois (1 à 12) et jour des fériés fixes : jour de l'an, 1er et 8 mai, 14 juillet, 15 août, Toussaint,
// 11 novembre, Noël.
const FIXED = new Set(['1-1', '5-1', '5-8', '7-14', '8-15', '11-1', '11-11', '12-25']);

/** Dimanche de Pâques (calendrier grégorien, algorithme de Meeus), à minuit local. */
export function easter(year: number): Date {
  const a = year % 19;
  const b = Math.floor(year / 100);
  const c = year % 100;
  const d = Math.floor(b / 4);
  const e = b % 4;
  const g = Math.floor((b - Math.floor((b + 8) / 25) + 1) / 3);
  const h = (19 * a + b - d - g + 15) % 30;
  const i = Math.floor(c / 4);
  const k = c % 4;
  const l = (32 + 2 * e + 2 * i - h - k) % 7;
  const m = Math.floor((a + 11 * h + 22 * l) / 451);
  const n = h + l - 7 * m + 114;
  return new Date(year, Math.floor(n / 31) - 1, (n % 31) + 1);
}

/** Férié : fixe, ou lundi de Pâques, Ascension, lundi de Pentecôte. */
export function isHoliday(d: Date): boolean {
  if (FIXED.has(`${d.getMonth() + 1}-${d.getDate()}`)) return true;
  const e = easter(d.getFullYear());
  return [1, 39, 50].some(
    (n) =>
      new Date(e.getFullYear(), e.getMonth(), e.getDate() + n).toDateString() === d.toDateString()
  );
}

/** Du lundi au vendredi, sauf les jours fériés. */
export function isWorkingDay(d: Date): boolean {
  return d.getDay() !== 0 && d.getDay() !== 6 && !isHoliday(d);
}

function nextWeekday(d: Date): Date {
  let x = d;
  while (!isWorkingDay(x)) x = addDays(x, 1); // ni samedi, ni dimanche, ni jour férié
  return x;
}

/** Une période de plus (rappel répété dont la première heure est déjà passée aujourd'hui). */
function stepRecur(d: Date, recur: Recur): Date {
  const hm: Hm = [d.getHours(), d.getMinutes()];
  if (recur === 'jour') return at(addDays(d, 1), hm);
  if (recur === 'ouvres') return at(nextWeekday(addDays(d, 1)), hm);
  if (recur === 'semaine') return at(addDays(d, 7), hm);
  return addMonths(d, recur === 'mois' ? 1 : 12);
}

/** `n` mois plus tard, le jour raboté au dernier du mois (31 janvier + 1 : 28 ou 29 février). */
function addMonths(d: Date, n: number): Date {
  const y = d.getFullYear() + Math.floor((d.getMonth() + n) / 12);
  const m = (((d.getMonth() + n) % 12) + 12) % 12;
  const last = new Date(y, m + 1, 0).getDate();
  return new Date(y, m, Math.min(d.getDate(), last), d.getHours(), d.getMinutes());
}

const RULES: Rule[] = [
  // Répétitions, en premier : « tous les lundis » n'est pas relu comme « lundi », ni « le 5 de chaque mois »
  // comme « le 5 ».
  {
    re: new RegExp(
      `${L}(?:(?:tous\\s+les|chaque)\\s+jours?\\s+(?:ouvr[ée]s?|de\\s+(?:la\\s+)?semaine)|en\\s+semaine)${R}`,
      'giu'
    ),
    hit: (m, now) => ({
      start: m.index,
      end: m.index + m[0].length,
      kind: 'day',
      date: nextWeekday(startOfDay(now)),
      time: null,
      recur: 'ouvres',
    }),
  },
  {
    re: new RegExp(
      `${L}(?:tous\\s+les|chaque)\\s+(${WEEKDAY_RE})s?(?:\\s+(${PERIOD_RE}))?${R}`,
      'giu'
    ),
    hit: (m, now) => {
      const target = WEEKDAYS[m[1].toLowerCase()];
      return {
        start: m.index,
        end: m.index + m[0].length,
        kind: 'day',
        date: addDays(startOfDay(now), (target - now.getDay() + 7) % 7),
        time: periodTime(m[2]),
        recur: 'semaine',
      };
    },
  },
  {
    re: new RegExp(
      `${L}(?:le\\s+(\\d{1,2})(?:er)?\\s+(?:de\\s+)?chaque\\s+mois|(?:tous\\s+les|chaque)\\s+(\\d{1,2})(?:er)?\\s+du\\s+mois)${R}`,
      'giu'
    ),
    hit: (m, now) => {
      const d = Number(m[1] ?? m[2]);
      if (d < 1 || d > 31) return null;
      const span = { start: m.index, end: m.index + m[0].length };
      for (let k = 0; k < 13; k++) {
        const ref = new Date(now.getFullYear(), now.getMonth() + k, 1);
        const last = new Date(ref.getFullYear(), ref.getMonth() + 1, 0).getDate();
        const date = new Date(ref.getFullYear(), ref.getMonth(), Math.min(d, last));
        if (date >= startOfDay(now))
          return { ...span, kind: 'day', date, time: null, recur: 'mois', monthDay: d };
      }
      return null;
    },
  },
  {
    re: new RegExp(
      `${L}(?:tous\\s+les\\s+(jours|mois|ans)|toutes\\s+les\\s+(semaines)|chaque\\s+(jour|semaine|mois|ann[ée]e|an))(?:\\s+(${PERIOD_RE}))?${R}`,
      'giu'
    ),
    hit: (m, now) => {
      const w = (m[1] ?? m[2] ?? m[3]).toLowerCase();
      const recur: Recur = w.startsWith('jour')
        ? 'jour'
        : w.startsWith('sem')
          ? 'semaine'
          : w.startsWith('mois')
            ? 'mois'
            : 'an';
      return {
        start: m.index,
        end: m.index + m[0].length,
        kind: 'day',
        date: startOfDay(now),
        time: periodTime(m[4]),
        recur,
        generic: recur !== 'jour',
      };
    },
  },
  // « dans 1h30 », « dans 1 h 30 », « dans 2 heures 15 min » : heures et minutes. Après une espace, les minutes
  // sont deux chiffres ou suivies de leur unité : « dans 1h 2 baguettes » reste « 2 baguettes » dans le titre.
  {
    re: new RegExp(
      `${L}dans\\s+(\\d{1,2})\\s*h(?:eures?)?(?:(\\d{1,2})|\\s*(\\d{1,2})\\s*(?:minutes?|mins?|mn)|\\s+(\\d{2}))${R}`,
      'giu'
    ),
    hit: (m, now) => {
      const minutes = Number(m[2] ?? m[3] ?? m[4]);
      const mins = Number(m[1]) * 60 + minutes;
      if (minutes > 59) return null;
      return {
        start: m.index,
        end: m.index + m[0].length,
        kind: 'at',
        at: new Date(+now + mins * 60e3),
      };
    },
  },
  // « dans une heure et demie », « dans 2 h et demie », « dans une demi-heure »
  {
    re: new RegExp(
      `${L}dans\\s+(?:(\\d{1,2}|une?)\\s*h(?:eures?)?\\s+et\\s+demie|une\\s+demi[- ]heure)${R}`,
      'giu'
    ),
    hit: (m, now) => {
      const hours = m[1] === undefined ? 0 : /^\d/.test(m[1]) ? Number(m[1]) : 1;
      return {
        start: m.index,
        end: m.index + m[0].length,
        kind: 'at',
        at: new Date(+now + (hours * 60 + 30) * 60e3),
      };
    },
  },
  // « dans 2 h », « dans 30 min », « dans 3 jours », « dans une semaine »
  {
    re: new RegExp(
      `${L}dans\\s+(\\d{1,3}|une?)\\s*(heures?|h|minutes?|mins?|mn|jours?|j|semaines?)${R}`,
      'giu'
    ),
    hit: (m, now) => {
      const n = /^\d/.test(m[1]) ? Number(m[1]) : 1;
      const unit = m[2].toLowerCase();
      const span = { start: m.index, end: m.index + m[0].length };
      if (unit.startsWith('h')) return { ...span, kind: 'at', at: new Date(+now + n * 3600e3) };
      if (unit.startsWith('m')) return { ...span, kind: 'at', at: new Date(+now + n * 60e3) };
      const days = unit.startsWith('s') ? n * 7 : n;
      return { ...span, kind: 'day', date: addDays(now, days), time: null };
    },
  },
  // « le 12/12 », « le 12/12/2027 »
  {
    // « le 15/01 », ou « 15/01 » sans « le » quand jour et mois ont deux chiffres (« 1/2 litre » reste du texte).
    re: new RegExp(
      `${L}(?:le\\s+|(?=\\d{2}\\/\\d{2}))(\\d{1,2})\\/(\\d{1,2})(?:\\/(\\d{2}|\\d{4}))?${R}`,
      'giu'
    ),
    hit: (m, now) => {
      const d = Number(m[1]);
      const mo = Number(m[2]) - 1;
      const span = { start: m.index, end: m.index + m[0].length };
      if (!m[3]) {
        // Sans année : la prochaine fois que ce jour existe (« le 29/02 » : la prochaine année bissextile, comme
        // « le 29 février »). Jamais : pas une date (« le 31/02 »).
        for (let y = now.getFullYear(); y <= now.getFullYear() + 8; y++) {
          const date = validDate(y, mo, d);
          if (date && date >= startOfDay(now)) return { ...span, kind: 'day', date, time: null };
        }
        return null;
      }
      const date = validDate(Number(m[3].length === 2 ? '20' + m[3] : m[3]), mo, d);
      if (!date) return null;
      // Date passée avec son année (« le 12/12/2025 ») : pas de rappel, plutôt qu'un rappel à l'heure suivante.
      if (date < startOfDay(now)) return { ...span, kind: 'void' };
      return { ...span, kind: 'day', date, time: null };
    },
  },
  // « le 12 décembre », « le 1er janvier 2027 », « jeudi 7 janvier » (le jour de la semaine ne compte pas : la
  // date l'emporte, sinon « jeudi » seul donnerait le prochain jeudi).
  {
    re: new RegExp(
      `${L}(?:(?:le\\s+)?(?:${WEEKDAY_RE})\\s+(?:le\\s+)?|le\\s+|(?=\\d{1,2}er\\s))(\\d{1,2})(?:er)?\\s+(${MONTH_RE})(?:\\s+(\\d{4}))?(?![\\p{L}\\d])`,
      'giu'
    ),
    hit: (m, now) => {
      const d = Number(m[1]);
      const name = m[2].toLowerCase();
      const mo = MONTHS.find(([re]) => re.test(name))?.[1];
      if (mo === undefined) return null;
      const span = { start: m.index, end: m.index + m[0].length };
      if (m[3]) {
        const date = validDate(Number(m[3]), mo, d);
        // Date impossible (« le 30 février 2027 ») ou passée (« le 3 mars 2025 ») : rien, et surtout pas
        // « le 30 » de ce mois-ci ni un rappel à l'heure suivante.
        return date && date >= startOfDay(now)
          ? { ...span, kind: 'day', date, time: null }
          : { ...span, kind: 'void' };
      }
      // Sans année : la prochaine fois que ce jour existe (« le 29 février » : la prochaine année bissextile).
      for (let y = now.getFullYear(); y <= now.getFullYear() + 8; y++) {
        const date = validDate(y, mo, d);
        if (date && date >= startOfDay(now)) return { ...span, kind: 'day', date, time: null };
      }
      return { ...span, kind: 'void' };
    },
  },
  // « le 12 », « le 1er » : ce mois-ci, ou le mois suivant si la date est passée.
  {
    re: new RegExp(`${L}le\\s+(\\d{1,2})(?:er)?(?![\\p{L}\\d:/])`, 'giu'),
    hit: (m, now) => {
      const d = Number(m[1]);
      if (d < 1 || d > 31) return null;
      // « Ranger le 1er tiroir » : un rang suivi d'un nom, pas une date.
      if (
        /er$/i.test(m[0]) &&
        /^\s+(?!(?:à|a|au|matin|midi|soir|après|apres|aprem|minuit|vers|dès|des)(?![\p{L}\d]))\p{Ll}/u.test(
          m.input.slice(m.index + m[0].length)
        )
      )
        return null;
      // Le jour courant reste valable (« le 9 à 18h » le 9 au matin) ; passé, on avance d'un mois.
      for (let k = 0; k < 13; k++) {
        const ref = new Date(now.getFullYear(), now.getMonth() + k, 1);
        const date = validDate(ref.getFullYear(), ref.getMonth(), d);
        if (date && date >= startOfDay(now))
          return { start: m.index, end: m.index + m[0].length, kind: 'day', date, time: null };
      }
      return null;
    },
  },
  // « ce soir », « ce matin », « cet aprem », « cet après-midi », « ce midi »
  {
    re: new RegExp(`${L}(?:ce|cet)\\s+(${PERIOD_RE})${R}`, 'giu'),
    hit: (m, now) => ({
      start: m.index,
      end: m.index + m[0].length,
      kind: 'day',
      date: startOfDay(now),
      time: periodTime(m[1]),
    }),
  },
  // « après-demain », « demain », « aujourd'hui », avec un moment facultatif (« demain soir »)
  {
    re: new RegExp(
      `${L}(apr[èe]s[- ]demain|demain|aujourd['’]hui)(?:\\s+(${PERIOD_RE}))?${R}`,
      'giu'
    ),
    hit: (m, now) => {
      const w = m[1].toLowerCase();
      // Avant 5 h, « demain » (et « après-demain ») se comptent depuis la nuit qu'on n'a pas encore dormie.
      const night = now.getHours() < 5 ? 1 : 0;
      const n = w.startsWith('apr') ? 2 - night : w.startsWith('dem') ? 1 - night : 0;
      return {
        start: m.index,
        end: m.index + m[0].length,
        kind: 'day',
        date: addDays(now, n),
        time: periodTime(m[2]),
      };
    },
  },
  // « lundi », « lundi prochain », « mardi soir » : prochaine occurrence, aujourd'hui exclu.
  {
    // « ce mardi », « lundi en huit » (celui d'après le prochain).
    re: new RegExp(
      `${L}(?:ce\\s+)?(${WEEKDAY_RE})(?:\\s+prochain|\\s+(en\\s+huit))?(?:\\s+(${PERIOD_RE}))?${R}`,
      'giu'
    ),
    hit: (m, now) => {
      const target = WEEKDAYS[m[1].toLowerCase()];
      // Avant 5 h, comme « demain » : la nuit pas encore dormie compte pour la veille (« lundi » dit le lundi
      // à 1 h, c'est ce lundi-là, pas celui d'après).
      const base = addDays(now, now.getHours() < 5 ? -1 : 0);
      const delta = (target - base.getDay() + 7) % 7 || 7;
      return {
        start: m.index,
        end: m.index + m[0].length,
        kind: 'day',
        date: addDays(base, delta + (m[2] ? 7 : 0)),
        time: periodTime(m[3]),
      };
    },
  },
  // « à 9h », « 9h30 », « 14 h », « 18:45 », « à midi », « à minuit »
  {
    re: new RegExp(
      `${L}(?:([àa])\\s+)?(?:(\\d{1,2})\\s?h\\s?(\\d{2})?|(\\d{1,2}):(\\d{2}))(?![\\p{L}\\d])`,
      'giu'
    ),
    hit: (m) => {
      const time = m[2] !== undefined ? hm(m[2], m[3]) : hm(m[4], m[5]);
      if (!time) return null;
      // « 2h de parking », « 1h30 de route », ou une heure de la nuit sans « à » (« Vol 1h30 retard »,
      // « épisode 1:30 ») : une durée, pas une heure. Elle ne compte que collée à un jour (« demain 1h30 »).
      const bare =
        !m[1] && (time[0] < 7 || /^\s+d(?:e\b|['’])/iu.test(m.input.slice(m.index + m[0].length)));
      if (bare) return { start: m.index, end: m.index + m[0].length, kind: 'time', time, bare };
      return { start: m.index, end: m.index + m[0].length, kind: 'time', time };
    },
  },
  {
    // « à minuit », ou « minuit » collé à un jour (« ce soir minuit ») : sans « à », il ne compte que collé.
    re: new RegExp(`${L}(?:([àa])\\s+)?(midi|minuit)${R}`, 'giu'),
    hit: (m) => ({
      start: m.index,
      end: m.index + m[0].length,
      kind: 'time',
      time: m[2].toLowerCase() === 'midi' ? [12, 0] : [0, 0],
      bare: !m[1],
    }),
  },
];

/**
 * « chaque mois le 5 », « tous les ans le 14 février », « toutes les semaines le lundi », « le 5 chaque mois » :
 * la répétition sans jour à elle prend le jour dit juste à côté (au lieu d'aujourd'hui, le jour laissé dans le titre).
 */
function mergeRecur(text: string, hits: Hit[]): Hit[] {
  const rec = hits.find((h): h is DayHit => h.kind === 'day' && !!h.generic);
  if (!rec) return hits;
  const near = (a: Span, b: Span) => {
    const [x, y] = a.start < b.start ? [a, b] : [b, a];
    return /^[\s,]*(?:le\s+)?$/iu.test(text.slice(x.end, y.start));
  };
  const other = hits.find(
    (h): h is DayHit => h !== rec && h.kind === 'day' && !h.recur && near(rec, h)
  );
  if (!other) return hits;
  const merged: DayHit = {
    start: Math.min(rec.start, other.start),
    end: Math.max(rec.end, other.end),
    kind: 'day',
    date: other.date,
    time: other.time ?? rec.time,
    recur: rec.recur,
  };
  return [...hits.filter((h) => h !== rec && h !== other), merged].sort(
    (a, b) => a.start - b.start
  );
}

function collect(text: string, now: Date): Hit[] {
  const hits: Hit[] = [];
  // Chaque règle ne voit que ce que les précédentes n'ont pas pris : « après-demain » n'est pas
  // relu comme « demain », ni le « 2 h » de « dans 2 h » comme une heure.
  let masked = text;
  for (const rule of RULES) {
    rule.re.lastIndex = 0;
    let m: RegExpExecArray | null;
    while ((m = rule.re.exec(masked))) {
      const h = rule.hit(m, now);
      if (h) {
        hits.push(h);
        masked = masked.slice(0, h.start) + ' '.repeat(h.end - h.start) + masked.slice(h.end);
      }
      if (m[0].length === 0) rule.re.lastIndex++;
    }
  }
  return hits.sort((a, b) => a.start - b.start);
}

/**
 * Cherche une date de rappel dans `text`, relative à `now`. Jour sans heure : 09:00 (aujourd'hui, 9 h passées :
 * l'heure pile suivante). Heure seule déjà passée : demain. Un jour et une heure côte à côte (« demain 9h »,
 * « lundi à 14h30 », « 18h le 12 ») font un seul rappel ; séparés par d'autres mots, seul le jour compte.
 * « 2h » sans « à » ni jour collé, suivi de « de » ou avant 7 h, est une durée (« Payer 2h de parking ») : ignoré.
 */
export function parseWhen(text: string, now: Date = new Date()): WhenMatch | null {
  const hits = mergeRecur(text, collect(text, now));
  const day = hits.find((h): h is DayHit | AtHit => h.kind === 'day' || h.kind === 'at');
  const touches = (a: Span, b: Span) => {
    const [x, y] = a.start < b.start ? [a, b] : [b, a];
    return /^[\s,]*$/.test(text.slice(x.end, y.start));
  };
  // Une heure « nue » qui ressemble à une durée (« 2h de parking ») ne compte que collée à un jour
  // (« demain 2h ») : seule, elle reste dans le titre.
  const time = hits.find(
    (h): h is TimeHit =>
      h.kind === 'time' &&
      // Une heure « nue » ne compte qu'après le jour (« demain 1h30 ») : « épisode 1:30 ce soir » garde son
      // numéro d'épisode, et le rappel est ce soir.
      (!h.bare ||
        (day !== undefined && day.kind === 'day' && day.start < h.start && touches(day, h)))
  );
  const recur = day?.kind === 'day' ? day.recur : undefined;
  const out = (d: Date, s: Span, first?: Date): WhenMatch => ({
    remindAt: toLocalIso(d),
    match: text.slice(s.start, s.end).trim(),
    ...(recur ? { recur } : {}),
    ...(recur && first && toLocalIso(first) !== toLocalIso(d)
      ? { recurAnchor: toLocalIso(first) }
      : {}),
  });
  // Début de la série : le jour demandé, même si ce mois-ci n'en a pas (« le 31 » en avril : le 31 mars).
  const seriesStart = (d: Date): Date => {
    const want = day?.kind === 'day' ? day.monthDay : undefined;
    if (!want || d.getDate() >= want) return d;
    for (let k = 1; k <= 12; k++) {
      const x: Date = new Date(
        d.getFullYear(),
        d.getMonth() - k,
        want,
        d.getHours(),
        d.getMinutes()
      );
      if (x.getDate() === want) return x;
    }
    return d;
  };
  // Rappel répété dont l'heure est passée aujourd'hui : la fois suivante, pas l'heure pile d'après. Comptée
  // depuis le début de la série, comme le backend : « chaque mois » un 31 retombe le 31 après un mois court.
  const later = (d: Date, first: Date): Date => {
    if (!recur)
      return new Date(now.getFullYear(), now.getMonth(), now.getDate(), now.getHours() + 1);
    if (recur === 'mois' || recur === 'an') {
      const step = recur === 'mois' ? 1 : 12;
      let x: Date = d;
      for (let k = 1; x <= now && k < 400; k++) x = addMonths(first, k * step);
      return x;
    }
    let x = d;
    while (x <= now) x = stepRecur(x, recur);
    return x;
  };

  if (day?.kind === 'at') return { ...out(day.at, day), inMs: +day.at - +now };
  if (day && time && touches(day, time)) {
    const [a, b] = day.start < time.start ? [day, time] : [time, day];
    const mn = time.time[1];
    let h = time.time[0];
    // « ce soir à minuit », « demain soir à 1h30 », « demain à 0h30 » : la nuit qui suit ce jour-là, donc le
    // lendemain (0 h comme 1 h 30). Lu sur l'heure dite, avant le passage à l'après-midi ci-dessous.
    const night = h === 0 || (day.time !== null && day.time[0] >= 20 && h < 5);
    // « ce soir à 9h », « cet après-midi à 3h » : le moment dit l'après-midi ou le soir (21 h, 15 h).
    if (!night && day.time && day.time[0] >= 14 && h >= 1 && h < 12) h += 12;
    let d = at(night ? addDays(day.date, 1) : day.date, [h, mn]);
    // « à minuit » : le rappel passe au lendemain du jour dit ; un début de série calculé sur ce lendemain (le 1er)
    // serait faux (« le 31 de chaque mois à minuit » : série du 31 mai pour un rappel le 1er juin). Pas de début à part.
    const first = night ? d : seriesStart(d);
    // Heure déjà passée aujourd'hui (« ce soir à 18h » dit à 19 h) : l'heure pile suivante, jamais un rappel
    // dans le passé qui partirait aussitôt et mettrait la tâche en retard dès sa création.
    if (d <= now) d = later(d, first);
    return out(d, { start: a.start, end: b.end }, first);
  }
  if (day) {
    // Jour sans heure dite (9 h, ou l'heure du moment : « ce matin » à 9 h) : aujourd'hui, une fois cette heure
    // passée, le rappel partirait aussitôt. Il tombe alors à l'heure pile suivante (« aujourd'hui » à 15 h 20 : 16 h).
    let d = at(day.date, day.time ?? DEFAULT_TIME);
    const first = seriesStart(d);
    if (d <= now) d = later(d, first);
    return out(d, day, first);
  }
  if (time) {
    let d = at(now, time.time);
    if (d <= now) d = at(addDays(now, 1), time.time);
    return out(d, time);
  }
  return null;
}

/**
 * Instant exact d'un rappel relatif (« dans 30 min ») en secondes depuis 1970, compté depuis l'heure réelle :
 * l'heure murale seule est ambiguë au changement d'heure d'automne (02:15 existe deux fois), et le backend
 * prendrait le mauvais passage. Rappel à un jour ou une heure dits (« demain 9h ») : null, l'heure murale suffit.
 */
export function whenInstant(
  w: WhenMatch | null | undefined,
  realNow: number = Date.now()
): number | null {
  return w?.inMs === undefined ? null : Math.floor((realNow + w.inMs) / 1000);
}

// Formules de rappel en tête (souvent dictées) : le rappel est posé, il ne reste que la chose à faire.
const ASK_RE =
  /^(?:(?:rappelle|rappelez)[- ](?:moi|nous)\s+(?:de\s+|d['’])|n['’]oublie pas\s+(?:de\s+|d['’])|je dois\s+)/iu;

/** Retire l'expression reconnue du titre, les liaisons qu'elle laisse orphelines, le point final d'une
 *  dictée et la formule « rappelle-moi de » : « Rappelle-moi d'appeler le garage demain à 14h. » donne
 *  « Appeler le garage ». */
export function stripWhen(text: string, match: string): string {
  const i = text.indexOf(match);
  const base = i < 0 ? text : text.slice(0, i) + ' ' + text.slice(i + match.length);
  const out = base
    .replace(/\s+/g, ' ')
    .replace(/\s+([,.;:!?])/g, '$1')
    .replace(/^[\s,;:]+|[\s,;:.]+$/g, '')
    .trim();
  const rest = out.replace(ASK_RE, '');
  // Formule seule (« Rappelle-moi ») : le titre reste tel quel.
  if (!rest || rest === out) return out;
  return rest.charAt(0).toLocaleUpperCase('fr-FR') + rest.slice(1);
}

/** L'heure telle que Nova l'écrit partout : « 9 h 05 ». */
export const clockLabel = (d: Date) =>
  `${d.getHours()}\u00a0h\u00a0${String(d.getMinutes()).padStart(2, '0')}`;
/** « 12 déc. à 18 h 04 ». */
export const dayClockLabel = (d: Date) =>
  `${d.toLocaleDateString('fr-FR', { day: 'numeric', month: 'short' })} à ${clockLabel(d)}`;

/** « 10 h 32 », « hier à 18 h 04 », « 12 déc. à 18 h 04 » : sans réseau, les données peuvent dater de plusieurs jours. */
export function whenRead(t: number, now = Date.now()): string {
  const at = new Date(t);
  const time = clockLabel(at);
  const day = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  // Arrondi : un jour de changement d'heure dure 23 ou 25 h.
  const days = Math.round((day(new Date(now)) - day(at)) / 86_400_000);
  if (days <= 0) return time;
  if (days === 1) return `hier à ${time}`;
  return dayClockLabel(at);
}
