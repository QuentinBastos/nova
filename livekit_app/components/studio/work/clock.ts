// Heure de référence des rappels : celle du Mac. Le backend écrit et déclenche les rappels à son
// heure locale (« 2026-12-10T18:00 » sans fuseau) ; un téléphone réglé sur un autre fuseau
// (voyage) comptait « aujourd'hui » et « en retard » à sa propre heure et proposait « ce soir 18h »
// à la mauvaise heure. `macNow()` rend une Date dont les champs locaux sont l'heure murale du Mac.

const KEY = 'jarvis.tz';

let macTz: string | null = (() => {
  try {
    return typeof window !== 'undefined' ? localStorage.getItem(KEY) : null;
  } catch {
    return null;
  }
})();

const deviceTz = () => {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone;
  } catch {
    return null;
  }
};

export function macNow(): Date {
  const now = new Date();
  if (!macTz || macTz === deviceTz()) return now;
  try {
    const parts = new Intl.DateTimeFormat('en-US', {
      timeZone: macTz,
      hourCycle: 'h23',
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
    }).formatToParts(now);
    const get = (t: string) => Number(parts.find((p) => p.type === t)?.value);
    return new Date(
      get('year'),
      get('month') - 1,
      get('day'),
      get('hour'),
      get('minute'),
      get('second'),
      now.getMilliseconds()
    );
  } catch {
    return now; // fuseau inconnu de ce navigateur : l'heure de l'appareil
  }
}

/** Lit le fuseau du Mac (une fois au lancement) et le garde pour les lancements hors ligne. */
export async function syncMacClock(): Promise<void> {
  try {
    const r = await fetch('/backend/api/clock');
    if (!r.ok) return;
    const { tz } = (await r.json()) as { tz?: string | null };
    if (!tz) return;
    macTz = tz;
    localStorage.setItem(KEY, tz);
  } catch {
    /* backend hors ligne : dernier fuseau connu */
  }
}
