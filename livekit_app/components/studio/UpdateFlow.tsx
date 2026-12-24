'use client';

// Mise à jour de Nova (et retour à la version précédente) : un seul parcours pour le bandeau « Mise à jour de
// Nova prête » (barre latérale, téléphone) et les boutons de Réglages > Entretien. Si rien ne tourne, elle part
// et la page suit sa progression ; sinon la fenêtre « Nova travaille encore » propose d'attendre la fin (le
// backend la lance seul, backend/updater.py) ou de mettre à jour quand même (il arrête d'abord les tâches ; pas
// pendant une reconstruction de Nova Studio, que la mise à jour ne peut qu'attendre).
// L'état est tenu hors des composants : fermer les Réglages ne coupe pas le suivi.
import { useEffect, useRef, useSyncExternalStore } from 'react';
import { ArrowRight, Loader2, RefreshCw } from 'lucide-react';
import { toast } from 'sonner';
import { dictationSettled } from './DictateButton';
import { ModalDialog } from './ui';

export type UpdateAction = 'update' | 'rollback';
export type UpdateStatus = {
  state: string;
  message?: string;
  from?: string;
  to?: string;
  at?: number;
  /** Échec effacé (« Effacer », sur n'importe quel appareil) : Entretien ne le remontre plus. */
  dismissed?: boolean;
};
/** Travail que le redémarrage de la fin couperait (backend : main._busy). */
export type UpdateBusy = {
  count: number;
  tasks: number;
  sessions: number;
  voice: boolean;
  /** Reconstruction de Nova Studio : la mise à jour ne part pas pendant ce temps, elle peut l'attendre. */
  build: boolean;
  /** « 2 tâches (dont 1 session Claude Code) et une conversation vocale ». */
  text: string;
};
/** Mise à jour en attente de la fin du travail, ou qui n'a pas pu partir (avec la raison). */
export type UpdatePending = {
  action: UpdateAction;
  state: 'waiting' | 'failed';
  at: number;
  message?: string;
};
type StatusReply = UpdateStatus & { pending?: UpdatePending | null; busy?: UpdateBusy };

type Flow = {
  /** Mise à jour lancée, suivie jusqu'au rechargement (ou résultat d'une mise à jour finie). */
  followed: UpdateStatus | null;
  pending: UpdatePending | null;
  /** Fenêtre « Nova travaille encore » ouverte pour cette action. */
  ask: { action: UpdateAction; busy: UpdateBusy | null } | null;
  /** Demande en route (relecture puis lancement, ou choix de la fenêtre) : un double clic n'en envoie qu'une. */
  sending: boolean;
  /** « Mettre à jour quand même » : le backend arrête les tâches avant de lancer. */
  forcing: boolean;
};

let flow: Flow = { followed: null, pending: null, ask: null, sending: false, forcing: false };
const listeners = new Set<() => void>();
function set(patch: Partial<Flow>) {
  flow = { ...flow, ...patch };
  listeners.forEach((l) => l());
}
function subscribe(l: () => void) {
  listeners.add(l);
  return () => {
    listeners.delete(l);
  };
}
const SERVER: Flow = { followed: null, pending: null, ask: null, sending: false, forcing: false };
export function useUpdateFlow(): Flow {
  return useSyncExternalStore(
    subscribe,
    () => flow,
    () => SERVER
  );
}
export function followedNow(): UpdateStatus | null {
  return flow.followed;
}
export function setFollowed(s: UpdateStatus | null) {
  set({ followed: s });
}

/** Écarte le résultat d'une mise à jour finie (échec, retour arrière, réussite sans rechargement). Un échec
 *  s'efface aussi au backend, pour tous les appareils : ni Entretien ni, partie de l'attente, le bandeau ou une
 *  notification ne le remontrent plus tard. */
export function dismissFollowed() {
  const done = flow.followed;
  if (!done || done.state === 'running') return;
  set({ followed: null });
  if (done.state !== 'ok')
    void fetch('/backend/api/update/cancel', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ finished_only: true }),
    }).catch(() => {});
}
// Date (horloge du backend) du dernier état lu par cette page : une mise à jour réussie plus récente s'est faite
// sans elle (onglet en arrière-plan, téléphone posé), elle recharge la page à son retour.
let seenAt: number | null = null;

