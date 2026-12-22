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

/** Ce qui suit « Allumé » : IA coupée (Ollama muet), modèle pas chargé, ou modèles en mémoire vidéo. */
export function desktopDetail(d: DesktopNode): string {
  if (!d.online) return 'IA coupée';
  const loaded = d.loaded_models ?? [];
  // Backend d'avant les états : le nom du modèle, comme avant.
  if (!d.state) return d.model;
  if (!loaded.length) return 'modèle pas chargé';
  return loaded
    .map((m) => `${m.name} chargé${m.vram_bytes ? ` (${gigabytes(m.vram_bytes)})` : ''}`)
    .join(', ');
}
