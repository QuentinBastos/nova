// PC à GPU vu par le Studio : modèle chargé, détail de la ligne « Allumé ».
import type { StatusPayload } from './types';

export type DesktopNode = StatusPayload['nodes']['desktop'];

/** Un modèle (celui choisi ou un autre) occupe-t-il la mémoire vidéo du PC ? */
export function hasDesktopModel(d: DesktopNode): boolean {
  return Boolean(d.model_loaded || d.loaded_models?.length);
}

export function gigabytes(bytes: number): string {
  const go = bytes / 2 ** 30;
  return go >= 10 ? `${Math.round(go)} Go` : `${go.toFixed(1).replace('.', ',')} Go`;
}

/** « à 7 h 29 », « hier à 7 h 29 », « le 25 décembre à 7 h 29 » (backend : presence.when). */
export function seenWhen(at: number, now = Date.now()): string {
  const then = new Date(at * 1000);
  const yesterday = new Date(now);
  yesterday.setDate(yesterday.getDate() - 1);
  const hour = `à ${then.getHours()} h ${String(then.getMinutes()).padStart(2, '0')}`;
  if (then.toDateString() === new Date(now).toDateString()) return hour;
  if (then.toDateString() === yesterday.toDateString()) return `hier ${hour}`;
  return `le ${then.toLocaleDateString('fr-FR', { day: 'numeric', month: 'long' })} ${hour}`;
}

/** État du PC en trois mots ; `tone` : « warn » quand il y a quelque chose à savoir. */
export function desktopState(d: DesktopNode): { text: string; tone?: 'warn' } {
  if (d.waking) return { text: 'Réveil en cours' };
  if (d.online) {
    if (!hasDesktopModel(d)) return { text: 'Allumé, modèle pas chargé' };
    return { text: d.private_loaded ? 'Allumé, modèle Privé chargé' : 'Allumé, modèle chargé' };
  }
  if (d.power_on) return { text: 'Allumé, IA coupée', tone: 'warn' };
  if (d.awake_offline) return { text: 'Allumé, hors Tailscale', tone: 'warn' };
  if (d.here) return { text: d.here[0].toUpperCase() + d.here.slice(1), tone: 'warn' };
  if (d.sleep_asked) return { text: 'En veille' };
  const seen = d.seen_at ? `, vu ${seenWhen(d.seen_at)}` : '';
  // Un réveil est resté sans réponse : il faut sans doute l'allumer sur place.
  if (d.unreachable) return { text: `Injoignable${seen}`, tone: 'warn' };
  return { text: `Ne répond pas${seen}` };
}

/** Place prise en mémoire vidéo par les modèles chargés (« 18 Go »), vide si on ne la connaît pas. */
export function desktopVram(d: DesktopNode): string {
  const bytes = (d.loaded_models ?? []).reduce((sum, m) => sum + (m.vram_bytes || 0), 0);
  return bytes ? gigabytes(bytes) : '';
}

export type Machine = {
  label: string;
  /** Elle marche pour de bon (allumée, et son IA répond). */
  on: boolean;
  /** Sinon : « en veille », « coupée », « allumé, IA coupée »… */
  off: string;
  /** Entre deux, à savoir d'abord. */
  warn?: boolean;
};

/** Les machines en une ligne, sous « Machines » : tout va, ce qui manque, ou combien sont allumées. */
export function machinesSummary(list: Machine[]): string {
  const off = list.filter((m) => !m.on);
  if (!list.length) return '';
  const odd = off.find((m) => m.warn);
  if (odd) return `${odd.label} ${odd.off}`;
  if (!off.length) return 'Tout est allumé';
  if (off.length === list.length) return 'Tout est éteint';
  if (off.length === 1) return `${off[0].label} ${off[0].off}`;
  const on = list.length - off.length;
  return `${on} sur ${list.length} ${on > 1 ? 'allumées' : 'allumée'}`;
}