let followTimer: number | null = null;
export function following(): boolean {
  return followTimer !== null;
}
function stopFollow() {
  if (followTimer !== null) window.clearInterval(followTimer);
  followTimer = null;
}

// Pendant la mise à jour, le backend redémarre : les erreurs de lecture sont normales un moment, seul un silence
// de 15 min la dit perdue (une étape longue, build lent, ne compte pas). Elle est partie : plus rien n'attend, et
// la fenêtre des choix n'a plus lieu d'être.
function followUpdate() {
  stopFollow();
  stopWatch();
  set({ ask: null, pending: null });
  let lastNews = Date.now();
  followTimer = window.setInterval(async () => {
    try {
      const r = await fetch('/backend/api/update/status', { cache: 'no-store' });
      if (r.ok) {
        lastNews = Date.now();
        const s = (await r.json()) as StatusReply;
        setFollowed({ state: s.state, message: s.message, from: s.from, to: s.to, at: s.at });
        if (s.state !== 'running') {
          stopFollow();
          finished(s);
          return;
        }
      }
    } catch {
      /* backend en cours de redémarrage */
    }
    if (Date.now() - lastNews > 15 * 60 * 1000) {
      stopFollow();
      const lost: UpdateStatus = {
        state: 'failed',
        message:
          'Pas de nouvelles de la mise à jour depuis 15 min : recharge la page, le détail est dans logs/update.log.',
      };
      setFollowed(lost);
      finished(lost);
    }
  }, 3000);
}

// Texte écrit dans la page (ticket, tâche, réglage, chat) : un rechargement l'effacerait. Un champ vide qui a le
// focus (celui du chat, presque toujours) ne perd rien.
function editing(): boolean {
  const el = document.activeElement;
  if (el instanceof HTMLElement && el.isContentEditable && el.textContent?.trim()) return true;
  return Array.from(
    document.querySelectorAll<HTMLInputElement | HTMLTextAreaElement>(
      'textarea, input:not([type]), input[type="text"]'
    )
  ).some((f) => f.value.trim() !== '');
}

/** Fin d'une mise à jour suivie : rechargement si elle a réussi, sinon la raison. Toutes les pages ouvertes la
 *  suivent, même lancée ailleurs ou partie seule : une page où l'on écrit (dictée en cours, champ rempli,
 *  réponse en route) le perdrait au rechargement, qui attend alors un clic. */
function finished(s: UpdateStatus) {
  seenAt = Math.max(seenAt ?? 0, s.at ?? 0);
  if (s.state !== 'ok') {
    toast.error(s.message ?? 'Mise à jour en échec');
    return;
  }
  reloadWhenFree(s.message ?? 'Nova est à jour');
}

/** Posé juste avant un rechargement annoncé : la page rechargée ne redit pas « Nova a été mise à jour ». */
export const TOLD_KEY = 'nova.build.told';
/** Un seul message de mise à jour à la fois : appris deux fois (réouverture et reconnexion), il s'affichait en double. */
export const BUILD_TOAST = 'nova-build';
function reload() {
  try {
    sessionStorage.setItem(TOLD_KEY, '1');
  } catch {
    /* stockage indisponible : le message sera seulement dit deux fois */
  }
  window.location.reload();
}

/** Recharge la page, ou attend un clic si un texte est en cours (champ rempli, dictée). */
export function reloadWhenFree(message: string) {
  if (dictationSettled() && !editing()) {
    toast.success(message, { id: BUILD_TOAST, description: 'Rechargement…' });
    window.setTimeout(reload, 2500);
    return;
  }
  toast.success(message, {
    id: BUILD_TOAST,
    description: 'Recharge la page quand tu auras fini d’écrire.',
    duration: Infinity,
    action: { label: 'Recharger', onClick: reload },
  });
}

