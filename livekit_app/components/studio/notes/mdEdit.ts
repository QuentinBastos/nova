// Édition de pages en Markdown, façon Notion : listes qui continuent à la ligne, cases à cocher, « / » pour
// insérer un bloc, « [[ » pour lier une autre page, raccourcis ⌘B ⌘I ⌘K. Fonctions pures (testées sous Node).

export type Edit = { value: string; start: number; end: number };

const lineStart = (v: string, i: number) => v.lastIndexOf('\n', i - 1) + 1;
const lineEnd = (v: string, i: number) => {
  const j = v.indexOf('\n', i);
  return j < 0 ? v.length : j;
};

const LIST = /^(\s*)(?:([-*+])\s(\[[ xX]\]\s)?|(\d+)([.)])\s|(>)\s?)/;

/** Entrée dans une liste, une case à cocher ou une citation : la ligne suivante reprend la puce (numéro + 1, case
 *  vide). Sur une puce vide, Entrée la retire (on sort de la liste), comme dans Notion. Null : Entrée normale. */
export function continueList(value: string, start: number, end: number): Edit | null {
  if (start !== end) return null;
  const ls = lineStart(value, start);
  const line = value.slice(ls, lineEnd(value, start));
  const m = LIST.exec(line);
  if (!m) return null;
  // Curseur dans la puce elle-même : Entrée normale.
  if (start - ls < m[0].length) return null;
  const [marker, indent, bullet, task, num, sep, quote] = m;
  if (line.slice(marker.length).trim() === '' && end === lineEnd(value, start)) {
    if (indent) {
      // Puce vide en retrait : elle remonte d'un niveau.
      const less = indent.slice(Math.min(2, indent.length));
      const next = value.slice(0, ls) + less + marker.trimStart() + value.slice(ls + line.length);
      const pos = ls + less.length + marker.trimStart().length;
      return { value: next, start: pos, end: pos };
    }
    // Sortie de la liste : une ligne vide la sépare du paragraphe qui suit (sinon Markdown l'y rattache).
    const gap = ls > 0 && LIST.test(value.slice(lineStart(value, ls - 1), ls - 1)) ? '\n' : '';
    const next = value.slice(0, ls) + gap + value.slice(ls + marker.length);
    return { value: next, start: ls + gap.length, end: ls + gap.length };
  }
  let prefix: string;
  if (quote) prefix = `${indent}> `;
  else if (bullet) prefix = `${indent}${bullet} ${task ? '[ ] ' : ''}`;
  else prefix = `${indent}${Number(num) + 1}${sep} `;
  const next = `${value.slice(0, start)}\n${prefix}${value.slice(end)}`;
  const pos = start + 1 + prefix.length;
  return { value: next, start: pos, end: pos };
}

/** Tab / Maj+Tab : décale les lignes sélectionnées de deux espaces (sous-liste). */
export function indentLines(value: string, start: number, end: number, outdent: boolean): Edit {
  const ls = lineStart(value, start);
  const le = lineEnd(
    value,
    Math.max(start, end - (end > start && value[end - 1] === '\n' ? 1 : 0))
  );
  const lines = value.slice(ls, le).split('\n');
  let first = 0;
  let total = 0;
  const changed = lines.map((l, i) => {
    if (outdent) {
      const cut = l.startsWith('  ') ? 2 : l.startsWith(' ') || l.startsWith('\t') ? 1 : 0;
      if (i === 0) first = -cut;
      total -= cut;
      return l.slice(cut);
    }
    if (i === 0) first = 2;
    total += 2;
    return `  ${l}`;
  });
  const next = value.slice(0, ls) + changed.join('\n') + value.slice(le);
  return {
    value: next,
    start: Math.max(ls, start + first),
    end: Math.max(ls, end + total),
  };
}

