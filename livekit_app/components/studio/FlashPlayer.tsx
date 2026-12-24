'use client';

// Flash info parlé (backend/flash.py) : lecteur posé dans la carte d'Aujourd'hui, en capsule sur les autres vues (la
// lecture continue de l'une à l'autre), ouvert par la notification (/?flash=<id>) ou par « Écouter le flash info ». L'audio (≈ 1 Mo en MP3) est chargé en
// entier : la lecture et l'avance ne dépendent plus du réseau. Les boutons des écouteurs et de l'écran verrouillé
// (Media Session) le mettent en pause, le relancent et avancent de 15 s.
import { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { Pause, Play, X } from 'lucide-react';
import { shellPlayFlash } from './NativeAppSection';
import { errorText, httpMessage } from './http';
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

function hour(f: Flash): string {
  const at = new Date(f.at);
  return `${at.getHours()} h ${String(at.getMinutes()).padStart(2, '0')}`;
}

function label(f: Flash): string {
  const at = new Date(f.at);
  const day = at.toLocaleDateString('fr-FR', { weekday: 'long', day: 'numeric', month: 'long' });
  return `${day}, ${hour(f)}`;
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
  slot,
  onShow,
  place,
  lower = false,
}: {
  /** Place réservée dans la carte d'Aujourd'hui ; null : une autre vue est affichée, le lecteur est une capsule. */
  slot: HTMLElement | null;
  /** Capsule touchée : retour au lecteur entier, dans Aujourd'hui. */
  onShow: () => void;
  /** Où poser la capsule : sous la barre du haut (Chat, dont le bas est pris par la saisie), au-dessus des onglets,
   *  ou au-dessus du mini-lecteur de musique. */
  place: 'top' | 'bottom' | 'above-mini';
  /** En haut, sous la capsule « Enregistrement en cours ». */
  lower?: boolean;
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
        setError(errorText(e, true));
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

  // Posé dans la carte : il se montre (notification touchée sur une page défilée) et reprend le focus du bouton
  // ou de la capsule qu'il vient de remplacer.
  const region = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    if (!slot) return;
    region.current?.scrollIntoView({ block: 'nearest' });
    if (document.activeElement === document.body) region.current?.focus({ preventScroll: true });
  }, [slot, request.n]);

  const total = length || flash?.seconds || 0;
  const told =
    phase === 'loading'
      ? 'Chargement…'
      : phase === 'making'
        ? `Nova prépare ton flash (${slow ? '2 à 3 min' : 'une demi-minute'})…`
        : phase === 'error'
          ? error
          : phase === 'native'
            ? 'Joué par l’appli : écran verrouillé et écouteurs'
            : flash
              ? today(flash)
                ? `Préparé à ${hour(flash)}`
                : label(flash)
              : '';
  const play = (
    <button
      type="button"
      onClick={toggle}
      disabled={phase !== 'ready' && phase !== 'native'}
      aria-label={phase === 'native' ? 'Relancer' : playing ? 'Pause' : 'Lecture'}
      className={cx(
        'bg-sys-blue-fill hit-44 relative flex shrink-0 items-center justify-center rounded-full text-white disabled:opacity-40',
        slot ? 'h-11 w-11' : 'h-10 w-10'
      )}
    >
      {playing ? (
        <Pause className="h-5 w-5 fill-current" aria-hidden />
      ) : (
        <Play className="ml-0.5 h-5 w-5 fill-current" aria-hidden />
      )}
    </button>
  );
  const close = (
    <button
      type="button"
      onClick={onClose}
      aria-label="Fermer le flash info"
      className="text-label-2 hover:text-label hit-44 relative flex h-8 w-8 shrink-0 items-center justify-center rounded-full"
    >
      <X className="h-[18px] w-[18px]" aria-hidden />
    </button>
  );

  if (!slot)
    return (
      <div
        role="region"
        aria-label="Flash info"
        className={cx(
          'glass-thick animate-rise fixed inset-x-4 z-20 flex items-center gap-3 rounded-[20px] p-2 pr-3 lg:right-6 lg:left-auto lg:w-[360px]',
          place === 'top'
            ? lower
              ? 'top-[calc(env(safe-area-inset-top)+108px)] lg:top-16'
              : 'top-[calc(env(safe-area-inset-top)+60px)] lg:top-16'
            : place === 'bottom'
              ? 'bottom-[calc(max(env(safe-area-inset-bottom),10px)+62px)] lg:bottom-6'
              : 'bottom-[calc(max(env(safe-area-inset-bottom),10px)+130px)] lg:bottom-[92px]'
        )}
      >
        {play}
        <button
          type="button"
          onClick={onShow}
          aria-label="Flash info, ouvrir le lecteur"
          className="min-w-0 flex-1 text-left"
        >
          <span className="text-label text-subhead block font-medium">Flash info</span>
          <span className="text-label-2 text-footnote block truncate tabular-nums">
            {phase === 'ready' ? `${clock(time)} sur ${clock(total)}` : told}
          </span>
        </button>
        {/* À part : le temps qui passe ne doit pas être annoncé chaque seconde. */}
        <span role="status" className="sr-only">
          {phase === 'ready' ? '' : told}
        </span>
        {close}
      </div>
    );

  return createPortal(
    <div ref={region} tabIndex={-1} role="region" aria-label="Flash info" className="outline-none">
      <div className="flex items-center gap-3.5">
        {play}
        <div className="min-w-0 flex-1">
          <p className="text-label text-body lg:text-subhead">Flash info</p>
          <p
            className={cx(
              'text-footnote [overflow-wrap:anywhere]',
              phase === 'error' ? 'text-sys-red' : 'text-label-2'
            )}
            role="status"
          >
            {told}
          </p>
        </div>
        {close}
      </div>
      {(phase === 'ready' || phase === 'native') && flash && (
        <>
          {phase === 'ready' && (
            <div className="mt-3.5">
              <input
                type="range"
                aria-label="Position dans le flash"
                aria-valuetext={`${clock(time)} sur ${clock(total)}`}
                min={0}
                max={Math.max(1, total)}
                step="any"
                value={Math.min(time, total)}
                onChange={(e) => {
                  const a = audioRef.current;
                  if (a) a.currentTime = Number(e.target.value);
                  setTime(Number(e.target.value));
                }}
                className="range block w-full"
                // Le bouton (14 px) reste dans la piste : son centre va de 7 px à la largeur moins 7 px.
                style={
                  {
                    '--range': `calc(7px + (100% - 14px) * ${Math.min(time, total) / Math.max(1, total)})`,
                  } as React.CSSProperties
                }
              />
              <p
                aria-hidden
                className="text-label-2 text-footnote mt-1 flex justify-between tabular-nums"
              >
                <span>{clock(time)}</span>
                <span>{clock(total)}</span>
              </p>
            </div>
          )}
          <div className="text-sys-blue text-subhead -mb-2 flex gap-6">
            <button
              type="button"
              onClick={() => setShowText((v) => !v)}
              aria-expanded={showText}
              className="min-h-11"
            >
              {showText ? 'Masquer le texte' : 'Lire le texte'}
            </button>
            <button type="button" onClick={onRefresh} className="min-h-11">
              Actualiser
            </button>
          </div>
          {showText && (
            <div className="text-label text-subhead mt-1 mb-2 space-y-2.5 leading-relaxed">
              {flash.parts.map((p, i) => (
                <p key={i}>{p}</p>
              ))}
            </div>
          )}
        </>
      )}
    </div>,
    slot
  );
}
