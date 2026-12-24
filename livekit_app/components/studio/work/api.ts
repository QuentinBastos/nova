// Données « travail » partagées par le Studio : todo du Mac et tickets (GitHub Issues).
// Nova, Claude lancé par Nova et toutes les sessions Claude Code du Mac écrivent les mêmes données
// (serveur MCP nova-work) : on recharge sur l'événement « work » et toutes les 30 s, page visible.
import { type SetStateAction, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { toast } from 'sonner';
import { shellSnapshot } from '../NativeAppSection';
import { httpMessage } from '../http';
import { profileNow } from '../profile';
import { macNow } from './clock';
import { localStamp } from './reminders';
import {
  type TodoBucket,
  boardCacheKey,
  isEveningAt,
  nextDayWithTasks,
  todoBucketAt,
} from './rules';

export type Priority = 'haute' | 'normale' | 'basse';
export type Todo = {
  id: number;
  title: string;
  notes: string;
  project: string;
  priority: Priority;
  due: string;
  remind_at: string;
  /** Instant du rappel (secondes depuis 1970) : c'est lui qui compte pour « en retard ». */
  remind_ts?: number | null;
  reminded: number;
  ticket: number | null;
  /** Ticket lié d'un autre dépôt (réglage des tickets changé depuis) : « autre/depot#12 », sans pastille. */
  ticket_elsewhere?: string | null;
  /** Page de notes liée (identifiant) et son titre ; null si la page n'existe plus. */
  note?: string | null;
  note_title?: string | null;
  note_icon?: string;
  /** Conversation du chat d'où vient la tâche, et son titre. */
  conversation?: string | null;
  conversation_title?: string | null;
  /** Rappel répété (jour, ouvres, semaine, mois, an ; vide = une fois). Cochée, la tâche repart au suivant. */
  recur?: string;
  /** Début de la série quand il diffère du rappel (reporté) : l'agenda en compte les fois suivantes. */
  series_start?: string;
  done: boolean;
};

export type TicketStatus = 'à faire' | 'en cours' | 'bloqué' | 'fait';
export type TicketRef = {
  number: number;
  title: string;
  status: TicketStatus;
  steps_done?: number;
  steps_total?: number;
  /** Adresse GitHub du ticket lié. */
  url?: string;
  /** Ticket d'un autre dépôt : jamais ouvert comme un ticket d'ici, mais sur GitHub. */
  external?: boolean;
  /** « #3 » ici, « autre/depot#3 » pour un ticket d'un autre dépôt. */
  label?: string;
};
export type TicketCard = {
  number: number;
  title: string;
  status: TicketStatus;
  labels: string[];
  steps_done: number;
  steps_total: number;
  updated_at: string;
  url: string;
  parent: TicketRef | null;
  children_total: number;
  children_done: number;
  blocked_by: TicketRef[];
  files: number;
  todos: number;
  /** Première étape non cochée, null s'il n'en reste aucune. */
  next_step: string | null;
  /** Dernière action notée sur le ticket (qui, quoi, quand), toutes sources confondues. */
  last_activity?: TicketActivity | null;
  /** Dernière session « Confier à Claude » lancée dans l'appli pour ce ticket. */
  session?: TicketSession | null;
  /** PR vue à la dernière ouverture de la fiche (moins de 6 h) : jamais lue pour tout le tableau (quota). */
  pr?: PrBadge | null;
};
export type PrBadge = Pick<PullRequest, 'number' | 'state' | 'draft' | 'checks' | 'url'> & {
  /** Nombre de PR liées au ticket (la pastille montre la plus utile). */
  count: number;
  seen_at: number;
};
export type TicketActivity = {
  actor: string;
  actor_label: string;
  action: string;
  /** Secondes depuis 1970. */
  at: number;
  /** Agent qui travaille hors du Studio (Claude Code, Gemini CLI, outil externe). */
  external: boolean;
};
export type TicketSession = {
  conversation_id: string;
  state: 'running' | 'done' | 'awaiting' | 'failed' | 'interrupted' | string;
  ended_at: number | null;
};
export type PullRequest = {
  number: number;
  title: string;
  state: 'OPEN' | 'MERGED' | 'CLOSED';
  draft: boolean;
  url: string;
  /** État de la CI du dernier commit, null si aucune vérification. */
  checks: 'SUCCESS' | 'FAILURE' | 'ERROR' | 'PENDING' | 'EXPECTED' | null;
  /** La PR ferme le ticket à la fusion (« Fixes #N »). */
  closes: boolean;
};
export type TicketFile = { name: string; size: number; path: string; mtime: number };
export type TicketFull = TicketCard & {
  body: string;
  /** Version du corps lu : à renvoyer (`expected_version`) avec un corps modifié, refusé (409) s'il a changé. */
  version?: string;
  steps: { index: number; text: string; done: boolean }[];
  children: TicketRef[];
  blocking: TicketRef[];
  blocked_by_all: TicketRef[];
  file_list: TicketFile[];
  todo_list: Todo[];
  comments: { author: string; at: string; body: string }[];
  /** PR liées : celles qui ferment le ticket puis celles qui le mentionnent. */
  prs: PullRequest[];
  /** Journal des actions (Studio, Nova, Claude, Gemini, outils), la plus récente d'abord. */
  activity?: TicketActivity[];
};

export const API = '/backend/api';
export const STATUSES: TicketStatus[] = ['à faire', 'en cours', 'bloqué', 'fait'];
export const STATUS_META: Record<
  TicketStatus,
  { label: string; dot: string; chip: string; text: string }
> = {
  'à faire': {
    label: 'À faire',
    dot: 'bg-sys-gray',
    chip: 'bg-fill-2 text-label-2',
    text: 'text-label-2',
  },
  'en cours': {
    label: 'En cours',
    dot: 'bg-sys-blue',
    chip: 'bg-sys-blue/20 text-sys-teal',
    text: 'text-sys-blue',
  },
  bloqué: {
    label: 'Bloqué',
    dot: 'bg-sys-red',
    chip: 'bg-sys-red/20 text-sys-red',
    text: 'text-sys-red',
  },
  fait: {
    label: 'Fait',
    dot: 'bg-sys-green',
    chip: 'bg-sys-green/20 text-sys-green',
    text: 'text-sys-green',
  },
};
export const LABEL_NAME: Record<string, string> = { enhancement: 'fonction' };

/** Le backend n'a pas répondu du tout (réseau coupé, Tailscale, machine en veille) : pas une erreur de GitHub. */
export class NovaOfflineError extends Error {}

/** Le backend a répondu par une erreur (`status` : 404 tâche introuvable, 400 donnée refusée…). */
export class HttpError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.status = status;
  }
}

