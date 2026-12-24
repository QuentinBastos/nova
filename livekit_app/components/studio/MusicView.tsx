'use client';

// Vue Musique : le Spotify de l'utilisateur piloté depuis Nova (backend/spotify.py). En lecture : la pochette, le titre,
// les commandes ; l'appareil et le volume, la recherche et les playlists s'ouvrent en feuille. Rien ne joue : reprendre
// le dernier morceau, chercher, ou toucher une playlist. « Parler à Nova » fait tout à la voix (mains libres). Le
// mini-lecteur (MiniPlayer) montre ce qui joue sur les autres vues.
import { useCallback, useEffect, useRef, useState } from 'react';
import {
  AudioLines,
  Check,
  ChevronRight,
  Laptop,
  ListMusic,
  Music2,
  Pause,
  Play,
  Search,
  Shuffle,
  SkipBack,
  SkipForward,
  Smartphone,
  Speaker,
  X,
} from 'lucide-react';
import { toast } from 'sonner';
import { PageHeader, TopBar } from './PageHeader';
import { Group as Cells } from './SettingsRows';
import { Sheet } from './Sheet';
import { errorText, httpMessage } from './http';
import { IconButton, cx } from './ui';

type Item = {
  name: string;
  artists: string;
  uri: string;
  album: string;
  image: string;
  duration_ms: number;
};
export type PlayerState = {
  playing?: boolean;
  progress_ms?: number;
  shuffle?: boolean;
  item?: Item | null;
  device?: {
    id: string;
    name: string;
    type: string;
    volume: number | null;
    volume_ok: boolean;
  } | null;
};
type Device = { id: string; name: string; type: string; active: boolean };
type Hit = { name: string; uri: string; image: string; artists?: string; owner?: string };
type Results = { artists: Hit[]; tracks: Hit[]; albums: Hit[]; playlists: Hit[] };
type Playlist = { name: string; uri: string; image: string; tracks: number };
type Status = { linked: boolean; relink?: boolean; account: string };

const POLL_MS = 3000;

async function api<T>(path: string, body?: unknown): Promise<T> {
  const r = await fetch(`/backend/api/spotify/${path}`, {
    cache: 'no-store',
    ...(body === undefined
      ? {}
      : {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body),
        }),
  });
  const data = await r.json().catch(() => null);
  if (!r.ok)
    throw new Error((data as { detail?: string } | null)?.detail || httpMessage(r.status, true));
  return data as T;
}

/** Bouton d'une commande de Spotify : l'erreur (aucun appareil ouvert…) dite en clair. */
export async function spotifyControl(body: Record<string, unknown>): Promise<boolean> {
  try {
    await api('control', body);
    return true;
  } catch (e) {
    toast.error(errorText(e, true));
    return false;
  }
}

function clock(ms: number): string {
  const s = Math.max(0, Math.floor(ms / 1000));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
}

function DeviceIcon({ type, className }: { type: string; className?: string }) {
  const Icon = type === 'Smartphone' ? Smartphone : type === 'Computer' ? Laptop : Speaker;
  return <Icon className={className} />;
}

function Cover({ src, size, round }: { src?: string; size: string; round?: boolean }) {
  return src ? (
    // Pochettes servies par Spotify (i.scdn.co) : pas d'optimisation d'image possible sans serveur.
    // eslint-disable-next-line @next/next/no-img-element
    <img
      src={src}
      alt=""
      className={cx(size, 'shrink-0 object-cover', round ? 'rounded-full' : 'rounded-[8px]')}
    />
  ) : (
    <span
      className={cx(
        size,
        'bg-fill-2 flex shrink-0 items-center justify-center',
        round ? 'rounded-full' : 'rounded-[8px]'
      )}
    >
      <Music2 className="text-label-3 h-1/3 w-1/3" />
    </span>
  );
}

