'use client';

// Flash info parlé (backend/flash.py) : lecteur posé au-dessus de la page, ouvert par la notification
// (/?flash=<id>) ou par « Écouter le flash info » de la vue Aujourd'hui. L'audio (≈ 1 Mo en MP3) est chargé en
// entier : la lecture et l'avance ne dépendent plus du réseau. Les boutons des écouteurs et de l'écran verrouillé
// (Media Session) le mettent en pause, le relancent et avancent de 15 s.
import { useEffect, useRef, useState } from 'react';
import { Pause, Play, X } from 'lucide-react';
import { shellPlayFlash } from './NativeAppSection';
import { httpMessage } from './http';
import { cx } from './ui';

/** `fresh` : un bulletin tout neuf (« Actualiser ») ; sinon celui du jour s'il existe, lu tout de suite. */
export type FlashRequest = { id?: string; fresh?: boolean; n: number };

type Flash = { id: string; at: string; parts: string[]; contains: string; seconds: number };

/** Bulletin du jour (celui de l'heure réglée, préparé d'avance) : lu tout de suite ; « Actualiser » en refait un. */
function today(f: Flash): boolean {
  const at = new Date(f.at);
  const now = new Date();
  return at.toDateString() === now.toDateString();
}
/** Bulletin préparé en tâche de fond (Voxtral : 2 à 3 min) : le lecteur regarde toutes les 3 s s'il est prêt. */
const POLL_MS = 3000;
const WAIT_MS = 16 * 60_000;

type FlashState = {
  voice: boolean;
  flash: (Flash & { made_at: number }) | null;
  building: boolean;
  error: string;
};

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));
const STEP_S = 15;

export function flashIdFromUrl(value: string | null): string | null {
  return value && /^\d{8}-\d{4}$/.test(value) ? value : null;
}

function clock(s: number): string {
  const t = Math.max(0, Math.floor(s));
  return `${Math.floor(t / 60)}:${String(t % 60).padStart(2, '0')}`;
}

function label(f: Flash): string {
  const at = new Date(f.at);
  const day = at.toLocaleDateString('fr-FR', { weekday: 'long', day: 'numeric', month: 'long' });
  return `${day}, ${at.getHours()} h ${String(at.getMinutes()).padStart(2, '0')}`;
}

async function getJson<T>(url: string, init?: RequestInit): Promise<T> {
  const r = await fetch(url, { cache: 'no-store', ...init });
  if (!r.ok) {
    const detail = await r
      .json()
      .then((d: { detail?: string }) => d.detail)
      .catch(() => '');
    throw new Error(detail || httpMessage(r.status, true));
  }
  return (await r.json()) as T;
}

