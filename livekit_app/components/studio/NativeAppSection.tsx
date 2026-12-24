'use client';

// Réglages > Nova Studio : l'appli native (native_app/) construite par la machine maison, et sa mise à jour.
// L'interface est servie par la machine maison et se met à jour seule ; seule l'appli elle-même (la fenêtre,
// l'écran « Nova injoignable ») a besoin d'une mise à jour. La page ne parle à l'appli qu'en ouvrant une adresse
// réservée de sa propre origine, que l'appli intercepte (native_app/src-tauri/src/update.rs) :
// - Android : ticket à usage unique (backend/native.py), puis l'appli télécharge l'APK, vérifie son sha256 et
//   ouvre l'installateur d'Android ;
// - Mac : la machine maison reconstruit l'appli en place (scripts/build_native.sh), l'appli propose de se relancer ;
// - Windows : la CI GitHub construit l'installateur, la machine maison le récupère et le sert comme l'APK ; l'appli
//   le télécharge, vérifie son sha256 et lance l'installateur.
import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from 'react';
import { AppWindow, Loader2 } from 'lucide-react';
import { toast } from 'sonner';
import { dictationSettled, onDictationChange, unsettled } from './DictateButton';
import { Waiting } from './SettingsRows';
import { httpMessage } from './http';
import { onReopen } from './reopen';
import { ModalDialog, SectionHeader, cx } from './ui';
import { type TodoBucket, todoBucketAt, todoNextDay, todoWhen } from './work/rules';
import { dayClockLabel } from './work/when';

type Platform = {
  build: string;
  version: string;
  version_code?: number;
  file?: string;
  size?: number;
  sha256?: string;
  at?: number;
  installed?: string;
};
type Manifest = {
  platforms: Record<string, Platform>;
  source_build: string;
  status: { state: string; message?: string; at?: number };
  supported: boolean;
  reason: string;
};
type Shell = {
  version: string;
  build: string;
  platform: string;
  /** versionCode Android de l'appli en place (0 : construite à la main). */
  version_code?: number;
  /** Dossier de l'appli sur un Mac : seule celle que la machine maison reconstruit peut se relancer à jour. */
  bundle?: string | null;
  /** Clé de cette session de l'appli, exigée par ses adresses réservées (un lien écrit d'avance ne l'a pas). */
  key?: string;
  /** L'appli sait télécharger et installer sa mise à jour (Android, Windows). Absent : version plus ancienne. */
  install?: boolean;
  /** Windows : l'appli affiche les notifications que la page relève (adresse réservée « notify »). */
  notify?: boolean;
  /** Windows : l'appli reste près de l'horloge fenêtre fermée, réveille la page chaque minute (évènement
   *  « nova-shell-tick ») et ouvre la page d'une notification touchée. Absent : version plus ancienne. */
  tray?: boolean;
  /** L'appli garde une copie d'Aujourd'hui pour l'écran « Nova injoignable » (adresse réservée « snapshot »). */
  snapshot?: boolean;
  /** L'appli a une page « Diagnostic » (adresse réservée « diagnostic »). Absent : version plus ancienne. */
  diagnostic?: boolean;
  /** L'appli garde les changements faits hors connexion (adresses réservées « queue » et « queue-done »). Absent :
   *  version plus ancienne. */
  queue?: boolean;
  /** Android : l'appli joue le flash info parlé elle-même, écran éteint compris (adresse réservée « flash »). */
  flash?: boolean;
  /** Android : l'appli baisse la musique pendant la conversation vocale (adresse réservée « duck »). */
  duck?: boolean;
  /** Android : l'appli mène la conversation vocale elle-même, écran verrouillé compris (adresse « talk »). */
  talk?: boolean;
  /** Android : la page signale qu'elle a rendu le micro (adresse « audio-reset »). */
  audio_reset?: boolean;
  /** Android : le téléphone écrit la dictée du chat lui-même (adresse « dictate », phoneDictation.ts). */
  dictate?: boolean;
  /** Mac : macOS écrit le texte pendant qu'on dicte (adresse « listen », macListening.ts). */
  listen?: boolean;
};

/** L'appli qui affiche cette page (posé par Nova Studio, src/update.rs), sinon null (navigateur, PWA). */
export function novaShell(): Shell | null {
  if (typeof window === 'undefined') return null;
  return ((window as unknown as { __novaShell?: Shell }).__novaShell ?? null) as Shell | null;
}

// Adresses réservées de l'appli (src/update.rs) : l'appli les intercepte, la page ne change pas. Deux
// navigations au même instant s'annuleraient (la seconde remplace la première avant que l'appli la voie) :
// elles partent une à une, espacées.
const shellQueue: string[] = [];
let shellBusy = false;
function shellGo(url: string) {
  shellQueue.push(url);
  if (shellBusy) return;
  shellBusy = true;
  const next = () => {
    const u = shellQueue.shift();
    if (!u) {
      shellBusy = false;
      return;
    }
    window.location.href = u;
    window.setTimeout(next, 400);
  };
  next();
}

/** Plateforme du manifeste qui correspond à l'appli (Mac : « macos »). */
function shellKey(shell: Shell): string {
  return shell.platform === 'macos' ? 'macos' : shell.platform;
}

/** Empreinte des sources d'une construction publiée, sans ses suffixes (« +fcm-… », « +sign-… », « -local »). */
export function sourceOf(build: string): string {
  return build.split('+')[0].replace(/-local$/, '');
}

/** Construction publiée (d'empreinte différente) pas plus ancienne que l'appli : numéro de construction (100000 +
 *  nombre de commits, posé par scripts/build_native.sh et la CI Windows) au moins égal au sien. Égal : mêmes
 *  commits reconstruits autrement (construction forcée « -local », autre signature). Les empreintes des sources ne
 *  se comparent pas (aucun ordre) ; un manifeste d'avant ce numéro (Mac, Windows) : toute construction différente,
 *  comme avant. Une appli d'avant ce numéro (0) est plus ancienne que toute construction qui le porte. */
export function newerBuild(p: Platform, shell: Shell): boolean {
  if (!p.version_code) return true;
  return p.version_code >= (shell.version_code ?? 0);
}

/** Mise à jour proposée à cette appli : une construction plus récente que la sienne existe pour sa plateforme.
 *  Android : seulement plus haute (Android refuse d'installer un versionCode plus bas). Mac : seulement pour
 *  l'appli que la machine maison a reconstruite en place (un autre Mac ne change pas en se relançant). */