/** Une mise à jour tourne (lancée ici, sur un autre appareil ou par l'attente) : la page la suit. Le backend dit
 *  déjà si update.sh est encore là (updater.status). */
function joinRunning(s: UpdateStatus) {
  if (s.state !== 'running' || following()) return false;
  setFollowed(s);
  followUpdate();
  return true;
}

async function readStatus(): Promise<StatusReply | null> {
  try {
    const r = await fetch('/backend/api/update/status', { cache: 'no-store' });
    return r.ok ? ((await r.json()) as StatusReply) : null;
  } catch {
    return null;
  }
}

// Attente de la fin du travail : relue toutes les 4 s, pour voir la mise à jour partir (ou ne pas pouvoir).
let watchTimer: number | null = null;
function stopWatch() {
  if (watchTimer !== null) window.clearInterval(watchTimer);
  watchTimer = null;
}
function apply(s: StatusReply) {
  const missed = s.state === 'ok' && seenAt !== null && (s.at ?? 0) > seenAt;
  seenAt = Math.max(seenAt ?? 0, s.at ?? 0);
  if (joinRunning(s)) return;
  const before = flow.pending;
  const pending = s.pending ?? null;
  // Relue toutes les 4 s : un état inchangé ne refait pas le rendu.
  if (JSON.stringify(pending) !== JSON.stringify(before)) set({ pending });
  // Une nouvelle attente (ou son échec) remplace le résultat d'une mise à jour d'avant.
  if (pending && flow.followed && flow.followed.state !== 'running') set({ followed: null });
  // Attente choisie ici ou sur un autre appareil : la fenêtre se ferme, le bandeau et Entretien la montrent.
  if (pending?.state === 'waiting') {
    if (flow.ask) set({ ask: null });
    if (watchTimer === null) watchTimer = window.setInterval(refresh, 4000);
    return;
  }
  stopWatch();
  if (before?.state === 'waiting') {
    // L'attente est finie sans qu'on ait vu la mise à jour tourner : partie et déjà finie entre deux lectures
    // (update.sh refuse vite un dépôt modifié ou injoignable), n'a pas pu partir, ou annulée sur un autre appareil.
    if (pending?.state === 'failed') {
      toast.error(pending.message ?? 'La mise à jour n’a pas pu partir');
      return;
    }
    if (s.state !== 'running' && s.state !== 'none' && (s.at ?? 0) >= before.at) {
      setFollowed({ state: s.state, message: s.message, from: s.from, to: s.to, at: s.at });
      finished(s);
      return;
    }
  }
  if (missed) {
    setFollowed({ state: s.state, message: s.message, from: s.from, to: s.to, at: s.at });
    finished(s);
  }
}
/** Relit l'état de la mise à jour (attente, mise à jour lancée ailleurs) et le rend, pour Entretien. */
export async function refreshUpdate(): Promise<StatusReply | null> {
  const s = await readStatus();
  if (s) apply(s);
  return s;
}
function refresh() {
  void refreshUpdate();
}

/** État partagé par tous les appareils (attente, mise à jour lancée ailleurs) : relu par le bandeau. */
export function useUpdateWatch() {
  useEffect(() => {
    const read = () => {
      if (document.visibilityState === 'visible' && !following()) refresh();
    };
    read();
    const timer = window.setInterval(read, 60 * 1000);
    document.addEventListener('visibilitychange', read);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', read);
    };
  }, []);
}

const ROUTE: Record<UpdateAction, string> = {
  update: '/backend/api/update',
  rollback: '/backend/api/update/rollback',
};
const STARTED: Record<UpdateAction, string> = {
  update: 'Mise à jour lancée',
  rollback: 'Retour à la version précédente lancé',
};
const IMPOSSIBLE: Record<UpdateAction, string> = {
  update: 'Mise à jour impossible',
  rollback: 'Retour impossible',
};

/** Une demande à la fois : les autres clics, tant qu'elle n'a pas abouti, ne font rien. */
async function once(run: () => Promise<void>) {
  if (flow.sending) return;
  set({ sending: true });
  try {
    await run();
  } finally {
    set({ sending: false });
  }
}

