// Actions d'une note proposées pour la Todo. Sans dépendance : testé par Node depuis tests/test_notes.py.
// Réunion : la section « Actions » (ou « Prochaines étapes », « Devoirs ») suffit ; sinon, pour un cours, les
// éléments de « À retenir et à faire ».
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
  let into: string[] | null = null;
  for (const line of md.split('\n')) {
    if (/^#{1,3}\s/.test(line)) {
      into = STRONG.test(line) ? strong : WEAK.test(line) ? weak : null;
      continue;
    }
    const m = into && line.match(/^\s*(?:[-*+]|\d+[.)])\s+(.*)/);
    if (!m || !into) continue;
    const text = clean(m[1]);
    if (text.length > 2 && !text.endsWith(':')) into.push(text.slice(0, 200));
  }
  return [...new Set(strong.length ? strong : weak)];
}