export function shellUpdate(m: Manifest | null, shell: Shell | null): Platform | null {
  if (!m || !shell?.key) return null;
  const p = m.platforms[shellKey(shell)];
  if (!p || !p.build || p.build === shell.build) return null;
  if (shell.platform === 'android') {
    return (p.version_code ?? 0) > (shell.version_code ?? 0) ? p : null;
  }
  if (!newerBuild(p, shell)) return null;
  if (shell.platform === 'windows') {
    // Installateur construit par la CI GitHub et récupéré par la machine maison : le même pour tous les PC.
    // Une appli d'avant cette mise à jour ne sait pas l'installer : rien à lui proposer (réinstallation depuis
    // Réglages > Nova Studio > « Télécharger » dans le navigateur).
    return shell.install && p.file && p.sha256 ? p : null;
  }
  if (shell.platform === 'macos') {
    // La machine maison elle-même (page servie en local) et son appli installée, pas un autre Mac au même chemin.
    const home = ['127.0.0.1', 'localhost', '[::1]', '::1'].includes(window.location.hostname);
    return home && p.installed && p.installed === shell.bundle ? p : null;
  }
  return null;
}

function when(at?: number): string {
  if (!at) return '';
  const d = new Date(at * 1000);
  return dayClockLabel(d);
}

const NAMES: Record<string, string> = { android: 'Android', macos: 'Mac', windows: 'Windows' };

/** Ce qui distingue la nouvelle version : son numéro Android (la version « 0.1.0 » ne change pas à chaque
 *  construction), ou sa date de reconstruction sur le Mac. */
export function updateLabel(p: Platform): string {
  return p.version_code
    ? `${p.version}, n° ${p.version_code}`
    : `${p.version}, reconstruite le ${when(p.at)}`;
}

async function readManifest(): Promise<Manifest | null> {
  try {
    const r = await fetch('/backend/api/native', { cache: 'no-store' });
    return r.ok ? ((await r.json()) as Manifest) : null;
  } catch {
    return null;
  }
}

/** Dit à la machine maison quelle version de l'appli affiche cette page (Réglages > Appareils). */
async function reportShell(shell: Shell): Promise<void> {
  try {
    await fetch('/backend/api/native/seen', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        platform: shell.platform,
        version: shell.version,
        version_code: shell.version_code ?? 0,
      }),
    });
  } catch {
    /* à la prochaine ouverture */
  }
}

/** Ticket à usage unique (5 min) pour télécharger un fichier de l'appli (backend/native.py). */
async function ticketFor(file: string): Promise<string> {
  const r = await fetch('/backend/api/native/ticket', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ file }),
  });
  if (!r.ok) throw new Error(String(r.status));
  return ((await r.json()) as { ticket: string }).ticket;
}

/** Navigateur ou PWA : télécharge l'APK ou l'installateur Windows pour une première installation. */
async function downloadFile(file: string): Promise<void> {
  const ticket = await ticketFor(file);
  window.location.href = `/backend/api/native/download/${encodeURIComponent(file)}?ticket=${encodeURIComponent(ticket)}`;
}

/** Android et Windows : ticket à usage unique, puis adresse réservée que l'appli intercepte (téléchargement,
 *  vérification du sha256, installateur). La suite arrive par l'évènement « nova-shell ». */
async function startInstall(update: Platform, shell: Shell): Promise<void> {
  if (!update.file || !update.sha256) throw new Error('Fichier inconnu');
  const ticket = await ticketFor(update.file);
  const q = new URLSearchParams({
    file: update.file,
    sha256: update.sha256,
    ticket,
    k: shell.key ?? '',
  });
  shellGo(`/__nova_shell__/install?${q}`);
}

function restartShell(shell: Shell) {
  shellGo(`/__nova_shell__/restart?k=${encodeURIComponent(shell.key ?? '')}`);
}

/** Page « Diagnostic » de l'appli, à la place de cette page ; son bouton « Revenir à Nova » y ramène. */
function openDiagnostic(shell: Shell) {
  shellGo(`/__nova_shell__/diagnostic?k=${encodeURIComponent(shell.key ?? '')}`);
}

type ShellReply = { action: string; ok: boolean; message: string };

/** La page a rendu le micro : l'appli Android sort les écouteurs du mode « appel » où le navigateur intégré les
 *  laissait parfois (musique muette dans les oreilles alors que Spotify jouait). Sans effet ailleurs. */
export function shellAudioReset(): void {
  const shell = novaShell();
  if (!shell?.audio_reset || !shell.key) return;
  shellGo(`/__nova_shell__/audio-reset?k=${encodeURIComponent(shell.key)}`);
}

/** Conversation vocale menée par l'appli Android (NovaTalkService.kt) : elle continue écran verrouillé, téléphone
 *  dans la poche. Faux si l'appli ne sait pas (ancienne version, autre système) ou si le micro n'est pas encore
 *  autorisé : la page la mène alors elle-même (et demande le micro). */
export function shellTalk(): Promise<boolean> {
  const shell = novaShell();
  if (!shell?.talk || !shell.key) return Promise.resolve(false);
  return new Promise((resolve) => {
    const done = (ok: boolean) => {
      window.removeEventListener('nova-shell', listener);
      window.clearTimeout(timer);
      resolve(ok);
    };
    const listener = (e: Event) => {
      const d = (e as CustomEvent<ShellReply>).detail;
      if (d?.action === 'talk') done(d.ok);
    };
    const timer = window.setTimeout(() => done(false), 5000);
    window.addEventListener('nova-shell', listener);
    shellGo(`/__nova_shell__/talk?k=${encodeURIComponent(shell.key ?? '')}`);
  });
}

/** Musique (Spotify…) baissée pendant la conversation vocale, puis remise (appli Android, NovaDuck.kt). Sans
 *  effet ailleurs. Répété à chaque étape de la conversation : l'appli rend la main seule après 3 min sans nouvelle. */
export function shellDuck(on: boolean): void {
  const shell = novaShell();
  if (!shell?.duck || !shell.key) return;
  shellGo(`/__nova_shell__/duck?k=${encodeURIComponent(shell.key)}&on=${on ? 1 : 0}`);
}

/** Dictée du chat par le téléphone (phoneDictation.ts). Faux si l'appli ne sait pas (ancienne version, autre système). */
export function shellDictate(op: 'start' | 'stop' | 'cancel', id: string): boolean {
  const shell = novaShell();
  if (!shell?.dictate || !shell.key) return false;
  shellGo(`/__nova_shell__/dictate?k=${encodeURIComponent(shell.key)}&op=${op}&id=${id}`);
  return true;
}

/** Texte écrit par macOS pendant une dictée (macListening.ts). Faux si l'appli ne sait pas. */
export function shellListen(op: 'start' | 'stop' | 'cancel', id: string): boolean {
  const shell = novaShell();
  if (!shell?.listen || !shell.key) return false;
  shellGo(`/__nova_shell__/listen?k=${encodeURIComponent(shell.key)}&op=${op}&id=${id}`);
  return true;
}