// Bouton qui a demandé la mise à jour, noté au clic : la demande le désactive (once), ce qui lui fait perdre le
// focus avant que la fenêtre s'ouvre. Elle le lui rend à sa fermeture.
let askOpener: HTMLElement | null = null;

/** « Mettre à jour » (bandeau, Entretien) ou « Revenir en arrière » : part tout de suite si rien ne tourne,
 *  sinon ouvre la fenêtre des trois choix. Rien si une attente vient d'être choisie sur un autre appareil. */
export function requestUpdate(action: UpdateAction) {
  if (!flow.sending) askOpener = document.activeElement as HTMLElement | null;
  return once(async () => {
    // Nouvelle demande : le résultat d'une mise à jour d'avant (échec, retour arrière) n'a plus lieu d'être.
    if (flow.followed && flow.followed.state !== 'running') set({ followed: null });
    const s = await readStatus();
    if (s) apply(s);
    if (following() || flow.pending?.state === 'waiting') return;
    if ((s?.busy?.count ?? 0) > 0) {
      set({ ask: { action, busy: s?.busy ?? null } });
      return;
    }
    await post(action, 'now');
  });
}

function send(action: UpdateAction, mode: 'idle' | 'force') {
  return once(() => post(action, mode));
}

async function post(action: UpdateAction, mode: 'now' | 'idle' | 'force') {
  if (mode === 'force') set({ forcing: true });
  try {
    const r = await fetch(ROUTE[action], {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ mode }),
    });
    const body = (await r.json().catch(() => null)) as {
      detail?: string;
      pending?: UpdatePending;
    } | null;
    if (!r.ok) {
      // Partie quand même : lancée ailleurs entre-temps (« déjà en cours »), ou réponse perdue en route (le
      // proxy de Next.js coupe à 30 s) alors que le backend a lancé. La page la suit plutôt qu'annoncer un échec.
      const s = mode !== 'idle' ? await readStatus() : null;
      if (s && joinRunning(s)) return;
      // Du travail a commencé entre-temps (« tout de suite »), ou a changé (« quand même » refusé, par une
      // reconstruction de Nova Studio partie entre-temps) : la fenêtre reste, à jour, plutôt qu'un simple refus.
      if (r.status === 409 && s?.busy && s.busy.count > 0) {
        set({ ask: { action, busy: s.busy } });
        if (mode === 'force') toast.error(body?.detail ?? IMPOSSIBLE[action]);
        return;
      }
      set({ ask: null });
      toast.error(body?.detail ?? IMPOSSIBLE[action]);
      return;
    }
    if (body?.pending) {
      apply({ state: 'none', pending: body.pending });
      return;
    }
    setFollowed({ state: 'running', message: STARTED[action] });
    followUpdate();
  } catch {
    toast.error(`${IMPOSSIBLE[action]} : Nova est injoignable`);
  } finally {
    if (mode === 'force') set({ forcing: false });
  }
}

/** Annule l'attente (ou efface l'échec d'une mise à jour qui n'a pas pu partir), pour tous les appareils. Celle
 *  que la page montre seulement : remplacée entre-temps sur un autre appareil, elle reste et la page la relit. */
export async function cancelPending() {
  const shown = flow.pending;
  const rollback = shown?.action === 'rollback';
  stopWatch();
  set({ pending: null });
  try {
    const r = await fetch('/backend/api/update/cancel', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ at: shown?.at }),
    });
    const body = (await r.json().catch(() => null)) as { ok?: boolean; started?: boolean } | null;
    // Partie juste avant (entre deux relectures) : rien n'est annulé, la page suit la mise à jour.
    if (body?.started)
      toast.error(
        rollback
          ? 'Le retour est déjà parti : Nova redémarre à la fin'
          : 'La mise à jour est déjà partie : Nova redémarre à la fin'
      );
    if (!body?.ok) refresh();
  } catch {
    toast.error('Annulation impossible : Nova est injoignable');
    refresh();
  }
}

