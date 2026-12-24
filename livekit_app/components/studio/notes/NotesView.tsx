'use client';

// Notes, façon Notion mais en Markdown et chez soi : des pages écrites à la main (sous-pages, favoris, icônes,
// liens entre pages, cases à cocher, modèles, corbeille), et des cours ou réunions enregistrés au micro (téléphone
// ou Mac), avec des photos du tableau, transcrits sur la machine maison puis mis en notes propres par l'IA
// (backend/notes.py). Tout vit dans la mémoire de Nova (« Prises de notes »), cherchable par Nova dans le chat.
import { memo, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { flushSync } from 'react-dom';
import dynamic from 'next/dynamic';
import {
  Camera,
  Check,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  Copy,
  CopyPlus,
  Download,
  Ellipsis,
  FileAudio,
  FilePlus,
  FileText,
  FolderInput,
  Hash,
  Home,
  ImagePlus,
  ListPlus,
  Loader2,
  Mic,
  PanelLeftClose,
  PanelLeftOpen,
  Pause,
  Play,
  Plus,
  RefreshCw,
  Search,
  Smile,
  Square,
  SquarePen,
  Star,
  Trash2,
  Upload,
} from 'lucide-react';
import { toast } from 'sonner';
import { Streamdown } from 'streamdown';
import { BarActions, PageHeader, TopBar, useTitlePassed } from '../PageHeader';
import { Sheet } from '../Sheet';
import { SwipeRow } from '../SwipeRow';
import { errorText, httpMessage } from '../http';
import { notesRehypePlugins } from '../safeMarkdown';
import {
  DialogButtons,
  GlassMenu,
  IconButton,
  MenuItem,
  MenuLabel,
  MenuSeparator,
  ModalDialog,
  SectionHeader,
  Segmented,
  afterModal,
  cx,
  isCoverEntry,
} from '../ui';
import { fold, shortDate, todoBucket, todoWhenLabel } from '../work/api';
import { macNow } from '../work/clock';
import { LinkChip, gotoConversation, gotoTodo } from '../work/links';
import { RECUR_LABELS, type Recur, parseWhen, stripWhen, whenInstant } from '../work/when';
import { NoteRow, type NoteStep } from './NoteRow';
import { PageCover } from './PageCover';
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

type Step = NoteStep;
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
  /** Image de couverture (fichier de la page), et sa partie visible, de 0 en haut à 100 en bas. */
  cover?: string;
  cover_y?: number;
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

/** « Aujourd’hui », « Hier », « 21 décembre » : sous le titre d'une page. */
function noteDate(ts: number): string {
  const d = new Date(ts * 1000);
  const now = new Date();
  const yesterday = new Date(now.getFullYear(), now.getMonth(), now.getDate() - 1);
  if (d.toDateString() === now.toDateString()) return 'Aujourd’hui';
  if (d.toDateString() === yesterday.toDateString()) return 'Hier';
  return d.toLocaleDateString('fr-FR', {
    day: 'numeric',
    month: 'long',
    ...(d.getFullYear() === now.getFullYear() ? {} : { year: 'numeric' }),
  });
}
/** « 24 min », « 1 h 05 », « 40 s ». */
function audioLength(s: number): string {
  const min = Math.round(s / 60);
  if (s < 60) return `${Math.max(1, Math.round(s))} s`;
  if (min < 60) return `${min} min`;
  return `${Math.floor(min / 60)} h${min % 60 ? ` ${String(min % 60).padStart(2, '0')}` : ''}`;
}

const STEP_LABEL: Record<Step, string> = {
  recording: 'Enregistrement',
  queued: 'En attente',
  transcribing: 'Transcription',
  writing: 'Rédaction des notes',
  done: 'Prête',
  error: 'Erreur',
};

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
  open,
  onOpen,
  onReduce,
  onHalt,
  onDone,
  onCancel,
}: {
  noteId: string;
  title: string;
  /** Feuille affichée ; réduite, l'enregistrement continue et une capsule la rouvre. */
  open: boolean;
  onOpen: () => void;
  onReduce: () => void;
  /** Le micro ne tourne plus sans qu'on l'ait demandé : à dire aussi dans les autres vues. */
  onHalt: () => void;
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
  // Micro coupé par le système (casque débranché, appel) : ce qui est enregistré peut encore être transcrit.
  const [cut, setCut] = useState(false);
  const ending = useRef(false);
  // Fini : la feuille se ferme d'abord si elle est ouverte (elle a pu être réduite puis rouverte pendant l'envoi).
  const [finished, setFinished] = useState<'done' | 'cancel' | null>(null);
  const closeRef = useRef<(() => void) | null>(null);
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
        // Arrêté sans qu'on l'ait demandé ; le dernier morceau est déjà parti dans la file.
        r.onstop = () => {
          if (cancelled || stopped.current || ending.current) return;
          pausedAt.current = pausedAt.current ?? Date.now();
          setCut(true);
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
    ending.current = true;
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
      setFinished('done');
    } catch (e) {
      setStopping(false);
      toast.error(`Enregistrement non terminé : ${(e as Error).message}`);
    }
  };

  const halted =
    error ?? (cut ? `Micro coupé : l'enregistrement s'est arrêté à ${clock(elapsed)}` : null);
  const on = useRef({ onOpen, onHalt, onDone, onCancel });
  on.current = { onOpen, onHalt, onDone, onCancel };
  const why = useRef(halted);
  why.current = halted;
  const stoppedAlone = halted !== null;
  useEffect(() => {
    if (!stoppedAlone) return;
    on.current.onHalt();
    // La feuille l'explique si les Notes sont à l'écran ; ailleurs, elle s'ouvrirait sans se voir.
    if (window.history.state?.view === 'notes') on.current.onOpen();
    else toast.error(why.current ?? '');
  }, [stoppedAlone]);
  useEffect(() => {
    if (!finished) return;
    if (open) closeRef.current?.();
    else if (finished === 'done') on.current.onDone();
    else on.current.onCancel();
  }, [finished, open]);
  // Réduite : le focus va à la capsule quand ce qui avait ouvert la feuille n'est plus là.
  const pill = useRef<HTMLButtonElement | null>(null);
  const wasOpen = useRef(open);
  useEffect(() => {
    if (!open && wasOpen.current && document.activeElement === document.body)
      pill.current?.focus({ preventScroll: true });
    wasOpen.current = open;
  }, [open]);

  if (!open && finished) return null;
  if (!open)
    return (
      <button
        type="button"
        onClick={onOpen}
        ref={pill}
        aria-label={`Enregistrement ${halted ? 'arrêté' : 'en cours'}, ${clock(elapsed)}. Ouvrir`}
        className="notes-mic fixed right-4 z-[18] flex h-14 items-center gap-2.5 rounded-full bg-[#d70015] px-5 text-[17px] font-semibold text-white tabular-nums shadow-lg lg:right-7"
      >
        <span
          aria-hidden
          className={cx(
            'h-2.5 w-2.5 rounded-full bg-white',
            !paused && !halted && 'animate-pulse motion-reduce:animate-none'
          )}
        />
        {halted ? 'Arrêté' : clock(elapsed)}
      </button>
    );
  return (
    <Sheet
      label={`Enregistrement : ${title}`}
      title={title}
      closeLabel="Réduire"
      closeIcon={ChevronDown}
      onClose={onReduce}
    >
      {(close) => {
        closeRef.current = () => close();
        return (
          <div className="flex flex-col items-center px-2 pt-5 pb-4 text-center">
            <p className="text-label text-[56px] leading-[64px] font-light tracking-tight tabular-nums">
              {clock(elapsed)}
            </p>
            <p className="text-label-2 text-subhead mt-1" role="status">
              {error
                ? ''
                : stopping
                  ? pending
                    ? `Envoi des derniers morceaux (${pending})… garde la page ouverte`
                    : 'Lancement de la transcription…'
                  : cut
                    ? halted
                    : paused
                      ? 'En pause'
                      : pending > 1
                        ? `Enregistrement en cours, ${pending} morceaux en attente d'envoi`
                        : 'Enregistrement en cours'}
              {photos ? `, ${photos} photo${photos > 1 ? 's' : ''}` : ''}
            </p>
            {error ? (
              <>
                <p role="alert" className="text-sys-red text-body mt-6 max-w-sm">
                  {error}
                </p>
                <button
                  type="button"
                  onClick={async () => {
                    // Rien d'enregistré (micro refusé, absent) : la note vide ne reste pas « en enregistrement ».
                    if (!seq.current)
                      await call(`/notes/${noteId}`, { method: 'DELETE' }).catch(() => null);
                    setFinished('cancel');
                  }}
                  className="bg-fill-2 text-label text-headline lg:text-subhead mt-6 flex h-[50px] items-center rounded-full px-8 font-semibold lg:h-10"
                >
                  {seq.current ? 'Fermer' : 'Annuler'}
                </button>
              </>
            ) : (
              <>
                <div className="my-9 flex h-[70px] items-center gap-1" aria-hidden>
                  {Array.from({ length: 24 }, (_, i) => (
                    <span
                      key={i}
                      className={cx('w-1 rounded-full', paused || cut ? 'bg-label-4' : 'bg-label')}
                      style={{
                        height: `${Math.max(6, (paused ? 0 : level) * 70 * (0.35 + 0.65 * Math.abs(Math.sin(i * 1.7 + elapsed))))}px`,
                      }}
                    />
                  ))}
                </div>
                <div className="flex items-center gap-9">
                  <button
                    type="button"
                    onClick={() => photoInput.current?.click()}
                    disabled={stopping}
                    className="bg-fill-2 text-label hover:bg-fill flex h-14 w-14 items-center justify-center rounded-full transition-colors disabled:opacity-40"
                    aria-label="Prendre une photo (tableau, diapo)"
                  >
                    <Camera className="h-6 w-6" aria-hidden />
                  </button>
                  <button
                    type="button"
                    onClick={() => void stop()}
                    disabled={stopping}
                    className="bg-sys-red flex h-[76px] w-[76px] items-center justify-center rounded-full text-white transition-transform active:scale-95 disabled:opacity-60"
                    aria-label="Terminer et transcrire"
                  >
                    {stopping ? (
                      <Loader2 className="h-7 w-7 animate-spin" aria-hidden />
                    ) : (
                      <Square className="h-6 w-6 fill-current" aria-hidden />
                    )}
                  </button>
                  <button
                    type="button"
                    onClick={togglePause}
                    disabled={stopping || cut}
                    className="bg-fill-2 text-label hover:bg-fill flex h-14 w-14 items-center justify-center rounded-full transition-colors disabled:opacity-40"
                    aria-label={paused ? 'Reprendre' : 'Pause'}
                  >
                    {paused ? (
                      <Play className="h-[22px] w-[22px] fill-current" aria-hidden />
                    ) : (
                      <Pause className="h-[22px] w-[22px] fill-current" aria-hidden />
                    )}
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
                <p className="text-label-2 text-footnote mt-9 max-w-xs">
                  Garde Nova ouvert. Le son va sur la machine maison par morceaux de 30 s, et repart
                  si le réseau coupe.
                </p>
              </>
            )}
          </div>
        );
      }}
    </Sheet>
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
    <ModalDialog back labelledBy="note-todo" onClose={onClose} closeLabel="Annuler">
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
                autoFocus={i === 0}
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
      <DialogButtons
        label={`Ajouter${count ? ` (${count})` : ''}`}
        disabled={!count}
        busy={busy}
        onCancel={onClose}
        onAction={async () => {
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
      />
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
                  'hit-44 relative flex h-[22px] w-[22px] shrink-0 items-center justify-center rounded-full border-2 transition-colors',
                  t.done ? 'bg-sys-green border-sys-green' : 'border-label-3 hover:border-label-2'
                )}
              >
                {t.done && <Check className="h-3 w-3 text-black" strokeWidth={3.5} />}
              </button>
              <button
                type="button"
                onClick={() => gotoTodo(t.id)}
                title="Ouvrir dans la Todo"
                className={cx(
                  'text-body lg:text-subhead min-w-0 flex-1 text-left',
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
                    !t.done && todoBucket(t) === 'retard' ? 'text-sys-red' : 'text-label-2'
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
            placeholder="Ajouter une tâche"
            aria-label="Nouvelle tâche liée à la page"
            className="text-label placeholder:text-label-3 text-body lg:text-subhead h-9 min-w-0 flex-1 bg-transparent outline-none"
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

/** En cours d'enregistrement ou de traitement, la supprimer perdrait la suite. */
const deletable = (n: NoteMeta) => n.step === 'done' || n.step === 'error';

/** Page et sous-pages mises à la corbeille : demandé d'abord, avec leur nombre. */
function DeletePageDialog({
  title,
  subpages,
  onCancel,
  onConfirm,
}: {
  title: string;
  subpages: number;
  onCancel: () => void;
  onConfirm: () => void;
}) {
  const n = subpages;
  const with_ = n === 0 ? '' : n === 1 ? ' et sa sous-page' : ` et ses ${n} sous-pages`;
  return (
    <ModalDialog back labelledBy="note-del" onClose={onCancel} closeLabel="Annuler">
      <h2 id="note-del" className="text-title3 font-semibold">
        Supprimer « {title} » ?
      </h2>
      <p className="text-label-2 text-subhead">
        La page{with_} part{n ? 'ent' : ''} dans la corbeille : tu peux {n ? 'les' : 'la'} restaurer
        pendant 30 jours.
      </p>
      <DialogButtons danger label="Supprimer" onCancel={onCancel} onAction={onConfirm} />
    </ModalDialog>
  );
}

function ListToggle({ shown, onClick }: { shown: boolean; onClick: () => void }) {
  const label = shown ? 'Replier la liste des pages' : 'Afficher la liste des pages';
  return (
    <button
      type="button"
      data-notes-list-toggle
      onClick={onClick}
      aria-label={label}
      title={label}
      className="text-label-2 hover:bg-fill-3 hover:text-label flex h-8 w-8 shrink-0 items-center justify-center rounded-[10px]"
    >
      {shown ? (
        <PanelLeftClose className="h-4 w-4" aria-hidden />
      ) : (
        <PanelLeftOpen className="h-4 w-4" aria-hidden />
      )}
    </button>
  );
}

const LIST_KEY = 'nova-notes-list';
/** Colonne des pages (grand écran) : repliée ou non, retenu sur cet appareil. */
function useListShown(): [boolean, (shown: boolean) => void] {
  const [shown, setShown] = useState(() => {
    try {
      return localStorage.getItem(LIST_KEY) !== '0';
    } catch {
      return true;
    }
  });
  const set = useCallback((on: boolean) => {
    setShown(on);
    try {
      localStorage.setItem(LIST_KEY, on ? '1' : '0');
    } catch {
      /* navigation privée : oublié au prochain chargement */
    }
    // Le bouton touché part avec la colonne (ou revient avec elle) : le focus va à celui qui le remplace.
    requestAnimationFrame(() =>
      Array.from(document.querySelectorAll<HTMLElement>('[data-notes-list-toggle]'))
        .find((el) => el.offsetParent !== null)
        ?.focus({ preventScroll: true })
    );
  }, []);
  return [shown, set];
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
  onDelete,
}: {
  kids: Kids;
  parent: string | null;
  depth: number;
  openId: string | null;
  expanded: Set<string>;
  onToggle: (id: string) => void;
  onOpen: (id: string) => void;
  onAdd: (parent: string) => void;
  onDelete: (note: NoteMeta, clicks: number) => void;
}) {
  const rows = kids.get(parent) ?? [];
  if (!rows.length) return null;
  return (
    <ul aria-label={depth ? undefined : 'Pages'}>
      {rows.map((n) => {
        const sub = kids.get(n.id)?.length ?? 0;
        const isOpen = expanded.has(n.id);
        return (
          <li key={n.id}>
            <div
              className={cx(
                'group flex items-center gap-1 rounded-[10px] pr-1',
                openId === n.id ? 'bg-white/[0.1]' : 'hover:bg-white/[0.05]'
              )}
              style={{ paddingLeft: depth * 14 }}
            >
              {sub ? (
                <button
                  type="button"
                  onClick={() => onToggle(n.id)}
                  aria-expanded={isOpen}
                  aria-label={`${isOpen ? 'Replier' : 'Déplier'} « ${n.title} »`}
                  className="text-label-3 flex h-8 w-6 shrink-0 items-center justify-center"
                >
                  <ChevronRight
                    className={cx('h-3.5 w-3.5 transition-transform', isOpen && 'rotate-90')}
                    aria-hidden
                  />
                </button>
              ) : (
                <span aria-hidden className="h-8 w-6 shrink-0" />
              )}
              <button
                type="button"
                onClick={() => onOpen(n.id)}
                aria-current={openId === n.id ? 'page' : undefined}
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
                      n.step === 'error'
                        ? 'bg-sys-red'
                        : 'bg-sys-blue animate-pulse motion-reduce:animate-none'
                    )}
                    aria-label={STEP_LABEL[n.step]}
                  />
                )}
              </button>
              {deletable(n) && (
                <button
                  type="button"
                  onClick={(e) => onDelete(n, e.detail)}
                  aria-label={`Supprimer « ${n.title} »`}
                  title="Mettre à la corbeille"
                  className="text-label-3 hover:text-sys-red flex h-7 w-7 shrink-0 items-center justify-center rounded-md opacity-0 group-focus-within:opacity-100 group-hover:opacity-100 [@media(pointer:coarse)]:hidden"
                >
                  <Trash2 className="h-3.5 w-3.5" aria-hidden />
                </button>
              )}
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
                onDelete={onDelete}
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
    <ModalDialog back labelledBy="note-move" onClose={onClose} closeLabel="Annuler">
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
    <ModalDialog back labelledBy="note-trash" onClose={onClose} closeLabel="Fermer">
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
                className="bg-fill-3 text-label text-footnote hit-44 relative h-8 rounded-full px-3 font-medium"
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
                className="text-sys-red hover:bg-fill-3 hit-44 relative flex h-8 w-8 items-center justify-center rounded-full"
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
          <DialogButtons
            danger
            label="Supprimer définitivement"
            onCancel={() => setPurging(null)}
            onAction={async () => {
              try {
                await call(`/notes/trash/${purging.id}`, { method: 'DELETE' });
                toast.success('Page supprimée définitivement');
              } catch (e) {
                toast.error((e as Error).message);
              }
              setPurging(null);
              void load();
            }}
          />
        </div>
      )}
      <div className="flex justify-end">
        <button
          type="button"
          autoFocus
          className="bg-fill-3 text-label text-footnote hit-44 relative h-9 rounded-full px-4 font-medium"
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
  flushRef,
  onDelete,
  onShowList,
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
  /** Dernières frappes enregistrées, avant que la liste ne mette cette page à la corbeille. */
  flushRef?: React.RefObject<(() => Promise<unknown>) | null>;
  /** Mise à la corbeille par la page elle-même (la liste s'occupe du reste). */
  onDelete: () => void;
  /** Colonne des pages repliée : bouton pour la rouvrir. */
  onShowList?: () => void;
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
  const [moving, setMoving] = useState(false);
  const [picking, setPicking] = useState(false);
  const coverInput = useRef<HTMLInputElement | null>(null);
  const { titleRef, barRef, passed } = useTitlePassed<HTMLDivElement>(
    note !== null && mode !== null
  );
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

  const back = <IconButton icon={ChevronLeft} label="Notes" onClick={onBack} />;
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
      <>
        <TopBar title="" leading={back} className="-mx-4 lg:hidden" />
        {onShowList && (
          <div className="mb-4 hidden items-center gap-1 lg:flex">
            <ListToggle shown={false} onClick={onShowList} />
            <button
              type="button"
              onClick={onBack}
              className="text-label-2 hover:text-label text-footnote"
            >
              Notes
            </button>
          </div>
        )}
        <p className="text-label-2 flex items-center gap-2 py-10" role="status">
          <Loader2 className="h-4 w-4 animate-spin" /> Ouverture de la page…
        </p>
      </>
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
    ...(note.photos.length ? [['photos', 'Photos']] : []),
  ] as [typeof tab, string][];
  const action =
    'bg-fill-3 hover:bg-fill-2 text-label text-footnote hit-44 relative inline-flex h-9 items-center gap-1.5 rounded-full px-3.5 font-medium disabled:opacity-50';
  const hint =
    'text-label-2 hover:bg-fill-3 hover:text-label text-footnote -ml-0.5 flex h-7 items-center gap-1.5 rounded-[8px] px-1.5';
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

  if (flushRef) flushRef.current = freshMarkdown;

  /** Image de couverture envoyée ; « Annuler » remet celle d'avant. */
  const setCover = (file: File) =>
    void run('cover', async () => {
      const before = { cover: note.cover ?? '', cover_y: note.cover_y ?? 50 };
      const body = new FormData();
      body.append('file', file);
      await call(`/notes/${id}/cover`, { method: 'POST', body });
      await load();
      if (before.cover) undoCover('Couverture changée', before);
    });
  const undoCover = (said: string, before: { cover: string; cover_y: number }) =>
    toast.success(said, {
      action: {
        label: 'Annuler',
        onClick: () => void patch(before).catch((e: Error) => toast.error(e.message)),
      },
    });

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
      className="text-label [&_a]:text-sys-blue [&_code]:bg-fill-3 [&_blockquote]:border-sys-blue/60 [&_strong]:text-label [&_input[type=checkbox]]:accent-sys-blue [&_li:has(>input:checked)]:text-label-3 mt-2 max-w-none text-[16px] leading-relaxed [overflow-wrap:anywhere] lg:text-[15px] [&_:is(h1,h2,h3)]:mt-6 [&_:is(h1,h2,h3)]:mb-2 [&_:is(h1,h2,h3)]:font-semibold [&_:is(h1,h2,h3):first-child]:mt-0 [&_blockquote]:border-l-2 [&_blockquote]:pl-3 [&_code]:rounded-md [&_code]:px-1 [&_h1]:text-[24px] [&_h2]:text-[20px] [&_h3]:text-[17px] [&_img]:my-3 [&_img]:max-h-[60vh] [&_img]:rounded-[14px] [&_input[type=checkbox]]:h-4 [&_input[type=checkbox]]:w-4 [&_input[type=checkbox]]:align-[-2px] [&_li_ol]:pl-5 [&_li_ul]:pl-5"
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

  // Première couverture en route : dit par le bouton du menu, visible partout.
  const sendingCover = busy === 'cover' && !note.cover;
  // Étoile et menu : dans la barre du haut au téléphone, au bout du chemin sur grand écran.
  const pageActions = (
    <BarActions>
      <button
        type="button"
        onClick={() => void run('fav', () => patch({ favorite: !meta?.favorite }))}
        aria-pressed={Boolean(meta?.favorite)}
        aria-label={meta?.favorite ? 'Retirer des favoris' : 'Ajouter aux favoris'}
        title={meta?.favorite ? 'Retirer des favoris' : 'Ajouter aux favoris'}
        className="hit-44 relative flex h-10 w-10 items-center justify-center rounded-full hover:bg-white/[0.08] lg:h-9 lg:w-9"
      >
        <Star
          aria-hidden
          className={cx(
            'h-[18px] w-[18px] lg:h-4 lg:w-4',
            meta?.favorite ? 'fill-sys-yellow text-sys-yellow' : 'text-label'
          )}
        />
      </button>
      <GlassMenu
        align="end"
        label="Actions de la page"
        // Écran bas (paysage) : la barre du haut est collée, le menu défile donc sur lui-même.
        className="max-h-[calc(100dvh-9.5rem)] w-72 overflow-y-auto overscroll-contain"
        trigger={(open, toggle) => (
          <IconButton
            bare
            icon={sendingCover ? Loader2 : Ellipsis}
            spin={sendingCover}
            label="Actions de la page"
            popup="menu"
            expanded={open}
            onClick={toggle}
          />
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
            <MenuItem
              action
              icon={Smile}
              label="Changer l’icône"
              onClick={() => {
                close();
                setPicking(true);
              }}
            />
            {!note.cover && !sendingCover && (
              <MenuItem
                action
                icon={ImagePlus}
                label="Ajouter une couverture"
                onClick={() => {
                  close();
                  coverInput.current?.click();
                }}
              />
            )}
            {tab === 'notes' && canEdit && (
              <MenuItem
                action
                icon={mode === 'page' ? Hash : FileText}
                label={mode === 'page' ? 'Écrire en Markdown' : 'Revenir à la mise en page'}
                onClick={() => {
                  close();
                  setModeSaved(mode === 'page' ? 'markdown' : 'page');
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
            {/* Enregistrée ici en ce moment : la supprimer couperait le micro et perdrait la suite. */}
            {!working && !recordingHere && (
              <>
                <MenuSeparator />
                <MenuItem
                  action
                  icon={Trash2}
                  tone="text-sys-red"
                  label="Supprimer"
                  onClick={() => {
                    close();
                    onDelete();
                  }}
                />
              </>
            )}
          </>
        )}
      </GlassMenu>
    </BarActions>
  );

  return (
    <div ref={barRef} className="contents">
      <TopBar
        title={note.title}
        titleShown={passed}
        solid={passed}
        leading={back}
        actions={pageActions}
        className="sticky top-0 z-[15] -mx-4 lg:hidden"
      />
      <h1 className="sr-only">Page de notes</h1>
      <div className="pb-10">
        <nav
          aria-label="Chemin"
          className={cx(
            // Au-dessus de la barre d'outils collée : le menu « … » descend dessus.
            'text-label-2 text-footnote mb-2 min-w-0 items-center gap-1 lg:relative lg:z-20 lg:mb-4 lg:flex',
            trail.length ? 'flex' : 'hidden'
          )}
        >
          {onShowList && (
            <span className="mr-1 hidden lg:block">
              <ListToggle shown={false} onClick={onShowList} />
            </span>
          )}
          <button
            type="button"
            onClick={onBack}
            className="hover:text-label hidden shrink-0 lg:inline"
          >
            Notes
          </button>
          {trail.map((p, i) => (
            <span key={p.id} className="flex min-w-0 items-center gap-1">
              <ChevronRight
                className={cx('text-label-4 h-3 w-3 shrink-0', i === 0 && 'hidden lg:block')}
                aria-hidden
              />
              <button
                type="button"
                onClick={() => onOpen(p.id)}
                className="hover:text-label hit-44 relative min-w-0"
              >
                <span className="block truncate">
                  {p.icon ? `${p.icon} ` : ''}
                  {p.title}
                </span>
              </button>
            </span>
          ))}
          <span className="flex-1" />
          <span className="hidden lg:block">{pageActions}</span>
        </nav>

        <input
          ref={coverInput}
          type="file"
          accept="image/jpeg,image/png,image/webp,image/gif"
          aria-label="Image de couverture"
          className="hidden"
          onChange={(e) => {
            const file = e.target.files?.[0];
            e.target.value = '';
            if (file) setCover(file);
          }}
        />
        {note.cover ? (
          <PageCover
            src={`${API}/notes/${id}/files/${note.cover}`}
            y={note.cover_y ?? 50}
            busy={busy === 'cover'}
            onChange={() => coverInput.current?.click()}
            onMove={(y) => run('cover', () => patch({ cover_y: y }))}
            onRemove={() =>
              void run('cover', async () => {
                const before = { cover: note.cover ?? '', cover_y: note.cover_y ?? 50 };
                await patch({ cover: '' });
                undoCover('Couverture retirée', before);
              })
            }
          />
        ) : null}

        <div className="group/title">
          {/* Comme dans Notion : au survol du titre (toujours là sur une page neuve ou sans souris). */}
          <div
            className={cx(
              'mb-1 hidden h-7 items-center gap-1 transition-opacity lg:flex',
              !fresh &&
                '[@media(hover:hover)]:opacity-0 [@media(hover:hover)]:group-focus-within/title:opacity-100 [@media(hover:hover)]:group-hover/title:opacity-100'
            )}
          >
            {!note.icon && (
              <button type="button" onClick={() => setPicking(true)} className={hint}>
                <Smile className="h-3.5 w-3.5" aria-hidden /> Ajouter une icône
              </button>
            )}
            {!note.cover && (
              <button
                type="button"
                disabled={busy === 'cover'}
                onClick={() => coverInput.current?.click()}
                className={hint}
              >
                {busy === 'cover' ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden />
                ) : (
                  <ImagePlus className="h-3.5 w-3.5" aria-hidden />
                )}{' '}
                Ajouter une couverture
              </button>
            )}
          </div>
          <div ref={titleRef} className="flex items-center gap-2">
            {note.icon && (
              <button
                type="button"
                onClick={() => setPicking(true)}
                aria-label="Changer l’icône"
                title="Changer l’icône"
                className="hover:bg-fill-3 hit-44 relative -ml-1 flex h-10 w-10 shrink-0 items-center justify-center rounded-[12px] text-[28px]"
              >
                {note.icon}
              </button>
            )}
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
              className="text-label text-title1 placeholder:text-label-3 min-w-0 flex-1 bg-transparent font-bold tracking-tight outline-none"
            />
          </div>
        </div>

        <div className="text-label-2 text-footnote mt-1 flex flex-wrap items-center gap-x-1.5 gap-y-1">
          <span>
            {noteDate(note.created)}
            {note.duration_s ? `, ${audioLength(note.duration_s)} d’audio` : ''}
            {tasks.total > 0 &&
              `, ${tasks.done} tâche${tasks.done > 1 ? 's' : ''} sur ${tasks.total}`}
          </span>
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
              className="bg-fill-3 text-label placeholder:text-label-3 h-7 w-36 rounded-full px-3 text-[16px] outline-none lg:h-6 lg:text-[13px]"
            />
          )}
          {/* Dit seulement ce qui ne va pas : l'enregistrement se fait tout seul. */}
          <span className="text-sys-red" aria-live="polite">
            {saveState === 'error' ? 'Non enregistrée' : ''}
          </span>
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
                  note.step !== 'transcribing' && 'animate-pulse motion-reduce:animate-none'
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
                <button type="button" className={cx(action, 'text-sys-red')} onClick={onDelete}>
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
              <button type="button" className={cx(action, 'text-sys-red')} onClick={onDelete}>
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
            {/* Une note enregistrée seulement : une page écrite n'a que son texte. */}
            {!written && (
              <Segmented
                label="Contenu de la note"
                value={tab}
                onChange={setTab}
                options={tabs.map(([id, label]) => ({ id, label }))}
                stretch
                className="mt-4 mb-2 lg:w-fit"
              />
            )}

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

        {children.length > 0 && (
          <section className="mt-8">
            <SectionHeader
              aside={
                <button
                  type="button"
                  onClick={() =>
                    void onCreate(id, '', true).catch((e: Error) => toast.error(e.message))
                  }
                  className="text-sys-blue text-footnote hit-44 relative"
                >
                  Ajouter
                </button>
              }
            >
              <span className="text-label-2 text-footnote font-semibold">Sous-pages</span>
            </SectionHeader>
            <ul className="cell rounded-card divide-inset overflow-hidden">
              {children.map((c) => (
                <li key={c.id}>
                  <NoteRow
                    note={c}
                    pages={kids.get(c.id)?.length ?? 0}
                    onOpen={() => onOpen(c.id)}
                  />
                </li>
              ))}
            </ul>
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
        {picking && (
          <ModalDialog
            back
            labelledBy="note-icon"
            onClose={() => setPicking(false)}
            closeLabel="Annuler"
          >
            <h2 id="note-icon" className="text-title3 font-semibold">
              Icône de la page
            </h2>
            <div className="grid grid-cols-8 gap-1">
              {ICONS.map((ic, i) => (
                <button
                  key={ic}
                  type="button"
                  autoFocus={note.icon && ICONS.includes(note.icon) ? note.icon === ic : i === 0}
                  aria-label={ic}
                  aria-pressed={note.icon === ic}
                  onClick={() => {
                    setPicking(false);
                    void run('icon', () => patch({ icon: clipIcon(ic) }));
                  }}
                  className={cx(
                    'hover:bg-fill-3 flex aspect-square items-center justify-center rounded-[10px] text-[24px] lg:text-[20px]',
                    note.icon === ic && 'bg-fill-2'
                  )}
                >
                  {ic}
                </button>
              ))}
            </div>
            {note.icon && (
              <button
                type="button"
                onClick={() => {
                  setPicking(false);
                  void run('icon', () => patch({ icon: '' }));
                }}
                className="text-sys-red text-body lg:text-subhead mx-auto flex min-h-11 items-center px-4"
              >
                Retirer l’icône
              </button>
            )}
          </ModalDialog>
        )}
      </div>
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
  onStart: (title: string, subject: string) => void;
}) {
  const [title, setTitle] = useState('');
  const [subject, setSubject] = useState('');
  const field =
    'bg-fill-3 text-label text-callout w-full rounded-[12px] px-3 py-2.5 outline-none focus:ring-2 focus:ring-sys-blue/50';
  return (
    <ModalDialog back labelledBy="new-note" onClose={onClose} closeLabel="Annuler">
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
      <button
        type="button"
        className="text-headline flex h-[50px] w-full items-center justify-center gap-2 rounded-full bg-[#d70015] font-semibold text-white lg:h-11"
        onClick={() => onStart(title, subject)}
      >
        <Mic className="h-5 w-5" aria-hidden /> Enregistrer au micro
      </button>
      <p className="text-label-2 text-footnote">
        La transcription se fait sur la machine maison. Seul le texte part à Claude pour la
        rédaction, ou rien si les notes sont réglées sur l’IA locale.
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
  shown,
  onRecording,
}: {
  refresh: number;
  /** Vue à l'écran ; pendant un enregistrement, elle reste montée, cachée derrière une autre. */
  shown: boolean;
  /** Titre de l'enregistrement en cours (null sinon) : le Studio garde la vue montée et montre une pastille. */
  onRecording?: (title: string | null, halted: boolean) => void;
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
  const openIdRef = useRef(openId);
  openIdRef.current = openId;
  // Recherche : derrière la loupe au téléphone, toujours là sur grand écran.
  const [searching, setSearching] = useState(false);
  const [q, setQ] = useState('');
  const [hits, setHits] = useState<Hit[] | null>(null);
  const setOpenId = useCallback(
    (id: string | null, how: 'push' | 'replace' | 'none' = 'push') => {
      // Une page s'ouvre (résultat, arbre, nouvelle page, lien) : la recherche se referme, elle la cacherait.
      if (id) {
        setSearching(false);
        setQ('');
        setHits(null);
      }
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
    // Sans la marque d'une feuille ou d'une fenêtre : en se refermant, elle déferait la page qui vient de s'ouvrir.
    const next = { view: 'notes', note: openId };
    const url = openId ? pageHref(openId) : window.location.pathname;
    if (how === 'push' && !isCoverEntry(st)) window.history.pushState(next, '', url);
    else window.history.replaceState(next, '', url);
  }, [openId]);
  useEffect(() => {
    const onPop = (e: PopStateEvent) => {
      if (e.state?.view !== 'notes') return;
      // Même page (une feuille ou un menu refermés) : rien à rouvrir, la lecture reste où elle en est.
      const id = validNoteId(e.state.note);
      if (id !== openIdRef.current) setOpenId(id, 'none');
    };
    window.addEventListener('popstate', onPop);
    return () => window.removeEventListener('popstate', onPop);
  }, [setOpenId]);
  const [recording, setRecording] = useState<{ id: string; title: string } | null>(null);
  const [halted, setHalted] = useState(false);
  useEffect(
    () => onRecording?.(recording?.title ?? null, halted),
    [recording, halted, onRecording]
  );
  // Création de la note en route : un second toucher lancerait un second enregistrement, qui couperait le premier.
  const [starting, setStarting] = useState(false);
  const startingRef = useRef(false);
  // Feuille de l'enregistrement : réduite, il continue.
  const [recorderOpen, setRecorderOpen] = useState(true);
  // Revenu d'une autre vue pendant un enregistrement : l'entrée d'historique ne dit pas quelle page est ouverte, et
  // refermer une feuille ou une fenêtre la fermerait avec elle.
  const syncEntry = useCallback(() => {
    const st = window.history.state;
    const id = openIdRef.current;
    if (st?.view === 'notes' && validNoteId(st.note) !== id)
      window.history.replaceState(
        { ...st, note: id },
        '',
        id ? pageHref(id) : window.location.pathname
      );
  }, []);
  // Au retour seulement : à l'ouverture, l'adresse demandée s'inscrit d'elle-même.
  const wasShown = useRef(shown);
  useEffect(() => {
    // Après la lecture de l'historique : revenu par Retour, c'est l'entrée qui dit la page, pas l'inverse.
    if (shown && !wasShown.current) setTimeout(syncEntry, 0);
    wasShown.current = shown;
  }, [shown, syncEntry]);
  const showRecorder = useCallback(() => {
    syncEntry();
    setRecorderOpen(true);
  }, [syncEntry]);
  useEffect(() => {
    const show = () => showRecorder();
    window.addEventListener('nova:recorder', show);
    return () => window.removeEventListener('nova:recorder', show);
  }, [showRecorder]);
  const [listShown, setListShown] = useListShown();
  // Page à mettre à la corbeille, avec ses sous-pages : demandé d'abord.
  const [deleting, setDeleting] = useState<NoteMeta | null>(null);
  const flushPage = useRef<(() => Promise<unknown>) | null>(null);
  const [recordDialog, setRecordDialog] = useState(false);
  const [trashOpen, setTrashOpen] = useState(false);
  const [importing, setImporting] = useState(false);
  const [trashCount, setTrashCount] = useState(0);
  const searchRef = useRef<HTMLInputElement | null>(null);
  const mdRef = useRef<HTMLInputElement | null>(null);
  // Dernière lecture de la liste en échec (Nova injoignable).
  const [unread, setUnread] = useState(false);

  const load = useCallback(async () => {
    try {
      const r = await call<{ notes: NoteMeta[]; stt: boolean }>('/notes');
      setList(r.notes);
      setStt(r.stt);
      setUnread(false);
      // « Corbeille, 3 » : sans importance si la lecture rate.
      call<{ pages: unknown[] }>('/notes/trash')
        .then((t) => setTrashCount(t.pages.length))
        .catch(() => undefined);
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
  const byDate = useMemo(
    () => [...all].sort((a, b) => (b.updated ?? b.created) - (a.updated ?? a.created)),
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
    if (!file) {
      if (startingRef.current || recording) return;
      startingRef.current = true;
      setStarting(true);
    }
    try {
      const meta = await call<{ id: string; title: string }>('/notes', {
        method: 'POST',
        body: JSON.stringify({ title, subject }),
      });
      if (!file) {
        setHalted(false);
        setRecorderOpen(true);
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
      if (!file) {
        startingRef.current = false;
        setStarting(false);
      }
      setImporting(false);
      void load();
    }
  };

  /** Import du menu : un son est transcrit, un texte devient une page. */
  const importFiles = async (files: File[]) => {
    const sound = files.filter(
      (f) =>
        /^(audio|video)\//.test(f.type) ||
        /\.(m4a|mp3|wav|ogg|opus|webm|aac|flac|mp4|mov)$/i.test(f.name)
    );
    const text = files.filter((f) => !sound.includes(f));
    if (sound.length && !stt) sayNoStt();
    else for (const f of sound) await startRecording(f.name.replace(/\.[^.]+$/, ''), '', f);
    if (text.length) await importMarkdown(text);
  };
  const sayNoStt = () =>
    toast.error(
      'La transcription n’est pas installée sur la machine maison (installateur avec --voice).'
    );
  const record = () => {
    if (recording) showRecorder();
    else if (!stt) sayNoStt();
    else if (!startingRef.current) setRecordDialog(true);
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

  const openSearch = () => {
    // Rendu tout de suite : iOS n'ouvre le clavier que si le champ prend le focus dans le geste même.
    flushSync(() => setSearching(true));
    searchRef.current?.focus();
  };
  const closeSearch = () => {
    setSearching(false);
    setQ('');
  };
  const newPage = (tpl?: Template) =>
    void createPage(null, '', true, tpl).catch((e: Error) => toast.error(e.message));

  const newMenu = (
    <GlassMenu
      align="end"
      // Écran bas (paysage) : la barre du haut est collée, le menu défile donc sur lui-même.
      className="max-h-[calc(100dvh-9.5rem)] w-72 overflow-y-auto overscroll-contain lg:w-60"
      label="Nouvelle page"
      trigger={(open, toggle) => (
        <IconButton
          bare
          icon={importing ? Loader2 : SquarePen}
          spin={importing}
          label="Nouvelle page"
          popup="menu"
          expanded={open}
          onClick={() => !importing && toggle()}
        />
      )}
    >
      {(close) => (
        <>
          <MenuItem
            action
            icon={FileText}
            label="Page vide"
            onClick={() => {
              close();
              newPage(templates(new Date()).find((t) => t.key === 'vide'));
            }}
          />
          <MenuLabel>Modèles</MenuLabel>
          {templates(new Date())
            .filter((t) => t.key !== 'vide')
            .map((t) => (
              <MenuItem
                key={t.key}
                action
                label={t.label}
                onClick={() => {
                  close();
                  newPage(t);
                }}
              />
            ))}
          <MenuSeparator />
          <MenuItem
            action
            icon={Upload}
            label="Importer du texte ou un son"
            onClick={() => {
              close();
              mdRef.current?.click();
            }}
          />
        </>
      )}
    </GlassMenu>
  );

  /** À la corbeille, avec « Annuler ». Ouverte (elle ou une de ses sous-pages), on revient à sa page parente. */
  const removing = useRef(new Set<string>());
  const removePage = async (n: NoteMeta) => {
    if (removing.current.has(n.id)) return;
    removing.current.add(n.id);
    const open = openIdRef.current;
    const wasOpen = open !== null && descendantIds(kids, n.id).has(open);
    try {
      // Ses dernières frappes d'abord : envoyées après, elles seraient refusées. Pas enregistrées (modifiée sur un
      // autre appareil), la page reste : « Annuler » ne les rendrait pas.
      if (wasOpen) await flushPage.current?.();
      await call(`/notes/${n.id}`, { method: 'DELETE' });
    } catch (e) {
      removing.current.delete(n.id);
      toast.error(`Page non supprimée : ${(e as Error).message}`);
      return;
    }
    if (wasOpen && openIdRef.current === open) setOpenId(n.parent, 'replace');
    void load().finally(() => removing.current.delete(n.id));
    toast.success('Page mise à la corbeille', {
      action: {
        label: 'Annuler',
        onClick: () =>
          void call(`/notes/trash/${n.id}/restore`, { method: 'POST' })
            .then(() => load())
            .then(() => wasOpen && setOpenId(open))
            .catch((e: Error) => toast.error(e.message)),
      },
    });
  };
  /** Une page seule part aussitôt (« Annuler » la rend) ; avec des sous-pages, on demande. */
  const askRemove = (n: NoteMeta, clicks = 0) => {
    // Second clic d'un double clic : la ligne suivante a pu prendre la place de celle-ci sous le pointeur.
    if (clicks > 1) return;
    if (kids.get(n.id)?.length) setDeleting(n);
    else void removePage(n);
  };

  const searchBox = (phone: boolean) => (
    <label className="bg-fill-3 focus-within:ring-sys-blue/60 flex h-11 min-w-0 flex-1 items-center gap-2 rounded-full px-3.5 focus-within:ring-2 lg:h-9">
      <Search className="text-label-3 h-4 w-4 shrink-0" aria-hidden />
      <input
        ref={phone ? searchRef : undefined}
        type="search"
        value={q}
        onChange={(e) => setQ(e.target.value)}
        onKeyDown={(e) => e.key === 'Escape' && closeSearch()}
        placeholder={phone ? 'Chercher dans les notes' : 'Chercher'}
        aria-label="Chercher dans les notes"
        className="text-label placeholder:text-label-3 w-full min-w-0 appearance-none bg-transparent text-[16px] outline-none lg:text-[13px] [&::-webkit-search-cancel-button]:hidden"
      />
    </label>
  );

  const noteRow = (n: NoteMeta, text?: string) => (
    <NoteRow
      note={n}
      pages={kids.get(n.id)?.length ?? 0}
      text={text}
      onOpen={() => setOpenId(n.id)}
    />
  );
  const rows = (items: NoteMeta[], text?: (n: NoteMeta) => string | undefined) => (
    <ul className="cell rounded-card divide-inset overflow-hidden [&>li+li]:before:z-10">
      {items.map((n) => (
        <li key={n.id} className="group relative">
          {deletable(n) ? (
            <>
              <SwipeRow
                label={`Supprimer « ${n.title} »`}
                onDelete={() => askRemove(n)}
                className="cell"
              >
                {noteRow(n, text?.(n))}
              </SwipeRow>
              {/* À la souris : la corbeille au survol. Au doigt, la ligne se balaie. */}
              <button
                type="button"
                onClick={(e) => askRemove(n, e.detail)}
                aria-label={`Supprimer « ${n.title} »`}
                title="Mettre à la corbeille"
                className="cell text-label-2 hover:text-sys-red absolute top-1/2 right-3 hidden h-8 w-8 -translate-y-1/2 items-center justify-center rounded-full opacity-0 transition-opacity group-hover:opacity-100 focus-visible:opacity-100 [@media(hover:hover)_and_(pointer:fine)]:flex"
              >
                <Trash2 className="h-4 w-4" aria-hidden />
              </button>
            </>
          ) : (
            noteRow(n, text?.(n))
          )}
        </li>
      ))}
    </ul>
  );
  const heading = (text: string) => (
    <SectionHeader>
      <span className="text-footnote lg:text-caption">{text}</span>
    </SectionHeader>
  );

  const found = (hits ?? []).flatMap((h) => byId.get(h.id) ?? []);
  const said =
    hits !== null &&
    (found.length
      ? `Recherche, pages trouvées : ${found.length}`
      : 'Recherche, aucune page trouvée');
  const results = hits !== null && (
    <section aria-label="Résultats">
      {heading(
        found.length ? `${found.length} résultat${found.length > 1 ? 's' : ''}` : 'Aucun résultat'
      )}
      {found.length > 0 && rows(found, (n) => hits.find((h) => h.id === n.id)?.snippet)}
    </section>
  );

  const trashRow = trashCount > 0 && (
    <div className="cell rounded-card overflow-hidden">
      <button
        type="button"
        onClick={() => setTrashOpen(true)}
        className="cell-press hover:bg-cell-hover flex min-h-11 w-full items-center gap-3 px-4 text-left transition-colors"
      >
        <Trash2 className="text-label-2 h-[18px] w-[18px]" aria-hidden />
        <span className="text-label text-body flex-1">Corbeille</span>
        <span className="text-label-2 text-body tabular-nums">{trashCount}</span>
        <ChevronRight className="text-label-4 h-4 w-4" aria-hidden />
      </button>
    </div>
  );

  // Barre latérale (grand écran) : favoris et arbre des pages.
  const nav = (
    <div className="space-y-5">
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
                    'text-label text-footnote block min-h-8 w-full truncate rounded-[10px] px-2 text-left',
                    openId === n.id ? 'bg-white/[0.14]' : 'hover:bg-white/[0.06]'
                  )}
                >
                  {n.icon ? `${n.icon} ` : ''}
                  {n.title}
                </button>
              </li>
            ))}
          </ul>
        </section>
      )}
      {all.length > 0 && (
        <section>
          <p className="text-label-2 text-caption mb-1 px-1 font-semibold">Pages</p>
          <PageTree
            kids={kids}
            parent={null}
            depth={0}
            openId={openId}
            expanded={expanded}
            onToggle={toggleExpanded}
            onOpen={setOpenId}
            onAdd={(p) => void createPage(p).catch((e: Error) => toast.error(e.message))}
            onDelete={askRemove}
          />
        </section>
      )}
      {trashCount > 0 && (
        <button
          type="button"
          onClick={() => setTrashOpen(true)}
          className="text-label-2 hover:text-label text-footnote flex items-center gap-2 px-1"
        >
          <Trash2 className="h-4 w-4" aria-hidden /> Corbeille
        </button>
      )}
    </div>
  );

  const roots = byDate.filter((n) => n.parent === null && !n.favorite);
  const favoritesByDate = byDate.filter((n) => n.favorite);
  const home = (
    <div className="contents">
      <PageHeader
        title="Notes"
        actions={
          <div className={cx('flex items-center gap-2', listShown && 'lg:hidden')}>
            {!listShown && (
              <span className="hidden lg:block">
                <ListToggle shown={false} onClick={() => setListShown(true)} />
              </span>
            )}
            <BarActions>
              {!listShown && (
                <span className="hidden lg:block">
                  <IconButton
                    bare
                    icon={starting ? Loader2 : Mic}
                    spin={starting}
                    label="Enregistrer un cours ou une réunion"
                    className="text-sys-red!"
                    onClick={record}
                  />
                </span>
              )}
              <IconButton
                bare
                icon={Search}
                label="Chercher dans les notes"
                pressed={searching}
                onClick={() => (searching ? closeSearch() : openSearch())}
              />
              {newMenu}
            </BarActions>
          </div>
        }
      />
      {searching && (
        <div className={cx('mb-6 flex', listShown && 'lg:hidden')}>{searchBox(true)}</div>
      )}
      {/* Au téléphone, de quoi lire la dernière ligne au-dessus du bouton du micro. */}
      <div className="space-y-6 pb-20 lg:pb-10">
        {list === null && unread ? (
          <p className="text-label-2 text-subhead">
            Tes notes sont sur la machine maison, qui ne répond pas. Elles s’afficheront dès qu’elle
            sera joignable.
          </p>
        ) : list === null ? (
          <p className="text-label-2 flex items-center gap-2" role="status">
            <Loader2 className="h-4 w-4 animate-spin" /> Lecture des notes…
          </p>
        ) : results ? (
          results
        ) : (
          <>
            {list.length === 0 && (
              <div className="px-5 py-14 text-center">
                <p className="text-label text-title3 font-semibold">Ta première page</p>
                <p className="text-label-2 text-subhead mx-auto mt-2 max-w-sm">
                  Écris-la, ou enregistre un cours ou une réunion : Nova le transcrit et te rend des
                  notes propres. Tout reste sur ta machine.
                </p>
                <button
                  type="button"
                  onClick={() => newPage()}
                  className="bg-sys-blue-fill text-headline lg:text-subhead mt-6 inline-flex h-[50px] items-center rounded-full px-6 font-semibold text-white lg:h-10"
                >
                  Écrire une page
                </button>
              </div>
            )}
            {favoritesByDate.length > 0 && (
              <section aria-label="Favoris" className="lg:hidden">
                {heading('Favoris')}
                {rows(favoritesByDate)}
              </section>
            )}
            {roots.length > 0 && (
              <section aria-label="Pages" className="lg:hidden">
                {heading('Pages')}
                {rows(roots)}
              </section>
            )}
            {/* Grand écran : l'arbre est à gauche, ici ce qui a bougé en dernier. */}
            {byDate.length > 0 && (
              <section aria-label="Récentes" className="hidden lg:block">
                {heading('Récentes')}
                {rows(byDate.slice(0, 10))}
              </section>
            )}
            <div className={cx(listShown && 'lg:hidden')}>{trashRow}</div>
          </>
        )}
      </div>
      {!recording && (
        <button
          type="button"
          onClick={record}
          aria-label="Enregistrer un cours ou une réunion"
          className="notes-mic glass-thick glass-press text-sys-red fixed right-4 z-[18] flex h-14 w-14 items-center justify-center rounded-full lg:hidden"
        >
          {starting ? (
            <Loader2 className="h-6 w-6 animate-spin" aria-hidden />
          ) : (
            <Mic className="h-6 w-6" aria-hidden />
          )}
        </button>
      )}
    </div>
  );

  return (
    <div
      id="notes-top"
      className={cx(listShown && 'lg:grid lg:grid-cols-[264px_minmax(0,1fr)] lg:gap-8')}
    >
      <aside className={cx('hidden', listShown && 'lg:block')}>
        <div className="sticky top-0 flex max-h-[calc(100dvh-3rem)] flex-col gap-4">
          {/* Hors du bloc qui défile : il couperait le menu. */}
          <div className="relative z-10 flex shrink-0 items-center gap-2">
            {searchBox(false)}
            <BarActions>
              <IconButton
                bare
                icon={starting ? Loader2 : Mic}
                spin={starting}
                label="Enregistrer un cours ou une réunion"
                className="text-sys-red!"
                onClick={record}
              />
              {newMenu}
            </BarActions>
            {listShown && (
              <ListToggle
                shown
                onClick={() => {
                  // Recherche en cours : son champ passe au-dessus des résultats.
                  if (q.trim()) setSearching(true);
                  setListShown(false);
                }}
              />
            )}
          </div>
          <div className="min-h-0 overflow-y-auto pr-1 pb-6">{nav}</div>
        </div>
      </aside>
      <div className="relative mx-auto w-full max-w-3xl min-w-0">
        <p role="status" className="sr-only">
          {said}
        </p>
        {/* Cachée pendant une recherche, pas démontée : un texte pas encore enregistré ne se perd pas. */}
        {openId && (
          <div className={results ? 'hidden' : 'contents'}>
            <PageSheet
              key={openId}
              id={openId}
              refresh={refresh}
              list={all}
              onOpen={setOpenId}
              recordingHere={recording?.id === openId}
              flushRef={flushPage}
              onDelete={() => {
                const n = byId.get(openId);
                if (n) setDeleting(n);
              }}
              onShowList={listShown ? undefined : () => setListShown(true)}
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
          </div>
        )}
        {(!openId || results) && home}
      </div>
      <input
        ref={mdRef}
        type="file"
        accept=".md,.markdown,.txt,text/markdown,text/plain,audio/*,video/*"
        aria-label="Fichiers à importer"
        multiple
        className="hidden"
        onChange={(e) => {
          const files = Array.from(e.target.files ?? []);
          e.target.value = '';
          if (files.length) void importFiles(files);
        }}
      />
      {recording && (
        <Recorder
          key={recording.id}
          noteId={recording.id}
          title={recording.title}
          open={recorderOpen}
          onOpen={showRecorder}
          onReduce={() => setRecorderOpen(false)}
          onHalt={() => setHalted(true)}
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
      )}
      {recordDialog && (
        <NewRecordingDialog
          subjects={subjects}
          onClose={() => setRecordDialog(false)}
          onStart={(title, subject) => {
            setRecordDialog(false);
            // La feuille de l'enregistrement pose sa propre entrée d'historique : celle-ci part d'abord.
            afterModal(() => void startRecording(title, subject, null));
          }}
        />
      )}
      {deleting && (
        <DeletePageDialog
          title={deleting.title}
          subpages={descendantIds(kids, deleting.id).size - 1}
          onCancel={() => setDeleting(null)}
          onConfirm={() => {
            const n = deleting;
            setDeleting(null);
            afterModal(() => void removePage(n));
          }}
        />
      )}
      {trashOpen && (
        <TrashDialog
          onClose={() => {
            setTrashOpen(false);
            void load(); // le nombre de pages de la corbeille a pu changer
          }}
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