/** Flash info parlé joué par l'appli Android (FlashService.kt) : continue écran éteint, avec ses commandes sur
 *  l'écran verrouillé et les écouteurs. Faux si l'appli ne sait pas (ancienne version, autre système) ou n'a pas
 *  pu : la page le joue alors elle-même. */
export function shellPlayFlash(id: string, subtitle: string): Promise<boolean> {
  const shell = novaShell();
  if (!shell?.flash || !shell.key) return Promise.resolve(false);
  return new Promise((resolve) => {
    const done = (ok: boolean) => {
      window.removeEventListener('nova-shell', listener);
      window.clearTimeout(timer);
      resolve(ok);
    };
    const listener = (e: Event) => {
      const d = (e as CustomEvent<ShellReply>).detail;
      if (d?.action === 'flash') done(d.ok);
    };
    const timer = window.setTimeout(() => done(false), 8000);
    window.addEventListener('nova-shell', listener);
    shellGo(
      `/__nova_shell__/flash?k=${encodeURIComponent(shell.key ?? '')}&id=${encodeURIComponent(id)}` +
        `&s=${encodeURIComponent(subtitle)}`
    );
  });
}

/** Réponses de l'appli (évènement posé par src/update.rs). */
function useShellReply(onReply: (d: ShellReply) => void) {
  const ref = useRef(onReply);
  ref.current = onReply;
  useEffect(() => {
    const listener = (e: Event) => {
      const d = (e as CustomEvent<ShellReply>).detail;
      if (d) ref.current(d);
    };
    window.addEventListener('nova-shell', listener);
    return () => window.removeEventListener('nova-shell', listener);
  }, []);
}

// ------------------------------------------------------------ notifications de l'appli Android (FCM)
// À chaque lancement de l'appli Android : si la machine maison a un projet Firebase (backend/fcm.py), l'appli
// donne le jeton FCM de l'appareil et sa clé de chiffrement (src/push.rs), que le Studio transmet à Nova. Sans
// Firebase (machine maison ou construction de l'appli) ni services Google sur le téléphone : l'état le dit.
type PushState =
  | { state: 'off' }
  | { state: 'unavailable'; reason: string }
  | { state: 'on'; permission: boolean; poll: string | null }
  | { state: 'error'; message: string };
let pushState: PushState = { state: 'off' };
const pushListeners = new Set<() => void>();
function setPushState(s: PushState) {
  pushState = s;
  pushListeners.forEach((l) => l());
}
export function usePushState(): PushState {
  return useSyncExternalStore(
    (l) => {
      pushListeners.add(l);
      return () => {
        pushListeners.delete(l);
      };
    },
    () => pushState,
    () => pushState
  );
}

// Pourquoi la machine maison ne propose pas Firebase (null : elle le propose), pour le texte de Réglages.
let pushWhy: string | null = null;

/** Enregistrement des notifications de l'appli Android : au lancement et au retour dans l'appli. Envoie aussi les
 *  changements faits hors connexion dans l'appli, puis `onOfflineSent` (recharger la todo). Ne rend rien. */
export function NativePushRegister({ onOfflineSent }: { onOfflineSent?: () => void }) {
  const [shell] = useState(novaShell);
  useShellReply((d) => {
    if (d.action !== 'push') return;
    const data = (d as ShellReply & { data?: Record<string, unknown> }).data ?? {};
    if (!d.ok) {
      setPushState({ state: 'unavailable', reason: String(data.reason ?? '') });
      return;
    }
    // Relève (pas de Firebase) : pourquoi, la machine maison pouvant le préciser (projets différents).
    const poll = data.mode === 'poll' ? (pushWhy ?? String(data.why ?? '')) : null;
    const label = `Appli Nova Studio${data.device ? ` (${String(data.device)})` : ''}`.slice(0, 60);
    void (async () => {
      try {
        const r = await fetch('/backend/api/push/native', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(
            poll !== null
              ? { mode: 'poll', label, install: String(data.install ?? '') }
              : {
                  mode: 'fcm',
                  token: data.token,
                  key: data.key,
                  project: data.project ?? '',
                  label,
                  // Appairage coupé : rattache l'abonnement à cette installation (comme la relève).
                  install: String(data.install ?? ''),
                }
          ),
        });
        if (!r.ok) {
          const body = (await r.json().catch(() => null)) as { detail?: string } | null;
          setPushState({ state: 'error', message: body?.detail ?? httpMessage(r.status) });
          return;
        }
        setPushState({ state: 'on', permission: data.permission !== false, poll });
      } catch {
        setPushState({ state: 'error', message: 'Nova est injoignable' });
      }
    })();
  });
  useEffect(() => {
    if (shell?.platform !== 'android' || !shell.key) return;
    let last = 0;
    const register = async () => {
      // Au lancement, puis au retour dans l'appli (au plus une fois par minute) : la réponse à la demande
      // d'autorisation d'Android, ou des notifications coupées entre-temps, se voient sans relancer l'appli.
      if (document.visibilityState !== 'visible' || Date.now() - last < 60000) return;
      last = Date.now();
      try {
        const r = await fetch('/backend/api/push/native', { cache: 'no-store' });
        if (!r.ok) return;
        const st = (await r.json()) as { configured: boolean; mismatch?: boolean };
        // Sans projet Firebase utilisable sur la machine maison, l'appli relève ses notifications.
        pushWhy = !st.configured ? 'server' : st.mismatch ? 'mismatch' : null;
        // La raison (why) va aussi à l'appli, pour sa page « Diagnostic » ; une appli d'avant l'ignore.
        const fcm = pushWhy === null ? 'fcm=1' : `fcm=0&why=${pushWhy}`;
        // Adresse réservée : l'appli répond par l'évènement « nova-shell » (action « push »).
        shellGo(`/__nova_shell__/push?k=${encodeURIComponent(shell.key ?? '')}&${fcm}`);
      } catch {
        /* hors connexion : nouvel essai au prochain retour dans l'appli */
      }
    };
    void register();
    document.addEventListener('visibilitychange', register);
    return () => document.removeEventListener('visibilitychange', register);
  }, [shell]);
  useWindowsNotifications(shell);
  useOfflineQueue(shell, onOfflineSent);
  return null;
}

/** Coupe sur des caractères entiers : la moitié d'un emoji rendrait le JSON illisible pour l'appli (Rust). */
function cut(text: string, n: number): string {
  return Array.from(text).slice(0, n).join('');
}

let lastSnapshot = '';
let lastSnapshotAt = 0;

/** Nova Studio : garde une copie des tâches à faire (titre, quand) pour l'écran « Nova injoignable » de
 *  l'appli. Envoyée quand elle change, au plus toutes les 30 minutes sinon. Rien hors de l'appli. `now` : heure du
 *  Mac (AAAA-MM-JJTHH:MM). Même rangement que la vue Aujourd'hui (work/rules.ts) : en retard, du jour, puis à venir. */