// Ce qui est attendu (tâches, conversation vocale, reconstruction de Nova Studio) change en route : texte neutre.
export function waitingText(action: UpdateAction): string {
  return action === 'rollback'
    ? 'En attente de la fin du travail en cours : Nova reviendra à la version précédente toute seule.'
    : 'En attente de la fin du travail en cours : Nova se mettra à jour toute seule.';
}

/** Fenêtre « Nova travaille encore » : attendre la fin (elle se ferme, le bandeau et Entretien montrent
 *  l'attente), mettre à jour quand même, ou annuler. */
export function UpdateDialog() {
  const { ask, sending, forcing } = useUpdateFlow();
  const mainRef = useRef<HTMLButtonElement | null>(null);
  // Focus au bouton principal une fois les boutons actifs (ouverte pendant une demande, ils sont encore
  // désactivés), et s'il est sorti de la fenêtre (bouton désactivé pendant « quand même »), pas à chaque relecture.
  const isOpen = ask !== null;
  useEffect(() => {
    const main = mainRef.current;
    if (!isOpen || sending || !main) return;
    if (!main.closest('[role="dialog"]')?.contains(document.activeElement)) main.focus();
  }, [isOpen, sending]);
  if (!ask) return null;
  // Pendant « quand même », fermer ne changerait rien (les tâches s'arrêtent, la mise à jour part) : pas de fermeture.
  const close = () => {
    if (!flow.forcing) set({ ask: null });
  };
  const rollback = ask.action === 'rollback';
  // Le backend refuse de lancer pendant une reconstruction de Nova Studio (updater.guards) : seulement attendre.
  const building = Boolean(ask.busy?.build);
  const force = rollback ? 'Revenir quand même' : 'Mettre à jour quand même';

  return (
    <ModalDialog
      labelledBy="update-busy-title"
      onClose={close}
      closeLabel="Fermer"
      opener={askOpener}
    >
      <div className="flex items-center gap-3">
        <RefreshCw className="text-sys-blue h-5 w-5 shrink-0" />
        <h2 id="update-busy-title" className="text-headline text-label font-semibold">
          Nova travaille encore
        </h2>
      </div>
      <p className="text-subhead text-label-2">
        En cours : {ask.busy?.text || 'du travail'}. Nova redémarre à la fin{' '}
        {rollback ? 'du retour' : 'de la mise à jour'} : elle peut attendre que tout soit fini et{' '}
        {rollback ? 'revenir en arrière' : 'se mettre à jour'} toute seule.
        {!building && ` « ${force} » arrête tout de suite ce qui est en cours.`}
      </p>
      {building && (
        <p className="text-footnote text-label-2">
          Nova Studio se reconstruit : {rollback ? 'le retour' : 'la mise à jour'} ne peut
          qu’attendre la fin.
        </p>
      )}
      {forcing && (
        <p role="status" className="text-footnote text-label-2 flex items-center gap-2">
          <Loader2 className="h-3.5 w-3.5 animate-spin" />
          Arrêt des tâches en cours, puis {rollback ? 'le retour part' : 'la mise à jour part'}…
        </p>
      )}
      <div className="flex flex-col gap-2.5 pt-2">
        <button
          ref={mainRef}
          type="button"
          onClick={() => void send(ask.action, 'idle')}
          disabled={sending}
          className="btn-tint text-headline flex h-[50px] items-center justify-center rounded-full font-semibold disabled:opacity-60 lg:h-10 lg:text-[15px]"
        >
          Attendre la fin
        </button>
        {!building && (
          <button
            type="button"
            onClick={() => void send(ask.action, 'force')}
            disabled={sending}
            className="bg-fill-2 text-sys-red text-headline flex h-[50px] items-center justify-center rounded-full font-semibold disabled:opacity-60 lg:h-10 lg:text-[15px]"
          >
            {force}
          </button>
        )}
        <button
          type="button"
          onClick={close}
          disabled={sending}
          className="text-label-2 text-subhead hover:text-label hit-44 relative mx-auto mt-0.5 min-h-9 px-4 transition-colors disabled:opacity-60"
        >
          Annuler
        </button>
      </div>
    </ModalDialog>
  );
}

