'use client';

// Vue Musique : le Spotify de l'utilisateur piloté depuis Nova (backend/spotify.py) — ce qui joue avec sa pochette,
// lecture, pause, suivant, aléatoire, volume, avancée, choix de l'appareil, recherche et playlists à toucher pour
// les jouer, et « Parler à Nova » pour tout faire à la voix (mains libres). Le mini-lecteur (MiniPlayer) montre ce
// qui joue sur les autres vues.
import { useCallback, useEffect, useRef, useState } from 'react';
import {
  Laptop,
  Menu,
  Mic,
  Music2,
  Pause,
  Play,
  Search,
  Shuffle,
  SkipBack,
  SkipForward,
  Smartphone,
  Speaker,
} from 'lucide-react';
import { toast } from 'sonner';
import { httpMessage } from './http';
import { IconButton, SectionHeader, cx } from './ui';
import { PageHeader } from './work/Workspace';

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
    toast.error(e instanceof Error ? e.message : 'Spotify ne répond pas');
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
      className={cx(size, 'shrink-0 object-cover', round ? 'rounded-full' : 'rounded-[10px]')}
    />
  ) : (
    <span
      className={cx(
        size,
        'bg-fill-2 flex shrink-0 items-center justify-center',
        round ? 'rounded-full' : 'rounded-[10px]'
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
    return () => window.clearInterval(timer);
  }, [active, every, reload]);
  return { state, error, reload, setState };
}

function Row({ hit, onPlay, round }: { hit: Hit; onPlay: (uri: string) => void; round?: boolean }) {
  return (
    <li>
      <button
        type="button"
        onClick={() => onPlay(hit.uri)}
        className="cell-press flex min-h-14 w-full items-center gap-3 px-3 py-2 text-left"
      >
        <Cover src={hit.image} size="h-11 w-11" round={round} />
        <span className="min-w-0 flex-1">
          <span className="text-label text-subhead block truncate">{hit.name}</span>
          {(hit.artists || hit.owner) && (
            <span className="text-label-2 text-footnote block truncate">
              {hit.artists || hit.owner}
            </span>
          )}
        </span>
        <Play className="text-sys-green h-4 w-4 shrink-0" />
      </button>
    </li>
  );
}

function Group({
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
    <section className="space-y-1.5">
      <SectionHeader>
        <span className="text-footnote font-semibold">{title}</span>
      </SectionHeader>
      <ul className="cell rounded-card divide-separator divide-y overflow-hidden">
        {hits.map((h) => (
          <Row key={h.uri} hit={h} onPlay={onPlay} round={round} />
        ))}
      </ul>
    </section>
  );
}