export function shellSnapshot(
  todos: {
    id: number;
    title: string;
    due: string;
    remind_at: string;
    remind_ts?: number | null;
    recur?: string | null;
    done: boolean;
  }[],
  now: string
) {
  const shell = novaShell();
  if (!shell?.key || !shell.snapshot) return;
  const rank: Record<TodoBucket, number> = {
    retard: 0,
    aujourdhui: 1,
    bientot: 2,
    plustard: 3,
    fait: 4,
  };
  const when = (bucket: TodoBucket, day: string) =>
    bucket === 'retard'
      ? 'en retard'
      : bucket === 'aujourdhui'
        ? 'aujourd’hui'
        : day
          ? day.split('-').reverse().slice(0, 2).join('/')
          : '';
  const items = todos
    .filter((t) => !t.done)
    .map((t) => ({ t, bucket: todoBucketAt(t, now, Date.now() / 1000) }))
    .sort(
      (a, b) =>
        rank[a.bucket] - rank[b.bucket] ||
        (todoWhen(a.t) || '9999').localeCompare(todoWhen(b.t) || '9999')
    )
    .slice(0, 40)
    .map(({ t, bucket }) => ({
      id: t.id,
      title: cut(t.title, 200),
      when: when(bucket, todoNextDay(t, now)),
    }));
  const d = JSON.stringify(items);
  if (d === lastSnapshot && Date.now() - lastSnapshotAt < 30 * 60000) return;
  lastSnapshot = d;
  lastSnapshotAt = Date.now();
  // Adresse réservée : l'appli enregistre la copie (src/update.rs, action « snapshot »), sans rien répondre.
  shellGo(`/__nova_shell__/snapshot?k=${encodeURIComponent(shell.key)}&d=${encodeURIComponent(d)}`);
}

// ------------------------------------------------------------ changements faits hors connexion
// Sur l'écran « Nova injoignable », l'appli laisse cocher une tâche de la copie d'Aujourd'hui et en ajouter une. Elle
// n'a pas de jeton de Nova : elle les garde (src/offline.rs) et la page les envoie à son chargement.
type OfflineChange =
  | { id: string; kind: 'done'; todo: number; title: string }
  | { id: string; kind: 'add'; title: string };

// Changements déjà appliqués, notés avant leur acquittement par l'appli.
const OFFLINE_SENT_KEY = 'nova-shell-offline-sent';
let offlineAsked = false;
let offlineBusy = false;
let offlineLeft = false;

function offlineSent(): string[] {
  try {
    const v: unknown = JSON.parse(window.localStorage.getItem(OFFLINE_SENT_KEY) ?? '[]');
    return Array.isArray(v) ? v.map(String) : [];
  } catch {
    return [];
  }
}

/** Applique les changements avec les requêtes habituelles de la page ; rend les identifiants réglés, à acquitter.
 *  Doublons : chaque changement appliqué est noté sur l'appareil avant l'acquittement, et un changement noté n'est
 *  pas rejoué : une page fermée entre l'envoi et l'acquittement ne refait rien au chargement suivant. Un ajout
 *  porte l'identifiant du changement (client_id) : renvoyé après une réponse perdue (connexion coupée, page tuée
 *  avant la note), Nova rend la tâche déjà créée au lieu d'un doublon. Une tâche cochée deux fois ne change rien. */
async function applyOffline(changes: OfflineChange[]): Promise<string[]> {
  const live = new Set(changes.map((c) => c.id));
  // Ce qui n'est plus dans la file de l'appli a été acquitté : oublié.
  const sent = new Set(offlineSent().filter((id) => live.has(id)));
  const handled: string[] = [];
  for (const c of changes) {
    if (!sent.has(c.id)) {
      try {
        const r =
          c.kind === 'add'
            ? await fetch('/backend/api/todos', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ title: c.title, client_id: c.id }),
              })
            : await fetch(`/backend/api/todos/${c.todo}`, {
                method: 'PATCH',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ done: true }),
              });
        // 404 sur une tâche cochée : supprimée entre-temps, rien de plus à faire. Toute autre erreur : réessayé
        // au prochain chargement.
        if (!r.ok && !(c.kind === 'done' && r.status === 404)) continue;
      } catch {
        continue; // Nova injoignable : ce changement attend
      }
      sent.add(c.id);
      try {
        window.localStorage.setItem(OFFLINE_SENT_KEY, JSON.stringify([...sent]));
      } catch {
        /* stockage plein : l'acquittement suit de près */
      }
    }
    handled.push(c.id);
  }
  return handled;
}

/** Au chargement de la page : l'appli rend ses changements faits hors connexion (évènement « nova-shell », action
 *  « queue »), la page les applique, les acquitte, recharge la todo et le dit. */
function useOfflineQueue(shell: Shell | null, onSent?: () => void) {
  const sentRef = useRef(onSent);
  sentRef.current = onSent;
  useShellReply((d) => {
    if (d.action !== 'queue' || !d.ok || !shell?.key || offlineBusy) return;
    const key = shell.key;
    const changes = (d as ShellReply & { data?: { items?: OfflineChange[] } }).data?.items ?? [];
    if (!changes.length) {
      window.localStorage.removeItem(OFFLINE_SENT_KEY);
      return;
    }
    offlineBusy = true;
    void applyOffline(changes)
      .then((done) => {
        offlineLeft = done.length < changes.length;
        if (!done.length) return;
        // Adresse réservée : l'appli retire ces changements de sa file (src/update.rs, action « queue-done »).
        shellGo(`/__nova_shell__/queue-done?k=${encodeURIComponent(key)}&ids=${done.join(',')}`);
        const s = done.length > 1 ? 's' : '';
        toast.success(`${done.length} changement${s} fait${s} hors connexion envoyé${s} à Nova`);
        sentRef.current?.();
      })
      .finally(() => {
        offlineBusy = false;
      });
  });
  useEffect(() => {
    if (!shell?.key || !shell.queue) return;
    const key = shell.key;
    // Adresse réservée : l'appli répond par l'évènement « nova-shell » (action « queue »).
    const ask = () => shellGo(`/__nova_shell__/queue?k=${encodeURIComponent(key)}`);
    if (!offlineAsked) {
      offlineAsked = true;
      ask();
    }
    // Un changement resté en attente (Nova injoignable ou refusant pendant l'envoi) : nouvel essai au retour dans
    // l'appli, et sur Windows (`tray`) au réveil de chaque minute, fenêtre cachée comprise.
    const retry = () => {
      if (!offlineLeft || offlineBusy) return;
      offlineLeft = false;
      ask();
    };
    const again = () => {
      if (document.visibilityState === 'visible') retry();
    };
    document.addEventListener('visibilitychange', again);
    if (shell.tray) window.addEventListener('nova-shell-tick', retry);
    return () => {
      document.removeEventListener('visibilitychange', again);
      window.removeEventListener('nova-shell-tick', retry);
    };
  }, [shell]);
}

