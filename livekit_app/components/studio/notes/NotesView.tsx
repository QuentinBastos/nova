'use client';

// Notes, façon Notion mais en Markdown et chez soi : des pages écrites à la main (sous-pages, favoris, icônes,
// liens entre pages, cases à cocher, modèles, corbeille), et des cours ou réunions enregistrés au micro (téléphone
// ou Mac), avec des photos du tableau, transcrits sur la machine maison puis mis en notes propres par l'IA
// (backend/notes.py). Tout vit dans la mémoire de Nova (« Prises de notes »), cherchable par Nova dans le chat.
import { memo, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import dynamic from 'next/dynamic';
import {
  ArrowLeft,
  Camera,
  Check,
  ChevronRight,
  Copy,
  CopyPlus,
  Download,
  FileAudio,
  FilePlus,
  FileText,
  FolderInput,
  Hash,
  Home,
  ListPlus,
  Loader2,
  Mic,
  MoreHorizontal,
  NotebookPen,
  Pause,
  Play,
  Plus,
  RefreshCw,
  Search,
  Square,
  Star,
  Trash2,
  Upload,
} from 'lucide-react';
import { toast } from 'sonner';
import { Streamdown } from 'streamdown';
import { PageHeader } from '../PageHeader';
import { errorText, httpMessage } from '../http';
import { notesRehypePlugins } from '../safeMarkdown';
import {
  GlassMenu,
  MenuItem,
  MenuLabel,
  MenuSeparator,
  ModalDialog,
  SectionHeader,
  Segmented,
  cx,
} from '../ui';
import { fold, shortDate, todoWhenLabel } from '../work/api';
import { macNow } from '../work/clock';
import { LinkChip, gotoConversation, gotoTodo } from '../work/links';
import { RECUR_LABELS, type Recur, parseWhen, stripWhen, whenInstant } from '../work/when';
import { PageEditor, type PageRef } from './PageEditor';
import { noteActions } from './actions';
import { type EditorHandle, QuietSaveError, type SaveState } from './autosave';
import {
  type Template,
  clipIcon,
  noteIdFromHref,
  pageHref,
  splitImported,
  taskCount,
  templates,
  toggleTask,
  validNoteId,
} from './mdEdit';

// Éditeur visuel (Milkdown, lourd) : chargé à l'ouverture d'une page, pas avec le Studio.
const RichEditor = dynamic(() => import('./RichEditor').then((m) => m.RichEditor), {
  ssr: false,
  loading: () => (
    <p className="text-label-3 flex min-h-[40dvh] items-start gap-2 pt-2" role="status">
      <Loader2 className="h-4 w-4 animate-spin" /> Ouverture de l’éditeur…
    </p>
  ),
});

type Step = 'recording' | 'queued' | 'transcribing' | 'writing' | 'done' | 'error';
type NoteMeta = {
  id: string;
  title: string;
  subject: string;
  created: number;
  updated?: number;
  parent: string | null;
  source: 'micro' | 'import' | 'texte';
  favorite: boolean;
  icon: string;
  step: Step;
  progress: number;
  error: string;
  duration_s: number | null;
  photos: number;
  excerpt: string;
};
type NoteDetail = Omit<NoteMeta, 'photos' | 'excerpt'> & {
  photos: { file: string; at: number | null }[];
  markdown: string;
  transcript: string;
  writer?: string;
  edited?: boolean;
  backlinks: PageRef[];
  /** Version du texte (augmente à chaque enregistrement) : un éditeur resté ouvert ailleurs ne l'écrase pas. */
  rev?: number;
  /** Actions trouvées par l'IA déjà proposées (ajoutées à la Todo ou ignorées). */
  actions_seen?: boolean;
};

const API = '/backend/api';
// Les envois non JSON passent l'en-tête X-Nova (protection contre les requêtes forgées d'une autre page).
const NOVA = { 'X-Nova': '1' };
const CHUNK_MS = 30_000;

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const isJson = typeof init?.body === 'string';
  let r: Response;
  try {
    r = await fetch(API + path, {
      ...init,
      headers: {
        ...NOVA,
        ...(isJson ? { 'Content-Type': 'application/json' } : {}),
        ...init?.headers,
      },
    });
  } catch (e) {
    // Réseau coupé : une phrase, pas « Failed to fetch » ou « Load failed » (sans code : pas un refus de Nova,
    // l'enregistrement en cours garde ses morceaux pour les renvoyer).
    throw new Error(errorText(e));
  }
  if (!r.ok) {
    let detail = '';
    try {
      detail = (await r.json()).detail;
    } catch {
      /* pas de JSON */
    }
    throw Object.assign(
      new Error(
        typeof detail === 'string' && detail
          ? detail
          : r.status >= 500
            ? 'Nova ne répond pas pour l’instant'
            : httpMessage(r.status)
      ),
      { status: r.status }
    );
  }
  return r.json();
}

/** Refus de Nova (4xx : enregistrement déjà terminé, note supprimée, fichier refusé), pas une coupure du réseau. */
const refusedByNova = (e: unknown) => {
  const status = (e as { status?: number } | null)?.status ?? 0;
  return status >= 400 && status < 500;
};

const clock = (s: number) => {
  const t = Math.max(0, Math.floor(s));
  const h = Math.floor(t / 3600);
  const m = Math.floor((t % 3600) / 60);
  const sec = t % 60;
  return h
    ? `${h}:${String(m).padStart(2, '0')}:${String(sec).padStart(2, '0')}`
    : `${String(m).padStart(2, '0')}:${String(sec).padStart(2, '0')}`;
};

const dayLabel = (ts: number) =>
  new Date(ts * 1000).toLocaleDateString('fr-FR', {
    weekday: 'short',
    day: 'numeric',
    month: 'short',
  });

const STEP_LABEL: Record<Step, string> = {
  recording: 'Enregistrement',
  queued: 'En attente',
  transcribing: 'Transcription',
  writing: 'Rédaction des notes',
  done: 'Prête',
  error: 'Erreur',
};

function StepChip({ step, progress }: { step: Step; progress: number }) {
  const busy = step === 'queued' || step === 'transcribing' || step === 'writing';
  return (
    <span
      className={cx(
        'text-caption inline-flex items-center gap-1 rounded-full px-2 py-0.5 font-medium',
        step === 'error'
          ? 'bg-sys-red/15 text-sys-red'
          : busy || step === 'recording'
            ? 'bg-sys-blue/15 text-sys-blue'
            : 'bg-fill-3 text-label-2'
      )}
    >
      {busy && <Loader2 className="h-3 w-3 animate-spin" aria-hidden />}
      {STEP_LABEL[step]}
      {step === 'transcribing' && progress > 0 ? ` ${Math.round(progress * 100)} %` : ''}
    </span>
  );
}

// ---------------------------------------------------------------- enregistreur
type Upload = { seq: number; blob: Blob };

function pickMime(): string {
  for (const m of ['audio/webm;codecs=opus', 'audio/webm', 'audio/mp4', 'audio/ogg;codecs=opus']) {
    if (typeof MediaRecorder !== 'undefined' && MediaRecorder.isTypeSupported(m)) return m;
  }
  return '';
}

/** Un morceau d'audio est arrivé il y a moins de deux minutes (ils partent toutes les 30 s) : l'enregistrement
 *  continue sur un autre appareil. Plus vieux : interrompu (page fermée, téléphone éteint). */
function recordingElsewhere(note: { updated?: number; created: number }): boolean {
  // Vrais instants des deux côtés (macNow décale l'heure pour l'affichage, pas l'instant).
  return Date.now() / 1000 - (note.updated ?? note.created) < 120;
}

