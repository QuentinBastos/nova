// Notifications de cet appareil (Web Push) : les rappels de la todo arrivent même Studio fermé.
// Exige un contexte sécurisé : https://<machine>.ts.net:8430 sur le téléphone, ou localhost sur la machine maison.
import { useCallback, useEffect, useState } from 'react';
import { androidModel } from '../PairScreen';
import { httpMessage } from '../http';
import { API } from './api';

export type PushState = 'unsupported' | 'denied' | 'off' | 'on' | 'busy';

function keyBytes(b64: string): Uint8Array<ArrayBuffer> {
  const pad = '='.repeat((4 - (b64.length % 4)) % 4);
  const raw = atob((b64 + pad).replace(/-/g, '+').replace(/_/g, '/'));
  const out = new Uint8Array(new ArrayBuffer(raw.length));
  for (let i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i);
  return out;
}

function supported(): boolean {
  return (
    typeof window !== 'undefined' &&
    window.isSecureContext &&
    'serviceWorker' in navigator &&
    'PushManager' in window &&
    'Notification' in window
  );
}

export function registerNovaWorker(): Promise<ServiceWorkerRegistration | null> {
  if (typeof window === 'undefined' || !('serviceWorker' in navigator) || !window.isSecureContext)
    return Promise.resolve(null);
  return navigator.serviceWorker.register('/sw.js').catch(() => null);
}

function deviceLabel(): string {
  const ua = navigator.userAgent;
  const android = /Android[^;)]*;\s*([^;)]+)/.exec(ua);
  if (android) return androidModel(android[1]);
  if (/Macintosh/.test(ua)) return 'Mac';
  return navigator.platform || 'Appareil';
}

// Abonnement déjà rattaché à cet appareil (son endpoint) : le renvoi de refresh() n'a lieu qu'une fois.
const ATTACHED_KEY = 'nova.push-rattache';

function readFlag(key: string): string | null {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

/**
 * Appareil appairé de nouveau (après un retrait, qui a supprimé ses abonnements côté machine maison) :
 * l'abonnement du navigateur, lui, est resté. Le drapeau oublié, refresh() le renvoie sous le nouvel
 * appairage au lieu d'afficher « Notifs » allumé sans plus rien recevoir.
 */
export function forgetPushAttachment() {
  try {
    localStorage.removeItem(ATTACHED_KEY);
  } catch {
    /* stockage interdit : rien n'a pu y être écrit non plus */
  }
}

function writeFlag(key: string, value: string) {
  try {
    localStorage.setItem(key, value);
  } catch {
    /* stockage plein ou interdit : le renvoi aura lieu à la prochaine ouverture */
  }
}

export function usePushNotifications() {
  const [state, setState] = useState<PushState>('busy');

  const refresh = useCallback(async () => {
    if (!supported()) return setState('unsupported');
    if (Notification.permission === 'denied') return setState('denied');
    const reg = await registerNovaWorker();
    const sub = await reg?.pushManager.getSubscription();
    // Renvoi sans rien demander, une seule fois par abonnement : rattache à cet appareil les abonnements
    // d'avant le rattachement, que le retrait de l'appareil coupe alors aussi. Pas à chaque ouverture :
    // un « push-off » tapé sur la machine maison serait annulé dès la réouverture du Studio.
    if (sub && readFlag(ATTACHED_KEY) !== sub.endpoint)
      void fetch(`${API}/push/subscribe`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ subscription: sub.toJSON(), label: deviceLabel() }),
      })
        .then((r) => {
          if (r.ok) writeFlag(ATTACHED_KEY, sub.endpoint);
        })
        .catch(() => undefined);
    setState(sub ? 'on' : 'off');
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const enable = useCallback(async () => {
    if (!supported()) return setState('unsupported');
    setState('busy');
    try {
      const permission = await Notification.requestPermission();
      if (permission !== 'granted') return setState(permission === 'denied' ? 'denied' : 'off');
      const reg = await registerNovaWorker();
      if (!reg) throw new Error('ce navigateur ne permet pas les notifications de Nova');
      await navigator.serviceWorker.ready;
      // Nova coupée : un message clair, pas « Unexpected token… is not valid JSON ».
      const keyResp = await fetch(`${API}/push/key`).catch(() => null);
      if (!keyResp?.ok) throw new Error('Nova ne répond pas, réessaie quand elle est joignable');
      const { key } = await keyResp.json();
      const existing = await reg.pushManager.getSubscription();
      const sub =
        existing ??
        (await reg.pushManager.subscribe({
          userVisibleOnly: true,
          applicationServerKey: keyBytes(key),
        }));
      const r = await fetch(`${API}/push/subscribe`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ subscription: sub.toJSON(), label: deviceLabel() }),
      }).catch(() => null);
      if (!r?.ok) {
        // Abonnement du navigateur créé à l'instant, mais pas enregistré par Nova : retiré, sinon le bouton
        // dirait « Notifs activées » sans qu'aucun rappel n'arrive.
        if (!existing) await sub.unsubscribe().catch(() => false);
        throw new Error(
          r
            ? `Nova a refusé l'abonnement : ${httpMessage(r.status)}`
            : 'Nova ne répond pas, réessaie plus tard'
        );
      }
      writeFlag(ATTACHED_KEY, sub.endpoint);
      setState('on');
      return true;
    } catch (e) {
      await refresh();
      throw e;
    }
  }, [refresh]);

  const disable = useCallback(async () => {
    setState('busy');
    const reg = await registerNovaWorker();
    const sub = await reg?.pushManager.getSubscription();
    if (sub) {
      await fetch(`${API}/push/unsubscribe`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ endpoint: sub.endpoint }),
      }).catch(() => undefined);
      await sub.unsubscribe().catch(() => undefined);
    }
    setState('off');
  }, []);

  return { state, enable, disable };
}
