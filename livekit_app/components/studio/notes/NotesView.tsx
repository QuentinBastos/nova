'use client';

// Prise de notes : un cours ou une réunion enregistré au micro (téléphone ou Mac), avec des photos du tableau,
// transcrit sur la machine maison puis mis en notes propres par l'IA (backend/notes.py). Les notes vivent dans la
// mémoire de Nova (« Prises de notes »), cherchables par Nova, et peuvent partir vers Notion.
import { memo, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  ArrowLeft,
  Camera,
  Check,
  ChevronRight,
  Copy,
  Download,
  FileAudio,
  ListPlus,
  Loader2,
  Mic,
  Pause,
  Pencil,
  Play,
  RefreshCw,
  Search,
  Settings2,
  Square,
  Trash2,
  Upload,
} from 'lucide-react';
import { toast } from 'sonner';
import { Streamdown } from 'streamdown';
import { notesRehypePlugins } from '../safeMarkdown';
import { ModalDialog, SectionHeader, cx } from '../ui';
import { PageHeader } from '../work/Workspace';
import { fold } from '../work/api';
import { macNow } from '../work/clock';
import { parseWhen, stripWhen } from '../work/when';
import { noteActions } from './actions';

type Step = 'recording' | 'queued' | 'transcribing' | 'writing' | 'done' | 'error';
type NoteMeta = {
  id: string;
  title: string;
  subject: string;
  created: number;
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
  notion_url?: string;
  source?: string;
};
type NotionStatus = { configured: boolean; has_token: boolean; parent: string };

const API = '/backend/api';
// Les envois non JSON passent l'en-tête X-Nova (protection contre les requêtes forgées d'une autre page).
const NOVA = { 'X-Nova': '1' };
const CHUNK_MS = 30_000;

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const isJson = typeof init?.body === 'string';
  const r = await fetch(API + path, {
    ...init,
    headers: {
      ...NOVA,
      ...(isJson ? { 'Content-Type': 'application/json' } : {}),
      ...init?.headers,
    },
  });
  if (!r.ok) {
    let detail = '';
    try {
      detail = (await r.json()).detail;
    } catch {
      /* pas de JSON */
    }
    throw new Error(
      typeof detail === 'string' && detail
        ? detail
        : r.status >= 500
          ? 'Nova ne répond pas pour l’instant'
          : `erreur ${r.status}`
    );
  }
  return r.json();
}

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