const POLL_LAST_KEY = 'nova-shell-polled';
const INSTALL_KEY = 'nova-shell-install';

/** Windows : la page relève les notifications de cet appareil chaque minute (file de relève de Nova, comme l'appli
 *  Android sans Firebase) et l'appli les affiche par Windows. Avec `tray`, l'appli reste près de l'horloge fenêtre
 *  fermée et réveille elle-même la page chaque minute (fenêtre cachée, WebView2 peut espacer les minuteries de la
 *  page) ; sans, la page n'a que sa minuterie, tant que la fenêtre est ouverte. */
function useWindowsNotifications(shell: Shell | null) {
  useEffect(() => {
    if (shell?.platform !== 'windows' || !shell.notify || !shell.key) return;
    const key = shell.key;
    let install = window.localStorage.getItem(INSTALL_KEY);
    if (!install) {
      install = crypto.randomUUID();
      window.localStorage.setItem(INSTALL_KEY, install);
    }
    let stopped = false;
    let registered = false;
    const poll = async () => {
      try {
        if (!registered) {
          const r = await fetch('/backend/api/push/native', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ mode: 'poll', label: 'Appli Nova Studio (Windows)', install }),
          });
          if (!r.ok) {
            const body = (await r.json().catch(() => null)) as { detail?: string } | null;
            setPushState({ state: 'error', message: body?.detail ?? httpMessage(r.status) });
            return;
          }
          registered = true;
          setPushState({
            state: 'on',
            permission: true,
            poll: shell.tray ? 'windows-tray' : 'windows',
          });
        }
        const after = window.localStorage.getItem(POLL_LAST_KEY) ?? '0';
        const r = await fetch(
          `/backend/api/push/poll?after=${encodeURIComponent(after)}&install=${encodeURIComponent(install ?? '')}`,
          { cache: 'no-store' }
        );
        if (!r.ok || stopped) return;
        const got = (await r.json()) as {
          messages: { title?: string; body?: string; url?: string }[];
          last: number;
        };
        // Par lots de 10 (ce que l'appli accepte par adresse, src/update.rs), textes coupés à ce qu'elle garde :
        // après une nuit l'appli fermée, rien de ce qui attendait n'est perdu. `url` : page ouverte quand la
        // notification est touchée (un chemin de Nova seulement ; une appli plus ancienne l'ignore).
        const all = got.messages.map((m) => ({
          title: cut(m.title ?? '', 120),
          body: cut(m.body ?? '', 300),
          url:
            m.url?.startsWith('/') && !m.url.startsWith('//') && m.url.length <= 500 ? m.url : '',
        }));
        for (let i = 0; i < all.length; i += 10) {
          const n = JSON.stringify(all.slice(i, i + 10));
          // Adresse réservée : l'appli affiche les notifications (src/update.rs, action « notify »).
          shellGo(`/__nova_shell__/notify?k=${encodeURIComponent(key)}&n=${encodeURIComponent(n)}`);
        }
        window.localStorage.setItem(POLL_LAST_KEY, String(got.last));
      } catch {
        /* Nova injoignable : nouvel essai à la minute suivante */
      }
    };
    void poll();
    const tick = () => void poll();
    if (shell.tray) {
      window.addEventListener('nova-shell-tick', tick);
      return () => {
        stopped = true;
        window.removeEventListener('nova-shell-tick', tick);
      };
    }
    const timer = window.setInterval(tick, 60000);
    return () => {
      stopped = true;
      window.clearInterval(timer);
    };
  }, [shell]);
}

// Pourquoi l'appli relève ses notifications au lieu de les recevoir aussitôt par Firebase.
const POLL_REASONS: Record<string, string> = {
  server: 'pas de projet Firebase sur la machine maison (voir native_app/README.md)',
  mismatch:
    'les deux fichiers Firebase de la machine maison viennent de projets différents (~/.nova/firebase)',
  'no-firebase': 'appli construite sans projet Firebase',
  'no-token': 'pas de services Google sur ce téléphone',
};

const PUSH_REASONS: Record<string, string> = {
  ...POLL_REASONS,
  plugin: 'erreur de l’appli',
};

function pushText(p: PushState): { tone: string; text: string } | null {
  switch (p.state) {
    case 'on': {
      if (!p.permission) {
        return {
          tone: 'text-sys-orange',
          text: 'Notifications de l’appli : autorise-les quand Android le demande (ou dans les réglages d’Android).',
        };
      }
      const twice =
        ' Si la PWA est aussi installée sur ce téléphone, coupe ses notifications (Todo > « … » > Notifications dans la PWA) pour ne pas les recevoir en double.';
      if (p.poll === 'windows-tray') {
        return {
          tone: 'text-sys-green',
          text: 'Notifications de Windows actives, relevées chaque minute, même fenêtre fermée : Nova Studio reste près de l’horloge (clic droit sur son icône > Quitter pour la fermer). Touchée pendant qu’elle est à l’écran, une notification ouvre sa page.',
        };
      }
      if (p.poll === 'windows') {
        return {
          tone: 'text-sys-green',
          text: 'Notifications de Windows actives tant que l’appli est ouverte (même réduite), relevées chaque minute. Mets l’appli à jour pour les recevoir fenêtre fermée.',
        };
      }
      return p.poll === null
        ? { tone: 'text-sys-green', text: `Notifications de l’appli actives.${twice}` }
        : {
            tone: 'text-sys-green',
            text: `Notifications de l’appli actives, relevées toutes les 15 minutes environ (${POLL_REASONS[p.poll] ?? p.poll}).${twice}`,
          };
    }
    case 'unavailable':
      return {
        tone: 'text-sys-orange',
        text: `Notifications de l’appli indisponibles : ${PUSH_REASONS[p.reason] ?? p.reason}`,
      };
    case 'error':
      return { tone: 'text-sys-red', text: `Notifications de l’appli : ${p.message}` };
    default:
      return null;
  }
}

// Relance ou installation de l'appli demandée pendant une dictée (la seule voix du Studio), avec un message pas
// encore envoyé ou pendant une réponse : elle couperait la dictée ou la réponse, et le texte du champ de saisie ne
// survit pas à la relance. Trois choix, comme pour la mise à jour de Nova : annuler, attendre la fin ou y aller
// quand même. Attendre ferme la fenêtre (la dictée doit pouvoir se finir) : un toast le rappelle, avec « Annuler »,
// et la relance ou le téléchargement part seul une fois tout fini et envoyé (ou effacé), comme quand tout finit
// avant le choix, fenêtre encore ouverte. `platform` : celle de l'appli (Shell.platform), pour les mots.
type VoiceGate = { run: () => void; waiting: boolean; platform: string };