function Recorder({
  noteId,
  title,
  onDone,
  onCancel,
}: {
  noteId: string;
  title: string;
  onDone: () => void;
  /** Micro refusé ou absent : la note vide part à la corbeille et l'écran d'enregistrement se ferme. */
  onCancel: () => void;
}) {
  const [elapsed, setElapsed] = useState(0);
  const [paused, setPaused] = useState(false);
  const [level, setLevel] = useState(0);
  const [pending, setPending] = useState(0);
  const [photos, setPhotos] = useState(0);
  const [stopping, setStopping] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const rec = useRef<MediaRecorder | null>(null);
  const stream = useRef<MediaStream | null>(null);
  const queue = useRef<Upload[]>([]);
  const seq = useRef(0);
  const sending = useRef(false);
  // Échecs de suite où Nova répond mais refuse d'enregistrer (5xx : disque plein…) : l'attente de fin a une borne.
  const serverFails = useRef(0);
  const stopped = useRef(false);
  const startedAt = useRef(0);
  const pausedFor = useRef(0);
  const pausedAt = useRef<number | null>(null);
  const photoInput = useRef<HTMLInputElement | null>(null);

  const recordedSeconds = useCallback(() => {
    // Pas encore commencé (autorisation du micro en attente, ou refusée) : 0, pas des centaines de milliers d'heures.
    if (!startedAt.current) return 0;
    const now = pausedAt.current ?? Date.now();
    return (now - startedAt.current - pausedFor.current) / 1000;
  }, []);

  // Envoi des morceaux dans l'ordre, un à la fois ; un échec (réseau coupé) se retente sans rien perdre.
  const pump = useCallback(async () => {
    if (sending.current) return;
    sending.current = true;
    try {
      while (queue.current.length) {
        const next = queue.current[0];
        try {
          await call(`/notes/${noteId}/audio?seq=${next.seq}`, { method: 'POST', body: next.blob });
          serverFails.current = 0;
          queue.current.shift();
          setPending(queue.current.length);
        } catch (e) {
          // Refusé par Nova (enregistrement terminé ailleurs, note supprimée) : renvoyer ne servira jamais ; on
          // le dit au lieu de réessayer sans fin. Réseau coupé ou Nova injoignable : nouvel essai.
          if (refusedByNova(e)) {
            queue.current = [];
            setPending(0);
            stopped.current = true;
            pausedAt.current = pausedAt.current ?? Date.now(); // l'horloge s'arrête avec l'enregistrement
            setError(`Enregistrement arrêté par Nova : ${(e as Error).message}`);
            if (rec.current && rec.current.state !== 'inactive') rec.current.stop();
            stream.current?.getTracks().forEach((t) => t.stop());
            break;
          }
          // Réseau coupé : l'attente n'a pas de borne. Nova qui répond en erreur : comptée (redémarrage : brève).
          const status = (e as { status?: number } | null)?.status ?? 0;
          serverFails.current = status >= 500 ? serverFails.current + 1 : 0;
          await new Promise((r) => setTimeout(r, 4000));
        }
      }
    } finally {
      sending.current = false;
    }
  }, [noteId]);

  useEffect(() => {
    let cancelled = false;
    let ctx: AudioContext | null = null;
    let raf = 0;
    let wake: { release: () => Promise<void> } | null = null;
    let flush: ReturnType<typeof setInterval> | undefined;
    const askWake = async () => {
      try {
        const nav = navigator as Navigator & {
          wakeLock?: { request: (t: 'screen') => Promise<{ release: () => Promise<void> }> };
        };
        wake = (await nav.wakeLock?.request('screen')) ?? null;
      } catch {
        /* écran qui peut s'éteindre : l'enregistrement continue tant que la page reste ouverte */
      }
    };
    const onVisible = () => document.visibilityState === 'visible' && void askWake();
    (async () => {
      try {
        // La réduction de bruit du navigateur s'ajoute au filtre de la machine maison ; l'annulation d'écho
        // abîme la voix d'un prof loin du micro.
        const s = await navigator.mediaDevices.getUserMedia({
          audio: { noiseSuppression: true, echoCancellation: false, autoGainControl: true },
        });
        if (cancelled) {
          s.getTracks().forEach((t) => t.stop());
          return;
        }
        stream.current = s;
        const mime = pickMime();
        const r = new MediaRecorder(
          s,
          mime ? { mimeType: mime, audioBitsPerSecond: 32000 } : undefined
        );
        r.ondataavailable = (e) => {
          if (!e.data.size) return;
          if (stopped.current) return; // arrêté (refusé par Nova) : le dernier morceau ne part pas
          queue.current.push({ seq: seq.current++, blob: e.data });
          setPending(queue.current.length);
          void pump();
        };
        // Morceau demandé toutes les 30 s (requestData) plutôt que confié au découpage du navigateur, qui
        // peut ne rien livrer avant l'arrêt : un cours de deux heures partirait d'un bloc, sans filet.
        r.start();
        flush = setInterval(() => r.state === 'recording' && r.requestData(), CHUNK_MS);
        rec.current = r;
        startedAt.current = Date.now();
        ctx = new AudioContext();
        const analyser = ctx.createAnalyser();
        analyser.fftSize = 512;
        ctx.createMediaStreamSource(s).connect(analyser);
        const buf = new Uint8Array(analyser.fftSize);
        const tick = () => {
          analyser.getByteTimeDomainData(buf);
          let peak = 0;
          for (const v of buf) peak = Math.max(peak, Math.abs(v - 128));
          setLevel(Math.min(1, peak / 64));
          raf = requestAnimationFrame(tick);
        };
        tick();
        void askWake();
        document.addEventListener('visibilitychange', onVisible);
      } catch (e) {
        setError(
          (e as Error).name === 'NotAllowedError'
            ? 'Micro refusé : autorise-le pour ce site dans le navigateur'
            : (e as Error).name === 'NotFoundError'
              ? 'Aucun micro trouvé sur cet appareil'
              : (e as Error).name === 'NotReadableError'
                ? 'Micro occupé par une autre application'
                : `Micro indisponible (${errorText(e)})`
        );
      }
    })();
    const timer = setInterval(() => setElapsed(recordedSeconds()), 500);
    const leave = (e: BeforeUnloadEvent) => {
      // Enregistrement en cours, ou derniers morceaux pas encore envoyés : quitter la page les perdrait.
      if ((rec.current && rec.current.state !== 'inactive') || queue.current.length)
        e.preventDefault();
    };
    window.addEventListener('beforeunload', leave);
    return () => {
      cancelled = true;
      clearInterval(timer);
      clearInterval(flush);
      cancelAnimationFrame(raf);
      window.removeEventListener('beforeunload', leave);
      document.removeEventListener('visibilitychange', onVisible);
      void ctx?.close();
      void wake?.release();
      stream.current?.getTracks().forEach((t) => t.stop());
    };
  }, [pump, recordedSeconds]);

  const togglePause = () => {
    const r = rec.current;
    if (!r) return;
    if (r.state === 'recording') {
      r.pause();
      pausedAt.current = Date.now();
      setPaused(true);
    } else if (r.state === 'paused') {
      pausedFor.current += Date.now() - (pausedAt.current ?? Date.now());
      pausedAt.current = null;
      r.resume();
      setPaused(false);
    }
  };

  const addPhoto = async (file: File) => {
    const at = recordedSeconds();
    const body = new FormData();
    body.append('file', file);
    try {
      await call(`/notes/${noteId}/photo?at=${at.toFixed(1)}`, { method: 'POST', body });
      setPhotos((n) => n + 1);
      toast.success(`Photo ajoutée à ${clock(at)}`);
    } catch (e) {
      toast.error(`Photo non envoyée : ${(e as Error).message}`);
    }
  };

  const stop = async () => {
    const r = rec.current;
    setStopping(true);
    if (r && r.state !== 'inactive') {
      await new Promise<void>((resolve) => {
        r.addEventListener('stop', () => resolve(), { once: true });
        r.stop();
      });
    }
    stream.current?.getTracks().forEach((t) => t.stop());
    // Les derniers morceaux partent avant de lancer la transcription, aussi longtemps qu'il le faut (réseau lent ou
    // coupé : l'envoi se retente) : lancée avant, la transcription refermerait l'enregistrement et la fin du cours,
    // refusée ensuite par Nova, serait perdue. Un refus de Nova (pump) vide la file et arrête l'attente ; Nova qui
    // répond en erreur depuis ~2 min (30 essais) aussi : la transcription part avec ce qui est arrivé, et le dit.
    while (queue.current.length && serverFails.current < 30) {
      void pump();
      await new Promise((res) => setTimeout(res, 500));
    }
    if (queue.current.length) {
      const n = queue.current.length;
      toast.error(
        `Fin de l'enregistrement non reçue par Nova (${n} morceau${n > 1 ? 'x' : ''}) : la transcription part avec ce qui est arrivé`
      );
    }
    try {
      await call(`/notes/${noteId}/finish`, { method: 'POST' });
      onDone();
    } catch (e) {
      setStopping(false);
      toast.error(`Enregistrement non terminé : ${(e as Error).message}`);
    }
  };

  return (
    <div className="flex min-h-[60dvh] flex-col items-center justify-center gap-6 py-8 text-center">
      <div>
        <p className="text-label-2 text-subhead">{title}</p>
        <p className="text-label mt-2 font-mono text-[56px] leading-none font-light tabular-nums lg:text-[64px]">
          {clock(elapsed)}
        </p>
        <p className="text-label-2 text-footnote mt-2" role="status">
          {error
            ? ''
            : stopping
              ? pending
                ? `Envoi des derniers morceaux (${pending})… garde la page ouverte`
                : 'Lancement de la transcription…'
              : paused
                ? 'En pause'
                : pending > 1
                  ? `Enregistrement · ${pending} morceaux en attente d'envoi`
                  : 'Enregistrement en cours'}
          {photos ? ` · ${photos} photo${photos > 1 ? 's' : ''}` : ''}
        </p>
      </div>
      {error ? (
        <p
          role="alert"
          className="bg-sys-red/15 text-sys-red text-footnote rounded-[12px] px-4 py-3"
        >
          {error}
        </p>
      ) : (
        <div className="flex h-10 items-end gap-1" aria-hidden>
          {Array.from({ length: 24 }, (_, i) => (
            <span
              key={i}
              className={cx(
                'w-1.5 rounded-full transition-all',
                paused ? 'bg-label-4' : 'bg-sys-red'
              )}
              style={{
                height: `${Math.max(6, (paused ? 0 : level) * 40 * (0.5 + 0.5 * Math.abs(Math.sin(i * 1.7 + elapsed))))}px`,
              }}
            />
          ))}
        </div>
      )}
      <div className="flex items-center gap-4">
        <button
          type="button"
          onClick={togglePause}
          disabled={Boolean(error) || stopping}
          className="glass glass-press text-label flex h-14 w-14 items-center justify-center rounded-full disabled:opacity-40"
          aria-label={paused ? 'Reprendre' : 'Pause'}
        >
          {paused ? <Play className="h-6 w-6" /> : <Pause className="h-6 w-6" />}
        </button>
        <button
          type="button"
          onClick={() => void stop()}
          disabled={stopping || Boolean(error)}
          className="bg-sys-red flex h-[72px] w-[72px] items-center justify-center rounded-full text-white shadow-lg disabled:opacity-60"
          aria-label="Terminer et transcrire"
        >
          {stopping ? (
            <Loader2 className="h-7 w-7 animate-spin" />
          ) : (
            <Square className="h-7 w-7 fill-current" />
          )}
        </button>
        <button
          type="button"
          onClick={() => photoInput.current?.click()}
          disabled={Boolean(error) || stopping}
          className="glass glass-press text-label flex h-14 w-14 items-center justify-center rounded-full disabled:opacity-40"
          aria-label="Prendre une photo (tableau, diapo)"
        >
          <Camera className="h-6 w-6" />
        </button>
        <input
          ref={photoInput}
          type="file"
          accept="image/*"
          capture="environment"
          className="hidden"
          onChange={(e) => {
            const f = e.target.files?.[0];
            e.target.value = '';
            if (f) void addPhoto(f);
          }}
        />
      </div>
      {error && (
        <button
          type="button"
          onClick={async () => {
            // Rien d'enregistré (micro refusé, absent) : la note vide ne reste pas « en enregistrement ».
            if (!seq.current)
              await call(`/notes/${noteId}`, { method: 'DELETE' }).catch(() => null);
            onCancel();
          }}
          className="text-sys-blue text-subhead font-semibold"
        >
          {seq.current ? 'Fermer' : 'Annuler'}
        </button>
      )}
      <p className="text-label-3 text-caption max-w-xs">
        Garde cette page ouverte. Chaque morceau de 30 s part aussitôt : si le réseau coupe, il est
        renvoyé.
      </p>
    </div>
  );
}

// ---------------------------------------------------------------- actions vers la Todo
function TodoDialog({
  title,
  noteId,
  items,
  onClose,
}: {
  title: string;
  /** Page à laquelle les tâches seront liées. */
  noteId: string;
  items: string[];
  onClose: () => void;
}) {
  const [picked, setPicked] = useState<boolean[]>(() => items.map(() => true));
  const [busy, setBusy] = useState(false);
  const count = picked.filter(Boolean).length;
  return (
    <ModalDialog labelledBy="note-todo" onClose={onClose} closeLabel="Annuler">
      <h2 id="note-todo" className="text-title3 font-semibold">
        Ajouter à la Todo
      </h2>
      <p className="text-label-2 text-footnote">
        Une date dans la phrase (« vendredi », « demain 14h ») devient un rappel.
      </p>
      <ul className="space-y-1">
        {items.map((t, i) => (
          <li key={t}>
            <label className="hover:bg-fill-3 flex cursor-pointer items-start gap-3 rounded-[12px] px-2 py-2">
              <input
                type="checkbox"
                checked={picked[i]}
                onChange={(e) =>
                  setPicked((p) => p.map((v, j) => (j === i ? e.target.checked : v)))
                }
                className="accent-sys-blue mt-1 h-4 w-4 shrink-0"
              />
              <span className="text-label text-subhead">{t}</span>
            </label>
          </li>
        ))}
      </ul>
      <div className="flex justify-end gap-2">
        <button
          type="button"
          className="bg-fill-3 text-label text-footnote h-9 rounded-full px-4 font-medium"
          onClick={onClose}
        >
          Annuler
        </button>
        <button
          type="button"
          disabled={!count || busy}
          className="bg-sys-blue-fill text-footnote h-9 rounded-full px-4 font-semibold text-white disabled:opacity-50"
          onClick={async () => {
            setBusy(true);
            let done = 0;
            for (const [i, text] of items.entries()) {
              if (!picked[i]) continue;
              const when = parseWhen(text, macNow());
              try {
                await call('/todos', {
                  method: 'POST',
                  body: JSON.stringify({
                    title: when ? stripWhen(text, when.match) || text : text,
                    remind_at: when?.remindAt ?? '',
                    remind_ts: whenInstant(when),
                    recur: when?.recur ?? '',
                    recur_anchor: when?.recurAnchor ?? '',
                    notes: `Depuis la note « ${title} »`,
                    project: 'perso',
                    note: noteId,
                  }),
                });
                done++;
              } catch (e) {
                toast.error(`« ${text.slice(0, 40)} » non ajoutée : ${(e as Error).message}`);
              }
            }
            setBusy(false);
            if (done)
              toast.success(
                `${done} tâche${done > 1 ? 's' : ''} ajoutée${done > 1 ? 's' : ''} à la Todo`
              );
            onClose();
          }}
        >
          Ajouter{count ? ` (${count})` : ''}
        </button>
      </div>
    </ModalDialog>
  );
}

// ---------------------------------------------------------------- tâches liées à une page
type LinkedTodo = {
  id: number;
  title: string;
  done: boolean;
  remind_at: string;
  due: string;
  conversation?: string | null;
  conversation_title?: string | null;
};

/** Bloc « Tâches » d'une page : ses tâches de la Todo (devoirs d'un cours, actions d'une réunion), à cocher, et
 *  un champ pour en ajouter une liée à la page (« rendre l'exercice 3 vendredi » pose un rappel). */