/** Requête vers le backend, erreurs rendues lisibles ; la réponse (OK) garde ses en-têtes. */
async function request(path: string, init?: RequestInit): Promise<Response> {
  const isJson = typeof init?.body === 'string';
  let r: Response;
  try {
    r = await fetch(API + path, {
      ...init,
      headers: isJson ? { 'Content-Type': 'application/json' } : undefined,
    });
  } catch {
    // « Failed to fetch » : réseau coupé ou machine maison en veille.
    throw new NovaOfflineError('Nova injoignable, vérifie la connexion à la machine maison');
  }
  if (!r.ok) {
    let detail: unknown;
    try {
      detail = (await r.json()).detail;
    } catch {
      /* corps vide ou pas en JSON */
    }
    // 5xx sans detail JSON : c'est le relais qui répond à la place du backend (Next en 500 quand le
    // backend ne répond pas, tailscale serve en 502/504 quand l'interface est arrêtée). Nova est donc
    // injoignable ; une vraie panne de GitHub arrive du backend avec un detail (« GitHub : ... »).
    if (r.status >= 500 && typeof detail !== 'string') {
      throw new NovaOfflineError('Nova ne répond pas pour l’instant, réessaie dans un moment');
    }
    throw new HttpError(typeof detail === 'string' ? detail : httpMessage(r.status), r.status);
  }
  return r;
}

function timeLimit(ms: number): AbortSignal | undefined {
  return typeof AbortSignal.timeout === 'function' ? AbortSignal.timeout(ms) : undefined;
}