/** Mots de la fenêtre : sur Android, l'appli s'appelle « Nova » (nom sous son icône) ; le Mac relance Nova Studio
 *  reconstruite sur place, Android et Windows téléchargent une nouvelle version, dont l'installation demande
 *  encore une confirmation (Android) ou ouvre l'installateur (Windows). */
function gateWords(platform: string) {
  const android = platform === 'android';
  const relaunch = !android && platform !== 'windows';
  return {
    name: android ? 'l’appli' : 'Nova Studio',
    verb: relaunch ? 'Relancer' : 'Mettre à jour',
    then: relaunch
      ? 'se relancer toute seule'
      : android
        ? 'télécharger la mise à jour (Android te demandera de confirmer)'
        : 'télécharger la mise à jour (l’installateur de Windows s’ouvrira)',
    later: relaunch ? 'se relancera' : 'téléchargera la mise à jour',
  };
}
/** Mots de ce qu'une relance perdrait maintenant (unsettled). */
function causeWords(cause: ReturnType<typeof unsettled>) {
  if (cause === 'dictation')
    return {
      title: 'Dictée en cours',
      lost: 'couperait la dictée',
      wait: 'que la dictée soit finie et ton message envoyé',
      done: 'une fois la dictée finie et ton message envoyé',
    };
  if (cause === 'reply')
    return {
      title: 'Réponse en cours',
      lost: 'couperait la réponse en cours',
      wait: 'que la réponse soit finie',
      done: 'une fois la réponse finie',
    };
  return {
    title: 'Message pas encore envoyé',
    lost: 'effacerait le message pas encore envoyé',
    wait: 'que ton message soit envoyé',
    done: 'une fois ton message envoyé',
  };
}
let gate: VoiceGate | null = null;
let stopWaiting: (() => void) | null = null;
const WAIT_TOAST = 'nova-shell-update-wait';
const gateListeners = new Set<() => void>();
function setGate(g: VoiceGate | null) {
  stopWaiting?.();
  stopWaiting = null;
  gate = g;
  gateListeners.forEach((l) => l());
}
function useVoiceGate(): VoiceGate | null {
  return useSyncExternalStore(
    (l) => {
      gateListeners.add(l);
      return () => {
        gateListeners.delete(l);
      };
    },
    () => gate,
    () => null
  );
}
/** Lance `run` tout de suite, ou demande d'abord si une relance perdrait quelque chose (unsettled). Une nouvelle
 *  demande remplace une attente en cours (« Attendre la fin ») : elle ne repartirait pas une seconde fois. Tout
 *  fini et envoyé, fenêtre ouverte ou non (une réponse arrive au bout, une dictée s'arrête seule), `run` part. */
function guardVoice(run: () => void, platform: string) {
  if (dictationSettled()) {
    run();
    return;
  }
  setGate({ run, waiting: false, platform });
  const unsubscribe = onDictationChange(() => {
    if (!dictationSettled()) return;
    setGate(null);
    run();
  });
  stopWaiting = () => {
    unsubscribe();
    toast.dismiss(WAIT_TOAST);
  };
}
/** « Attendre la fin » : la fenêtre se ferme pour laisser finir, guardVoice relance à la fin ; un toast le rappelle. */
function waitForDictation(g: VoiceGate) {
  gate = { ...g, waiting: true };
  gateListeners.forEach((l) => l());
  const w = gateWords(g.platform);
  const who = w.name.charAt(0).toUpperCase() + w.name.slice(1);
  toast(`${who} ${w.later} ${causeWords(unsettled()).done}.`, {
    id: WAIT_TOAST,
    duration: Infinity,
    dismissible: false,
    action: { label: 'Annuler', onClick: () => setGate(null) },
  });
}

function VoiceGateDialog({ g }: { g: VoiceGate }) {
  const mainRef = useRef<HTMLButtonElement | null>(null);
  useEffect(() => {
    mainRef.current?.focus();
  }, []);
  const c = causeWords(useSyncExternalStore(onDictationChange, unsettled, () => null));
  const close = () => setGate(null);
  const w = gateWords(g.platform);
  return (
    <ModalDialog back labelledBy="voice-gate-title" onClose={close} closeLabel="Annuler">
      <div className="flex items-center gap-3">
        <AppWindow className="text-sys-blue h-5 w-5 shrink-0" />
        <h2 id="voice-gate-title" className="text-headline text-label font-semibold">
          {c.title}
        </h2>
      </div>
      <p className="text-subhead text-label-2">
        {w.verb} {w.name} maintenant {c.lost}. L’appli peut attendre {c.wait}, puis {w.then}.
      </p>
      <div className="flex flex-col gap-2.5 pt-2">
        <button
          ref={mainRef}
          type="button"
          onClick={() => waitForDictation(g)}
          className="btn-tint text-headline flex h-[50px] items-center justify-center rounded-full font-semibold lg:h-10 lg:text-[15px]"
        >
          Attendre la fin
        </button>
        <button
          type="button"
          onClick={() => {
            setGate(null);
            g.run();
          }}
          className="bg-fill-2 text-sys-red text-headline flex h-[50px] items-center justify-center rounded-full font-semibold lg:h-10 lg:text-[15px]"
        >
          {w.verb} quand même
        </button>
        <button
          type="button"
          onClick={close}
          className="text-label-2 text-subhead hover:text-label hit-44 relative mx-auto mt-0.5 min-h-9 px-4 transition-colors"
        >
          Annuler
        </button>
      </div>
    </ModalDialog>
  );
}

// « Plus tard » : la fenêtre ne revient pas pour cette version avant la prochaine ouverture de l'appli. Rouverte
// après un quart d'heure en arrière-plan, l'appli compte comme lancée : Android la garde en mémoire, la page n'est
// pas rechargée et « Plus tard » durerait sinon des jours.
const LATER_KEY = 'nova-shell-update-later';
const REOPEN_MS = 15 * 60 * 1000;
const RECHECK_MS = 30 * 60 * 1000;
// Nova injoignable à l'ouverture (Tailscale qui se réveille) : nouveaux essais rapprochés, puis chaque minute.
const RETRY_MS = [3000, 10000, 30000, 60000];

/** Fenêtre « Mise à jour de Nova Studio » : au lancement de l'appli, à son retour au premier plan et toutes les
 *  30 minutes, si la machine maison a une version plus récente de l'appli. Rien hors de Nova Studio. */