function PageTasks({ noteId, title }: { noteId: string; title: string }) {
  const [items, setItems] = useState<LinkedTodo[] | null>(null);
  const [draft, setDraft] = useState('');
  const [showDone, setShowDone] = useState(false);
  const load = useCallback(async () => {
    try {
      setItems(
        await call<LinkedTodo[]>(`/todos?include_done=true&note=${encodeURIComponent(noteId)}`)
      );
    } catch {
      setItems((cur) => cur ?? []);
    }
  }, [noteId]);
  useEffect(() => {
    void load();
    const on = () => void load();
    window.addEventListener('nova:todos-changed', on);
    return () => window.removeEventListener('nova:todos-changed', on);
  }, [load]);

  const add = async () => {
    const raw = draft.trim();
    if (!raw) return;
    const when = parseWhen(raw, macNow());
    setDraft('');
    try {
      await call('/todos', {
        method: 'POST',
        body: JSON.stringify({
          title: (when && stripWhen(raw, when.match)) || raw,
          remind_at: when?.remindAt ?? '',
          remind_ts: whenInstant(when),
          recur: when?.recur ?? '',
          recur_anchor: when?.recurAnchor ?? '',
          project: 'perso',
          note: noteId,
        }),
      });
      if (when)
        toast.success(
          `Rappel posé : ${shortDate(when.remindAt)}${when.recur ? `, puis ${RECUR_LABELS[when.recur as Recur]}` : ''}`
        );
      await load();
    } catch (e) {
      setDraft((cur) => cur || raw);
      toast.error(`Ajout impossible : ${(e as Error).message}`);
    }
  };
  const toggle = async (t: LinkedTodo) => {
    setItems((cur) => cur?.map((x) => (x.id === t.id ? { ...x, done: !t.done } : x)) ?? cur);
    try {
      await call(`/todos/${t.id}`, { method: 'PATCH', body: JSON.stringify({ done: !t.done }) });
    } catch (e) {
      toast.error((e as Error).message);
    }
    void load();
  };

  const open = (items ?? []).filter((t) => !t.done);
  const done = (items ?? []).filter((t) => t.done);
  return (
    <section className="mt-8" aria-label={`Tâches de « ${title} »`}>
      <SectionHeader
        aside={
          done.length > 0 ? (
            <button
              type="button"
              onClick={() => setShowDone((v) => !v)}
              className="text-label-2 text-footnote"
            >
              {showDone
                ? 'Masquer les faites'
                : `${done.length} faite${done.length > 1 ? 's' : ''}`}
            </button>
          ) : undefined
        }
      >
        <span className="text-label-2 text-footnote font-semibold">
          Tâches{open.length ? ` (${open.length})` : ''}
        </span>
      </SectionHeader>
      <div className="cell rounded-card divide-inset overflow-hidden [--sep-inset:50px]">
        {[...open, ...(showDone ? done : [])].map((t) => {
          const when = todoWhenLabel(t).text;
          return (
            <div key={t.id} className="flex items-center gap-3 px-4 py-2.5">
              <button
                type="button"
                role="checkbox"
                aria-checked={t.done}
                aria-label={t.title}
                onClick={() => void toggle(t)}
                className={cx(
                  'flex h-[22px] w-[22px] shrink-0 items-center justify-center rounded-full border-2 transition-colors',
                  t.done ? 'bg-sys-blue border-sys-blue' : 'border-label-3 hover:border-sys-blue'
                )}
              >
                {t.done && <Check className="h-3.5 w-3.5 text-white" strokeWidth={3} />}
              </button>
              <button
                type="button"
                onClick={() => gotoTodo(t.id)}
                title="Ouvrir dans la Todo"
                className={cx(
                  'text-subhead min-w-0 flex-1 text-left',
                  t.done ? 'text-label-3 line-through' : 'text-label'
                )}
              >
                {t.title}
              </button>
              {t.conversation && t.conversation_title && (
                <LinkChip
                  kind="conversation"
                  label={t.conversation_title}
                  onOpen={() => gotoConversation(t.conversation!)}
                />
              )}
              {when && (
                <span
                  className={cx(
                    'text-caption shrink-0',
                    t.remind_at && !t.done ? 'text-sys-orange' : 'text-label-3'
                  )}
                >
                  {when}
                </span>
              )}
            </div>
          );
        })}
        <form
          onSubmit={(e) => {
            e.preventDefault();
            void add();
          }}
          className="flex items-center gap-3 px-4 py-2"
        >
          <Plus className="text-sys-blue h-[22px] w-[22px] shrink-0 p-0.5" aria-hidden />
          <input
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            placeholder="Ajouter une tâche pour cette page (« réviser vendredi »)"
            aria-label="Nouvelle tâche liée à la page"
            className="text-label placeholder:text-label-3 text-subhead h-9 min-w-0 flex-1 bg-transparent outline-none"
          />
        </form>
      </div>
    </section>
  );
}

// ---------------------------------------------------------------- pages : arbre, icônes, déplacement
function withImages(md: string, id: string) {
  return md.replace(
    /\]\(images\/(\d{3,5}\.(?:jpg|png|webp|gif))\)/g,
    `](${API}/notes/${id}/files/$1)`
  );
}

const ICONS = [
  '📝',
  '📚',
  '🤝',
  '📓',
  '🚀',
  '✅',
  '💡',
  '📌',
  '⭐',
  '🎯',
  '📅',
  '🧠',
  '🔬',
  '🧪',
  '📐',
  '💻',
  '🎨',
  '🎵',
  '🏠',
  '✈️',
  '🍳',
  '💪',
  '💰',
  '❤️',
  '📖',
  '🗂️',
  '🧾',
  '🌱',
  '🔥',
  '⚙️',
  '🎓',
  '🗣️',
];

function PageIcon({
  note,
  className,
}: {
  note: Pick<NoteMeta, 'icon' | 'source'>;
  className?: string;
}) {
  if (note.icon) return <span className={cx('leading-none', className)}>{note.icon}</span>;
  const Icon = note.source === 'micro' ? Mic : note.source === 'import' ? FileAudio : FileText;
  return <Icon className={cx('text-label-3 h-4 w-4', className)} aria-hidden />;
}

type Kids = Map<string | null, NoteMeta[]>;

/** Sous-pages de chaque page : la racine de la plus récente à la plus ancienne, les sous-pages dans l'ordre
 *  où elles ont été créées (comme on les écrit). */
function childrenOf(list: NoteMeta[]): Kids {
  const by: Kids = new Map();
  for (const n of list) by.set(n.parent, [...(by.get(n.parent) ?? []), n]);
  for (const [k, v] of by)
    v.sort((a, b) => (k === null ? b.created - a.created : a.created - b.created));
  return by;
}

function ancestors(list: NoteMeta[], id: string): NoteMeta[] {
  const byId = new Map(list.map((n) => [n.id, n]));
  const out: NoteMeta[] = [];
  let cur = byId.get(id)?.parent ?? null;
  while (cur && byId.has(cur) && out.length < 20) {
    const n = byId.get(cur)!;
    out.unshift(n);
    cur = n.parent;
  }
  return out;
}

function descendantIds(kids: Kids, id: string): Set<string> {
  const out = new Set<string>([id]);
  const todo = [id];
  while (todo.length) {
    for (const c of kids.get(todo.pop()!) ?? []) {
      if (!out.has(c.id)) {
        out.add(c.id);
        todo.push(c.id);
      }
    }
  }
  return out;
}

const OPEN_KEY = 'nova-notes-open';
function useExpanded(): [Set<string>, (id: string, open?: boolean) => void] {
  const [open, setOpen] = useState<Set<string>>(() => {
    try {
      return new Set(JSON.parse(localStorage.getItem(OPEN_KEY) ?? '[]') as string[]);
    } catch {
      return new Set();
    }
  });
  const toggle = useCallback((id: string, force?: boolean) => {
    setOpen((cur) => {
      const next = new Set(cur);
      if (force ?? !next.has(id)) next.add(id);
      else next.delete(id);
      try {
        localStorage.setItem(OPEN_KEY, JSON.stringify([...next].slice(-300)));
      } catch {
        /* stockage plein ou interdit : l'arbre se replie au prochain chargement */
      }
      return next;
    });
  }, []);
  return [open, toggle];
}

function PageTree({
  kids,
  parent,
  depth,
  openId,
  expanded,
  onToggle,
  onOpen,
  onAdd,
}: {
  kids: Kids;
  parent: string | null;
  depth: number;
  openId: string | null;
  expanded: Set<string>;
  onToggle: (id: string) => void;
  onOpen: (id: string) => void;
  onAdd: (parent: string) => void;
}) {
  const rows = kids.get(parent) ?? [];
  if (!rows.length) return null;
  return (
    <ul role={depth ? 'group' : 'tree'} aria-label={depth ? undefined : 'Pages'}>
      {rows.map((n) => {
        const sub = kids.get(n.id)?.length ?? 0;
        const isOpen = expanded.has(n.id);
        return (
          <li
            key={n.id}
            role="treeitem"
            aria-expanded={sub ? isOpen : undefined}
            aria-selected={openId === n.id}
          >
            <div
              className={cx(
                'group flex items-center gap-1 rounded-[10px] pr-1',
                openId === n.id ? 'bg-white/[0.1]' : 'hover:bg-white/[0.05]'
              )}
              style={{ paddingLeft: depth * 14 }}
            >
              <button
                type="button"
                onClick={() => sub && onToggle(n.id)}
                aria-label={sub ? (isOpen ? 'Replier' : 'Déplier') : undefined}
                tabIndex={sub ? 0 : -1}
                className={cx(
                  'text-label-3 flex h-8 w-6 shrink-0 items-center justify-center',
                  !sub && 'pointer-events-none opacity-0'
                )}
              >
                <ChevronRight
                  className={cx('h-3.5 w-3.5 transition-transform', isOpen && 'rotate-90')}
                />
              </button>
              <button
                type="button"
                onClick={() => onOpen(n.id)}
                className="flex min-h-9 min-w-0 flex-1 items-center gap-2 py-1 text-left lg:min-h-8"
              >
                <span className="flex w-5 shrink-0 justify-center">
                  <PageIcon note={n} />
                </span>
                <span className="text-label text-subhead lg:text-footnote truncate">{n.title}</span>
                {n.step !== 'done' && (
                  <span
                    className={cx(
                      'h-1.5 w-1.5 shrink-0 rounded-full',
                      n.step === 'error' ? 'bg-sys-red' : 'bg-sys-blue animate-pulse'
                    )}
                    aria-label={STEP_LABEL[n.step]}
                  />
                )}
              </button>
              <button
                type="button"
                onClick={() => onAdd(n.id)}
                aria-label={`Nouvelle sous-page dans « ${n.title} »`}
                title="Nouvelle sous-page"
                className="text-label-3 hover:text-label flex h-7 w-7 shrink-0 items-center justify-center rounded-md opacity-0 group-focus-within:opacity-100 group-hover:opacity-100 [@media(pointer:coarse)]:hidden"
              >
                <Plus className="h-3.5 w-3.5" />
              </button>
            </div>
            {sub > 0 && isOpen && (
              <PageTree
                kids={kids}
                parent={n.id}
                depth={depth + 1}
                openId={openId}
                expanded={expanded}
                onToggle={onToggle}
                onOpen={onOpen}
                onAdd={onAdd}
              />
            )}
          </li>
        );
      })}
    </ul>
  );
}

function MoveDialog({
  note,
  list,
  onClose,
  onMove,
}: {
  note: NoteMeta;
  list: NoteMeta[];
  onClose: () => void;
  onMove: (parent: string | null) => void;
}) {
  const [q, setQ] = useState('');
  const banned = useMemo(() => descendantIds(childrenOf(list), note.id), [list, note.id]);
  const shown = list
    .filter((n) => !banned.has(n.id) && n.id !== note.parent)
    .filter((n) => !q.trim() || fold(n.title).includes(fold(q.trim())))
    .slice(0, 50);
  return (
    <ModalDialog labelledBy="note-move" onClose={onClose} closeLabel="Annuler">
      <h2 id="note-move" className="text-title3 font-semibold">
        Déplacer « {note.title} »
      </h2>
      <input
        autoFocus
        type="search"
        value={q}
        onChange={(e) => setQ(e.target.value)}
        placeholder="Chercher une page"
        aria-label="Chercher une page"
        className="bg-fill-3 text-label text-callout w-full rounded-[12px] px-3 py-2.5 outline-none"
      />
      <ul className="max-h-[45dvh] space-y-0.5 overflow-y-auto">
        {note.parent && !q.trim() && (
          <li>
            <button
              type="button"
              onClick={() => onMove(null)}
              className="hover:bg-fill-3 flex w-full items-center gap-2.5 rounded-[12px] px-2.5 py-2 text-left"
            >
              <Home className="text-label-2 h-4 w-4" />
              <span className="text-label text-subhead">Racine (aucune page parente)</span>
            </button>
          </li>
        )}
        {shown.map((n) => (
          <li key={n.id}>
            <button
              type="button"
              onClick={() => onMove(n.id)}
              className="hover:bg-fill-3 flex w-full items-center gap-2.5 rounded-[12px] px-2.5 py-2 text-left"
            >
              <span className="flex w-5 justify-center">
                <PageIcon note={n} />
              </span>
              <span className="text-label text-subhead truncate">{n.title}</span>
            </button>
          </li>
        ))}
        {!shown.length && <li className="text-label-2 text-footnote px-2.5 py-2">Aucune page</li>}
      </ul>
    </ModalDialog>
  );
}

type Trashed = { id: string; title: string; icon: string; trashed: number; subpages: number };

/** Jours restant avant l'effacement automatique d'une page de la corbeille. */
function daysLeft(trashed: number, days: number) {
  const left = Math.max(0, Math.ceil((trashed + days * 86400 - Date.now() / 1000) / 86400));
  return left <= 1 ? 'effacée sous 24 h' : `encore ${left} jours`;
}

