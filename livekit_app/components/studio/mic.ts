// Micro de la dictée et de la conversation vocale. Aucune dépendance : les règles sont testables seules.

// Sans annulation d'écho : avec elle (le réglage par défaut), le navigateur d'Android passe tout le téléphone en mode
// « appel » dès que le micro s'ouvre. Les écouteurs Bluetooth changent alors de canal en pleine musique : un son
// horrible et très fort, puis plus rien. Elle ne sert qu'à un appel : Nova ne parle jamais pendant qu'on dicte.
export const MIC = {
  echoCancellation: false,
  noiseSuppression: true,
  autoGainControl: true,
} as const;

type Device = { kind: string; deviceId: string; label: string };
const HEADSET =
  /bluetooth|airpods|beats|\bbuds\b|headset|headphone|casque|écouteurs|hands-?free|\bw[hf]-\d/i;
const BUILT_IN = /macbook|imac|mac (?:mini|studio)|built-?in|intégré|internal|interne/i;

/**
 * Micro de l'ordinateur à prendre à la place de celui d'écouteurs sans fil : ouvrir leur micro les fait passer en
 * qualité « appel » (musique étouffée, volume qui saute). Null : garder le micro par défaut (celui de la machine, un
 * micro branché exprès, ou pas de nom connu : le navigateur ne les donne qu'une fois le micro autorisé).
 */
export function builtInMic(devices: readonly Device[]): string | null {
  const mics = devices.filter((d) => d.kind === 'audioinput');
  const current = mics.find((d) => d.deviceId === 'default') ?? mics[0];
  if (!current || !HEADSET.test(current.label)) return null;
  const own = mics.find(
    (d) => d.deviceId !== 'default' && BUILT_IN.test(d.label) && !HEADSET.test(d.label)
  );
  return own?.deviceId || null;
}

/** Ouvre le micro sans déranger la musique. */
export async function openMic(): Promise<MediaStream> {
  let own: string | null = null;
  try {
    own = builtInMic(await navigator.mediaDevices.enumerateDevices());
  } catch {
    /* liste indisponible : micro par défaut */
  }
  return navigator.mediaDevices.getUserMedia({
    audio: { ...MIC, ...(own ? { deviceId: { ideal: own } } : {}) },
  });
}