/** Ce qui joue : relu toutes les 3 s tant que la vue est à l'écran (`active`). */
export function useSpotifyPlayer(active: boolean, every = POLL_MS) {
  const [state, setState] = useState<PlayerState | null>(null);
  const [error, setError] = useState('');
  const reload = useCallback(async () => {
    try {
      setState(await api<PlayerState>('player'));
      setError('');
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Spotify ne répond pas');
    }
  }, []);
  useEffect(() => {
    if (!active) return;
    void reload();
    const timer = window.setInterval(() => {
      if (document.visibilityState === 'visible') void reload();
    }, every);
    // De retour sur Nova : la musique a pu être mise en pause ailleurs, le bouton ne doit pas dater.
    const back = () => {
      if (document.visibilityState === 'visible') void reload();
    };
    document.addEventListener('visibilitychange', back);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', back);
    };
  }, [active, every, reload]);
  return { state, error, reload, setState };
}

function Row({ hit, onPlay, round }: { hit: Hit; onPlay: (uri: string) => void; round?: boolean }) {
  const under = hit.artists || hit.owner;
  return (
    <button
      type="button"
      onClick={() => onPlay(hit.uri)}
      className="cell-press hover:bg-cell-hover flex min-h-[60px] w-full items-center gap-4 px-4 py-2 text-left transition-colors"
    >
      <Cover src={hit.image} size="h-11 w-11" round={round} />
      <span className="min-w-0 flex-1">
        <span className="text-label text-body lg:text-subhead block truncate">{hit.name}</span>
        {under && <span className="text-label-2 text-footnote block truncate">{under}</span>}
      </span>
    </button>
  );
}

function Hits({
  title,
  hits,
  onPlay,
  round,
}: {
  title: string;
  hits: Hit[];
  onPlay: (uri: string) => void;
  round?: boolean;
}) {
  if (!hits.length) return null;
  return (
    <div className="[--sep-inset:76px]">
      <Cells title={title}>
        {hits.map((h) => (
          <Row key={h.uri} hit={h} onPlay={onPlay} round={round} />
        ))}
      </Cells>
    </div>
  );
}

/** Curseur : suit le doigt, n'envoie qu'au lâcher. */
function Slider({
  label,
  value,
  max,
  step = 1,
  text,
  onChange,
  onCommit,
}: {
  label: string;
  value: number;
  max: number;
  step?: number;
  /** Valeur dite par les lecteurs d'écran. */
  text: string;
  onChange: (v: number) => void;
  onCommit: (v: number) => void;
}) {
  // L'événement « change » du navigateur (celui de React est « input ») : au lâcher, à la touche, et quand un lecteur
  // d'écran règle le curseur, qui n'envoie ni l'un ni l'autre.
  const ref = useRef<HTMLInputElement | null>(null);
  const commit = useRef(onCommit);
  commit.current = onCommit;
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const done = () => commit.current(Number(el.value));
    el.addEventListener('change', done);
    return () => el.removeEventListener('change', done);
  }, []);
  return (
    <input
      ref={ref}
      type="range"
      aria-label={label}
      aria-valuetext={text}
      min={0}
      max={max}
      step={step}
      value={Math.min(value, max)}
      onChange={(e) => onChange(Number(e.target.value))}
      style={
        { '--range': `${max ? (Math.min(value, max) / max) * 100 : 0}%` } as React.CSSProperties
      }
      className="range w-full"
    />
  );
}

// Dernier morceau vu sur cet appareil : proposé quand rien ne joue (Spotify ne le dit pas).
const LAST_KEY = 'nova.music.last';
function readLast(): Item | null {
  try {
    const it = JSON.parse(localStorage.getItem(LAST_KEY) ?? 'null') as Item | null;
    return it?.uri?.startsWith('spotify:track:') ? it : null;
  } catch {
    return null;
  }
}