function Recorder({
  noteId,
  title,
  onDone,
}: {
  noteId: string;
  title: string;
  onDone: () => void;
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
  const startedAt = useRef(0);
  const pausedFor = useRef(0);
  const pausedAt = useRef<number | null>(null);
  const photoInput = useRef<HTMLInputElement | null>(null);

  const recordedSeconds = useCallback(() => {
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
          queue.current.shift();
          setPending(queue.current.length);
        } catch {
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
            : `Micro indisponible (${(e as Error).message})`
        );
      }
    })();
    const timer = setInterval(() => setElapsed(recordedSeconds()), 500);
    const leave = (e: BeforeUnloadEvent) => {
      if (rec.current && rec.current.state !== 'inactive') e.preventDefault();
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
    // Les derniers morceaux partent avant de lancer la transcription (réseau lent : on attend).
    for (let i = 0; queue.current.length && i < 600; i++) {
      void pump();
      await new Promise((res) => setTimeout(res, 500));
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
                ? `Envoi des derniers morceaux (${pending})…`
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
          disabled={stopping}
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
  items,
  onClose,
}: {
  title: string;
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
          className="bg-sys-blue text-footnote h-9 rounded-full px-4 font-semibold text-white disabled:opacity-50"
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
                    notes: `Depuis la note « ${title} »`,
                    project: 'perso',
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

// ---------------------------------------------------------------- fiche d'une note
function withImages(md: string, id: string) {
  return md.replace(
    /\]\(images\/(\d{3}\.(?:jpg|png|webp|gif))\)/g,
    `](${API}/notes/${id}/files/$1)`
  );
}

function NoteSheet({
  id,
  refresh,
  notion,
  onBack,
  onNotionSettings,
  recordingHere = false,
}: {
  id: string;
  refresh: number;
  notion: NotionStatus | null;
  /** Cette page enregistre encore cette note (pas un enregistrement abandonné). */
  recordingHere?: boolean;
  onBack: () => void;
  onNotionSettings: () => void;
}) {
  const [note, setNote] = useState<NoteDetail | null>(null);
  const [tab, setTab] = useState<'notes' | 'transcript' | 'photos'>('notes');
  const [editing, setEditing] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [todoItems, setTodoItems] = useState<string[] | null>(null);
  const plugins = useMemo(() => notesRehypePlugins(window.location.origin), []);

  const load = useCallback(async () => {
    try {
      setNote(await call<NoteDetail>(`/notes/${id}`));
    } catch (e) {
      toast.error(`Note illisible : ${(e as Error).message}`);
    }
  }, [id]);

  useEffect(() => {
    void load();
  }, [load, refresh]);

  // Traitement en cours : l'avancement se relit (le flux d'événements le signale aussi).
  const working = note && ['queued', 'transcribing', 'writing'].includes(note.step);
  useEffect(() => {
    if (!working) return;
    const t = setInterval(() => void load(), 2500);
    return () => clearInterval(t);
  }, [working, load]);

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

  if (!note) {
    return (
      <p className="text-label-2 flex items-center gap-2 py-10" role="status">
        <Loader2 className="h-4 w-4 animate-spin" /> Ouverture de la note…
      </p>
    );
  }

  const md = withImages(note.markdown, id);
  const tabs = [
    ['notes', 'Notes'],
    ['transcript', 'Transcription'],
    ...(note.photos.length ? [['photos', `Photos (${note.photos.length})`]] : []),
  ] as [typeof tab, string][];
  const action =
    'bg-fill-3 hover:bg-fill-2 text-label text-footnote inline-flex h-9 items-center gap-1.5 rounded-full px-3.5 font-medium disabled:opacity-50';

  return (
    <div className="pb-10">
      <button
        type="button"
        onClick={onBack}
        className="text-sys-blue text-body hit-44 relative mb-3 inline-flex items-center gap-1"
      >
        <ArrowLeft className="h-4 w-4" /> Notes
      </button>
      <input
        key={`t-${note.title}`}
        defaultValue={note.title}
        aria-label="Titre de la note"
        onBlur={(e) => {
          const v = e.target.value.trim();
          if (v && v !== note.title)
            void run('title', async () => {
              await call(`/notes/${id}`, { method: 'PATCH', body: JSON.stringify({ title: v }) });
              await load();
            });
        }}
        className="text-label text-title2 lg:text-title1 w-full bg-transparent font-bold tracking-tight outline-none"
      />
      <div className="text-label-2 text-footnote mt-1 flex flex-wrap items-center gap-x-2 gap-y-1">
        <input
          key={`s-${note.subject}`}
          defaultValue={note.subject}
          placeholder="Matière"
          aria-label="Matière"
          onBlur={(e) => {
            const v = e.target.value.trim();
            if (v !== note.subject)
              void run('subject', async () => {
                await call(`/notes/${id}`, {
                  method: 'PATCH',
                  body: JSON.stringify({ subject: v }),
                });
                await load();
              });
          }}
          className="bg-fill-3 text-label w-36 rounded-full px-2.5 py-0.5 outline-none"
        />
        <span>{dayLabel(note.created)}</span>
        {note.duration_s ? <span>· {clock(note.duration_s)} d’audio</span> : null}
        <StepChip step={note.step} progress={note.progress} />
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
      {note.step === 'recording' && !recordingHere && (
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

      {(note.markdown || note.transcript) && (
        <>
          <div className="mt-5 flex flex-wrap items-center gap-2">
            {tabs.map(([key, label]) => (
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
          </div>

          {tab === 'notes' &&
            (editing !== null ? (
              <div className="mt-4 space-y-2">
                <textarea
                  value={editing}
                  onChange={(e) => setEditing(e.target.value)}
                  aria-label="Notes en Markdown"
                  className="bg-fill-3 text-label text-callout min-h-[50dvh] w-full rounded-[14px] p-3 font-mono outline-none"
                />
                <div className="flex gap-2">
                  <button
                    type="button"
                    className="bg-sys-blue text-footnote inline-flex h-9 items-center gap-1.5 rounded-full px-4 font-semibold text-white"
                    disabled={busy !== null}
                    onClick={() =>
                      void run('save', async () => {
                        await call(`/notes/${id}`, {
                          method: 'PATCH',
                          body: JSON.stringify({ markdown: editing }),
                        });
                        setEditing(null);
                        await load();
                        toast.success('Notes enregistrées');
                      })
                    }
                  >
                    <Check className="h-4 w-4" /> Enregistrer
                  </button>
                  <button type="button" className={action} onClick={() => setEditing(null)}>
                    Annuler
                  </button>
                </div>
              </div>
            ) : note.markdown ? (
              <article className="text-label [&_a]:text-sys-blue [&_code]:bg-fill-3 [&_blockquote]:border-sys-blue/60 [&_strong]:text-label mt-4 max-w-none text-[16px] leading-relaxed [overflow-wrap:anywhere] lg:text-[15px] [&_:is(h1,h2,h3)]:mt-6 [&_:is(h1,h2,h3)]:mb-2 [&_:is(h1,h2,h3)]:font-semibold [&_:is(h1,h2,h3):first-child]:mt-0 [&_blockquote]:border-l-2 [&_blockquote]:pl-3 [&_code]:rounded-md [&_code]:px-1 [&_h1]:text-[24px] [&_h2]:text-[20px] [&_h3]:text-[17px] [&_img]:my-3 [&_img]:max-h-[60vh] [&_img]:rounded-[14px] [&_li_ol]:pl-5 [&_li_ul]:pl-5">
                <Streamdown rehypePlugins={plugins}>{md}</Streamdown>
              </article>
            ) : (
              <p className="text-label-2 mt-4">Les notes ne sont pas encore rédigées.</p>
            ))}

          {tab === 'transcript' && (
            <article className="text-label-2 [&_strong]:text-label-3 mt-4 text-[15px] leading-relaxed [&_p]:mb-3">
              <Streamdown rehypePlugins={plugins}>
                {note.transcript.replace(/^# .*\n/, '') || 'Pas encore de transcription.'}
              </Streamdown>
            </article>
          )}

          {tab === 'photos' && (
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

          {editing === null && (
            <div className="mt-6 flex flex-wrap gap-2">
              {note.markdown && (
                <button type="button" className={action} onClick={() => setEditing(note.markdown)}>
                  <Pencil className="h-3.5 w-3.5" /> Modifier
                </button>
              )}
              {note.markdown && (
                <button
                  type="button"
                  className={action}
                  onClick={() =>
                    void navigator.clipboard
                      .writeText(note.markdown)
                      .then(() => toast.success('Notes copiées'))
                      .catch(() => toast.error('Copie impossible'))
                  }
                >
                  <Copy className="h-3.5 w-3.5" /> Copier
                </button>
              )}
              {note.markdown && (
                <a
                  className={action}
                  download={`${note.title}.md`}
                  href={`data:text/markdown;charset=utf-8,${encodeURIComponent(note.markdown)}`}
                >
                  <Download className="h-3.5 w-3.5" /> Markdown
                </a>
              )}
              {note.markdown && (
                <button
                  type="button"
                  className={action}
                  disabled={busy !== null}
                  onClick={() =>
                    notion?.configured
                      ? void run('notion', async () => {
                          const r = await call<{ url: string }>(`/notes/${id}/notion`, {
                            method: 'POST',
                          });
                          toast.success('Envoyée vers Notion', {
                            action: r.url
                              ? {
                                  label: 'Ouvrir',
                                  onClick: () => window.open(r.url, '_blank', 'noopener'),
                                }
                              : undefined,
                          });
                          await load();
                        })
                      : onNotionSettings()
                  }
                >
                  {busy === 'notion' ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Upload className="h-3.5 w-3.5" />
                  )}
                  {note.notion_url ? 'Renvoyer vers Notion' : 'Envoyer vers Notion'}
                </button>
              )}
              {note.markdown && noteActions(note.markdown).length > 0 && (
                <button
                  type="button"
                  className={action}
                  onClick={() => setTodoItems(noteActions(note.markdown))}
                >
                  <ListPlus className="h-3.5 w-3.5" /> Ajouter à la Todo
                </button>
              )}
              {note.transcript && !working && (
                <button
                  type="button"
                  className={action}
                  disabled={busy !== null}
                  onClick={() =>
                    void run('rewrite', async () => {
                      await call(`/notes/${id}/retry`, {
                        method: 'POST',
                        body: JSON.stringify({ step: 'writing' }),
                      });
                      await load();
                      toast('Nouvelle rédaction lancée');
                    })
                  }
                >
                  <RefreshCw className="h-3.5 w-3.5" /> Rédiger de nouveau
                </button>
              )}
              {!working && (
                <button
                  type="button"
                  className={cx(action, 'text-sys-red')}
                  onClick={() => setConfirmDelete(true)}
                >
                  <Trash2 className="h-3.5 w-3.5" /> Supprimer
                </button>
              )}
            </div>
          )}
          {note.writer && (
            <p className="text-label-3 text-caption mt-3">
              Notes rédigées par {note.writer === 'claude' ? 'Claude' : 'l’IA locale'}
              {note.notion_url ? ' · copie dans Notion' : ''}
            </p>
          )}
        </>
      )}

      {todoItems && (
        <TodoDialog title={note.title} items={todoItems} onClose={() => setTodoItems(null)} />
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
            Les notes, la transcription, les photos et l’enregistrement sont effacés de la machine
            maison. Une copie déjà envoyée vers Notion reste dans Notion.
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
                  toast.success('Note supprimée');
                  onBack();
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

// ---------------------------------------------------------------- réglages Notion
function NotionDialog({ status, onClose }: { status: NotionStatus | null; onClose: () => void }) {
  const [token, setToken] = useState('');
  const [parent, setParent] = useState(status?.parent ?? '');
  const [busy, setBusy] = useState(false);
  const field =
    'bg-fill-3 text-label text-callout w-full rounded-[12px] px-3 py-2.5 outline-none focus:ring-2 focus:ring-sys-blue/50';
  return (
    <ModalDialog labelledBy="notion-title" onClose={onClose} closeLabel="Fermer">
      <h2 id="notion-title" className="text-title3 font-semibold">
        Relier Notion
      </h2>
      <ol className="text-label-2 text-subhead list-decimal space-y-1.5 pl-5">
        <li>
          Crée une intégration interne sur{' '}
          <a
            className="text-sys-blue"
            href="https://www.notion.so/profile/integrations"
            target="_blank"
            rel="noopener noreferrer"
          >
            notion.so/profile/integrations
          </a>{' '}
          et copie son jeton.
        </li>
        <li>
          Dans Notion, ouvre la page qui recevra tes notes, puis … › Connexions › ton intégration.
        </li>
        <li>Colle ici le jeton et le lien de cette page.</li>
      </ol>
      <label className="block space-y-1">
        <span className="text-label-2 text-footnote">
          Jeton {status?.has_token ? '(déjà donné : laisse vide pour le garder)' : ''}
        </span>
        <input
          type="password"
          autoComplete="off"
          value={token}
          onChange={(e) => setToken(e.target.value)}
          placeholder="ntn_…"
          className={field}
        />
      </label>
      <label className="block space-y-1">
        <span className="text-label-2 text-footnote">Lien de la page Notion</span>
        <input
          value={parent}
          onChange={(e) => setParent(e.target.value)}
          placeholder="https://www.notion.so/…"
          className={field}
        />
      </label>
      <p className="text-label-3 text-caption">
        Le jeton reste sur la machine maison (lisible par toi seul) et n’est jamais donné à une IA.
      </p>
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
          disabled={busy}
          className="bg-sys-blue text-footnote h-9 rounded-full px-4 font-semibold text-white disabled:opacity-50"
          onClick={async () => {
            setBusy(true);
            try {
              const r = await call<NotionStatus>('/notion', {
                method: 'POST',
                body: JSON.stringify({ token: token.trim() || null, parent }),
              });
              toast.success(
                r.configured ? 'Notion relié' : 'Enregistré : il manque encore le jeton ou la page'
              );
              onClose();
            } catch (e) {
              toast.error((e as Error).message);
            } finally {
              setBusy(false);
            }
          }}
        >
          Enregistrer
        </button>
      </div>
    </ModalDialog>
  );
}

// ---------------------------------------------------------------- nouvelle note
function NewNoteDialog({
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
        Nouvelle prise de notes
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
        <span className="text-label-2 text-footnote">Matière ou dossier (facultatif)</span>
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
export function requestNoteOpen(id: string) {
  pendingOpen = id;
  window.dispatchEvent(new Event('nova:open-note'));
}

function NotesViewInner({
  refresh,
  onRecording,
}: {
  refresh: number;
  /** Titre de l'enregistrement en cours (null sinon) : le Studio garde la vue montée et montre une pastille. */
  onRecording?: (title: string | null) => void;
}) {
  const [list, setList] = useState<NoteMeta[] | null>(null);
  const [notion, setNotion] = useState<NotionStatus | null>(null);
  const [stt, setStt] = useState(true);
  const [openId, setOpenId] = useState<string | null>(() => {
    const id = pendingOpen;
    pendingOpen = null;
    return id;
  });
  useEffect(() => {
    const onOpen = () => {
      if (pendingOpen) setOpenId(pendingOpen);
      pendingOpen = null;
    };
    window.addEventListener('nova:open-note', onOpen);
    return () => window.removeEventListener('nova:open-note', onOpen);
  }, []);
  const [recording, setRecording] = useState<{ id: string; title: string } | null>(null);
  useEffect(() => onRecording?.(recording?.title ?? null), [recording, onRecording]);
  const [creating, setCreating] = useState(false);
  const [notionOpen, setNotionOpen] = useState(false);
  const [importing, setImporting] = useState(false);
  const [q, setQ] = useState('');

  const load = useCallback(async () => {
    try {
      const r = await call<{ notes: NoteMeta[]; notion: NotionStatus; stt: boolean }>('/notes');
      setList(r.notes);
      setNotion(r.notion);
      setStt(r.stt);
    } catch (e) {
      setList((cur) => cur ?? []);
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

  const subjects = useMemo(
    () => [...new Set((list ?? []).map((n) => n.subject).filter(Boolean))].sort(),
    [list]
  );
  const groups = useMemo(() => {
    const needle = fold(q.trim());
    const shown = (list ?? []).filter(
      (n) =>
        !needle ||
        fold(n.title).includes(needle) ||
        fold(n.subject).includes(needle) ||
        fold(n.excerpt).includes(needle)
    );
    const by = new Map<string, NoteMeta[]>();
    for (const n of shown)
      by.set(n.subject || 'Sans matière', [...(by.get(n.subject || 'Sans matière') ?? []), n]);
    return [...by.entries()];
  }, [list, q]);

  const start = async (title: string, subject: string, file: File | null) => {
    setCreating(false);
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
      await call(`/notes/${meta.id}/import`, { method: 'POST', body });
      toast.success('Enregistrement importé : transcription lancée');
      setOpenId(meta.id);
    } catch (e) {
      toast.error(`Impossible : ${(e as Error).message}`);
    } finally {
      setImporting(false);
      void load();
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
      />
    );
  }

  if (openId) {
    return (
      <>
        <NoteSheet
          id={openId}
          refresh={refresh}
          notion={notion}
          onBack={() => {
            setOpenId(null);
            void load();
          }}
          onNotionSettings={() => setNotionOpen(true)}
        />
        {notionOpen && (
          <NotionDialog
            status={notion}
            onClose={() => {
              setNotionOpen(false);
              void load();
            }}
          />
        )}
      </>
    );
  }

  return (
    <div className="pb-10">
      <PageHeader
        title="Notes"
        subtitle="Cours et réunions enregistrés, mis en notes par l’IA"
        actions={
          <>
            <button
              type="button"
              onClick={() => setNotionOpen(true)}
              aria-label="Relier Notion"
              title={notion?.configured ? 'Notion relié' : 'Relier Notion'}
              className="glass glass-press text-label-2 flex h-10 w-10 items-center justify-center rounded-full"
            >
              <Settings2 className="h-4 w-4" />
            </button>
            <button
              type="button"
              onClick={() => setCreating(true)}
              disabled={!stt || importing}
              className="bg-sys-red flex h-10 items-center gap-1.5 rounded-full px-4 text-[14px] font-semibold text-white disabled:opacity-50"
            >
              {importing ? (
                <Loader2 className="h-4 w-4 animate-spin" />
              ) : (
                <Mic className="h-4 w-4" />
              )}
              Nouvelle
            </button>
          </>
        }
      />
      {!stt && (
        <p
          role="alert"
          className="bg-sys-orange/15 text-sys-orange text-footnote mb-4 rounded-[12px] px-3.5 py-2.5"
        >
          La transcription n’est pas installée sur la machine maison (uv sync --extra voice).
        </p>
      )}
      {list && list.length > 3 && (
        <label className="bg-fill-3 mb-4 flex h-10 items-center gap-2 rounded-full px-3.5">
          <Search className="text-label-3 h-4 w-4 shrink-0" />
          <input
            type="search"
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="Chercher dans les notes"
            aria-label="Chercher dans les notes"
            className="text-label text-body w-full bg-transparent outline-none"
          />
        </label>
      )}
      {list === null && (
        <p className="text-label-2 flex items-center gap-2" role="status">
          <Loader2 className="h-4 w-4 animate-spin" /> Lecture des notes…
        </p>
      )}
      {list?.length === 0 && (
        <div className="cell rounded-card px-5 py-8 text-center">
          <Mic className="text-sys-red mx-auto h-8 w-8" />
          <p className="text-label text-headline mt-3">Ta première prise de notes</p>
          <p className="text-label-2 text-subhead mx-auto mt-1 max-w-sm">
            Enregistre un cours ou une réunion, prends le tableau en photo au passage : Nova
            transcrit, enlève les bruits et te rend des notes propres, rangées ici et cherchables
            dans le chat.
          </p>
          <button
            type="button"
            onClick={() => setCreating(true)}
            disabled={!stt}
            className="bg-sys-red mt-4 inline-flex h-11 items-center gap-2 rounded-full px-5 font-semibold text-white disabled:opacity-50"
          >
            <Mic className="h-4 w-4" /> Commencer
          </button>
        </div>
      )}
      <div className="space-y-6">
        {groups.map(([subject, notes]) => (
          <section key={subject}>
            <SectionHeader
              aside={
                <span className="text-label-2 text-footnote tabular-nums">{notes.length}</span>
              }
            >
              <span className="text-label-2 text-footnote font-semibold">{subject}</span>
            </SectionHeader>
            <ul className="cell rounded-card divide-separator divide-y overflow-hidden">
              {notes.map((n) => (
                <li key={n.id}>
                  <button
                    type="button"
                    onClick={() => setOpenId(n.id)}
                    className="cell-press hover:bg-cell-hover flex w-full items-start gap-3 px-4 py-3 text-left"
                  >
                    <span className="min-w-0 flex-1">
                      <span className="text-label text-body lg:text-subhead line-clamp-2 block font-medium">
                        {n.title}
                      </span>
                      <span className="text-label-2 text-footnote mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-1">
                        {dayLabel(n.created)}
                        {n.duration_s ? ` · ${clock(n.duration_s)}` : ''}
                        {n.photos ? ` · ${n.photos} photo${n.photos > 1 ? 's' : ''}` : ''}
                        {n.step !== 'done' && <StepChip step={n.step} progress={n.progress} />}
                      </span>
                      {n.excerpt && (
                        <span className="text-label-3 text-footnote mt-1 line-clamp-2 block">
                          {n.excerpt}
                        </span>
                      )}
                    </span>
                    <ChevronRight className="text-label-4 mt-1 h-4 w-4 shrink-0" />
                  </button>
                </li>
              ))}
            </ul>
          </section>
        ))}
      </div>
      {creating && (
        <NewNoteDialog subjects={subjects} onClose={() => setCreating(false)} onStart={start} />
      )}
      {notionOpen && (
        <NotionDialog
          status={notion}
          onClose={() => {
            setNotionOpen(false);
            void load();
          }}
        />
      )}
    </div>
  );
}

/** Mémoïsée : ne se redessine pas à chaque morceau de réponse du chat. */
export const NotesView = memo(NotesViewInner);
