// Actions d'une note proposées pour la Todo. Sans dépendance : testé par Node depuis tests/test_notes.py.
// Réunion : la section « Actions » (ou « Prochaines étapes », « Devoirs ») suffit ; sinon, pour un cours, les
// éléments de « À retenir et à faire ». Page écrite à la main sans ces sections : ses cases pas encore cochées.
const STRONG = /^#{2,3}\s+(actions?|prochaines étapes|devoirs)\b/i;
const WEAK = /^#{2,3}\s+(à retenir et à faire|à faire)\b/i;

function clean(text: string): string {
  return text
    .replace(/\*\*|__|`|⚠️/g, '')
    .replace(/^(à faire|action|todo)\s*:\s*/i, '')
    .replace(/\s+/g, ' ')
    .trim();
}

/** Éléments de liste des sections d'actions des notes, en texte simple, sans doublon. */
export function noteActions(md: string): string[] {
  const strong: string[] = [];
  const weak: string[] = [];
  const tasks: string[] = [];
  let into: string[] | null = null;
  let code = false;
  for (const line of md.split('\n')) {
    if (/^\s*(```|~~~)/.test(line)) code = !code;
    if (code) continue;
    if (/^#{1,3}\s/.test(line)) {
      into = STRONG.test(line) ? strong : WEAK.test(line) ? weak : null;
      continue;
    }
    const m = line.match(/^\s*(?:[-*+]|\d+[.)])\s+(?:\[([ xX])\]\s+)?(.*)/);
    if (!m || m[1] === 'x' || m[1] === 'X') continue; // case déjà cochée : faite
    const text = clean(m[2]);
    if (text.length <= 2 || text.endsWith(':')) continue;
    if (into) into.push(text.slice(0, 200));
    if (m[1] === ' ') tasks.push(text.slice(0, 200));
  }
  return [...new Set(strong.length ? strong : weak.length ? weak : tasks)];
}