export function MusicView({
  onMenu,
  menuOpen = false,
  onTalk,
  onSettings,
}: {
  onMenu?: () => void;
  menuOpen?: boolean;
  /** « Parler à Nova » : conversation vocale (« mets du Zutomayo », « suivant »…). */
  onTalk: () => void;
  onSettings: () => void;
}) {
  const [status, setStatus] = useState<Status | null>(null);
  const { state, error, reload, setState } = useSpotifyPlayer(Boolean(status?.linked));
  const [devices, setDevices] = useState<Device[]>([]);
  const [query, setQuery] = useState('');
  const [results, setResults] = useState<Results | null>(null);
  const [lists, setLists] = useState<Playlist[] | null>(null);
  const [volume, setVolume] = useState<number | null>(null);
  const searchSeq = useRef(0);

  useEffect(() => {
    api<Status>('status')
      .then(setStatus)
      .catch(() => setStatus({ linked: false, account: '' }));
  }, []);
  useEffect(() => {
    if (!status?.linked) return;
    api<Device[]>('devices')
      .then(setDevices)
      .catch(() => undefined);
    api<Playlist[]>('playlists')
      .then(setLists)
      .catch(() => setLists([]));
  }, [status?.linked]);
  useEffect(() => {
    if (state?.device?.volume != null) setVolume(state.device.volume);
  }, [state?.device?.volume]);

  // Recherche au fil de la frappe (après 350 ms sans frappe), la dernière demande gagne.
  useEffect(() => {
    const q = query.trim();
    if (!q) {
      setResults(null);
      return;
    }
    const seq = ++searchSeq.current;
    const timer = window.setTimeout(() => {
      api<Results>(`search?q=${encodeURIComponent(q)}`)
        .then((r) => seq === searchSeq.current && setResults(r))
        .catch((e) => toast.error(e instanceof Error ? e.message : 'Recherche impossible'));
    }, 350);
    return () => window.clearTimeout(timer);
  }, [query]);

  const play = async (uri: string) => {
    try {
      await api('play', { uri });
      window.setTimeout(() => void reload(), 700);
    } catch (e) {
      toast.error(e instanceof Error ? e.message : 'Spotify ne répond pas');
    }
  };
  const control = async (body: Record<string, unknown>, optimistic?: Partial<PlayerState>) => {
    if (optimistic) setState((s) => ({ ...(s ?? {}), ...optimistic }));
    if (await spotifyControl(body)) window.setTimeout(() => void reload(), 600);
    else void reload();
  };

  const item = state?.item;
  const header = (
    <PageHeader
      title="Musique"
      subtitle={status?.linked ? `Spotify · ${status.account}` : 'Spotify'}
      actions={
        onMenu && (
          <span className="lg:hidden">
            <IconButton
              icon={Menu}
              label="Conversations et machines"
              onClick={onMenu}
              expanded={menuOpen}
            />
          </span>
        )
      }
    />
  );

  return (
    <div className="flex min-h-0 flex-1 flex-col overflow-y-auto px-4 pt-4 lg:px-7 lg:pt-6">
      <div className="mx-auto w-full max-w-3xl space-y-6 pb-28 lg:pb-8">
        {header}
        {status && !status.linked && (
          <div className="cell rounded-card space-y-2 px-4 py-3.5">
            <p className="text-label text-subhead">Spotify n’est pas relié à Nova.</p>
            <p className="text-label-2 text-footnote">
              Relie ton compte (Spotify Premium) pour voir ce qui joue, chercher un morceau ou une
              playlist et piloter la musique du téléphone, aussi à la voix : « mets du jazz », «
              suivant ».
            </p>
            <button
              type="button"
              onClick={onSettings}
              className="hit-44 text-sys-blue text-subhead relative font-semibold"
            >
              Réglages &gt; Spotify
            </button>
          </div>
        )}
        {status?.linked && (
          <>
            {/* Ce qui joue */}
            <section aria-label="En cours" className="cell rounded-card space-y-3 p-4">
              <div className="flex items-center gap-4">
                <Cover src={item?.image} size="h-24 w-24 lg:h-28 lg:w-28" />
                <div className="min-w-0 flex-1">
                  <p className="text-label text-headline truncate font-semibold">
                    {item?.name || (error ? 'Spotify ne répond pas' : 'Rien ne joue')}
                  </p>
                  <p className="text-label-2 text-subhead truncate">
                    {item ? item.artists : error || 'Lance un artiste ou une playlist ci-dessous'}
                  </p>
                  {state?.device && (
                    <p className="text-label-3 text-footnote mt-1 flex items-center gap-1 truncate">
                      <DeviceIcon type={state.device.type} className="h-3.5 w-3.5" />
                      {state.device.name}
                    </p>
                  )}
                </div>
              </div>
              {item && (
                <div className="flex items-center gap-2">
                  <span className="text-label-2 text-caption w-9 tabular-nums">
                    {clock(state?.progress_ms ?? 0)}
                  </span>
                  <input
                    type="range"
                    aria-label="Position dans le morceau"
                    min={0}
                    max={Math.max(1, item.duration_ms)}
                    step={1000}
                    value={Math.min(state?.progress_ms ?? 0, item.duration_ms)}
                    onChange={(e) =>
                      setState((s) => ({ ...(s ?? {}), progress_ms: Number(e.target.value) }))
                    }
                    onPointerUp={(e) =>
                      void control({
                        action: 'seek',
                        position_ms: Number((e.target as HTMLInputElement).value),
                      })
                    }
                    className="accent-sys-green h-1 flex-1"
                  />
                  <span className="text-label-2 text-caption w-9 text-right tabular-nums">
                    {clock(item.duration_ms)}
                  </span>
                </div>
              )}
              <div className="flex items-center justify-center gap-5">
                <button
                  type="button"
                  aria-label={state?.shuffle ? 'Aléatoire activé' : 'Aléatoire désactivé'}
                  aria-pressed={Boolean(state?.shuffle)}
                  onClick={() =>
                    void control(
                      { action: 'shuffle', state: !state?.shuffle },
                      { shuffle: !state?.shuffle }
                    )
                  }
                  className={cx(
                    'hit-44 relative',
                    state?.shuffle ? 'text-sys-green' : 'text-label-2'
                  )}
                >
                  <Shuffle className="h-5 w-5" />
                </button>
                <button
                  type="button"
                  aria-label="Morceau précédent"
                  onClick={() => void control({ action: 'previous' })}
                  className="text-label hit-44 relative"
                >
                  <SkipBack className="h-6 w-6" />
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
                  className="bg-sys-green flex h-14 w-14 items-center justify-center rounded-full text-black"
                >
                  {state?.playing ? (
                    <Pause className="h-6 w-6" />
                  ) : (
                    <Play className="ml-0.5 h-6 w-6" />
                  )}
                </button>
                <button
                  type="button"
                  aria-label="Morceau suivant"
                  onClick={() => void control({ action: 'next' })}
                  className="text-label hit-44 relative"
                >
                  <SkipForward className="h-6 w-6" />
                </button>
                <span className="w-5" aria-hidden />
              </div>
              {state?.device?.volume_ok && volume != null && (
                <label className="flex items-center gap-2">
                  <span className="text-label-2 text-footnote">Volume</span>
                  <input
                    type="range"
                    min={0}
                    max={100}
                    value={volume}
                    onChange={(e) => setVolume(Number(e.target.value))}
                    onPointerUp={(e) =>
                      void control({
                        action: 'volume',
                        volume: Number((e.target as HTMLInputElement).value),
                      })
                    }
                    className="accent-sys-green h-1 flex-1"
                  />
                </label>
              )}
            </section>

            {/* Mains libres */}
            <button
              type="button"
              onClick={onTalk}
              className="cell cell-press rounded-card flex min-h-14 w-full items-center gap-3 px-4 py-3 text-left"
            >
              <span className="bg-sys-blue flex h-9 w-9 shrink-0 items-center justify-center rounded-full text-white">
                <Mic className="h-4.5 w-4.5" />
              </span>
              <span className="min-w-0 flex-1">
                <span className="text-label text-body block">Parler à Nova</span>
                <span className="text-label-2 text-footnote block">
                  « Mets du Zutomayo », « suivant », « baisse le son », « c’est quoi ce morceau ? »
                </span>
              </span>
            </button>

            {/* Appareils */}
            {devices.length > 1 && (
              <section className="space-y-1.5">
                {/* Pastilles hors cellule, depuis le bord : le titre garde son retrait d'avant (12 px). */}
                <SectionHeader className="px-3">
                  <span className="text-footnote font-semibold">Jouer sur</span>
                </SectionHeader>
                <div className="flex flex-wrap gap-2">
                  {devices.map((d) => {
                    const on = d.id === state?.device?.id || (!state?.device && d.active);
                    return (
                      <button
                        key={d.id}
                        type="button"
                        aria-pressed={on}
                        onClick={() =>
                          !on &&
                          void control({ action: 'transfer', device_id: d.id }).then(() =>
                            api<Device[]>('devices')
                              .then(setDevices)
                              .catch(() => undefined)
                          )
                        }
                        className={cx(
                          'text-footnote flex h-9 items-center gap-1.5 rounded-full px-3 font-medium',
                          on ? 'bg-sys-green text-black' : 'bg-fill-2 text-label'
                        )}
                      >
                        <DeviceIcon type={d.type} className="h-3.5 w-3.5" />
                        {d.name}
                      </button>
                    );
                  })}
                </div>
              </section>
            )}

            {/* Recherche */}
            <section className="space-y-3">
              <label className="bg-fill-2 flex h-11 items-center gap-2 rounded-[12px] px-3">
                <Search className="text-label-3 h-4 w-4 shrink-0" />
                <input
                  type="search"
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  placeholder="Artiste, morceau, album, playlist…"
                  aria-label="Chercher sur Spotify"
                  className="text-label min-w-0 flex-1 bg-transparent text-[16px] outline-none lg:text-[14px]"
                />
              </label>
              {results && (
                <div className="space-y-4">
                  <Group title="Artistes" hits={results.artists} onPlay={play} round />
                  <Group title="Morceaux" hits={results.tracks} onPlay={play} />
                  <Group title="Playlists" hits={results.playlists} onPlay={play} />
                  <Group title="Albums" hits={results.albums} onPlay={play} />
                </div>
              )}
            </section>

            {/* Playlists de l'utilisateur */}
            {!results && (
              <section className="space-y-1.5">
                <SectionHeader>
                  <span className="text-footnote font-semibold">Tes playlists</span>
                </SectionHeader>
                {status.relink ? (
                  <div className="cell rounded-card space-y-1 px-4 py-3">
                    <p className="text-label-2 text-footnote">
                      Pour voir tes playlists, relie ton compte de nouveau (Nova demande maintenant
                      l’accès à tes playlists).
                    </p>
                    <button
                      type="button"
                      onClick={onSettings}
                      className="hit-44 text-sys-blue text-subhead relative font-semibold"
                    >
                      Réglages &gt; Spotify
                    </button>
                  </div>
                ) : lists === null ? (
                  <div className="bg-fill-2 rounded-card h-24 animate-pulse" aria-hidden />
                ) : lists.length === 0 ? (
                  <p className="cell rounded-card text-label-2 text-subhead px-4 py-3">
                    Aucune playlist.
                  </p>
                ) : (
                  <ul className="cell rounded-card divide-separator divide-y overflow-hidden">
                    {lists.map((p) => (
                      <Row
                        key={p.uri}
                        hit={{ ...p, owner: `${p.tracks} titre${p.tracks > 1 ? 's' : ''}` }}
                        onPlay={play}
                      />
                    ))}
                  </ul>
                )}
              </section>
            )}
          </>
        )}
      </div>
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
      <button
        type="button"
        aria-label="Pause"
        onClick={() => {
          setState((s) => ({ ...(s ?? {}), playing: false }));
          void spotifyControl({ action: 'pause' }).then(() => void reload());
        }}
        className="text-label hit-44 relative"
      >
        <Pause className="h-5 w-5" />
      </button>
      <button
        type="button"
        aria-label="Morceau suivant"
        onClick={() =>
          void spotifyControl({ action: 'next' }).then(() => window.setTimeout(reload, 600))
        }
        className="text-label hit-44 relative"
      >
        <SkipForward className="h-5 w-5" />
      </button>
    </div>
  );
}