export async function call<T>(path: string, init?: RequestInit): Promise<T> {
  return (await request(path, init)).json();
}

// Tâches ajoutées quand Nova ne répond pas (Tailscale coupé, Mac en redémarrage) : gardées sur l'appareil et
// envoyées dès qu'il répond. Leur `client_id` fait qu'un envoi rejoué (réponse perdue) ne crée pas de doublon.
const PENDING_TODOS = 'nova.pending.todos';
export type PendingTodo = {
  client_id: string;
  title: string;
  project: string;
  remind_at: string;
  /** Instant exact d'un rappel relatif (« dans 30 min »), fixé à la saisie. */
  remind_ts?: number | null;
  note?: string;
  recur?: string;
  recur_anchor?: string;
};

export function pendingTodos(): PendingTodo[] {
  try {
    const v: unknown = JSON.parse(localStorage.getItem(PENDING_TODOS) ?? '[]');
    return Array.isArray(v) ? (v as PendingTodo[]).filter((p) => p && p.client_id && p.title) : [];
  } catch {
    return [];
  }
}

function savePending(list: PendingTodo[]) {
  try {
    if (list.length) localStorage.setItem(PENDING_TODOS, JSON.stringify(list));
    else localStorage.removeItem(PENDING_TODOS);
  } catch {
    /* stockage indisponible (navigation privée) : rien à garder */
  }
}

/** Identifiant d'un ajout, envoyé dès le premier essai : si la réponse se perd (page rechargée, réseau coupé)
 *  alors que Nova a bien créé la tâche, le renvoi depuis la file hors connexion ne fait pas de doublon. */
export function newClientId(): string {
  const bytes = crypto.getRandomValues(new Uint8Array(8));
  return Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('');
}

export function queueTodo(
  todo: Omit<PendingTodo, 'client_id'> & { client_id?: string }
): PendingTodo {
  const item = { ...todo, client_id: todo.client_id || newClientId() };
  savePending([...pendingTodos(), item]);
  return item;
}

let flushing = false;
/** Envoie les tâches en attente, dans l'ordre ; s'arrête à la première quand Nova ne répond toujours pas. Une
 *  tâche refusée (400 : date ou ticket faux) est retirée et rendue dans `refused`, pour le dire. */
export async function flushPendingTodos(): Promise<{ sent: Todo[]; refused: string[] }> {
  const out = { sent: [] as Todo[], refused: [] as string[] };
  if (flushing) return out;
  flushing = true;
  try {
    for (const p of pendingTodos()) {
      try {
        out.sent.push(await call<Todo>('/todos', { method: 'POST', body: JSON.stringify(p) }));
      } catch (e) {
        if (!(e instanceof HttpError) || e.status >= 500 || e.status === 401) break;
        out.refused.push(`${p.title} (${e.message})`);
      }
      savePending(pendingTodos().filter((x) => x.client_id !== p.client_id));
    }
  } finally {
    flushing = false;
  }
  return out;
}

export const todayIso = () => {
  const d = macNow();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
};