export function ShellUpdateDialog() {
  const [shell] = useState(novaShell);
  const [m, setM] = useState<Manifest | null>(null);
  const [later, setLater] = useState<string | null>(() =>
    typeof window === 'undefined' ? null : window.sessionStorage.getItem(LATER_KEY)
  );
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null);
  const actionRef = useRef<HTMLButtonElement | null>(null);

  useEffect(() => {
    if (!shell) return;
    let stopped = false;
    let reported = false;
    let retry: number | undefined;
    const load = async (tries = 0) => {
      window.clearTimeout(retry);
      if (stopped || document.visibilityState !== 'visible') return;
      const next = await readManifest();
      if (stopped) return;
      if (next) {
        setM(next);
        // Nova répond : le bon moment pour lui dire quelle version est installée ici, une fois par ouverture.
        if (!reported) void reportShell(shell);
        reported = true;
        return;
      }
      window.clearTimeout(retry);
      retry = window.setTimeout(
        () => void load(tries + 1),
        RETRY_MS[Math.min(tries, RETRY_MS.length - 1)]
      );
    };
    const again = () => void load();
    again();
    const timer = window.setInterval(again, RECHECK_MS);
    document.addEventListener('visibilitychange', again);
    window.addEventListener('online', again);
    const stopReopen = onReopen(REOPEN_MS, () => {
      window.sessionStorage.removeItem(LATER_KEY);
      setLater(null);
    });
    return () => {
      stopped = true;
      window.clearTimeout(retry);
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', again);
      window.removeEventListener('online', again);
      stopReopen();
    };
  }, [shell]);

  useShellReply((d) => {
    if (d.action !== 'install' && d.action !== 'restart') return;
    setBusy(false);
    setMessage({ ok: d.ok, text: d.message });
  });

  const voiceGate = useVoiceGate();
  const update = shellUpdate(m, shell);
  const open = Boolean(shell && update && later !== update.build);
  useEffect(() => {
    if (open && !voiceGate) actionRef.current?.focus();
  }, [open, voiceGate]);
  // En attente de la fin de la dictée : rien ne couvre la page (le toast le rappelle).
  if (voiceGate?.waiting) return null;
  if (voiceGate) return <VoiceGateDialog g={voiceGate} />;
  if (!open || !shell || !update) return null;

  const android = shell.platform === 'android';
  // Android et Windows téléchargent la nouvelle version ; le Mac se relance (reconstruite sur place).
  const download = android || shell.platform === 'windows';
  const close = () => {
    window.sessionStorage.setItem(LATER_KEY, update.build);
    setLater(update.build);
    setMessage(null);
  };
  const act = async () => {
    setMessage(null);
    if (!download) {
      restartShell(shell);
      return;
    }
    setBusy(true);
    try {
      await startInstall(update, shell);
      // Sans réponse de l'appli en 2 min, le bouton revient.
      window.setTimeout(() => setBusy(false), 120000);
    } catch {
      setBusy(false);
      setMessage({ ok: false, text: 'Téléchargement impossible : Nova est injoignable.' });
    }
  };
  return (
    <ModalDialog back labelledBy="shell-update-title" onClose={close} closeLabel="Plus tard">
      <div className="flex items-center gap-3">
        <AppWindow className="text-sys-blue h-5 w-5 shrink-0" />
        <h2 id="shell-update-title" className="text-headline text-label font-semibold">
          {/* Sur Android, l'appli s'appelle « Nova » (nom sous son icône). */}
          {android ? 'Mise à jour de l’appli Nova' : 'Mise à jour de Nova Studio'}
        </h2>
      </div>
      <p className="text-subhead text-label-2">
        {android
          ? `Une nouvelle version de l’appli est prête (${updateLabel(update)} ; tu as le n° ${shell.version_code || 'de développement'}). Android te demandera de confirmer l’installation.`
          : download
            ? `Une nouvelle version de l’appli est prête (${updateLabel(update)}). L’installateur de Windows s’ouvrira et Nova Studio se fermera pendant l’installation.`
            : `Nova Studio a été reconstruite sur ce Mac le ${when(update.at)}. Relance l’appli pour utiliser la nouvelle version.`}
      </p>
      {message && (
        <p
          role="status"
          className={cx('text-footnote', message.ok ? 'text-label' : 'text-sys-red')}
        >
          {message.text}
        </p>
      )}
      <div className="flex flex-col gap-2.5 pt-2">
        <button
          ref={actionRef}
          type="button"
          onClick={() => guardVoice(() => void act(), shell.platform)}
          disabled={busy}
          className="btn-tint text-headline flex h-[50px] items-center justify-center gap-2 rounded-full font-semibold disabled:opacity-60 lg:h-10 lg:text-[15px]"
        >
          {busy && <Loader2 className="h-4 w-4 animate-spin" />}
          {busy ? 'Téléchargement…' : download ? 'Mettre à jour maintenant' : 'Relancer maintenant'}
        </button>
        <button
          type="button"
          onClick={close}
          className="text-label-2 text-subhead hover:text-label hit-44 relative mx-auto mt-0.5 min-h-9 px-4 transition-colors"
        >
          Plus tard
        </button>
      </div>
    </ModalDialog>
  );
}