/** ⌘B, ⌘I, ⌘E… : entoure la sélection (ou le mot sous le curseur) de `mark`, ou l'enlève si elle l'est déjà. */
export function toggleWrap(value: string, start: number, end: number, mark: string): Edit {
  let s = start;
  let e = end;
  if (s === e) {
    while (s > 0 && /[\p{L}\p{N}_'-]/u.test(value[s - 1])) s--;
    while (e < value.length && /[\p{L}\p{N}_'-]/u.test(value[e])) e++;
  }
  const n = mark.length;
  if (value.slice(s - n, s) === mark && value.slice(e, e + n) === mark) {
    const next = value.slice(0, s - n) + value.slice(s, e) + value.slice(e + n);
    return { value: next, start: start - n, end: end - n };
  }
  const inner = value.slice(s, e);
  if (inner.length >= 2 * n && inner.startsWith(mark) && inner.endsWith(mark)) {
    const next = value.slice(0, s) + inner.slice(n, -n) + value.slice(e);
    return { value: next, start: s, end: e - 2 * n };
  }
  const next = value.slice(0, s) + mark + inner + mark + value.slice(e);
  if (s === e) return { value: next, start: s + n, end: s + n };
  return { value: next, start: start + n, end: end + n };
}

/** ⌘K : la sélection devient un lien ; le curseur se place dans l'adresse à remplir. */
export function insertLink(value: string, start: number, end: number): Edit {
  const text = value.slice(start, end) || 'lien';
  const isUrl = /^https?:\/\/\S+$/.test(text);
  const md = isUrl ? `[${text}](${text})` : `[${text}](https://)`;
  const next = value.slice(0, start) + md + value.slice(end);
  if (isUrl) return { value: next, start: start + 1, end: start + 1 + text.length };
  const pos = start + text.length + 3 + 'https://'.length;
  return { value: next, start: pos, end: pos };
}

function fenced(md: string): boolean[] {
  // Pour chaque ligne : dans un bloc de code ``` (où rien n'est une case à cocher) ?
  let inside = false;
  return md.split('\n').map((l) => {
    if (/^\s*(```|~~~)/.test(l)) {
      inside = !inside;
      return true;
    }
    return inside;
  });
}

const TASK = /^(\s*(?:[-*+]|\d+[.)])\s+)\[([ xX])\]/;

/** Coche ou décoche la case numéro `index` (dans l'ordre du texte, hors blocs de code). */
export function toggleTask(md: string, index: number): string {
  const lines = md.split('\n');
  const code = fenced(md);
  let n = 0;
  for (let i = 0; i < lines.length; i++) {
    if (code[i]) continue;
    const m = TASK.exec(lines[i]);
    if (!m) continue;
    if (n++ === index) {
      lines[i] = `${m[1]}[${m[2] === ' ' ? 'x' : ' '}]${lines[i].slice(m[0].length)}`;
      return lines.join('\n');
    }
  }
  return md;
}

/** Cases cochées et total (« 3/5 » dans la liste des pages). */
export function taskCount(md: string): { done: number; total: number } {
  const code = fenced(md);
  let done = 0;
  let total = 0;
  md.split('\n').forEach((l, i) => {
    if (code[i]) return;
    const m = TASK.exec(l);
    // Case sans texte (modèle pas encore rempli) : pas une tâche.
    if (!m || !l.slice(m[0].length).trim()) return;
    total++;
    if (m[2] !== ' ') done++;
  });
  return { done, total };
}

// ---------------------------------------------------------------- commandes « / »
export type SlashCommand = {
  key: string;
  label: string;
  hint: string;
  words: string;
  /** Texte inséré ; « ¦ » marque la place du curseur. Null : action gérée par l'éditeur (image, page). */
  snippet: string | null;
  /** Le bloc commence une ligne : un retour à la ligne est ajouté si le curseur n'est pas en début de ligne. */
  block?: boolean;
};

export const SLASH_COMMANDS: SlashCommand[] = [
  {
    key: 'h1',
    label: 'Titre 1',
    hint: '#',
    words: 'titre heading h1 grand',
    snippet: '# ¦',
    block: true,
  },
  {
    key: 'h2',
    label: 'Titre 2',
    hint: '##',
    words: 'titre heading h2 moyen',
    snippet: '## ¦',
    block: true,
  },
  {
    key: 'h3',
    label: 'Titre 3',
    hint: '###',
    words: 'titre heading h3 petit',
    snippet: '### ¦',
    block: true,
  },
  {
    key: 'todo',
    label: 'Case à cocher',
    hint: '- [ ]',
    words: 'todo tache tâche case cocher checkbox',
    snippet: '- [ ] ¦',
    block: true,
  },
  {
    key: 'ul',
    label: 'Liste à puces',
    hint: '-',
    words: 'liste puces bullet ul',
    snippet: '- ¦',
    block: true,
  },
  {
    key: 'ol',
    label: 'Liste numérotée',
    hint: '1.',
    words: 'liste numerotee numéro ol',
    snippet: '1. ¦',
    block: true,
  },
  {
    key: 'quote',
    label: 'Citation',
    hint: '>',
    words: 'citation quote',
    snippet: '> ¦',
    block: true,
  },
  {
    key: 'callout',
    label: 'Encadré',
    hint: '> 💡',
    words: 'encadre encadré callout note astuce important',
    snippet: '> 💡 **À noter** : ¦',
    block: true,
  },
  {
    key: 'code',
    label: 'Code',
    hint: '```',
    words: 'code bloc programme',
    snippet: '```\n¦\n```',
    block: true,
  },
  {
    key: 'table',
    label: 'Tableau',
    hint: '| |',
    words: 'tableau table grille',
    snippet: '| Colonne 1 | Colonne 2 |\n| --- | --- |\n| ¦ |  |',
    block: true,
  },
  {
    key: 'hr',
    label: 'Séparateur',
    hint: '---',
    words: 'separateur séparateur ligne divider',
    snippet: '---\n¦',
    block: true,
  },
  {
    key: 'math',
    label: 'Formule',
    hint: '$$',
    words: 'formule math equation latex',
    snippet: '$$\n¦\n$$',
    block: true,
  },
  {
    key: 'details',
    label: 'Bloc repliable',
    hint: '▸',
    words: 'repliable toggle details cacher',
    snippet: '<details>\n<summary>Titre</summary>\n\n¦\n\n</details>',
    block: true,
  },
  {
    key: 'date',
    label: 'Date du jour',
    hint: 'jj/mm',
    words: 'date aujourd hui jour',
    snippet: null,
  },
  { key: 'image', label: 'Image', hint: '🖼', words: 'image photo illustration', snippet: null },
  {
    key: 'link',
    label: 'Lien vers une page',
    hint: '[[',
    words: 'lien page mention renvoi',
    snippet: null,
  },
  {
    key: 'page',
    label: 'Sous-page',
    hint: '📄',
    words: 'sous page nouvelle enfant',
    snippet: null,
  },
];

const plain = (s: string) => s.normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase();

export function filterCommands(query: string): SlashCommand[] {
  const q = plain(query.trim());
  if (!q) return SLASH_COMMANDS;
  return SLASH_COMMANDS.filter((c) => plain(`${c.label} ${c.words} ${c.key}`).includes(q));
}

/** Requête en cours après « / » (début de ligne ou après une espace), ou null. */
export function slashQuery(value: string, caret: number): { from: number; query: string } | null {
  const ls = lineStart(value, caret);
  const before = value.slice(ls, caret);
  const m = /(?:^|\s)\/([\p{L}\p{N} ]{0,20})$/u.exec(before);
  if (!m || /\s{2}|^\s/.test(m[1])) return null;
  return { from: caret - m[1].length - 1, query: m[1] };
}

/** Requête en cours après « [[ », ou null. */
export function linkQuery(value: string, caret: number): { from: number; query: string } | null {
  const ls = lineStart(value, caret);
  const m = /\[\[([^\]\n]{0,40})$/.exec(value.slice(ls, caret));
  return m ? { from: caret - m[1].length - 2, query: m[1] } : null;
}

/** Remplace `value[from:to]` par `text` (« ¦ » = curseur), en ouvrant une ligne pour un bloc. */
export function replaceRange(
  value: string,
  from: number,
  to: number,
  text: string,
  block = false
): Edit {
  let t = text;
  if (block && from > 0 && value[from - 1] !== '\n') {
    // Espaces laissées en fin de ligne avant le bloc : retirées.
    while (from > 0 && (value[from - 1] === ' ' || value[from - 1] === '\t')) from--;
    if (from > 0 && value[from - 1] !== '\n') t = `\n${t}`;
  }
  // Bloc qui n'est pas une liste juste après une liste ou une citation : une ligne vide l'en sépare, sinon
  // Markdown le rattache au dernier élément (une image se retrouverait dans la puce).
  if (block && !LIST.test(t.replace(/^\n/, ''))) {
    const at = t.startsWith('\n') ? from : from - 1;
    const prev = at > 0 ? value.slice(lineStart(value, at), at) : '';
    if (LIST.test(prev)) t = `\n${t}`;
  }
  const caret = t.indexOf('¦');
  const clean = t.replace('¦', '');
  const next = value.slice(0, from) + clean + value.slice(to);
  const pos = from + (caret < 0 ? clean.length : caret);
  return { value: next, start: pos, end: pos };
}

// ---------------------------------------------------------------- liens entre pages
export const pageHref = (id: string) => `?view=notes&note=${id}`;
export const pageLink = (title: string, id: string) =>
  `[${title.replace(/[[\]]/g, '')}](${pageHref(id)})`;

/** Identifiant de page d'un lien « ?view=notes&note=… » (relatif ou complet), sinon null. */
export function noteIdFromHref(href: string): string | null {
  const m = /[?&]view=notes&note=([0-9a-z-]{10,80})(?:$|[&#])/.exec(href);
  return m ? m[1] : null;
}

/** Identifiant de page valide (forme des identifiants du backend), sinon null. */
export function validNoteId(id: unknown): string | null {
  return typeof id === 'string' && /^[0-9a-z-]{10,80}$/.test(id) ? id : null;
}

// ---------------------------------------------------------------- icône de page
/** Même limite que le backend (ICON_MAX), en points de code. */
export const ICON_MAX = 32;

/** Icône d'une page coupée entre deux emojis, jamais au milieu : 👩‍💻, 🇫🇷, 👍🏽 ou 1️⃣ restent entiers
 *  (Intl.Segmenter découpe en caractères tels qu'on les voit). Un emoji seul trop long est retiré en entier. */
export function clipIcon(icon: string, max = ICON_MAX): string {
  const text = icon.replace(/[\u0000-\u001f\u007f-\u009f\s]/g, '');
  const parts =
    typeof Intl !== 'undefined' && 'Segmenter' in Intl
      ? Array.from(
          new Intl.Segmenter(undefined, { granularity: 'grapheme' }).segment(text),
          (s) => s.segment
        )
      : Array.from(text);
  let out = '';
  for (const g of parts) {
    if (Array.from(out + g).length > max) break;
    out += g;
  }
  return out;
}

/** Titre d'un fichier .md importé : son premier « # Titre » (retiré du corps), sinon le nom du fichier. */
export function splitImported(md: string, filename: string): { title: string; body: string } {
  const text = md.replace(/^﻿/, '').replace(/\r\n?/g, '\n');
  const m = /^\s*#\s+(.+)\n?/.exec(text);
  if (m)
    return { title: m[1].trim().slice(0, 120), body: text.slice(m[0].length).replace(/^\n+/, '') };
  return { title: filename.replace(/\.(md|markdown|txt)$/i, '').slice(0, 120), body: text };
}

// ---------------------------------------------------------------- modèles
export type Template = { key: string; label: string; icon: string; title: string; body: string };

export function templates(now: Date): Template[] {
  const day = now.toLocaleDateString('fr-FR', { weekday: 'long', day: 'numeric', month: 'long' });
  return [
    { key: 'vide', label: 'Page vide', icon: '', title: '', body: '' },
    {
      key: 'reunion',
      label: 'Réunion',
      icon: '🤝',
      title: `Réunion du ${now.toLocaleDateString('fr-FR')}`,
      body: '**Participants** : \n\n## Ordre du jour\n- \n\n## Notes\n\n## Décisions\n- \n\n## Actions\n- [ ] ',
    },
    {
      key: 'cours',
      label: 'Cours',
      icon: '📚',
      title: '',
      body: '## Résumé\n\n## Notions clés\n- **** : \n\n## Exemples\n\n## À retenir et à faire\n- [ ] \n\n## Questions pour réviser\n1. ',
    },
    {
      key: 'journal',
      label: 'Journal',
      icon: '📓',
      title: day.charAt(0).toUpperCase() + day.slice(1),
      body: '## Aujourd’hui\n\n## Ce qui s’est bien passé\n- \n\n## À faire demain\n- [ ] ',
    },
    {
      key: 'projet',
      label: 'Projet',
      icon: '🚀',
      title: '',
      body: '## Objectif\n\n## Étapes\n- [ ] \n\n## Ressources\n- \n\n## Idées\n- ',
    },
    {
      key: 'liste',
      label: 'Liste de tâches',
      icon: '✅',
      title: '',
      body: '- [ ] ',
    },
  ];
}

// ---------------------------------------------------------------- texte de l'éditeur visuel → fichier
/**
 * Markdown sorti de l'éditeur visuel, réécrit comme à la main pour le fichier : chemins d'images relatifs
 * (« images/001.png »), puces « - » au lieu de « * », pas de « <br /> » pour les lignes vides, liens de page
 * sans « \& ». Les blocs de code (``` ou ~~~, même en retrait dans une liste) restent intacts.
 */
export function editorToFile(md: string, filesPrefix: string): string {
  const out: string[] = [];
  let fence: { char: string; len: number } | null = null;
  for (const raw of md.split(filesPrefix).join('images/').split('\n')) {
    const open = /^\s*(`{3,}|~{3,})/.exec(raw);
    if (fence) {
      out.push(raw);
      if (
        open &&
        open[1][0] === fence.char &&
        open[1].length >= fence.len &&
        !raw.trim().slice(open[1].length).trim()
      )
        fence = null;
      continue;
    }
    if (open) {
      fence = { char: open[1][0], len: open[1].length };
      out.push(raw);
      continue;
    }
    if (raw === '<br />' && (out.length === 0 || out[out.length - 1] === '')) {
      out.push('\u0000'); // ligne vide gardée par l'éditeur : retirée plus bas avec la ligne vide qui suit
      continue;
    }
    out.push(
      raw.replace(/^(\s*)\* (?=\S)/, '$1- ').replace(/\?view=notes\\&note=/g, '?view=notes&note=')
    );
  }
  return out
    .join('\n')
    .replace(/\u0000\n(?=\n|$)/g, '')
    .replace(/\u0000$/, '')
    .replace(/\u0000/g, '<br />');
}