function TrashDialog({
  onClose,
  onRestored,
}: {
  onClose: () => void;
  onRestored: (id: string) => void;
}) {
  const [pages, setPages] = useState<Trashed[] | null>(null);
  const [days, setDays] = useState(30);
  const [purging, setPurging] = useState<Trashed | null>(null);
  const load = useCallback(async () => {
    try {
      const r = await call<{ pages: Trashed[]; days: number }>('/notes/trash');
      setPages(r.pages);
      setDays(r.days);
    } catch (e) {
      setPages([]);
      toast.error(`Corbeille illisible : ${(e as Error).message}`);
    }
  }, []);
  useEffect(() => {
    void load();
  }, [load]);
  return (
    <ModalDialog labelledBy="note-trash" onClose={onClose} closeLabel="Fermer">
      <h2 id="note-trash" className="text-title3 font-semibold">
        Corbeille
      </h2>
      <p className="text-label-2 text-footnote">
        Les pages supprimées y restent {days} jours, avec leurs sous-pages, puis sont effacées.
      </p>
      {pages === null ? (
        <p className="text-label-2 flex items-center gap-2" role="status">
          <Loader2 className="h-4 w-4 animate-spin" /> Lecture…
        </p>
      ) : pages.length === 0 ? (
        <p className="text-label-2 text-subhead py-2">La corbeille est vide.</p>
      ) : (
        <ul className="divide-separator max-h-[50dvh] divide-y overflow-y-auto">
          {pages.map((p) => (
            <li key={p.id} className="flex items-center gap-2 py-2">
              <span className="w-5 text-center">
                {p.icon || <FileText className="text-label-3 inline h-4 w-4" />}
              </span>
              <span className="min-w-0 flex-1">
                <span className="text-label text-subhead block truncate">{p.title}</span>
                <span className="text-label-3 text-caption">
                  Supprimée {dayLabel(p.trashed)} · {daysLeft(p.trashed, days)}
                  {p.subpages ? ` · ${p.subpages} sous-page${p.subpages > 1 ? 's' : ''}` : ''}
                </span>
              </span>
              <button
                type="button"
                className="bg-fill-3 text-label text-footnote h-8 rounded-full px-3 font-medium"
                onClick={async () => {
                  try {
                    await call(`/notes/trash/${p.id}/restore`, { method: 'POST' });
                    toast.success(`« ${p.title} » restaurée`);
                    onRestored(p.id);
                  } catch (e) {
                    toast.error((e as Error).message);
                  }
                }}
              >
                Restaurer
              </button>
              <button
                type="button"
                aria-label={`Supprimer définitivement « ${p.title} »`}
                title="Supprimer définitivement"
                className="text-sys-red hover:bg-fill-3 flex h-8 w-8 items-center justify-center rounded-full"
                onClick={() => setPurging(p)}
              >
                <Trash2 className="h-4 w-4" />
              </button>
            </li>
          ))}
        </ul>
      )}
      {purging && (
        <div role="alert" className="bg-sys-red/10 space-y-2 rounded-[14px] px-3.5 py-3">
          <p className="text-label text-subhead">
            Supprimer définitivement « {purging.title} »
            {purging.subpages
              ? ` et ses ${purging.subpages} sous-page${purging.subpages > 1 ? 's' : ''}`
              : ''}{' '}
            pour de bon ? Impossible à annuler.
          </p>
          <div className="flex justify-end gap-2">
            <button
              type="button"
              className="bg-fill-3 text-label text-footnote h-8 rounded-full px-3 font-medium"
              onClick={() => setPurging(null)}
            >
              Annuler
            </button>
            <button
              type="button"
              className="bg-sys-red text-footnote h-8 rounded-full px-3 font-semibold text-white"
              onClick={async () => {
                try {
                  await call(`/notes/trash/${purging.id}`, { method: 'DELETE' });
                  toast.success('Page supprimée définitivement');
                } catch (e) {
                  toast.error((e as Error).message);
                }
                setPurging(null);
                void load();
              }}
            >
              Supprimer définitivement
            </button>
          </div>
        </div>
      )}
      <div className="flex justify-end">
        <button
          type="button"
          className="bg-fill-3 text-label text-footnote h-9 rounded-full px-4 font-medium"
          onClick={onClose}
        >
          Fermer
        </button>
      </div>
    </ModalDialog>
  );
}

// ---------------------------------------------------------------- une page
const MODE_KEY = 'nova-notes-mode';
/** Pages créées depuis l'ouverture du Studio : elles s'ouvrent en écriture. */
const justCreated = new Set<string>();