export function FlashPlayer({
  request,
  onClose,
  onRefresh,
}: {
  request: FlashRequest;
  onClose: () => void;
  /** Un bulletin tout neuf, avec les dernières infos. */
  onRefresh: () => void;
}) {
  const [flash, setFlash] = useState<Flash | null>(null);
  // « native » : joué par l'appli Android (écran éteint, commandes sur l'écran verrouillé et les écouteurs).
  const [phase, setPhase] = useState<'loading' | 'making' | 'ready' | 'native' | 'error'>(
    'loading'
  );
  const [slow, setSlow] = useState(false);
  const [error, setError] = useState('');
  const [playing, setPlaying] = useState(false);
  const [time, setTime] = useState(0);
  const [length, setLength] = useState(0);
  const [showText, setShowText] = useState(false);
  const audioRef = useRef<HTMLAudioElement | null>(null);

  useEffect(() => {
    let cancelled = false;
    let url: string | null = null;
    const audio = new Audio();
    audioRef.current = audio;
    audio.onplay = () => setPlaying(true);
    audio.onpause = () => setPlaying(false);
    audio.onended = () => setPlaying(false);
    audio.ontimeupdate = () => setTime(audio.currentTime);
    audio.onloadedmetadata = () => setLength(audio.duration);
    setPhase('loading');
    setFlash(null);
    setTime(0);
    void (async () => {
      try {
        let f: Flash;
        if (request.id) {
          f = await getJson<Flash>(`/backend/api/flash/${request.id}`);
        } else {
          const now = await getJson<FlashState>('/backend/api/flash');
          if (now.flash && !request.fresh && today(now.flash)) f = now.flash;
          else {
            if (!now.voice)
              throw new Error('Aucune voix de Nova n’est installée sur la machine maison');
            if (!cancelled) setPhase('making');
            const asked = Date.now();
            const started = await getJson<{ voice: string }>('/backend/api/flash', {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: '{}',
            });
            if (!cancelled) setSlow(started.voice !== 'kokoro');
            let made: Flash | null = null;
            while (!made && !cancelled && Date.now() - asked < WAIT_MS) {
              await sleep(POLL_MS);
              const st = await getJson<FlashState>('/backend/api/flash').catch(() => null);
              if (st?.flash && st.flash.made_at * 1000 >= asked - 5000) made = st.flash;
              else if (st && !st.building && st.error) throw new Error(st.error);
            }
            if (cancelled) return;
            if (!made) throw new Error('Le flash info n’est pas prêt : réessaie dans un moment');
            f = made;
          }
        }
        // Appli Android : elle joue le flash comme une musique, écran éteint compris.
        if (await shellPlayFlash(f.id, label(f))) {
          if (cancelled) return;
          setFlash(f);
          setLength(f.seconds);
          setPhase('native');
          return;
        }
        const r = await fetch(`/backend/api/flash/${f.id}/audio`);
        if (!r.ok) throw new Error('Ce flash info n’est plus gardé');
        const blob = await r.blob();
        if (cancelled) return;
        url = URL.createObjectURL(blob);
        audio.src = url;
        setFlash(f);
        setLength(f.seconds);
        setPhase('ready');
        if ('mediaSession' in navigator) {
          navigator.mediaSession.metadata = new MediaMetadata({
            title: 'Flash info',
            artist: 'Nova',
            album: label(f),
          });
        }
        // Ouvert par la notification ou un bouton : la lecture part seule (l'appli Android l'autorise ; un
        // navigateur qui refuse laisse le bouton Lecture).
        await audio.play().catch(() => undefined);
      } catch (e) {
        if (cancelled) return;
        setError(e instanceof Error ? e.message : 'Nova est injoignable');
        setPhase('error');
      }
    })();
    return () => {
      cancelled = true;
      audio.pause();
      audio.removeAttribute('src');
      if (url) URL.revokeObjectURL(url);
      audioRef.current = null;
    };
  }, [request.id, request.fresh, request.n]);

  // Écouteurs et écran verrouillé : lecture, pause, ±15 s, arrêt.
  useEffect(() => {
    if (!('mediaSession' in navigator) || phase !== 'ready') return;
    const ms = navigator.mediaSession;
    const seek = (d: number) => {
      const a = audioRef.current;
      if (a) a.currentTime = Math.min(Math.max(0, a.currentTime + d), a.duration || a.currentTime);
    };
    const handlers: [MediaSessionAction, MediaSessionActionHandler][] = [
      ['play', () => void audioRef.current?.play()],
      ['pause', () => audioRef.current?.pause()],
      ['seekbackward', () => seek(-STEP_S)],
      ['seekforward', () => seek(STEP_S)],
      ['stop', () => onClose()],
    ];
    for (const [action, fn] of handlers) {
      try {
        ms.setActionHandler(action, fn);
      } catch {
        /* action inconnue de ce navigateur */
      }
    }
    return () => {
      for (const [action] of handlers) {
        try {
          ms.setActionHandler(action, null);
        } catch {
          /* idem */
        }
      }
      ms.metadata = null;
    };
  }, [phase, onClose]);

  const toggle = () => {
    // Joué par l'appli : ses commandes sont sur l'écran verrouillé ; ce bouton le relance depuis le début.
    if (phase === 'native' && flash) {
      void shellPlayFlash(flash.id, label(flash));
      return;
    }
    const a = audioRef.current;
    if (!a) return;
    if (a.paused) void a.play();
    else a.pause();
  };

  return (
    <div
      role="region"
      aria-label="Flash info"
      className="glass fixed inset-x-3 top-[calc(env(safe-area-inset-top)+0.5rem)] z-50 rounded-[20px] p-3 shadow-[0_12px_40px_-12px_rgb(0_0_0/0.55)] lg:top-4 lg:right-6 lg:left-auto lg:w-[400px]"
    >
      <div className="flex items-center gap-3">
        <button
          type="button"
          onClick={toggle}
          disabled={phase !== 'ready' && phase !== 'native'}
          aria-label={phase === 'native' ? 'Relancer' : playing ? 'Pause' : 'Lecture'}
          className="bg-sys-blue flex h-11 w-11 shrink-0 items-center justify-center rounded-full text-white disabled:opacity-40"
        >
          {playing ? <Pause className="h-5 w-5" /> : <Play className="ml-0.5 h-5 w-5" />}
        </button>
        <div className="min-w-0 flex-1">
          <p className="text-label text-subhead font-semibold">Flash info</p>
          <p className="text-label-2 text-footnote truncate" role="status">
            {phase === 'loading'
              ? 'Chargement…'
              : phase === 'making'
                ? `Nova prépare ton flash (${slow ? '2 à 3 min' : 'une demi-minute'})…`
                : phase === 'error'
                  ? error
                  : phase === 'native'
                    ? 'Joué par l’appli : écran verrouillé et écouteurs'
                    : flash && `${label(flash)} · ${clock(length || flash.seconds)}`}
          </p>
        </div>
        <button
          type="button"
          onClick={onClose}
          aria-label="Fermer le flash info"
          className="text-label-2 hit-44 relative flex h-8 w-8 shrink-0 items-center justify-center rounded-full"
        >
          <X className="h-4 w-4" />
        </button>
      </div>
      {(phase === 'ready' || phase === 'native') && flash && (
        <>
          <div className={cx('mt-2 flex items-center gap-2', phase === 'native' && 'hidden')}>
            <span className="text-label-2 text-caption w-9 tabular-nums">{clock(time)}</span>
            <input
              type="range"
              aria-label="Position dans le flash"
              min={0}
              max={Math.max(1, length || flash.seconds)}
              step={1}
              value={Math.min(time, length || flash.seconds)}
              onChange={(e) => {
                const a = audioRef.current;
                if (a) a.currentTime = Number(e.target.value);
                setTime(Number(e.target.value));
              }}
              className="accent-sys-blue h-1 flex-1"
            />
            <span className="text-label-2 text-caption w-9 text-right tabular-nums">
              {clock(length || flash.seconds)}
            </span>
          </div>
          <div className="mt-1 flex items-center gap-4">
            <button
              type="button"
              onClick={() => setShowText((v) => !v)}
              aria-expanded={showText}
              className="text-sys-blue text-footnote font-medium"
            >
              {showText ? 'Masquer le texte' : 'Lire le texte'}
            </button>
            <button
              type="button"
              onClick={onRefresh}
              className="text-sys-blue text-footnote font-medium"
            >
              Actualiser
            </button>
          </div>
          {showText && (
            <div
              className={cx(
                'text-label text-footnote mt-2 max-h-[40vh] space-y-2 overflow-y-auto pr-1',
                'leading-relaxed'
              )}
            >
              {flash.parts.map((p, i) => (
                <p key={i}>{p}</p>
              ))}
            </div>
          )}
        </>
      )}
    </div>
  );
}