export function MusicView({
  onTalk,
  onSettings,
}: {
  /** « Parler à Nova » : conversation vocale (« mets du Zutomayo », « suivant »…). */
  onTalk: () => void;
  onSettings: () => void;
}) {
  const [status, setStatus] = useState<Status | null>(null);
  const { state, error, reload, setState } = useSpotifyPlayer(Boolean(status?.linked));
  const [devices, setDevices] = useState<Device[]>([]);
  const [query, setQuery] = useState('');
  const [results, setResults] = useState<Results | null>(null);
  const [resultsFor, setResultsFor] = useState('');
  const [lists, setLists] = useState<Playlist[] | null>(null);
  const [volume, setVolume] = useState<number | null>(null);
  const searchSeq = useRef(0);
  const readDevices = useCallback(
    () =>
      api<Device[]>('devices')
        .then(setDevices)
        .catch(() => undefined),
    []
  );
  const [sheet, setSheet] = useState<'device' | 'search' | 'lists' | null>(null);
  // Curseur tenu : la relecture (toutes les 3 s) ne le ramène pas en arrière.
  const [seek, setSeek] = useState<number | null>(null);
  const [last, setLast] = useState<Item | null>(null);
  useEffect(() => setLast(readLast()), []);
  const played = state?.item;
  useEffect(() => {
    // Ni un épisode ni un fichier de l'ordinateur : Spotify ne sait pas les relancer par leur adresse.
    if (!played?.uri?.startsWith('spotify:track:')) return;
    setLast(played);
    try {
      localStorage.setItem(LAST_KEY, JSON.stringify(played));
    } catch {
      /* stockage indisponible : pas de « Reprendre » la prochaine fois */
    }
  }, [played]);
  // Entre deux relectures, l'avancée suit l'horloge au lieu de sauter.
  useEffect(() => {
    if (!state?.playing || error) return;
    const timer = window.setInterval(
      () => setState((s) => (s?.playing ? { ...s, progress_ms: (s.progress_ms ?? 0) + 1000 } : s)),
      1000
    );
    return () => window.clearInterval(timer);
  }, [state?.playing, error, setState]);

  useEffect(() => {
    api<Status>('status')
      .then(setStatus)
      .catch(() => setStatus({ linked: false, account: '' }));
  }, []);
  useEffect(() => {
    if (!status?.linked) return;
    void readDevices();
    api<Playlist[]>('playlists')
      .then(setLists)
      .catch(() => setLists([]));
  }, [status?.linked, readDevices]);
  useEffect(() => {
    if (state?.device?.volume != null) setVolume(state.device.volume);
  }, [state?.device?.volume]);

  // Recherche au fil de la frappe (après 350 ms sans frappe), la dernière demande gagne.
  useEffect(() => {
    // Comptée même vide : une réponse encore en route ne repose pas ses résultats sous un champ vidé.
    const seq = ++searchSeq.current;
    const q = query.trim();
    if (!q) {
      setResults(null);
      return;
    }
    const timer = window.setTimeout(() => {
      api<Results>(`search?q=${encodeURIComponent(q)}`)
        .then((r) => {
          if (seq !== searchSeq.current) return;
          setResults(r);
          setResultsFor(q);
        })
        .catch((e) => toast.error(`Recherche impossible : ${errorText(e)}`));
    }, 350);
    return () => window.clearTimeout(timer);
  }, [query]);

  const play = async (uri: string) => {
    try {
      await api('play', { uri });
      setSheet(null);
      setQuery('');
      window.setTimeout(() => void reload(), 700);
    } catch (e) {
      toast.error(errorText(e, true));
    }
  };
  const control = async (body: Record<string, unknown>, optimistic?: Partial<PlayerState>) => {
    if (optimistic) setState((s) => ({ ...(s ?? {}), ...optimistic }));
    if (await spotifyControl(body)) window.setTimeout(() => void reload(), 600);
    else void reload();
  };

  const item = state?.item;
  // Podcast ou publicité : Spotify peut jouer sans dire quoi, les commandes restent là.
  const on = Boolean(item || state?.playing);
  // Un morceau démarre pendant qu'on cherche : la recherche passe en feuille avec son texte, sans couper la frappe.
  const [wasOn, setWasOn] = useState(false);
  if (wasOn !== on) {
    setWasOn(on);
    if (on && query.trim()) setSheet((s) => s ?? 'search');
  }
  const [scrolled, setScrolled] = useState(false);
  const searchRef = useRef<HTMLInputElement | null>(null);
  const device = state?.device ?? devices.find((d) => d.active) ?? null;

  const searchField = (focus: boolean) => (
    <label className="bg-fill-3 focus-within:ring-sys-blue/60 flex h-11 items-center gap-2.5 rounded-full px-4 focus-within:ring-2 lg:h-10">
      <Search className="text-label-3 h-[18px] w-[18px] shrink-0" aria-hidden />
      <input
        ref={searchRef}
        type="search"
        autoFocus={focus}
        value={query}
        onChange={(e) => setQuery(e.target.value)}
        placeholder="Artiste, morceau, album…"
        aria-label="Chercher sur Spotify"
        className="text-label placeholder:text-label-3 min-w-0 flex-1 appearance-none bg-transparent text-[16px] outline-none lg:text-[14px] [&::-webkit-search-cancel-button]:hidden"
      />
      {query && (
        <button
          type="button"
          aria-label="Effacer"
          onClick={() => {
            setQuery('');
            searchRef.current?.focus();
          }}
          className="bg-fill hit-44 relative flex h-5 w-5 shrink-0 items-center justify-center rounded-full"
        >
          <X className="h-3 w-3" aria-hidden />
        </button>
      )}
    </label>
  );
  const none =
    results &&
    !(
      results.artists.length +
      results.tracks.length +
      results.playlists.length +
      results.albums.length
    );
  const found = results && (
    <div className="space-y-6">
      <Hits title="Artistes" hits={results.artists} onPlay={play} round />
      <Hits title="Morceaux" hits={results.tracks} onPlay={play} />
      <Hits title="Playlists" hits={results.playlists} onPlay={play} />
      <Hits title="Albums" hits={results.albums} onPlay={play} />
      {none && (
        <p className="text-label-2 text-subhead py-6 text-center">
          Rien trouvé pour « {query.trim()} ».
        </p>
      )}
    </div>
  );
  // Dit aux lecteurs d'écran que la recherche a répondu.
  const spoken = (
    <p role="status" className="sr-only">
      {results &&
        resultsFor === query.trim() &&
        (none ? 'Aucun résultat' : `Résultats pour ${resultsFor}`)}
    </p>
  );
  const playlists = (title?: string) =>
    status?.relink ? (
      <Cells title={title}>
        <div className="space-y-1 px-4 py-3">
          <p className="text-label-2 text-subhead lg:text-footnote">
            Pour voir tes playlists, relie ton compte de nouveau (Nova demande maintenant l’accès à
            tes playlists).
          </p>
          <button
            type="button"
            onClick={onSettings}
            className="hit-44 text-sys-blue text-subhead relative"
          >
            Réglages &gt; Spotify
          </button>
        </div>
      </Cells>
    ) : lists === null ? (
      <div
        className="bg-fill-3 rounded-card h-24 animate-pulse motion-reduce:animate-none"
        aria-hidden
      />
    ) : lists.length === 0 ? (
      <p className="text-label-2 text-subhead px-4">Aucune playlist.</p>
    ) : (
      <div className="[--sep-inset:76px]">
        <Cells title={title} label="Playlists">
          {lists.map((p) => (
            <Row
              key={p.uri}
              hit={{ ...p, owner: `${p.tracks} titre${p.tracks > 1 ? 's' : ''}` }}
              onPlay={play}
            />
          ))}
        </Cells>
      </div>
    );

  const openDevices = () => {
    void readDevices();
    setSheet('device');
  };
  const loadingPlayer = Boolean(status?.linked && state === null && !error);
  const progress = seek ?? Math.min(state?.progress_ms ?? 0, item?.duration_ms ?? 0);

  return (
    <div
      onScroll={(e) => setScrolled(e.currentTarget.scrollTop > 4)}
      className="flex min-h-0 flex-1 scroll-pt-16 flex-col overflow-y-auto px-4 lg:scroll-pt-0 lg:px-7 lg:pt-6"
    >
      <div className="mx-auto flex w-full max-w-3xl flex-col pb-28 lg:pb-8">
        {status?.linked && on ? (
          <>
            {/* En lecture, la pochette tient lieu de grand titre. */}
            <TopBar
              title="Musique"
              solid={scrolled}
              actions={
                <IconButton
                  icon={Search}
                  label="Chercher sur Spotify"
                  onClick={() => setSheet('search')}
                />
              }
              className="sticky top-0 z-[15] -mx-4 lg:hidden"
            />
            <div className="lg:mb-2 lg:flex lg:items-center">
              <h1 className="text-label text-title1 sr-only flex-1 font-bold tracking-tight lg:not-sr-only">
                Musique
              </h1>
              <IconButton
                icon={Search}
                label="Chercher sur Spotify"
                className="hidden lg:flex"
                onClick={() => setSheet('search')}
              />
            </div>
            <section
              aria-label="En cours"
              className="mx-auto flex w-full max-w-[326px] flex-col pt-3 lg:pt-0"
            >
              {/* Écran bas : la pochette rapetisse, les commandes restent visibles. */}
              <div className="mx-auto aspect-square w-full max-w-[max(160px,calc(100dvh-29rem))]">
                <Cover src={item?.image} size="h-full w-full rounded-[14px]!" />
              </div>
              <p className="text-label text-title2 mt-6 line-clamp-2 font-semibold">
                {item?.name || 'Lecture en cours'}
              </p>
              <p className="text-label-2 text-body mt-0.5 min-h-6 truncate">{item?.artists}</p>
              {error && <p className="text-label-2 text-footnote mt-1">Spotify ne répond pas</p>}
              {item && (
                <div className="mt-4">
                  <Slider
                    label="Position dans le morceau"
                    value={progress}
                    max={Math.max(1, item.duration_ms)}
                    step={1000}
                    text={`${clock(progress)} sur ${clock(item.duration_ms)}`}
                    onChange={setSeek}
                    onCommit={(v) => {
                      setSeek(null);
                      void control({ action: 'seek', position_ms: v }, { progress_ms: v });
                    }}
                  />
                  <div className="text-label-2 text-footnote mt-1 flex justify-between tabular-nums">
                    <span>{clock(progress)}</span>
                    <span>{clock(item.duration_ms)}</span>
                  </div>
                </div>
              )}
              <div className="mt-2 flex items-center justify-between">
                <button
                  type="button"
                  aria-label="Aléatoire"
                  aria-pressed={Boolean(state?.shuffle)}
                  onClick={() =>
                    void control(
                      { action: 'shuffle', state: !state?.shuffle },
                      { shuffle: !state?.shuffle }
                    )
                  }
                  className={cx(
                    'flex h-11 w-11 shrink-0 items-center justify-center rounded-full transition-colors',
                    state?.shuffle ? 'bg-sys-green/15 text-sys-green' : 'text-label hover:bg-fill-3'
                  )}
                >
                  <Shuffle className="h-5 w-5" aria-hidden />
                </button>
                <button
                  type="button"
                  aria-label="Morceau précédent"
                  onClick={() => void control({ action: 'previous' })}
                  className="text-label hover:bg-fill-3 flex h-[52px] w-[52px] shrink-0 items-center justify-center rounded-full transition-colors"
                >
                  <SkipBack className="h-7 w-7 fill-current" aria-hidden />
                </button>
                <button
                  type="button"
                  aria-label={state?.playing ? 'Pause' : 'Lecture'}
                  onClick={() =>
                    void control(
                      { action: state?.playing ? 'pause' : 'resume' },
                      { playing: !state?.playing }
                    )
                  }
                  className="bg-label flex h-[68px] w-[68px] shrink-0 items-center justify-center rounded-full text-black transition-transform active:scale-95"
                >
                  {state?.playing ? (
                    <Pause className="h-7 w-7 fill-current" aria-hidden />
                  ) : (
                    <Play className="ml-1 h-7 w-7 fill-current" aria-hidden />
                  )}
                </button>
                <button
                  type="button"
                  aria-label="Morceau suivant"
                  onClick={() => void control({ action: 'next' })}
                  className="text-label hover:bg-fill-3 flex h-[52px] w-[52px] shrink-0 items-center justify-center rounded-full transition-colors"
                >
                  <SkipForward className="h-7 w-7 fill-current" aria-hidden />
                </button>
                <button
                  type="button"
                  aria-label="Parler à Nova"
                  title="« Mets du jazz », « suivant », « baisse le son »"
                  onClick={onTalk}
                  className="text-label hover:bg-fill-3 flex h-11 w-11 shrink-0 items-center justify-center rounded-full transition-colors"
                >
                  <AudioLines className="h-5 w-5" aria-hidden />
                </button>
              </div>
              <div className="mt-6 flex flex-wrap justify-center gap-2.5">
                {device && (
                  <button
                    type="button"
                    onClick={openDevices}
                    aria-haspopup="dialog"
                    className="bg-fill-2 text-label hover:bg-fill text-footnote hit-44 relative flex h-[34px] max-w-full min-w-0 items-center gap-2 rounded-full px-3.5 font-medium transition-colors"
                  >
                    <DeviceIcon type={device.type} className="h-4 w-4 shrink-0" />
                    <span className="truncate">{device.name}</span>
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => setSheet('lists')}
                  aria-haspopup="dialog"
                  className="bg-fill-2 text-label hover:bg-fill text-footnote hit-44 relative flex h-[34px] items-center gap-2 rounded-full px-3.5 font-medium transition-colors"
                >
                  <ListMusic className="h-4 w-4 shrink-0" aria-hidden />
                  Playlists
                </button>
              </div>
            </section>
          </>
        ) : (
          <>
            <PageHeader
              title="Musique"
              subtitle={
                status?.linked && !loadingPlayer
                  ? error
                    ? 'Spotify ne répond pas'
                    : 'Rien ne joue'
                  : undefined
              }
            />
            {status && !status.linked && (
              <div className="px-5 py-14 text-center">
                <p className="text-label text-title3 font-semibold">
                  Spotify n’est pas relié à Nova.
                </p>
                <p className="text-label-2 text-subhead mx-auto mt-2 max-w-sm">
                  Relie ton compte (Spotify Premium) pour voir ce qui joue, chercher un morceau et
                  piloter la musique du téléphone, aussi à la voix : « mets du jazz », « suivant ».
                </p>
                <button
                  type="button"
                  onClick={onSettings}
                  className="bg-sys-blue-fill text-headline lg:text-subhead mt-6 inline-flex h-[50px] items-center rounded-full px-6 font-semibold text-white lg:h-10"
                >
                  Relier Spotify
                </button>
              </div>
            )}
            {status?.linked && !loadingPlayer && (
              <div className="space-y-6">
                {error && <p className="text-label-2 text-subhead px-4">{error}</p>}
                <div className="[--sep-inset:76px]">
                  <Cells label="Reprendre">
                    {last && (
                      <button
                        type="button"
                        onClick={() => void play(last.uri)}
                        className="cell-press hover:bg-cell-hover flex min-h-[60px] w-full items-center gap-4 px-4 py-2 text-left transition-colors"
                      >
                        <Cover src={last.image} size="h-11 w-11" />
                        <span className="min-w-0 flex-1">
                          <span className="text-label text-body lg:text-subhead block">
                            Reprendre
                          </span>
                          <span className="text-label-2 text-footnote block truncate">
                            {[last.name, last.artists].filter(Boolean).join(', ')}
                          </span>
                        </span>
                        <Play className="text-label h-5 w-5 shrink-0 fill-current" aria-hidden />
                      </button>
                    )}
                    <button
                      type="button"
                      onClick={openDevices}
                      aria-haspopup="dialog"
                      className="cell-press hover:bg-cell-hover flex min-h-11 w-full items-center gap-4 px-4 text-left transition-colors"
                    >
                      <span className="flex w-11 justify-center">
                        <DeviceIcon type={device?.type ?? ''} className="text-label-2 h-5 w-5" />
                      </span>
                      <span className="text-label text-body lg:text-subhead min-w-0 flex-1 truncate">
                        {device?.name ?? 'Choisir un appareil'}
                      </span>
                      <ChevronRight className="text-label-4 h-4 w-4 shrink-0" aria-hidden />
                    </button>
                  </Cells>
                </div>
                {searchField(false)}
                {spoken}
                {found || playlists('Tes playlists')}
                <Cells label="À la voix">
                  <button
                    type="button"
                    onClick={onTalk}
                    className="cell-press hover:bg-cell-hover flex min-h-[60px] w-full items-center gap-4 px-4 py-2 text-left transition-colors"
                  >
                    <span className="flex w-11 shrink-0 justify-center">
                      <AudioLines className="text-label h-5 w-5" aria-hidden />
                    </span>
                    <span className="min-w-0 flex-1">
                      <span className="text-label text-body lg:text-subhead block">
                        Parler à Nova
                      </span>
                      <span className="text-label-2 text-footnote block">
                        « Mets quelque chose de calme »
                      </span>
                    </span>
                  </button>
                </Cells>
              </div>
            )}
          </>
        )}
      </div>

      {sheet === 'device' && (
        <Sheet label="Jouer sur" title="Jouer sur" onClose={() => setSheet(null)}>
          {() => (
            <div className="space-y-6">
              {devices.length > 0 && (
                <div className="[--sep-inset:52px]">
                  <Cells label="Appareils">
                    {devices.map((d) => {
                      const on = d.id === state?.device?.id || (!state?.device && d.active);
                      return (
                        <button
                          key={d.id}
                          type="button"
                          aria-pressed={on}
                          onClick={() =>
                            !on &&
                            void control({ action: 'transfer', device_id: d.id }).then(readDevices)
                          }
                          className="cell-press hover:bg-cell-hover text-body lg:text-subhead flex min-h-11 w-full items-center gap-4 px-4 text-left transition-colors"
                        >
                          <DeviceIcon type={d.type} className="text-label-2 h-5 w-5 shrink-0" />
                          <span className="text-label min-w-0 flex-1 truncate">{d.name}</span>
                          {on && <Check className="text-sys-blue h-5 w-5 shrink-0" aria-hidden />}
                        </button>
                      );
                    })}
                  </Cells>
                </div>
              )}
              {!devices.length && (
                <p className="text-label-2 text-subhead px-4">
                  Aucun appareil : ouvre Spotify sur le téléphone ou l’ordinateur.
                </p>
              )}
              {state?.device?.volume_ok && volume != null && (
                <div className="px-4">
                  <p className="text-label-2 text-footnote mb-1.5 font-semibold">Volume</p>
                  <Slider
                    label="Volume"
                    value={volume}
                    max={100}
                    text={`${volume} %`}
                    onChange={setVolume}
                    onCommit={(v) => void control({ action: 'volume', volume: v })}
                  />
                </div>
              )}
            </div>
          )}
        </Sheet>
      )}
      {sheet === 'search' && (
        <Sheet
          label="Chercher sur Spotify"
          title="Chercher"
          onClose={() => {
            setSheet(null);
            setQuery('');
          }}
        >
          {() => (
            <div className="min-h-[50dvh] space-y-6 pt-1">
              {searchField(true)}
              {spoken}
              {found}
            </div>
          )}
        </Sheet>
      )}
      {sheet === 'lists' && (
        <Sheet label="Tes playlists" title="Tes playlists" onClose={() => setSheet(null)}>
          {() => playlists()}
        </Sheet>
      )}
    </div>
  );
}

/** Mini-lecteur des autres vues : ce qui joue sur Spotify, pause/lecture et suivant ; touché, ouvre Musique. */
export function MiniPlayer({
  onOpen,
  enabled,
  onShown,
}: {
  onOpen: () => void;
  enabled: boolean;
  /** Montré ou caché : la page laisse de la place en bas pour ne rien cacher sous lui. */
  onShown?: (shown: boolean) => void;
}) {
  const { state, reload, setState } = useSpotifyPlayer(enabled, 10000);
  const item = state?.item;
  const shown = Boolean(enabled && item && state?.playing);
  useEffect(() => {
    onShown?.(shown);
    return () => onShown?.(false);
  }, [shown, onShown]);
  if (!shown || !item) return null;
  return (
    <div className="glass flex items-center gap-3 rounded-[18px] p-2 pr-3 shadow-[0_8px_30px_-10px_rgb(0_0_0/0.5)]">
      <button
        type="button"
        onClick={onOpen}
        className="flex min-w-0 flex-1 items-center gap-3 text-left"
      >
        <Cover src={item.image} size="h-10 w-10" />
        <span className="min-w-0 flex-1">
          <span className="text-label text-subhead block truncate font-medium">{item.name}</span>
          <span className="text-label-2 text-footnote block truncate">{item.artists}</span>
        </span>
      </button>
      {/* Zones de toucher côte à côte, sans se recouvrir. */}
      <div className="-mr-2 flex shrink-0">
        <button
          type="button"
          aria-label="Pause"
          onClick={() => {
            setState((s) => ({ ...(s ?? {}), playing: false }));
            void spotifyControl({ action: 'pause' }).then(() => void reload());
          }}
          className="text-label hit-44 relative flex h-10 w-11 items-center justify-center"
        >
          <Pause className="h-5 w-5" />
        </button>
        <button
          type="button"
          aria-label="Morceau suivant"
          onClick={() =>
            void spotifyControl({ action: 'next' }).then(() => window.setTimeout(reload, 600))
          }
          className="text-label hit-44 relative flex h-10 w-11 items-center justify-center"
        >
          <SkipForward className="h-5 w-5" />
        </button>
      </div>
    </div>
  );
}