export function nowLocal(): string {
  const d = macNow();
  return `${todayIso()}T${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
}

/** Date montrée sur une ligne de tâche. En retard à cause de son échéance passée (le rappel, lui, peut être à
 *  venir) : l'échéance, nommée comme telle (« En retard · 21 déc. 09h00 » se lisait comme une date à venir). */
export function todoWhenLabel(t: { due: string; remind_at: string; done?: boolean }): {
  text: string;
  byDue: boolean;
} {
  const due = (t.due || '').slice(0, 10);
  if (!t.done && due && due < todayIso() && t.remind_at && t.remind_at.slice(0, 10) >= todayIso())
    return { text: `échéance ${shortDate(due)}`, byDue: true };
  return { text: shortDate(t.remind_at || t.due), byDue: false };
}

export function shortDate(iso: string): string {
  if (!iso) return '';
  const day = iso.slice(0, 10);
  const today = todayIso();
  const tomorrow = macNow();
  tomorrow.setDate(tomorrow.getDate() + 1);
  const tIso = `${tomorrow.getFullYear()}-${String(tomorrow.getMonth() + 1).padStart(2, '0')}-${String(tomorrow.getDate()).padStart(2, '0')}`;
  // « hier à 18 h », « demain à 9 h 30 »
  const [h, m] = [Number(iso.slice(11, 13)), iso.slice(14, 16)];
  const time = iso.length > 10 ? ` à\u00a0${h}\u00a0h${m && m !== '00' ? `\u00a0${m}` : ''}` : '';
  if (day === today) return `aujourd'hui${time}`;
  if (day === tIso) return `demain${time}`;
  const yesterday = macNow();
  yesterday.setDate(yesterday.getDate() - 1);
  if (day === localStamp(yesterday).slice(0, 10)) return `hier${time}`;
  // L'année n'apparaît que si elle n'est pas l'année en cours (« 1 janv. 2026 », pas « 1 janv. »).
  // Et aussi pour une date à plus de six mois : « 1 janv. » en décembre se lirait « le mois prochain ».
  const far = Math.abs(new Date(day + 'T12:00:00').getTime() - Date.now()) > 182 * 86400000;
  const otherYear = far || day.slice(0, 4) !== today.slice(0, 4);
  return (
    new Date(day + 'T12:00:00').toLocaleDateString('fr-FR', {
      day: 'numeric',
      month: 'short',
      ...(otherYear ? { year: 'numeric' } : {}),
    }) + time
  );
}

export {
  todoWhen,
  compareTodoWhen,
  ticketBlocked,
  ticketRunning,
  refLabel,
  type TodoBucket,
} from './rules';

/** Où tombe une tâche maintenant (heure du Mac) : règle commune de ./rules, reprise par le backend. */
export function todoBucket(
  t: Pick<Todo, 'due' | 'remind_at' | 'remind_ts' | 'done' | 'recur'>
): TodoBucket {
  return todoBucketAt(t, nowLocal(), Date.now() / 1000);
}

/** Tâche à faire demain, et le soir venu (heure du Mac) : bloc « Demain » de la vue Aujourd'hui. */
/** Bloc du soir : demain, ou le prochain jour qui a des tâches dans les trois jours (le vendredi : lundi). */
export function nextDayTodos(todos: Todo[]) {
  return nextDayWithTasks(todos, nowLocal(), Date.now() / 1000);
}
export const isEvening = () => isEveningAt(nowLocal());

/**
 * Tâches supprimées dont le délai d'annulation court encore (id → minuterie du DELETE). Vit hors
 * des vues : changer de vue ne perd ni la suppression ni son « Annuler », et les rechargements
 * ne font pas réapparaître la tâche. Si la page se ferme pendant le délai, le DELETE part.
 */
// Texte sans casse ni accents, pour chercher comme on tape au téléphone (« video » trouve « Vidéos »).
export const fold = (text: string) => text.normalize('NFD').replace(/\p{M}/gu, '').toLowerCase();

export { localStamp, reminderPresets } from './reminders';

// Tâche touchée ailleurs (Aujourd'hui, accueil du chat) : la liste Todo l'ouvre et la montre en arrivant.
let focusTodo: number | null = null;
export const requestTodoFocus = (id: number) => {
  focusTodo = id;
};
export const takeTodoFocus = () => {
  const id = focusTodo;
  focusTodo = null;
  return id;
};

// Délai pour « Annuler » une suppression ou une tâche cochée (8 s : le temps de lire le message).
export const UNDO_MS = 8000;
export const pendingDeletes = new Map<number, ReturnType<typeof setTimeout>>();
if (typeof window !== 'undefined') {
  const flush = () => {
    for (const [id, timer] of pendingDeletes) {
      clearTimeout(timer);
      void fetch(`${API}/todos/${id}`, { method: 'DELETE', keepalive: true }).catch(() => {});
    }
    pendingDeletes.clear();
  };
  window.addEventListener('pagehide', flush);
  // L'appli du téléphone tuée depuis les applis récentes ne reçoit pas toujours « pagehide », mais
  // passe d'abord en arrière-plan : la suppression part là. Au bureau (souris), un changement
  // d'onglet ne raccourcit pas la fenêtre « Annuler ».
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'hidden' && window.matchMedia('(pointer: coarse)').matches)
      flush();
  });
}

