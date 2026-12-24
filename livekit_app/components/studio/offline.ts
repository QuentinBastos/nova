'use client';

// Appli ouverte sans réseau (service worker, public/sw.js) : le lien vers Tailscale que montrait la page « Nova
// injoignable », et la version de l'interface vérifiée quand Nova répond de nouveau.
import { toast } from 'sonner';
import { BUILD_TOAST, TOLD_KEY, reloadWhenFree } from './UpdateFlow';

// Même lien que la page « Nova injoignable » de public/sw.js (l'explication y est).
export const TAILSCALE_ANDROID =
  'intent://navigate/main/devices#Intent;scheme=tailscale;package=com.tailscale.ipn;end';

/** Téléphone Android, ailleurs que sur la machine maison : Tailscale coupé est la cause la plus probable. */
export function canOpenTailscale(): boolean {
  if (typeof window === 'undefined') return false;
  const host = window.location.hostname.replace(/^\[|\]$/g, '');
  const home = host === 'localhost' || host === '::1' || /^127\./.test(host);
  return !home && /Android/i.test(navigator.userAgent);
}

const RELOADED = 'nova.build.reloaded';

/** Scripts cités par la page elle-même ; ceux que webpack ajoute à la demande portent data-webpack. */
function pageScripts(): string[] {
  return Array.from(document.querySelectorAll<HTMLScriptElement>('script[src*="/_next/static/"]'))
    .filter((s) => !s.dataset.webpack)
    .map((s) => new URL(s.src).pathname);
}

const SEEN = 'nova.build.seen';

/** À l'ouverture : dit que l'interface a changé depuis la dernière fois sur cet appareil. Elle se charge seule, rien
 *  ne le montrait. Muet à la première ouverture, et après un rechargement qui vient de l'annoncer. */
export function announceBuild(): void {
  if (process.env.NODE_ENV !== 'production' || window.location.pathname !== '/') return;
  try {
    const mine = pageScripts().sort().join(' ');
    const seen = localStorage.getItem(SEEN);
    const told = sessionStorage.getItem(TOLD_KEY);
    sessionStorage.removeItem(TOLD_KEY);
    if (!mine || mine === seen) return;
    localStorage.setItem(SEEN, mine);
    if (seen && !told)
      toast.success('Nova a été mise à jour', {
        id: BUILD_TOAST,
        description: 'L’interface est la dernière version.',
      });
  } catch {
    /* stockage indisponible : rien à comparer */
  }
}

/** Nova répond : si l'interface a été mise à jour depuis que cette page est chargée (appli gardée sur l'appareil, ou
 *  restée en mémoire et rouverte), elle se recharge
 *  (après un clic si un texte est en cours). Une fois par quart d'heure au plus : jamais en boucle. */
export async function checkBuild(): Promise<void> {
  if (process.env.NODE_ENV !== 'production') return;
  try {
    const mine = pageScripts();
    const r = await fetch('/', { cache: 'no-store' });
    if (!r.ok || !mine.length) return;
    const html = await r.text();
    if (!html.includes('/_next/static/') || mine.every((src) => html.includes(src))) return;
    if (Date.now() - Number(sessionStorage.getItem(RELOADED) ?? 0) < 15 * 60_000) return;
    sessionStorage.setItem(RELOADED, String(Date.now()));
    reloadWhenFree('Nova a été mise à jour');
  } catch {
    /* Nova repartie, ou stockage indisponible : à la prochaine ouverture */
  }
}