function PageSheet({
  id,
  refresh,
  list,
  onOpen,
  onBack,
  onChanged,
  onCreate,
  recordingHere = false,
  onMissing,
}: {
  id: string;
  refresh: number;
  list: NoteMeta[];
  onOpen: (id: string) => void;
  onBack: () => void;
  /** La liste des pages a changé (titre, icône, place, suppression). */
  onChanged: () => void;
  /** Nouvelle page écrite (sous-page de `parent`), ouverte ou non. */
  onCreate: (parent: string | null, title?: string, open?: boolean) => Promise<NoteMeta>;
  /** Cette page enregistre encore cette note (pas un enregistrement abandonné). */
  recordingHere?: boolean;
  /** Page introuvable (supprimée, identifiant inconnu d'une adresse ou de l'historique). */
  onMissing?: () => void;
}) {
  const [note, setNote] = useState<NoteDetail | null>(null);
  const [missing, setMissing] = useState(false);
  const [tab, setTab] = useState<'notes' | 'transcript' | 'photos'>('notes');
  // « page » : éditeur visuel (le Markdown prend forme en tapant) ; « markdown » : le texte brut.
  const [mode, setMode] = useState<'page' | 'markdown' | null>(null);
  // Texte à jour à chaque frappe, pour passer d'un mode à l'autre sans attendre l'enregistrement.
  const liveMd = useRef<string | null>(null);
  const [saveState, setSaveState] = useState<SaveState>('saved');
  const saveStateRef = useRef<SaveState>('saved');
  saveStateRef.current = saveState;
  // Éditeur ouvert (texte exact du moment, envoi immédiat) et version du texte sur laquelle il travaille.
  const handle = useRef<EditorHandle | null>(null);
  const baseRev = useRef<number | null>(null);
  const savedMd = useRef<string | null>(null);
  const saveChain = useRef<Promise<void>>(Promise.resolve());
  const [editorKey, setEditorKey] = useState(0);
  const [conflict, setConflict] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [moving, setMoving] = useState(false);
  const [todoItems, setTodoItems] = useState<string[] | null>(null);
  const [drawn, setDrawn] = useState(0);
  const plugins = useMemo(() => notesRehypePlugins(window.location.origin), []);

  const load = useCallback(async () => {
    try {
      const n = await call<NoteDetail>(`/notes/${id}`);
      const rev = n.rev ?? 0;
      if (baseRev.current === null) {
        baseRev.current = rev;
        savedMd.current = n.markdown;
      } else if (
        rev > baseRev.current &&
        saveStateRef.current === 'saved' &&
        !(handle.current?.dirty() ?? false)
      ) {
        // Modifiée ailleurs (autre appareil, nouvelle rédaction) et rien d'en cours ici, frappes toutes récentes
        // comprises : l'éditeur la reprend, sans rien renvoyer de l'ancien texte.
        handle.current?.discard();
        baseRev.current = rev;
        savedMd.current = n.markdown;
        liveMd.current = null;
        setEditorKey((k) => k + 1);
      }
      setNote(n);
      setMissing(false);
      setMode((m) => {
        if (m) return m;
        // Page qui vient d'être créée (modèle compris) : toujours l'éditeur visuel.
        if (justCreated.has(n.id)) return 'page';
        return localStorage.getItem(MODE_KEY) === 'markdown' ? 'markdown' : 'page';
      });
    } catch (e) {
      if (/introuvable|inconnue/i.test((e as Error).message)) setMissing(true);
      else toast.error(`Page illisible : ${(e as Error).message}`);
    }
  }, [id]);

  useEffect(() => {
    void load();
  }, [load, refresh]);
  const onMissingRef = useRef(onMissing);
  onMissingRef.current = onMissing;
  useEffect(() => {
    if (missing) onMissingRef.current?.();
  }, [missing]);

  // Traitement en cours : l'avancement se relit (le flux d'événements le signale aussi).
  const working = note && ['queued', 'transcribing', 'writing'].includes(note.step);
  useEffect(() => {
    if (!working) return;
    const t = setInterval(() => void load(), 2500);
    return () => clearInterval(t);
  }, [working, load]);
  // Enregistrement sur un autre appareil : relu toutes les 30 s, pour passer à « interrompu » s'il s'arrête là-bas
  // (aucun événement n'est envoyé à chaque morceau reçu).
  const watchingElsewhere = note?.step === 'recording' && !recordingHere;
  useEffect(() => {
    if (!watchingElsewhere) return;
    const t = setInterval(() => void load(), 30_000);
    return () => clearInterval(t);
  }, [watchingElsewhere, load]);

  const run = async (key: string, fn: () => Promise<void>) => {
    setBusy(key);
    try {
      await fn();
    } catch (e) {
      toast.error((e as Error).message);
    } finally {
      setBusy(null);
    }
  };

  const patch = async (body: Record<string, unknown>) => {
    await call(`/notes/${id}`, { method: 'PATCH', body: JSON.stringify(body) });
    await load();
    onChanged();
  };

  // Titre tapé : enregistré après une pause et à la fermeture de l'onglet, pas seulement à la sortie du champ
  // (un rechargement le perdait). Envoi direct, sans relire la page : le champ garde la saisie et le focus.
  const titleDraft = useRef<string | null>(null);
  const titleTimer = useRef<number | undefined>(undefined);
  // Entrée dans le titre : le texte de la page prend le focus. L'enregistrement du titre relit la page et la
  // redessine, ce qui le lui reprenait (les lettres tapées ensuite partaient en raccourcis) : on le redonne après.
  const bodyAfterTitle = useRef(false);
  const focusPageText = () =>
    document.querySelector<HTMLElement>('#note-body textarea, #note-body .ProseMirror')?.focus();
  const flushTitle = useRef<() => void>(() => {});
  flushTitle.current = () => {
    window.clearTimeout(titleTimer.current);
    const draft = titleDraft.current;
    titleDraft.current = null;
    if (draft === null) return;
    const title = draft.trim() || 'Sans titre';
    void call(`/notes/${id}`, {
      method: 'PATCH',
      body: JSON.stringify({ title }),
      keepalive: true,
    })
      .then(() => onChanged())
      .catch(() => {});
  };
  useEffect(() => {
    const flush = () => flushTitle.current();
    window.addEventListener('pagehide', flush);
    return () => {
      window.removeEventListener('pagehide', flush);
      flush();
    };
  }, [id]);

  const kids = useMemo(() => childrenOf(list), [list]);
  const pageRefs = useMemo(
    () => list.map((n) => ({ id: n.id, title: n.title, icon: n.icon })),
    [list]
  );

  if (missing) {
    return (
      <div className="py-10 text-center">
        <p className="text-label text-headline">Cette page n’existe plus</p>
        <p className="text-label-2 text-subhead mt-1">
          Elle a peut-être été supprimée (voir la corbeille).
        </p>
        <button type="button" onClick={onBack} className="text-sys-blue text-body mt-3">
          Retour aux notes
        </button>
      </div>
    );
  }
  if (!note || !mode) {
    return (
      <p className="text-label-2 flex items-center gap-2 py-10" role="status">
        <Loader2 className="h-4 w-4 animate-spin" /> Ouverture de la page…
      </p>
    );
  }

  const meta = list.find((n) => n.id === id);
  const trail = ancestors(list, id);
  const children = kids.get(id) ?? [];
  const written = note.source === 'texte';
  const md = withImages(note.markdown, id);
  const tasks = taskCount(note.markdown);
  const actions = noteActions(note.markdown);
  const tabs = [
    ['notes', 'Notes'],
    ['transcript', 'Transcription'],
    ...(note.photos.length ? [['photos', `Photos (${note.photos.length})`]] : []),
  ] as [typeof tab, string][];
  const action =
    'bg-fill-3 hover:bg-fill-2 text-label text-footnote inline-flex h-9 items-center gap-1.5 rounded-full px-3.5 font-medium disabled:opacity-50';
  const canEdit = !working && note.step !== 'recording';
  const fresh = written && note.title === 'Sans titre' && !note.markdown;
  const showBody = written || note.markdown || note.transcript;

  // Envois l'un après l'autre (les deux éditeurs passent par ici quand on change de mode) : chacun part avec la
  // version obtenue par le précédent, et un texte déjà enregistré n'est pas renvoyé.
  const saveMarkdown = (text: string, force = false): Promise<void> => {
    const job = saveChain.current.then(async () => {
      if (!force && text === savedMd.current) return;
      try {
        const body = JSON.stringify({ markdown: text, base_rev: force ? null : baseRev.current });
        const meta = await call<{ rev?: number }>(`/notes/${id}`, {
          method: 'PATCH',
          body,
          // Page quittée ou rechargée pendant l'enregistrement : sans keepalive, le navigateur annule la requête
          // et la dernière frappe est perdue. (keepalive : 64 Ko au plus ; au-delà, l'envoi normal.)
          // Mesuré en octets : une page pleine d'emojis ou de caractères chinois dépasse 64 Ko bien avant
          // 64 000 caractères, et un envoi keepalive trop gros échoue sans rien envoyer.
          ...((leavingPage || document.visibilityState === 'hidden') &&
          new TextEncoder().encode(body).length < 60_000
            ? { keepalive: true }
            : {}),
        });
        baseRev.current = meta.rev ?? (baseRev.current ?? 0) + 1;
        savedMd.current = text;
        setConflict(false);
        setNote((n) => (n ? { ...n, markdown: text, rev: meta.rev } : n));
      } catch (e) {
        if ((e as { status?: number }).status === 409) {
          setConflict(true);
          throw new QuietSaveError((e as Error).message);
        }
        throw e;
      }
    });
    saveChain.current = job.catch(() => undefined);
    return job;
  };

  /** Texte exact de l'éditeur, envoyé d'abord (copier, exporter, dupliquer partent de la dernière frappe). */
  const freshMarkdown = async () => {
    const text = handle.current?.text() ?? note.markdown;
    if (handle.current && !(await handle.current.flush()))
      throw new Error('les dernières modifications ne sont pas enregistrées');
    return text;
  };

  const reloadFromServer = async () => {
    const n = await call<NoteDetail>(`/notes/${id}`);
    // Mon texte refusé est abandonné : l'éditeur fermé ne doit pas le renvoyer par-dessus l'autre version.
    handle.current?.discard();
    baseRev.current = n.rev ?? 0;
    savedMd.current = n.markdown;
    liveMd.current = null;
    setNote(n);
    setConflict(false);
    setSaveState('saved');
    setEditorKey((k) => k + 1);
  };

  const toggleBox = (index: number) => {
    const next = toggleTask(note.markdown, index);
    if (next === note.markdown) return;
    setNote({ ...note, markdown: next });
    // Le navigateur garde l'état qu'il a affiché d'une case touchée : l'aperçu est redessiné à neuf.
    setDrawn((d) => d + 1);
    void saveMarkdown(next).catch((e: Error) => {
      toast.error(`Case non enregistrée : ${e.message}`);
      void load();
    });
  };

  const onReadClick = (e: React.MouseEvent<HTMLElement>) => {
    const t = e.target as HTMLElement;
    if (t instanceof HTMLInputElement && t.type === 'checkbox') {
      const boxes = Array.from(e.currentTarget.querySelectorAll('input[type="checkbox"]'));
      const i = boxes.indexOf(t);
      // Le navigateur annule lui-même la case après le clic (preventDefault) : la nouvelle page est dessinée
      // juste après, sinon il défait l'affichage que React vient de poser.
      e.preventDefault();
      if (i >= 0 && canEdit) window.setTimeout(() => toggleBox(i), 0);
      return;
    }
    const a = t.closest('a');
    const target = a && noteIdFromHref(a.getAttribute('href') ?? '');
    if (target) {
      e.preventDefault();
      e.stopPropagation();
      onOpen(target);
    }
  };

  const setModeSaved = (m: 'page' | 'markdown') => {
    // Le texte tapé dans l'autre mode suit, jusqu'à la dernière frappe (l'éditeur quitté envoie ce qui reste).
    const text = handle.current?.text();
    if (text !== undefined) liveMd.current = text;
    setMode(m);
    try {
      localStorage.setItem(MODE_KEY, m);
    } catch {
      /* préférence non gardée : sans gravité */
    }
  };

  const uploadImage = async (file: File) => {
    const body = new FormData();
    body.append('file', file);
    const r = await call<{ photos: { file: string }[] }>(`/notes/${id}/photo`, {
      method: 'POST',
      body,
    });
    const last = r.photos[r.photos.length - 1];
    return `images/${last.file}`;
  };
  const createSub = async (title: string) => {
    const sub = await onCreate(id, title, false);
    return { id: sub.id, title: sub.title, icon: sub.icon };
  };

  const reader = (
    <article
      onClickCapture={onReadClick}
      className="text-label [&_a]:text-sys-blue [&_code]:bg-fill-3 [&_blockquote]:border-sys-blue/60 [&_strong]:text-label [&_input[type=checkbox]]:accent-sys-blue [&_li:has(>input:checked)]:text-label-3 mt-2 max-w-none text-[16px] leading-relaxed [overflow-wrap:anywhere] lg:text-[15px] [&_:is(h1,h2,h3)]:mt-6 [&_:is(h1,h2,h3)]:mb-2 [&_:is(h1,h2,h3)]:font-semibold [&_:is(h1,h2,h3):first-child]:mt-0 [&_blockquote]:border-l-2 [&_blockquote]:pl-3 [&_code]:rounded-md [&_code]:px-1 [&_h1]:text-[24px] [&_h2]:text-[20px] [&_h3]:text-[17px] [&_img]:my-3 [&_img]:max-h-[60vh] [&_img]:rounded-[14px] [&_input[type=checkbox]]:h-4 [&_input[type=checkbox]]:w-4 [&_input[type=checkbox]]:align-[-2px] [&_li_ol]:pl-5 [&_li_ul]:pl-5 [&_li:has(>input:checked)]:line-through"
    >
      {note.markdown.trim() ? (
        <Streamdown key={drawn} rehypePlugins={plugins}>
          {md}
        </Streamdown>
      ) : (
        <p className="text-label-3">
          {written ? 'Page vide.' : 'Les notes ne sont pas encore rédigées.'}
        </p>
      )}
    </article>
  );

  const focusBody = written && !note.markdown && note.title !== 'Sans titre';
  const editor =
    mode === 'markdown' ? (
      <PageEditor
        key={`md-${id}-${editorKey}`}
        initial={liveMd.current ?? note.markdown}
        savedText={savedMd.current ?? note.markdown}
        handle={handle}
        pages={pageRefs}
        selfId={id}
        autoFocus={focusBody}
        onState={setSaveState}
        onSave={saveMarkdown}
        onChange={(t) => (liveMd.current = t)}
        onUploadImage={uploadImage}
        onCreateSubpage={createSub}
      />
    ) : (
      <RichEditor
        key={`page-${id}-${editorKey}`}
        noteId={id}
        initial={liveMd.current ?? note.markdown}
        savedText={savedMd.current ?? note.markdown}
        handle={handle}
        pages={pageRefs}
        autoFocus={focusBody}
        onState={setSaveState}
        onSave={saveMarkdown}
        onChange={(t) => (liveMd.current = t)}
        onUploadImage={uploadImage}
        onCreateSubpage={createSub}
        onOpenPage={onOpen}
      />
    );

  return (
    <div className="pt-4 pb-10 lg:pt-0">
      <nav
        aria-label="Chemin"
        className="text-label-2 text-footnote mb-3 flex min-w-0 items-center gap-1"
      >
        <button
          type="button"
          onClick={onBack}
          className="text-sys-blue hit-44 relative inline-flex shrink-0 items-center gap-1 lg:hidden"
        >
          <ArrowLeft className="h-4 w-4" /> Notes
        </button>
        <button
          type="button"
          onClick={onBack}
          className="hover:text-label hidden shrink-0 lg:inline"
        >
          Notes
        </button>
        {trail.map((p) => (
          <span key={p.id} className="flex min-w-0 items-center gap-1">
            <ChevronRight className="text-label-4 h-3 w-3 shrink-0" />
            <button
              type="button"
              onClick={() => onOpen(p.id)}
              className="hover:text-label truncate"
            >
              {p.icon ? `${p.icon} ` : ''}
              {p.title}
            </button>
          </span>
        ))}
        <span className="flex-1" />
        <span className="text-label-3 text-caption shrink-0" aria-live="polite">
          {saveState === 'saving'
            ? 'Enregistrement…'
            : saveState === 'dirty'
              ? 'Modifiée'
              : saveState === 'error'
                ? 'Non enregistrée'
                : canEdit && tab === 'notes'
                  ? 'Enregistrée'
                  : ''}
        </span>
      </nav>

      <div className="flex items-start gap-2">
        <GlassMenu
          label="Icône de la page"
          trigger={(open, toggle) => (
            <button
              type="button"
              aria-haspopup="menu"
              aria-expanded={open}
              onClick={toggle}
              aria-label="Changer l’icône"
              title="Changer l’icône"
              className="hover:bg-fill-3 flex h-11 w-11 shrink-0 items-center justify-center rounded-[12px] text-[28px]"
            >
              {note.icon || (
                <PageIcon note={{ icon: '', source: note.source }} className="h-6 w-6" />
              )}
            </button>
          )}
        >
          {(close) => (
            <div className="w-64 p-1">
              <div className="grid grid-cols-8 gap-0.5">
                {ICONS.map((ic) => (
                  <button
                    key={ic}
                    type="button"
                    role="menuitem"
                    onClick={() => {
                      close();
                      void run('icon', () => patch({ icon: clipIcon(ic) }));
                    }}
                    className="hover:bg-fill-3 flex h-8 w-8 items-center justify-center rounded-md text-[18px]"
                  >
                    {ic}
                  </button>
                ))}
              </div>
              {note.icon && (
                <button
                  type="button"
                  role="menuitem"
                  onClick={() => {
                    close();
                    void run('icon', () => patch({ icon: '' }));
                  }}
                  className="text-label-2 hover:bg-fill-3 mt-1 w-full rounded-md px-2 py-1.5 text-left text-[13px]"
                >
                  Retirer l’icône
                </button>
              )}
            </div>
          )}
        </GlassMenu>
        <input
          key={`t-${note.title}`}
          defaultValue={fresh ? '' : note.title}
          // Nouvelle page : on tape d'abord son titre, puis Entrée passe au contenu (comme dans Notion).
          autoFocus={fresh}
          placeholder="Sans titre"
          aria-label="Titre de la page"
          onKeyDown={(e) => {
            if (e.key === 'Enter' || (e.key === 'ArrowDown' && written)) {
              e.preventDefault();
              bodyAfterTitle.current = true;
              e.currentTarget.blur();
              focusPageText();
            }
          }}
          onChange={(e) => {
            titleDraft.current = e.target.value;
            window.clearTimeout(titleTimer.current);
            titleTimer.current = window.setTimeout(() => flushTitle.current(), 800);
          }}
          onBlur={(e) => {
            window.clearTimeout(titleTimer.current);
            titleDraft.current = null;
            const v = e.target.value.trim() || 'Sans titre';
            const refocus = bodyAfterTitle.current;
            bodyAfterTitle.current = false;
            if (v !== note.title)
              void run('title', () => patch({ title: v })).then(() => {
                if (refocus && document.activeElement === document.body)
                  requestAnimationFrame(focusPageText);
              });
          }}
          className="text-label text-title2 lg:text-title1 placeholder:text-label-4 min-w-0 flex-1 bg-transparent py-1 font-bold tracking-tight outline-none"
        />
        <button
          type="button"
          onClick={() => void run('fav', () => patch({ favorite: !meta?.favorite }))}
          aria-pressed={Boolean(meta?.favorite)}
          aria-label={meta?.favorite ? 'Retirer des favoris' : 'Ajouter aux favoris'}
          title={meta?.favorite ? 'Retirer des favoris' : 'Ajouter aux favoris'}
          className="hover:bg-fill-3 flex h-11 w-11 shrink-0 items-center justify-center rounded-full"
        >
          <Star
            className={cx(
              'h-5 w-5',
              meta?.favorite ? 'fill-sys-yellow text-sys-yellow' : 'text-label-3'
            )}
          />
        </button>
        <GlassMenu
          align="end"
          label="Actions de la page"
          trigger={(open, toggle) => (
            <button
              type="button"
              aria-haspopup="menu"
              aria-expanded={open}
              onClick={toggle}
              aria-label="Actions de la page"
              className="hover:bg-fill-3 text-label-2 flex h-11 w-11 shrink-0 items-center justify-center rounded-full"
            >
              <MoreHorizontal className="h-5 w-5" />
            </button>
          )}
        >
          {(close) => (
            <>
              <MenuItem
                action
                icon={FilePlus}
                label="Nouvelle sous-page"
                onClick={() => {
                  close();
                  void onCreate(id, '', true).catch((e: Error) => toast.error(e.message));
                }}
              />
              {meta && (
                <MenuItem
                  action
                  icon={FolderInput}
                  label="Déplacer vers…"
                  onClick={() => {
                    close();
                    setMoving(true);
                  }}
                />
              )}
              {canEdit && (
                <MenuItem
                  action
                  icon={CopyPlus}
                  label="Dupliquer"
                  onClick={() => {
                    close();
                    void run('dup', async () => {
                      await freshMarkdown();
                      const c = await call<NoteMeta>(`/notes/${id}/duplicate`, { method: 'POST' });
                      onChanged();
                      toast.success('Page dupliquée', {
                        action: { label: 'Ouvrir', onClick: () => onOpen(c.id) },
                      });
                    });
                  }}
                />
              )}
              <MenuSeparator />
              {note.markdown && (
                <MenuItem
                  action
                  icon={Copy}
                  label="Copier le Markdown"
                  onClick={() => {
                    close();
                    const text = handle.current?.text() ?? note.markdown;
                    void navigator.clipboard
                      .writeText(`# ${note.title}\n\n${text}`)
                      .then(() => toast.success('Markdown copié'))
                      .catch(() => toast.error('Copie impossible'));
                  }}
                />
              )}
              {note.markdown && (
                <MenuItem
                  action
                  icon={Download}
                  label="Exporter en .md"
                  onClick={() => {
                    close();
                    const text = handle.current?.text() ?? note.markdown;
                    const a = document.createElement('a');
                    a.href = URL.createObjectURL(
                      new Blob([`# ${note.title}\n\n${text}`], { type: 'text/markdown' })
                    );
                    a.download = `${note.title.replace(/[\\/:*?"<>|]/g, '-')}.md`;
                    a.click();
                    window.setTimeout(() => URL.revokeObjectURL(a.href), 2000);
                  }}
                />
              )}
              {actions.length > 0 && (
                <MenuItem
                  action
                  icon={ListPlus}
                  label="Ajouter à la Todo"
                  hint={`${actions.length} action${actions.length > 1 ? 's' : ''}`}
                  onClick={() => {
                    close();
                    setTodoItems(noteActions(handle.current?.text() ?? note.markdown));
                  }}
                />
              )}
              {note.transcript && !working && (
                <MenuItem
                  action
                  icon={RefreshCw}
                  label="Rédiger de nouveau"
                  hint="L’IA réécrit les notes depuis la transcription"
                  onClick={() => {
                    close();
                    void run('rewrite', async () => {
                      await call(`/notes/${id}/retry`, {
                        method: 'POST',
                        body: JSON.stringify({ step: 'writing' }),
                      });
                      await load();
                      toast('Nouvelle rédaction lancée');
                    });
                  }}
                />
              )}
              {!working && (
                <>
                  <MenuSeparator />
                  <MenuItem
                    action
                    icon={Trash2}
                    tone="text-sys-red"
                    label="Supprimer"
                    onClick={() => {
                      close();
                      setConfirmDelete(true);
                    }}
                  />
                </>
              )}
            </>
          )}
        </GlassMenu>
      </div>

      <div className="text-label-2 text-footnote mt-1 flex flex-wrap items-center gap-x-2 gap-y-1">
        {!written && (
          <input
            key={`s-${note.subject}`}
            defaultValue={note.subject}
            placeholder="Matière"
            aria-label="Matière"
            onBlur={(e) => {
              const v = e.target.value.trim();
              if (v !== note.subject) void run('subject', () => patch({ subject: v }));
            }}
            className="bg-fill-3 text-label w-36 rounded-full px-2.5 py-0.5 outline-none"
          />
        )}
        <span>{dayLabel(note.created)}</span>
        {note.duration_s ? <span>· {clock(note.duration_s)} d’audio</span> : null}
        {tasks.total > 0 && (
          <span className={cx(tasks.done === tasks.total && 'text-sys-green')}>
            · {tasks.done}/{tasks.total} fait{tasks.done > 1 ? 's' : ''}
          </span>
        )}
        {note.step !== 'done' && <StepChip step={note.step} progress={note.progress} />}
      </div>

      {working && (
        <div className="cell rounded-card mt-4 px-4 py-3">
          <p className="text-label text-subhead">
            {note.step === 'queued'
              ? 'En attente de traitement (une note à la fois)…'
              : note.step === 'transcribing'
                ? 'Transcription sur la machine maison…'
                : 'L’IA rédige les notes…'}
          </p>
          <div className="bg-fill-3 mt-2 h-1.5 overflow-hidden rounded-full">
            <div
              className={cx(
                'bg-sys-blue h-full rounded-full transition-all',
                note.step !== 'transcribing' && 'animate-pulse'
              )}
              style={{
                width: `${note.step === 'writing' ? 100 : Math.max(4, Math.round(note.progress * 100))}%`,
              }}
            />
          </div>
          <p className="text-label-3 text-caption mt-2">
            Tu peux fermer la page : la note continue sur la machine maison.
          </p>
        </div>
      )}
      {note.step === 'error' && (
        <div role="alert" className="bg-sys-red/10 mt-4 rounded-[14px] px-4 py-3">
          <p className="text-sys-red text-subhead">{note.error || 'Traitement interrompu'}</p>
          <div className="mt-2 flex flex-wrap gap-2">
            <button
              type="button"
              className={action}
              disabled={busy !== null}
              onClick={() =>
                void run('retry', async () => {
                  await call(`/notes/${id}/retry`, {
                    method: 'POST',
                    body: JSON.stringify({ step: note.transcript ? 'writing' : 'transcribing' }),
                  });
                  await load();
                })
              }
            >
              <RefreshCw className="h-3.5 w-3.5" /> Réessayer
            </button>
            {!note.markdown && !note.transcript && (
              <button
                type="button"
                className={cx(action, 'text-sys-red')}
                onClick={() => setConfirmDelete(true)}
              >
                <Trash2 className="h-3.5 w-3.5" /> Supprimer
              </button>
            )}
          </div>
        </div>
      )}
      {note.step === 'recording' && !recordingHere && recordingElsewhere(note) && (
        <p
          role="status"
          className="bg-sys-blue/10 text-sys-blue text-subhead mt-4 rounded-[14px] px-4 py-3"
        >
          Enregistrement en cours sur un autre appareil : la transcription partira quand il sera
          terminé là-bas.
        </p>
      )}
      {note.step === 'recording' && !recordingHere && !recordingElsewhere(note) && (
        <div role="alert" className="bg-sys-orange/10 mt-4 rounded-[14px] px-4 py-3">
          <p className="text-sys-orange text-subhead">
            Enregistrement interrompu (page fermée ou téléphone éteint). Ce qui a été reçu peut
            encore être transcrit.
          </p>
          <div className="mt-2 flex flex-wrap gap-2">
            <button
              type="button"
              className={action}
              disabled={busy !== null}
              onClick={() =>
                void run('finish', async () => {
                  await call(`/notes/${id}/finish`, { method: 'POST' });
                  await load();
                })
              }
            >
              <FileAudio className="h-3.5 w-3.5" /> Transcrire ce qui a été reçu
            </button>
            <button
              type="button"
              className={cx(action, 'text-sys-red')}
              onClick={() => setConfirmDelete(true)}
            >
              <Trash2 className="h-3.5 w-3.5" /> Supprimer
            </button>
          </div>
        </div>
      )}

      {!written && note.step === 'done' && !note.actions_seen && actions.length > 0 && (
        <div className="bg-sys-blue/10 mt-4 flex flex-wrap items-center gap-x-3 gap-y-2 rounded-[14px] px-4 py-3">
          <ListPlus className="text-sys-blue h-5 w-5 shrink-0" />
          <p className="text-label text-subhead min-w-0 flex-1">
            {actions.length} action{actions.length > 1 ? 's' : ''} ou devoir
            {actions.length > 1 ? 's' : ''} dans ces notes : ajoute-les à la Todo, liés à cette
            page.
          </p>
          <div className="flex gap-2">
            <button
              type="button"
              className="bg-sys-blue-fill text-footnote h-9 rounded-full px-3.5 font-semibold text-white"
              onClick={() => setTodoItems(actions)}
            >
              Choisir
            </button>
            <button
              type="button"
              className={action}
              onClick={() => void run('seen', () => patch({ actions_seen: true }))}
            >
              Ignorer
            </button>
          </div>
        </div>
      )}
      {conflict && (
        <div role="alert" className="bg-sys-orange/10 mt-4 rounded-[14px] px-4 py-3">
          <p className="text-sys-orange text-subhead">
            Cette page a été modifiée sur un autre appareil pendant que tu écrivais. Tes dernières
            modifications ne sont pas encore enregistrées.
          </p>
          <div className="mt-2 flex flex-wrap gap-2">
            <button
              type="button"
              className={action}
              onClick={() =>
                void run('mine', async () => {
                  await saveMarkdown(
                    handle.current?.text() ?? liveMd.current ?? note.markdown,
                    true
                  );
                  setSaveState('saved');
                  toast.success('Ta version est enregistrée');
                })
              }
            >
              Garder ma version
            </button>
            <button
              type="button"
              className={action}
              onClick={() => void run('theirs', reloadFromServer)}
            >
              Prendre l’autre version
            </button>
          </div>
        </div>
      )}
      {showBody && (
        <>
          <div className="mt-4 flex flex-wrap items-center gap-2">
            {!written &&
              tabs.map(([key, label]) => (
                <button
                  key={key}
                  type="button"
                  onClick={() => setTab(key)}
                  aria-pressed={tab === key}
                  className={cx(
                    'text-footnote h-8 rounded-full px-3 font-medium',
                    tab === key ? 'bg-label text-black' : 'bg-fill-3 text-label-2'
                  )}
                >
                  {label}
                </button>
              ))}
            <span className="flex-1" />
            {tab === 'notes' && canEdit && (
              <Segmented
                size="sm"
                label="Mode de la page"
                value={mode}
                onChange={setModeSaved}
                options={[
                  {
                    id: 'page',
                    label: 'Page',
                    icon: FileText,
                    title: 'Le Markdown prend forme en tapant',
                  },
                  {
                    id: 'markdown',
                    label: 'Markdown',
                    icon: Hash,
                    title: 'Le texte Markdown brut',
                  },
                ]}
              />
            )}
          </div>

          {tab === 'notes' &&
            (canEdit ? (
              <div id="note-body" className="mt-3">
                {editor}
              </div>
            ) : (
              reader
            ))}

          {tab === 'transcript' && !written && (
            <article className="text-label-2 [&_strong]:text-label-3 mt-4 text-[15px] leading-relaxed [&_p]:mb-3">
              <Streamdown rehypePlugins={plugins}>
                {note.transcript.replace(/^# .*\n/, '') || 'Pas encore de transcription.'}
              </Streamdown>
            </article>
          )}

          {tab === 'photos' && !written && (
            <div className="mt-4 grid grid-cols-2 gap-2 lg:grid-cols-3">
              {note.photos.map((p) => (
                <a
                  key={p.file}
                  href={`${API}/notes/${id}/files/${p.file}`}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="relative block overflow-hidden rounded-[14px]"
                >
                  {/* eslint-disable-next-line @next/next/no-img-element */}
                  <img
                    src={`${API}/notes/${id}/files/${p.file}`}
                    alt={`Photo prise à ${p.at != null ? clock(p.at) : '?'}`}
                    className="aspect-[4/3] w-full object-cover"
                  />
                  {p.at != null && (
                    <span className="text-caption absolute bottom-1.5 left-1.5 rounded-full bg-black/60 px-2 py-0.5 text-white">
                      {clock(p.at)}
                    </span>
                  )}
                </a>
              ))}
            </div>
          )}
          {note.writer && (
            <p className="text-label-3 text-caption mt-3">
              Notes rédigées par {note.writer === 'claude' ? 'Claude' : 'l’IA locale'}
              {note.edited ? ', retouchées à la main' : ''}
            </p>
          )}
        </>
      )}

      {(children.length > 0 || (written && canEdit)) && (
        <section className="mt-8">
          <SectionHeader
            aside={
              <button
                type="button"
                onClick={() =>
                  void onCreate(id, '', true).catch((e: Error) => toast.error(e.message))
                }
                className="text-sys-blue text-footnote inline-flex items-center gap-1 font-medium"
              >
                <Plus className="h-3.5 w-3.5" /> Sous-page
              </button>
            }
          >
            <span className="text-label-2 text-footnote font-semibold">
              Sous-pages{children.length ? ` (${children.length})` : ''}
            </span>
          </SectionHeader>
          {children.length > 0 ? (
            <ul className="cell rounded-card divide-inset overflow-hidden [--sep-inset:48px]">
              {children.map((c) => (
                <li key={c.id}>
                  <button
                    type="button"
                    onClick={() => onOpen(c.id)}
                    className="cell-press hover:bg-cell-hover flex w-full items-center gap-3 px-4 py-2.5 text-left"
                  >
                    <span className="flex w-5 justify-center">
                      <PageIcon note={c} />
                    </span>
                    <span className="text-label text-subhead min-w-0 flex-1 truncate">
                      {c.title}
                    </span>
                    {(kids.get(c.id)?.length ?? 0) > 0 && (
                      <span className="text-label-3 text-caption tabular-nums">
                        {kids.get(c.id)!.length}
                      </span>
                    )}
                    <ChevronRight className="text-label-4 h-4 w-4 shrink-0" />
                  </button>
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-label-3 text-footnote">
              Range ici les pages liées à celle-ci (chapitres, comptes rendus…).
            </p>
          )}
        </section>
      )}

      <PageTasks noteId={id} title={note.title} />

      {note.backlinks.length > 0 && (
        <section className="mt-6">
          <p className="text-label-2 text-footnote mb-1.5 font-semibold">Mentionnée dans</p>
          <div className="flex flex-wrap gap-1.5">
            {note.backlinks.map((b) => (
              <button
                key={b.id}
                type="button"
                onClick={() => onOpen(b.id)}
                className="bg-fill-3 text-label text-footnote inline-flex h-8 items-center gap-1.5 rounded-full px-3"
              >
                {b.icon || <FileText className="text-label-3 h-3.5 w-3.5" />}
                {b.title}
              </button>
            ))}
          </div>
        </section>
      )}

      {todoItems && (
        <TodoDialog
          title={note.title}
          noteId={id}
          items={todoItems}
          onClose={() => {
            setTodoItems(null);
            if (!note.actions_seen) void patch({ actions_seen: true }).catch(() => undefined);
          }}
        />
      )}
      {moving && meta && (
        <MoveDialog
          note={meta}
          list={list}
          onClose={() => setMoving(false)}
          onMove={(parent) => {
            setMoving(false);
            void run('move', async () => {
              await patch({ parent });
              toast.success(
                parent
                  ? `Déplacée dans « ${list.find((n) => n.id === parent)?.title ?? 'la page'} »`
                  : 'Déplacée à la racine'
              );
            });
          }}
        />
      )}
      {confirmDelete && (
        <ModalDialog
          labelledBy="note-del"
          onClose={() => setConfirmDelete(false)}
          closeLabel="Annuler"
        >
          <h2 id="note-del" className="text-title3 font-semibold">
            Supprimer « {note.title} » ?
          </h2>
          <p className="text-label-2 text-subhead">
            {(() => {
              const n = descendantIds(kids, id).size - 1;
              const with_ = n === 0 ? '' : n === 1 ? ' et sa sous-page' : ` et ses ${n} sous-pages`;
              return `La page${with_} part${n ? 'ent' : ''} dans la corbeille : tu peux ${n ? 'les' : 'la'} restaurer pendant 30 jours.`;
            })()}
          </p>
          <div className="flex justify-end gap-2">
            <button type="button" className={action} onClick={() => setConfirmDelete(false)}>
              Annuler
            </button>
            <button
              type="button"
              className="bg-sys-red text-footnote h-9 rounded-full px-4 font-semibold text-white"
              onClick={() =>
                void run('delete', async () => {
                  await call(`/notes/${id}`, { method: 'DELETE' });
                  setConfirmDelete(false);
                  toast.success('Page mise à la corbeille', {
                    action: {
                      label: 'Annuler',
                      onClick: () =>
                        void call(`/notes/trash/${id}/restore`, { method: 'POST' })
                          .then(() => {
                            onChanged();
                            onOpen(id);
                          })
                          .catch((e: Error) => toast.error(e.message)),
                    },
                  });
                  onChanged();
                  if (note.parent && list.some((n) => n.id === note.parent)) onOpen(note.parent);
                  else onBack();
                })
              }
            >
              Supprimer
            </button>
          </div>
        </ModalDialog>
      )}
    </div>
  );
}

// ---------------------------------------------------------------- enregistrement : titre et matière
function NewRecordingDialog({
  subjects,
  onClose,
  onStart,
}: {
  subjects: string[];
  onClose: () => void;
  onStart: (title: string, subject: string, file: File | null) => void;
}) {
  const [title, setTitle] = useState('');
  const [subject, setSubject] = useState('');
  const fileRef = useRef<HTMLInputElement | null>(null);
  const field =
    'bg-fill-3 text-label text-callout w-full rounded-[12px] px-3 py-2.5 outline-none focus:ring-2 focus:ring-sys-blue/50';
  return (
    <ModalDialog labelledBy="new-note" onClose={onClose} closeLabel="Annuler">
      <h2 id="new-note" className="text-title3 font-semibold">
        Enregistrer un cours ou une réunion
      </h2>
      <label className="block space-y-1">
        <span className="text-label-2 text-footnote">Titre (facultatif)</span>
        <input
          autoFocus
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          placeholder="Ex. Cours de biologie : la photosynthèse"
          className={field}
        />
      </label>
      <label className="block space-y-1">
        <span className="text-label-2 text-footnote">Matière (facultatif)</span>
        <input
          value={subject}
          onChange={(e) => setSubject(e.target.value)}
          list="note-subjects"
          placeholder="Ex. Biologie, Réunions"
          className={field}
        />
        <datalist id="note-subjects">
          {subjects.map((s) => (
            <option key={s} value={s} />
          ))}
        </datalist>
      </label>
      <div className="grid gap-2">
        <button
          type="button"
          className="bg-sys-red flex h-12 items-center justify-center gap-2 rounded-full font-semibold text-white"
          onClick={() => onStart(title, subject, null)}
        >
          <Mic className="h-5 w-5" /> Enregistrer au micro
        </button>
        <button
          type="button"
          className="bg-fill-3 text-label flex h-12 items-center justify-center gap-2 rounded-full font-medium"
          onClick={() => fileRef.current?.click()}
        >
          <FileAudio className="h-5 w-5" /> Importer un enregistrement
        </button>
        <input
          ref={fileRef}
          type="file"
          accept="audio/*,video/*"
          className="hidden"
          onChange={(e) => {
            const f = e.target.files?.[0];
            e.target.value = '';
            if (f) onStart(title || f.name.replace(/\.[^.]+$/, ''), subject, f);
          }}
        />
      </div>
      <p className="text-label-3 text-caption">
        Transcription et notes se font sur la machine maison ; seul le texte part à Claude pour la
        rédaction (ou rien du tout si les notes sont réglées sur l’IA locale).
      </p>
    </ModalDialog>
  );
}

// ---------------------------------------------------------------- vue
// Note à ouvrir en arrivant (lien d'une notification « Notes prêtes »), lue une fois par la vue.
let pendingOpen: string | null = null;
// Page en train d'être quittée ou rechargée (posé avant que les éditeurs n'envoient leur dernier texte) : les
// enregistrements partent alors en keepalive, que le navigateur n'annule pas.
let leavingPage = false;
if (typeof window !== 'undefined') {
  window.addEventListener('pagehide', () => (leavingPage = true), { capture: true });
  window.addEventListener('pageshow', () => (leavingPage = false));
}

export function requestNoteOpen(id: string) {
  pendingOpen = id;
  window.dispatchEvent(new Event('nova:open-note'));
}

type Hit = { id: string; snippet: string };

function NotesViewInner({
  refresh,
  onRecording,
}: {
  refresh: number;
  /** Titre de l'enregistrement en cours (null sinon) : le Studio garde la vue montée et montre une pastille. */
  onRecording?: (title: string | null) => void;
}) {
  const [list, setList] = useState<NoteMeta[] | null>(null);
  const [stt, setStt] = useState(true);
  // Page ouverte, aussi dans l'adresse (?view=notes&note=…) et l'historique : un rechargement la rouvre, le
  // retour arrière revient à la page ou à la liste d'avant.
  const [openId, setOpenIdRaw] = useState<string | null>(() => {
    const id = pendingOpen;
    pendingOpen = null;
    const st = window.history.state;
    return id ?? (st?.view === 'notes' ? validNoteId(st.note) : null);
  });
  // Façon d'inscrire le prochain changement de page dans l'historique : nouvelle entrée, entrée remplacée, ou
  // rien (changement venu de l'historique lui-même). Au montage : remplacée (page venue d'un lien).
  const navMode = useRef<'push' | 'replace' | 'none'>('replace');
  const [expanded, toggleExpanded] = useExpanded();
  // Page ouverte : ses parentes se déplient dans l'arbre, et le haut de la vue revient en vue.
  const listRef = useRef<NoteMeta[] | null>(null);
  listRef.current = list;
  const setOpenId = useCallback(
    (id: string | null, how: 'push' | 'replace' | 'none' = 'push') => {
      navMode.current = how;
      setOpenIdRaw(id);
      if (id && listRef.current)
        for (const a of ancestors(listRef.current, id)) toggleExpanded(a.id, true);
      document.getElementById('notes-top')?.scrollIntoView({ block: 'start' });
    },
    [toggleExpanded]
  );
  useEffect(() => {
    const onOpen = () => {
      if (pendingOpen) setOpenId(pendingOpen);
      pendingOpen = null;
    };
    window.addEventListener('nova:open-note', onOpen);
    return () => window.removeEventListener('nova:open-note', onOpen);
  }, [setOpenId]);
  useEffect(() => {
    const how = navMode.current;
    navMode.current = 'push';
    const st = window.history.state ?? {};
    // Vue Notes cachée (enregistrement en cours sur un autre onglet) : l'historique appartient à l'autre vue.
    if (how === 'none' || st.view !== 'notes') return;
    if (validNoteId(st.note) === openId) return;
    const next = { ...st, view: 'notes', note: openId };
    const url = openId ? pageHref(openId) : window.location.pathname;
    if (how === 'push') window.history.pushState(next, '', url);
    else window.history.replaceState(next, '', url);
  }, [openId]);
  useEffect(() => {
    const onPop = (e: PopStateEvent) => {
      if (e.state?.view !== 'notes') return;
      setOpenId(validNoteId(e.state.note), 'none');
    };
    window.addEventListener('popstate', onPop);
    return () => window.removeEventListener('popstate', onPop);
  }, [setOpenId]);
  const [recording, setRecording] = useState<{ id: string; title: string } | null>(null);
  useEffect(() => onRecording?.(recording?.title ?? null), [recording, onRecording]);
  const [recordDialog, setRecordDialog] = useState(false);
  const [trashOpen, setTrashOpen] = useState(false);
  const [importing, setImporting] = useState(false);
  const [q, setQ] = useState('');
  const [hits, setHits] = useState<Hit[] | null>(null);
  const mdRef = useRef<HTMLInputElement | null>(null);
  // Dernière lecture de la liste en échec (Nova injoignable).
  const [unread, setUnread] = useState(false);

  const load = useCallback(async () => {
    try {
      const r = await call<{ notes: NoteMeta[]; stt: boolean }>('/notes');
      setList(r.notes);
      setStt(r.stt);
      setUnread(false);
    } catch (e) {
      // Pas une liste vide : « Ta première page » laisserait croire que les notes ont disparu.
      setUnread(true);
      toast.error(`Notes illisibles : ${(e as Error).message}`);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load, refresh]);

  // Une note en cours de traitement : la liste suit son avancement.
  const busy = list?.some((n) => ['queued', 'transcribing', 'writing'].includes(n.step));
  useEffect(() => {
    if (!busy) return;
    const t = setInterval(() => void load(), 4000);
    return () => clearInterval(t);
  }, [busy, load]);

  // Recherche dans tout le texte (backend), un peu après la dernière frappe.
  useEffect(() => {
    const needle = q.trim();
    if (!needle) {
      setHits(null);
      return;
    }
    // Une réponse arrivée après une nouvelle frappe (ou un champ vidé) est ignorée.
    let alive = true;
    const t = window.setTimeout(() => {
      call<{ hits: Hit[] }>(`/notes/search?q=${encodeURIComponent(needle)}`)
        .then((r) => alive && setHits(r.hits))
        .catch(() => alive && setHits([]));
    }, 220);
    return () => {
      alive = false;
      window.clearTimeout(t);
    };
  }, [q, refresh]);

  const all = useMemo(() => list ?? [], [list]);
  const kids = useMemo(() => childrenOf(all), [all]);
  const byId = useMemo(() => new Map(all.map((n) => [n.id, n])), [all]);
  const favorites = useMemo(() => all.filter((n) => n.favorite), [all]);
  const recent = useMemo(
    () => [...all].sort((a, b) => (b.updated ?? b.created) - (a.updated ?? a.created)).slice(0, 6),
    [all]
  );
  const subjects = useMemo(
    () => [...new Set(all.map((n) => n.subject).filter(Boolean))].sort(),
    [all]
  );

  const createPage = useCallback(
    async (parent: string | null, title = '', open = true, tpl?: Template) => {
      const meta = await call<NoteMeta>('/notes', {
        method: 'POST',
        body: JSON.stringify({
          source: 'texte',
          parent,
          title: title || tpl?.title || '',
          markdown: tpl?.body ?? '',
          icon: clipIcon(tpl?.icon ?? ''),
        }),
      });
      justCreated.add(meta.id);
      if (parent) toggleExpanded(parent, true);
      await load();
      if (open) setOpenId(meta.id);
      return meta;
    },
    [load, setOpenId, toggleExpanded]
  );

  const startRecording = async (title: string, subject: string, file: File | null) => {
    setRecordDialog(false);
    try {
      const meta = await call<{ id: string; title: string }>('/notes', {
        method: 'POST',
        body: JSON.stringify({ title, subject }),
      });
      if (!file) {
        setRecording({ id: meta.id, title: meta.title });
        return;
      }
      setImporting(true);
      const body = new FormData();
      body.append('file', file);
      try {
        await call(`/notes/${meta.id}/import`, { method: 'POST', body });
      } catch (e) {
        // Import refusé par Nova (fichier vide, trop gros) : la note créée pour lui ne reste pas vide. Réponse
        // perdue (réseau) : l'import a peut-être réussi, la note est gardée.
        if (refusedByNova(e))
          await call(`/notes/${meta.id}`, { method: 'DELETE' }).catch(() => null);
        throw e;
      }
      toast.success('Enregistrement importé : transcription lancée');
      setOpenId(meta.id);
    } catch (e) {
      toast.error(`Impossible : ${(e as Error).message}`);
    } finally {
      setImporting(false);
      void load();
    }
  };

  const importMarkdown = async (files: File[]) => {
    let last: string | null = null;
    for (const f of files) {
      if (f.size > 2_000_000) {
        toast.error(`« ${f.name} » dépasse 2 Mo`);
        continue;
      }
      try {
        const { title, body } = splitImported(await f.text(), f.name);
        const meta = await call<NoteMeta>('/notes', {
          method: 'POST',
          body: JSON.stringify({ source: 'texte', title, markdown: body }),
        });
        last = meta.id;
      } catch (e) {
        toast.error(`« ${f.name} » non importé : ${(e as Error).message}`);
      }
    }
    await load();
    if (last) {
      toast.success(files.length > 1 ? 'Pages importées' : 'Page importée');
      setOpenId(last);
    }
  };

  if (recording) {
    return (
      <Recorder
        noteId={recording.id}
        title={recording.title}
        onDone={() => {
          setOpenId(recording.id);
          setRecording(null);
          void load();
        }}
        onCancel={() => {
          setRecording(null);
          void load();
        }}
      />
    );
  }

  const newMenu = (compact: boolean) => (
    <GlassMenu
      align="end"
      // Écran bas (paysage) : la barre du haut est collée, le menu défile donc sur lui-même.
      className="max-h-[calc(100dvh-9.5rem)] overflow-y-auto overscroll-contain"
      label="Nouvelle page"
      trigger={(open, toggle) => (
        <button
          type="button"
          aria-haspopup="menu"
          aria-expanded={open}
          onClick={toggle}
          disabled={importing}
          className={cx(
            'bg-sys-blue-fill flex items-center gap-1.5 rounded-full font-semibold text-white disabled:opacity-50',
            compact ? 'h-8 px-3 text-[13px]' : 'h-10 px-4 text-[14px]'
          )}
        >
          {importing ? <Loader2 className="h-4 w-4 animate-spin" /> : <Plus className="h-4 w-4" />}
          Nouvelle
        </button>
      )}
    >
      {(close) => (
        <>
          <MenuLabel>Page</MenuLabel>
          {templates(new Date()).map((t) => (
            <MenuItem
              key={t.key}
              action
              icon={t.key === 'vide' ? FileText : undefined}
              label={`${t.icon ? `${t.icon}  ` : ''}${t.label}`}
              onClick={() => {
                close();
                void createPage(null, '', true, t).catch((e: Error) => toast.error(e.message));
              }}
            />
          ))}
          <MenuSeparator />
          <MenuItem
            action
            icon={Mic}
            tone="text-sys-red"
            label="Enregistrer un cours ou une réunion"
            hint={stt ? 'Transcrit et mis en notes par l’IA' : 'Transcription non installée'}
            onClick={() => {
              close();
              if (stt) setRecordDialog(true);
              else
                toast.error(
                  'La transcription n’est pas installée sur la machine maison (installateur avec --voice).'
                );
            }}
          />
          <MenuItem
            action
            icon={Upload}
            label="Importer des fichiers .md"
            onClick={() => {
              close();
              mdRef.current?.click();
            }}
          />
        </>
      )}
    </GlassMenu>
  );

  const searchBox = (
    <label className="bg-fill-3 flex h-10 items-center gap-2 rounded-full px-3.5 lg:h-9">
      <Search className="text-label-3 h-4 w-4 shrink-0" />
      <input
        type="search"
        value={q}
        onChange={(e) => setQ(e.target.value)}
        placeholder="Chercher dans les notes"
        aria-label="Chercher dans les notes"
        className="text-label text-body lg:text-footnote w-full bg-transparent outline-none"
      />
    </label>
  );

  const results =
    hits === null ? null : (
      <div className="space-y-1">
        <p className="text-label-2 text-footnote px-1 pb-1">
          {hits.length ? `${hits.length} résultat${hits.length > 1 ? 's' : ''}` : 'Aucun résultat'}
        </p>
        {hits.map((h) => {
          const n = byId.get(h.id);
          if (!n) return null;
          return (
            <button
              key={h.id}
              type="button"
              onClick={() => setOpenId(h.id)}
              className={cx(
                'flex w-full items-start gap-2.5 rounded-[12px] px-2 py-2 text-left hover:bg-white/[0.05]',
                openId === h.id && 'bg-white/[0.1]'
              )}
            >
              <span className="mt-0.5 flex w-5 shrink-0 justify-center">
                <PageIcon note={n} />
              </span>
              <span className="min-w-0 flex-1">
                <span className="text-label text-subhead lg:text-footnote block truncate font-medium">
                  {n.title}
                </span>
                {h.snippet && (
                  <span className="text-label-3 text-caption line-clamp-2 block">{h.snippet}</span>
                )}
              </span>
            </button>
          );
        })}
      </div>
    );

  const nav = (
    <div className="space-y-5">
      {results ?? (
        <>
          {favorites.length > 0 && (
            <section>
              <p className="text-label-2 text-caption mb-1 px-1 font-semibold">Favoris</p>
              <ul>
                {favorites.map((n) => (
                  <li key={n.id}>
                    <button
                      type="button"
                      onClick={() => setOpenId(n.id)}
                      className={cx(
                        'flex min-h-9 w-full items-center gap-2 rounded-[10px] px-2 text-left lg:min-h-8',
                        openId === n.id ? 'bg-white/[0.1]' : 'hover:bg-white/[0.05]'
                      )}
                    >
                      <span className="flex w-5 justify-center">
                        <PageIcon note={n} />
                      </span>
                      <span className="text-label text-subhead lg:text-footnote truncate">
                        {n.title}
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
            </section>
          )}
          <section>
            <div className="mb-1 flex items-center px-1">
              <p className="text-label-2 text-caption flex-1 font-semibold">Pages</p>
              <button
                type="button"
                onClick={() => void createPage(null).catch((e: Error) => toast.error(e.message))}
                aria-label="Nouvelle page"
                title="Nouvelle page"
                className="text-label-3 hover:text-label flex h-7 w-7 items-center justify-center rounded-md"
              >
                <Plus className="h-4 w-4" />
              </button>
            </div>
            {all.length ? (
              <PageTree
                kids={kids}
                parent={null}
                depth={0}
                openId={openId}
                expanded={expanded}
                onToggle={toggleExpanded}
                onOpen={setOpenId}
                onAdd={(p) => void createPage(p).catch((e: Error) => toast.error(e.message))}
              />
            ) : list === null ? null : (
              // Liste pas encore arrivée : rien, plutôt qu'un « aucune » qui serait faux une seconde plus tard.
              <p className="text-label-3 text-footnote px-1">Aucune page pour l’instant.</p>
            )}
          </section>
          <button
            type="button"
            onClick={() => setTrashOpen(true)}
            className="text-label-2 hover:text-label text-footnote flex items-center gap-2 px-1"
          >
            <Trash2 className="h-4 w-4" /> Corbeille
          </button>
        </>
      )}
    </div>
  );

  const home = (
    <div className="pb-10">
      <PageHeader
        title="Notes"
        subtitle="Tes pages en Markdown, et tes cours ou réunions mis en notes par l’IA"
        actions={newMenu(false)}
      />
      {list === null && unread ? (
        <p className="text-label-2 text-subhead">
          Tes notes sont sur la machine maison, qui ne répond pas. Elles s’afficheront dès qu’elle
          sera joignable.
        </p>
      ) : list === null ? (
        <p className="text-label-2 flex items-center gap-2" role="status">
          <Loader2 className="h-4 w-4 animate-spin" /> Lecture des notes…
        </p>
      ) : list.length === 0 ? (
        <div className="cell rounded-card px-5 py-8 text-center">
          <NotebookPen className="text-sys-blue mx-auto h-8 w-8" />
          <p className="text-label text-headline mt-3">Ta première page</p>
          <p className="text-label-2 text-subhead mx-auto mt-1 max-w-sm">
            Écris en Markdown, range tes pages les unes dans les autres, coche tes listes. Ou
            enregistre un cours : Nova le transcrit et te rend des notes propres. Tout reste sur ta
            machine et Nova les retrouve dans le chat.
          </p>
          <div className="mt-4 flex flex-wrap justify-center gap-2">
            <button
              type="button"
              onClick={() => void createPage(null).catch((e: Error) => toast.error(e.message))}
              className="bg-sys-blue-fill inline-flex h-11 items-center gap-2 rounded-full px-5 font-semibold text-white"
            >
              <Plus className="h-4 w-4" /> Nouvelle page
            </button>
            <button
              type="button"
              onClick={() => setRecordDialog(true)}
              disabled={!stt}
              className="bg-fill-3 text-label inline-flex h-11 items-center gap-2 rounded-full px-5 font-medium disabled:opacity-50"
            >
              <Mic className="text-sys-red h-4 w-4" /> Enregistrer
            </button>
          </div>
        </div>
      ) : (
        <>
          <div className="mb-5 lg:hidden">{searchBox}</div>
          <div className="lg:hidden">{nav}</div>
          <section className="hidden lg:block">
            <p className="text-label-2 text-footnote mb-2 font-semibold">Récentes</p>
            <div className="grid grid-cols-2 gap-3 xl:grid-cols-3">
              {recent.map((n) => (
                <button
                  key={n.id}
                  type="button"
                  onClick={() => setOpenId(n.id)}
                  className="cell rounded-card hover:bg-cell-hover flex h-32 flex-col items-start gap-1.5 p-3.5 text-left"
                >
                  <span className="text-[22px]">
                    <PageIcon note={n} className="h-5 w-5" />
                  </span>
                  <span className="text-label text-subhead line-clamp-1 font-semibold">
                    {n.title}
                  </span>
                  <span className="text-label-3 text-caption line-clamp-2">
                    {n.excerpt || dayLabel(n.updated ?? n.created)}
                  </span>
                </button>
              ))}
            </div>
            <p className="text-label-2 text-footnote mt-6 mb-2 font-semibold">
              Commencer avec un modèle
            </p>
            <div className="flex flex-wrap gap-2">
              {templates(new Date())
                .filter((t) => t.key !== 'vide')
                .map((t) => (
                  <button
                    key={t.key}
                    type="button"
                    onClick={() =>
                      void createPage(null, '', true, t).catch((e: Error) => toast.error(e.message))
                    }
                    className="bg-fill-3 text-label text-footnote inline-flex h-9 items-center gap-1.5 rounded-full px-3.5"
                  >
                    {t.icon} {t.label}
                  </button>
                ))}
            </div>
          </section>
        </>
      )}
    </div>
  );

  return (
    <div id="notes-top" className="lg:grid lg:grid-cols-[230px_minmax(0,1fr)] lg:gap-8">
      <aside className="hidden lg:block">
        <div className="sticky top-0 max-h-[calc(100dvh-3rem)] space-y-4 overflow-y-auto pr-1 pb-6">
          <div className="flex items-center gap-2">
            <p className="text-label text-headline flex-1 font-semibold">Notes</p>
            {newMenu(true)}
          </div>
          {searchBox}
          {nav}
        </div>
      </aside>
      <div className="mx-auto w-full max-w-3xl min-w-0">
        {openId ? (
          <PageSheet
            key={openId}
            id={openId}
            refresh={refresh}
            list={all}
            onOpen={setOpenId}
            onBack={() => {
              setOpenId(null);
              void load();
            }}
            onChanged={() => void load()}
            onCreate={(parent, title, open) => createPage(parent, title, open)}
            onMissing={() => {
              // Lien, rechargement ou retour arrière vers une page supprimée : l'accueil des notes, sans
              // entrée d'historique en plus (sinon le retour arrière y ramènerait).
              toast.info('Cette page n’existe plus (voir la corbeille)');
              setOpenId(null, 'replace');
              void load();
            }}
          />
        ) : (
          home
        )}
      </div>
      <input
        ref={mdRef}
        type="file"
        accept=".md,.markdown,.txt,text/markdown,text/plain"
        multiple
        className="hidden"
        onChange={(e) => {
          const files = Array.from(e.target.files ?? []);
          e.target.value = '';
          if (files.length) void importMarkdown(files);
        }}
      />
      {recordDialog && (
        <NewRecordingDialog
          subjects={subjects}
          onClose={() => setRecordDialog(false)}
          onStart={startRecording}
        />
      )}
      {trashOpen && (
        <TrashDialog
          onClose={() => setTrashOpen(false)}
          onRestored={(id) => {
            setTrashOpen(false);
            void load().then(() => setOpenId(id));
          }}
        />
      )}
    </div>
  );
}

/** Mémoïsée : ne se redessine pas à chaque morceau de réponse du chat. */
export const NotesView = memo(NotesViewInner);