export function NativeAppSection({ open }: { open: boolean }) {
  const push = usePushState();
  const [unread, setUnread] = useState(false);
  const [m, setM] = useState<Manifest | null>(null);
  const [busy, setBusy] = useState<'' | 'build' | 'install'>('');
  const shell = novaShell();

  const load = useCallback(async () => {
    try {
      const r = await fetch('/backend/api/native', { cache: 'no-store' });
      if (!r.ok) throw new Error(String(r.status));
      setM((await r.json()) as Manifest);
      setUnread(false);
    } catch {
      setUnread(true);
    }
  }, []);

  useEffect(() => {
    if (open) void load();
  }, [open, load]);

  // Construction en cours : l'état est relu toutes les 5 s, Réglages ouverts.
  const running = m?.status.state === 'running';
  useEffect(() => {
    if (!open || !running) return;
    const timer = window.setInterval(() => void load(), 5000);
    return () => window.clearInterval(timer);
  }, [open, running, load]);

  // Réponse de l'appli à « Installer », depuis cette section (la fenêtre de mise à jour a la sienne).
  useShellReply((d) => {
    if (d.action !== 'install' || busy !== 'install') return;
    setBusy('');
    if (d.ok) toast.success(d.message);
    else toast.error(d.message);
  });

  const build = async () => {
    setBusy('build');
    try {
      const r = await fetch('/backend/api/native/build', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ force: false }),
      });
      if (!r.ok) {
        const body = (await r.json().catch(() => null)) as { detail?: string } | null;
        toast.error(body?.detail ?? 'Construction impossible');
        return;
      }
      toast('Construction de Nova Studio lancée', { description: 'Plusieurs minutes.' });
      await load();
    } catch {
      toast.error('Construction impossible : Nova est injoignable');
    } finally {
      setBusy('');
    }
  };

  const update = shellUpdate(m, shell);
  const install = async () => {
    if (!update || !shell) return;
    setBusy('install');
    try {
      await startInstall(update, shell);
      // Sans réponse de l'appli en 2 min (version trop ancienne pour cette adresse), le bouton revient.
      window.setTimeout(() => setBusy((b) => (b === 'install' ? '' : b)), 120000);
    } catch {
      setBusy('');
      toast.error('Téléchargement impossible : Nova est injoignable');
    }
  };

  // Constructions de la machine maison : rien à montrer sans manifeste, ou sans versions quand elle ne sait pas
  // construire (machine maison sous Linux ou Windows, Docker). Dans l'appli, la section reste : sa version, ses
  // notifications et son « Diagnostic ».
  const builds = m && (m.supported || Object.keys(m.platforms).length > 0) ? m : null;
  if (!builds && !shell)
    return (
      <Waiting
        error={unread ? 'Nova est injoignable.' : undefined}
        note={
          m
            ? 'Pas d’appli à installer depuis cette machine : Nova s’ouvre dans le navigateur, ou s’installe depuis son menu.'
            : undefined
        }
      />
    );
  // L'empreinte publiée peut porter un suffixe (« +fcm-… » : projet Firebase de la construction ; « -local » :
  // construction forcée avec des modifications non commitées, des mêmes sources).
  const outdated = Object.values(builds?.platforms ?? {}).some(
    (p) => p.build && sourceOf(p.build) !== builds?.source_build
  );
  const failed = builds?.status.state === 'failed';
  return (
    <section aria-labelledby="settings-native" className="space-y-2">
      <SectionHeader>
        <span id="settings-native" className="text-label-2 text-footnote font-semibold uppercase">
          Nova Studio
        </span>
      </SectionHeader>
      <div className="cell rounded-card space-y-3.5 px-4 py-4">
        <div className="flex items-start gap-3">
          <AppWindow className="text-sys-blue mt-0.5 h-4 w-4 shrink-0" />
          <div className="text-subhead min-w-0 flex-1 space-y-1">
            <p className="text-label [overflow-wrap:anywhere]">
              {shell
                ? `Cette appli : ${NAMES[shell.platform] ?? shell.platform}, version ${shell.version}${shell.version_code ? `, n° ${shell.version_code}` : ''}`
                : 'Appli native (Mac, Android, Windows)'}
            </p>
            {(() => {
              const t = pushText(push);
              return t ? <p className={cx('text-footnote', t.tone)}>{t.text}</p> : null;
            })()}
            {shell?.build === 'dev' && (
              <p className="text-label-3 text-footnote">
                Construite à la main : la mise à jour automatique s’applique à la prochaine
                installation par la machine maison.
              </p>
            )}
            {shell?.key && shell.diagnostic && (
              <button
                type="button"
                onClick={() => openDiagnostic(shell)}
                className="text-sys-blue text-subhead lg:text-footnote hover:text-sys-blue/80 flex min-h-11 items-center font-semibold transition-colors lg:min-h-8"
              >
                Diagnostic de l’appli
              </button>
            )}
          </div>
        </div>

        {update && (shell?.platform === 'android' || shell?.platform === 'windows') && (
          <button
            type="button"
            onClick={() => shell && guardVoice(() => void install(), shell.platform)}
            disabled={busy === 'install'}
            className="btn-tint text-subhead flex min-h-11 items-center gap-2 rounded-full px-5 py-2 text-left font-semibold disabled:opacity-60 lg:min-h-9 lg:px-4 lg:py-1.5"
          >
            {busy === 'install' && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
            {busy === 'install'
              ? 'Téléchargement…'
              : `Installer la mise à jour (${update.version})`}
          </button>
        )}
        {update && shell?.platform === 'macos' && (
          <div className="space-y-2.5">
            <p className="text-footnote text-label">
              Nova Studio a été reconstruite le {when(update.at)}.
            </p>
            <button
              type="button"
              onClick={() => shell && guardVoice(() => restartShell(shell), shell.platform)}
              className="btn-tint text-subhead min-h-11 rounded-full px-5 py-2 font-semibold lg:min-h-9 lg:px-4 lg:py-1.5"
            >
              Relancer Nova Studio
            </button>
          </div>
        )}

        {builds && (
          <>
            <ul className="text-footnote text-label-2 border-separator space-y-1.5 border-t pt-3.5 [overflow-wrap:anywhere]">
              {Object.entries(builds.platforms).map(([key, p]) => (
                <li key={key}>
                  {NAMES[key] ?? key} : version {p.version}
                  {p.version_code ? ` (${p.version_code})` : ''}, construite le {when(p.at)}
                  {p.size ? `, ${Math.round(p.size / 1e6)} Mo` : ''}
                  {/* Première installation, depuis le navigateur ou la PWA de l'appareil. */}
                  {!shell && p.file && (
                    <>
                      {' · '}
                      <button
                        type="button"
                        onClick={() =>
                          void downloadFile(p.file ?? '').catch(() =>
                            toast.error('Téléchargement impossible : Nova est injoignable')
                          )
                        }
                        className="text-sys-blue font-semibold"
                      >
                        Télécharger
                      </button>
                    </>
                  )}
                </li>
              ))}
              {Object.keys(builds.platforms).length === 0 && <li>Pas encore construite.</li>}
            </ul>

            {builds.status.message && builds.status.state !== 'none' && (
              <p
                role="status"
                className={cx(
                  'text-footnote flex items-start gap-2 [overflow-wrap:anywhere]',
                  running ? 'text-label-2' : failed ? 'text-sys-red' : 'text-label-3'
                )}
              >
                {running && <Loader2 className="mt-0.5 h-3.5 w-3.5 shrink-0 animate-spin" />}
                <span className="min-w-0 flex-1">{builds.status.message}</span>
              </p>
            )}

            {builds.supported && !running && (
              <div className="space-y-1.5">
                {outdated && (
                  <p className="text-footnote text-sys-orange">
                    Les sources de l’appli ont changé depuis la dernière construction.
                  </p>
                )}
                <button
                  type="button"
                  onClick={() => void build()}
                  disabled={busy === 'build'}
                  className="text-sys-blue text-subhead hover:text-sys-blue/80 flex min-h-11 items-center font-semibold transition-colors disabled:opacity-50 lg:min-h-8"
                >
                  {busy === 'build' ? 'Lancement…' : 'Reconstruire Nova Studio'}
                </button>
                <p className="text-label-3 text-footnote">
                  Sur la machine maison : APK Android, l’appli Mac si elle est installée, et
                  l’installateur Windows construit par la CI GitHub (avec gh connecté). Une mise à
                  jour de Nova qui touche l’appli la reconstruit aussi.
                </p>
              </div>
            )}
            {!builds.supported && <p className="text-footnote text-label-2">{builds.reason}</p>}
          </>
        )}
      </div>
    </section>
  );
}