// Dernière version connue du tableau et de la todo, gardée sur l'appareil : au lancement (le téléphone
// qui sort de veille, Tailscale qui se reconnecte), l'écran s'affiche tout de suite avec elles, et
// le bandeau dit leur heure si Nova ne répond pas. Le tableau est rangé sous le dépôt des tickets (profil) :
// après un changement de dépôt, celui de l'ancien ne s'affiche jamais à la place du nouveau.
const LEGACY_CACHE_BOARD = 'nova.cache.board';
const CACHE_TODOS = 'nova.cache.todos';
const boardKey = () => boardCacheKey(profileNow().tickets_repo);
function readCache<T>(key: string | null): { at: number; rows: T } | null {
  if (!key) return null;
  try {
    const raw = localStorage.getItem(key);
    return raw ? (JSON.parse(raw) as { at: number; rows: T }) : null;
  } catch {
    return null;
  }
}
function writeCache(key: string | null, rows: unknown, at = Date.now()) {
  if (!key) return;
  try {
    localStorage.setItem(key, JSON.stringify({ at, rows }));
  } catch {
    /* stockage plein ou navigation privée : on s'en passe */
  }
}

export function useWorkData(refreshKey: number) {
  const [board, setBoard] = useState<TicketCard[] | null>(null);
  const [todos, setTodos] = useState<Todo[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  // Tableau en échec parce que Nova est injoignable (et non parce que GitHub refuse).
  const [boardOffline, setBoardOffline] = useState(false);
  const [todosError, setTodosError] = useState<string | null>(null);
  // Une réponse plus ancienne que la dernière demandée est jetée, et aucun rechargement ne
  // s'applique pendant une écriture (un déplacement de carte), qui le referait revenir en arrière.
  const seq = useRef(0);
  const writing = useRef(0);
  // Même règle pour la Todo : la réponse d'une lecture plus ancienne ne remet pas une tâche cochée à faire.
  const todoSeq = useRef(0);
  // Heure de la dernière lecture réussie, par source : affichée quand elle échoue (données d'avant).
  const [boardAt, setBoardAt] = useState<number | null>(null);
  const [todosAt, setTodosAt] = useState<number | null>(null);

  // Modification faite à l'écran (case cochée, tâche ajoutée) : une lecture déjà partie est plus vieille qu'elle,
  // sa réponse est ignorée (elle décocherait la case un instant) ; la relecture qui suit l'enregistrement compte.
  const setTodosLocal = useCallback((v: SetStateAction<Todo[] | null>) => {
    todoSeq.current++;
    setTodos(v);
  }, []);
  // Copie de la liste gardée sur l'appareil à chaque changement (ajout, case cochée), pas seulement à la relecture
  // complète : un rechargement pendant une coupure montre ce qu'on vient de faire.
  useEffect(() => {
    // Heure de la dernière lecture réussie, pas celle du changement : le bandeau « données de HH:MM » reste juste.
    if (todos && todosAt) writeCache(CACHE_TODOS, todos, todosAt);
  }, [todos, todosAt]);

  const loadTodos = useCallback(async () => {
    const mine = ++todoSeq.current;
    try {
      // Nova répond de nouveau : d'abord les tâches ajoutées pendant la coupure.
      if (pendingTodos().length) {
        const { sent, refused } = await flushPendingTodos();
        if (sent.length) {
          const n = sent.length > 1 ? `${sent.length} tâches ajoutées` : 'Tâche ajoutée';
          toast.success(`${n} hors connexion, envoyée${sent.length > 1 ? 's' : ''} à Nova`);
        }
        for (const r of refused) toast.error(`Tâche refusée par Nova : ${r}`);
      }
      // Machine en veille : la connexion peut rester des minutes sans réponse, et la liste gardée passerait pour
      // fraîche tout ce temps.
      const rows = await call<Todo[]>('/todos', { signal: timeLimit(15_000) });
      if (mine !== todoSeq.current) return;
      setTodos(rows.filter((t) => !pendingDeletes.has(t.id)));
      setTodosError(null);
      setTodosAt(Date.now());
      writeCache(CACHE_TODOS, rows);
      shellSnapshot(rows, nowLocal());
    } catch (e) {
      /* backend coupé : on garde la dernière liste */
      setTodosError((e as Error).message);
    }
  }, []);
  const loadBoard = useCallback(async () => {
    const mine = ++seq.current;
    const profile = profileNow();
    if (profile.known && !profile.tickets_enabled) {
      setBoard([]);
      setError(null);
      setBoardOffline(false);
      return;
    }
    try {
      const r = await request('/tickets/board');
      const rows = (await r.json()) as TicketCard[];
      if (mine !== seq.current || writing.current > 0) return;
      // GitHub refuse (quota, panne, gh déconnecté) : le backend sert son dernier tableau et le signale,
      // avec l'heure de sa dernière lecture réussie. Le bandeau « GitHub indisponible » s'affiche alors.
      const staleErr = r.headers.get('X-Nova-Stale-Error');
      const staleAt = Number(r.headers.get('X-Nova-Stale-At') || 0);
      setBoard(rows);
      setBoardOffline(false);
      if (staleErr) {
        setError(decodeURIComponent(staleErr));
        if (staleAt) setBoardAt(staleAt);
      } else {
        setError(null);
        setBoardAt(Date.now());
      }
      writeCache(boardKey(), rows, staleErr && staleAt ? staleAt : Date.now());
    } catch (e) {
      if (mine === seq.current) {
        setError((e as Error).message);
        setBoardOffline(e instanceof NovaOfflineError);
      }
    }
  }, []);
  /** Enveloppe une écriture sur les tickets : le tableau ne se recharge qu'après elle. */
  const write = useCallback(async <T>(fn: () => Promise<T>): Promise<T> => {
    writing.current++;
    try {
      return await fn();
    } finally {
      writing.current--;
    }
  }, []);
  const reload = useCallback(async () => {
    await Promise.all([loadBoard(), loadTodos()]);
  }, [loadBoard, loadTodos]);

  // Avant la première réponse : la dernière version connue (seulement si rien n'est encore là).
  useEffect(() => {
    try {
      localStorage.removeItem(LEGACY_CACHE_BOARD); // ancien tableau, sans dépôt : jamais relu
    } catch {
      /* stockage indisponible */
    }
    const b = readCache<TicketCard[]>(boardKey());
    if (b && Array.isArray(b.rows)) {
      setBoard((cur) => cur ?? b.rows);
      setBoardAt((cur) => cur ?? b.at);
    }
    const t = readCache<Todo[]>(CACHE_TODOS);
    if (t && Array.isArray(t.rows)) {
      setTodos((cur) => cur ?? t.rows.filter((x) => !pendingDeletes.has(x.id)));
      setTodosAt((cur) => cur ?? t.at);
    }
  }, []);

  useEffect(() => {
    void reload();
    const t = setInterval(() => document.visibilityState === 'visible' && void reload(), 30000);
    const onVis = () => document.visibilityState === 'visible' && void reload();
    // Réseau revenu (téléphone sorti du métro) : les tâches en attente partent sans attendre 30 s.
    const onOnline = () => void reload();
    document.addEventListener('visibilitychange', onVis);
    window.addEventListener('online', onOnline);
    return () => {
      clearInterval(t);
      document.removeEventListener('visibilitychange', onVis);
      window.removeEventListener('online', onOnline);
    };
  }, [reload, refreshKey]);

  // Objet stable tant que les données ne changent pas : les vues mémoïsées ne se redessinent
  // pas à chaque morceau de réponse du chat.
  return useMemo(
    () => ({
      board,
      setBoard,
      todos,
      setTodos: setTodosLocal,
      error,
      boardOffline,
      todosError,
      boardAt,
      todosAt,
      reload,
      loadTodos,
      loadBoard,
      write,
    }),
    [
      board,
      todos,
      error,
      boardOffline,
      todosError,
      boardAt,
      todosAt,
      reload,
      loadTodos,
      loadBoard,
      write,
      setTodosLocal,
    ]
  );
}
export type WorkData = ReturnType<typeof useWorkData>;