/** Bandeau discret « Mise à jour de Nova prête → » (comme « Relancer pour mettre à jour » de Claude) : bas de la
 *  barre latérale, et au-dessus de la barre d'onglets du téléphone. Il montre aussi l'attente et la progression.
 *  `available` : même condition que la pastille de Réglages. Rien du tout sinon (pas même `className`). */
export function UpdateBanner({ available, className }: { available: boolean; className?: string }) {
  const { followed, pending, sending } = useUpdateFlow();
  const running = followed?.state === 'running';
  const waiting = !running && pending?.state === 'waiting' ? pending : null;
  // Mise à jour qui n'a pas pu partir (attendue), ou partie puis en échec (dépôt injoignable, retour à la version
  // d'avant, plus de nouvelles) : la raison reste ici, comme dans Entretien, jusqu'à « Effacer ».
  const failed =
    !running && pending?.state === 'failed'
      ? { message: pending.message ?? 'La mise à jour n’a pas pu partir', clear: cancelPending }
      : followed && !running && followed.state !== 'ok'
        ? { message: followed.message ?? 'Mise à jour en échec', clear: dismissFollowed }
        : null;
  // Réussie sans rechargement (dictée, message pas encore envoyé) : Nova est déjà à jour, le message de fin
  // propose « Recharger ». `available` date d'avant (relu toutes les 10 min) : plus rien à proposer ici.
  const installed = followed?.state === 'ok';
  if (!running && !waiting && !failed && (!available || installed)) return null;

  return (
    <div className={className}>
      {failed ? (
        <div
          role="status"
          className="bg-sys-red/12 text-sys-red flex items-start gap-3 rounded-[14px] px-3.5 py-2.5 text-[13px] leading-[18px] lg:text-[12px] lg:leading-4"
        >
          <span className="min-w-0 flex-1 [overflow-wrap:anywhere]">{failed.message}</span>
          <button
            type="button"
            onClick={() => void failed.clear()}
            className="text-sys-blue hit-44 relative shrink-0 font-semibold"
          >
            Effacer
          </button>
        </div>
      ) : running || waiting ? (
        // Le focus y revient à la fermeture de la fenêtre ouverte par le bouton qu'elle remplace (ModalDialog),
        // plutôt que sur « Annuler », qu'un Entrée de plus toucherait.
        <div
          role="status"
          tabIndex={-1}
          data-focus-return
          className="bg-sys-blue/12 text-label-2 flex items-start gap-3 rounded-[14px] px-3.5 py-2.5 text-[13px] leading-[18px] lg:text-[12px] lg:leading-4"
        >
          <Loader2 className="text-sys-blue mt-0.5 h-3.5 w-3.5 shrink-0 animate-spin lg:mt-px" />
          <span className="min-w-0 flex-1 [overflow-wrap:anywhere]">
            {waiting ? waitingText(waiting.action) : (followed?.message ?? 'Mise à jour en cours…')}
          </span>
          {waiting && (
            <button
              type="button"
              onClick={() => void cancelPending()}
              className="text-sys-blue hit-44 relative shrink-0 font-semibold"
            >
              Annuler
            </button>
          )}
        </div>
      ) : (
        <button
          type="button"
          onClick={() => void requestUpdate('update')}
          disabled={sending}
          aria-busy={sending}
          className="bg-sys-blue/12 text-sys-blue hover:bg-sys-blue/20 flex min-h-11 w-full items-center gap-2 rounded-[14px] px-3.5 py-2 text-[15px] font-semibold transition-colors disabled:opacity-60 lg:min-h-9 lg:px-3 lg:py-1.5 lg:text-[13px]"
        >
          <span className="flex-1 text-left">Mise à jour de Nova prête</span>
          {sending ? (
            <Loader2 className="h-4 w-4 shrink-0 animate-spin" />
          ) : (
            <ArrowRight className="h-4 w-4 shrink-0" />
          )}
        </button>
      )}
    </div>
  );
}
