'use client';

// Réglages > Connecteurs : les serveurs MCP de mcp.yaml (une seule liste pour l'IA locale, Claude et Gemini).
// Pour l'IA locale : état de chaque serveur, ses outils, l'allumer ou le couper, le relancer après une panne,
// et relire mcp.yaml après l'avoir modifié, sans redémarrer Nova.
import { useCallback, useEffect, useState } from 'react';
import { ChevronDown, FileCog, Loader2, Plug, RotateCw } from 'lucide-react';
import { toast } from 'sonner';
import { errorText, httpMessage } from './http';
import { SectionHeader, Switch, cx } from './ui';

type McpState = 'ready' | 'starting' | 'idle' | 'error' | 'off' | 'ignored' | 'elsewhere';

type McpServer = {
  name: string;
  targets: string[];
  local: boolean;
  state: McpState;
  detail: string;
  tools: string[];
  missing?: string[];
  enabled: boolean;
  /** Coffre déverrouillable (Bitwarden) : le serveur expose status, unlock et lock. */
  vault?: boolean;
};

const VAULT: Record<string, { text: string; tone: 'ok' | 'warn' | 'dim' }> = {
  unlocked: { text: 'Déverrouillé', tone: 'ok' },
  locked: { text: 'Verrouillé', tone: 'warn' },
  unauthenticated: { text: 'Non connecté', tone: 'dim' },
};

const TARGETS: Record<string, string> = { local: 'IA locale', claude: 'Claude', gemini: 'Gemini' };

async function post<T>(path: string, body?: unknown): Promise<T> {
  const r = await fetch(`/backend/api/mcp${path}`, {
    method: 'POST',
    headers: body ? { 'Content-Type': 'application/json' } : undefined,
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = (await r.json().catch(() => ({}))) as T & { detail?: string };
  if (!r.ok) throw new Error(data.detail || httpMessage(r.status));
  return data;
}

/** Nom court d'un outil (« bitwarden_get » → « get ») : le serveur est déjà écrit au-dessus. */
const shortTool = (server: string, tool: string) =>
  tool.startsWith(`${server.replace(/\W/g, '_')}_`) ? tool.slice(server.length + 1) : tool;

function stateText(s: McpServer): { text: string; tone: 'ok' | 'warn' | 'bad' | 'dim' } {
  switch (s.state) {
    case 'ready':
      return {
        text: `Prêt · ${s.tools.length} outil${s.tools.length > 1 ? 's' : ''}`,
        tone: 'ok',
      };
    case 'idle':
      return { text: 'Arrêté, relancé au prochain appel', tone: 'warn' };
    case 'starting':
      return { text: 'Démarrage…', tone: 'dim' };
    case 'error':
      return { text: s.detail || 'En panne', tone: 'bad' };
    case 'off':
      return { text: 'Coupé pour l’IA locale', tone: 'dim' };
    case 'ignored':
      return { text: `Ignoré : ${s.detail}`, tone: 'dim' };
    default:
      return {
        text: `Pour ${s.targets.map((t) => TARGETS[t] ?? t).join(' et ') || 'personne'}`,
        tone: 'dim',
      };
  }
}

export function ConnectorsSection({ open }: { open: boolean }) {
  const [servers, setServers] = useState<McpServer[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  // mcp.yaml cassé au démarrage de Nova : aucun serveur, et la raison.
  const [configError, setConfigError] = useState('');
  const [tick, setTick] = useState(0);
  const [busy, setBusy] = useState<string | null>(null);
  const [shown, setShown] = useState<string | null>(null);
  // État de chaque coffre (Bitwarden) : verrouillé / déverrouillé, lu par son outil « status ».
  const [vault, setVault] = useState<Record<string, string>>({});

  const refreshVault = useCallback(async (name: string) => {
    try {
      const r = await fetch(`/backend/api/mcp/${encodeURIComponent(name)}/vault`, {
        cache: 'no-store',
      });
      if (r.ok) {
        const { status } = (await r.json()) as { status: string };
        setVault((v) => ({ ...v, [name]: status }));
      }
    } catch {
      /* lecture d'état : sans gravité */
    }
  }, []);

  const load = useCallback(async () => {
    try {
      const r = await fetch('/backend/api/mcp', { cache: 'no-store' });
      if (!r.ok) throw new Error(httpMessage(r.status));
      const data = (await r.json()) as { servers: McpServer[]; error?: string };
      setServers(data.servers);
      setConfigError(data.error ?? '');
      setError(null);
      for (const s of data.servers) if (s.vault && s.state === 'ready') void refreshVault(s.name);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setTick((t) => t + 1);
    }
  }, [refreshVault]);
  useEffect(() => {
    if (open) void load();
  }, [open, load]);
  // Un serveur qui démarre (npx le télécharge parfois) : l'état se relit jusqu'à ce qu'il soit prêt.
  useEffect(() => {
    if (!open || !servers?.some((s) => s.state === 'starting')) return;
    // `tick` : relu même si la lecture précédente a échoué (sinon « Démarrage… » restait affiché).
    const t = window.setTimeout(() => void load(), 2000);
    return () => window.clearTimeout(t);
  }, [open, servers, tick, load]);

  const replace = (one: McpServer) =>
    setServers((cur) => cur?.map((s) => (s.name === one.name ? one : s)) ?? cur);

  const act = async (key: string, run: () => Promise<void>) => {
    setBusy(key);
    try {
      await run();
    } catch (e) {
      toast.error(errorText(e, true));
    } finally {
      setBusy(null);
    }
  };

  const toggle = (s: McpServer) =>
    act(s.name, async () => {
      const one = await post<McpServer>(`/${encodeURIComponent(s.name)}/enabled`, {
        enabled: !s.enabled,
      });
      replace(one);
      if (one.state === 'error') toast.error(`${s.name} ne démarre pas : ${one.detail}`);
    });

  const restart = (s: McpServer) =>
    act(s.name, async () => {
      const one = await post<McpServer>(`/${encodeURIComponent(s.name)}/restart`);
      replace(one);
      if (one.state === 'ready') toast.success(`${s.name} relancé`);
      else if (one.state === 'error') toast.error(`${s.name} ne démarre pas : ${one.detail}`);
    });

  // Déverrouillage demandé : la pop-up masquée (mot de passe maître) s'ouvre ailleurs dans le Studio ; on relit
  // l'état du coffre jusqu'à ce qu'il soit déverrouillé (~1 min), sans bloquer la section.
  const pollVault = useCallback((name: string) => {
    let tries = 0;
    const tick = async () => {
      const r = await fetch(`/backend/api/mcp/${encodeURIComponent(name)}/vault`, {
        cache: 'no-store',
      }).catch(() => null);
      const st = r && r.ok ? ((await r.json()).status as string) : undefined;
      if (st) setVault((v) => ({ ...v, [name]: st }));
      if (st !== 'unlocked' && ++tries < 40) window.setTimeout(() => void tick(), 1500);
    };
    window.setTimeout(() => void tick(), 1200);
  }, []);

  const unlockVault = (s: McpServer) =>
    act(`${s.name}:vault`, async () => {
      await post(`/${encodeURIComponent(s.name)}/vault`, { action: 'unlock' });
      pollVault(s.name);
    });

  const lockVault = (s: McpServer) =>
    act(`${s.name}:vault`, async () => {
      const r = await post<{ status: string }>(`/${encodeURIComponent(s.name)}/vault`, {
        action: 'lock',
      });
      setVault((v) => ({ ...v, [s.name]: r.status }));
    });

  const reload = () =>
    act('*', async () => {
      const r = await post<{ servers: McpServer[] }>('/reload');
      setServers(r.servers);
      setConfigError('');
      toast.success('mcp.yaml relu');
    });

  return (
    <section aria-labelledby="settings-mcp">
      <SectionHeader>
        <span id="settings-mcp" className="text-label-2 text-footnote font-semibold uppercase">
          Connecteurs (MCP)
        </span>
      </SectionHeader>
      <div className="cell rounded-card divide-inset overflow-hidden">
        {(configError || (error && servers !== null)) && (
          <p role="alert" className="text-sys-red text-footnote px-4 py-3 [overflow-wrap:anywhere]">
            {configError || `Connecteurs illisibles : ${error}`}
          </p>
        )}
        {servers === null ? (
          <p className="text-label-2 text-subhead px-4 py-3.5">
            {error ? `Connecteurs illisibles : ${error}` : 'Lecture…'}
          </p>
        ) : servers.length === 0 ? (
          <p className="text-label-2 text-subhead px-4 py-3.5">Aucun connecteur dans mcp.yaml.</p>
        ) : (
          servers.map((s) => {
            const st = stateText(s);
            const vs = vault[s.name];
            const vinfo = VAULT[vs ?? ''] ?? { text: vs ? '…' : 'Lecture…', tone: 'dim' as const };
            const unlocked = vs === 'unlocked';
            const canToggle = s.local && s.state !== 'ignored';
            const canRestart = s.local && s.enabled && s.state !== 'ignored';
            const expanded = shown === s.name && s.tools.length > 0;
            return (
              <div key={s.name} className="px-4 py-3">
                <div className="flex min-h-11 items-center gap-3">
                  <Plug className="text-label-3 h-4 w-4 shrink-0" aria-hidden />
                  <button
                    type="button"
                    disabled={!s.tools.length}
                    onClick={() => setShown(expanded ? null : s.name)}
                    aria-expanded={s.tools.length ? expanded : undefined}
                    className="min-w-0 flex-1 text-left disabled:cursor-default"
                  >
                    <span className="text-label text-body lg:text-subhead flex items-center gap-1 font-medium">
                      <span className="truncate">{s.name}</span>
                      {s.tools.length > 0 && (
                        <ChevronDown
                          className={cx(
                            'text-label-3 h-3.5 w-3.5 shrink-0 transition-transform',
                            expanded && 'rotate-180'
                          )}
                          aria-hidden
                        />
                      )}
                    </span>
                    <span
                      className={cx(
                        'text-footnote block [overflow-wrap:anywhere]',
                        st.tone === 'ok' && 'text-sys-green',
                        st.tone === 'warn' && 'text-sys-orange',
                        st.tone === 'bad' && 'text-sys-red',
                        st.tone === 'dim' && 'text-label-2'
                      )}
                    >
                      {st.text}
                    </span>
                  </button>
                  {canRestart && (
                    <button
                      type="button"
                      onClick={() => void restart(s)}
                      disabled={busy !== null}
                      aria-label={`Relancer ${s.name}`}
                      title={`Relancer ${s.name}`}
                      className="bg-fill-3 text-label-2 hit-44 relative flex h-8 w-8 shrink-0 items-center justify-center rounded-full disabled:opacity-50"
                    >
                      {busy === s.name ? (
                        <Loader2 className="h-4 w-4 animate-spin" />
                      ) : (
                        <RotateCw className="h-4 w-4" />
                      )}
                    </button>
                  )}
                  {canToggle && (
                    <Switch
                      on={s.enabled}
                      onChange={() => void toggle(s)}
                      disabled={busy !== null}
                      label={`${s.name} pour l’IA locale`}
                    />
                  )}
                </div>
                {s.vault && s.state === 'ready' && (
                  <div className="mt-2 flex items-center gap-3 pl-7">
                    <span
                      className={cx(
                        'text-footnote',
                        vinfo.tone === 'ok' && 'text-sys-green',
                        vinfo.tone === 'warn' && 'text-sys-orange',
                        vinfo.tone === 'dim' && 'text-label-2'
                      )}
                    >
                      Coffre : {vinfo.text}
                    </span>
                    <button
                      type="button"
                      onClick={() => void (unlocked ? lockVault(s) : unlockVault(s))}
                      disabled={busy !== null || vs === undefined}
                      className="text-sys-blue hit-44 text-footnote relative font-medium disabled:opacity-50"
                    >
                      {busy === `${s.name}:vault`
                        ? '…'
                        : unlocked
                          ? 'Verrouiller'
                          : 'Déverrouiller'}
                    </button>
                  </div>
                )}
                {expanded && (
                  <div className="mt-1 pl-7">
                    <p className="text-label-2 text-footnote">
                      Outils montrés à l’IA locale :{' '}
                      {s.tools.map((t) => shortTool(s.name, t)).join(', ')}
                    </p>
                    {!!s.missing?.length && (
                      <p className="text-sys-orange text-footnote mt-1">
                        Inconnus du serveur (à corriger dans expose) : {s.missing.join(', ')}
                      </p>
                    )}
                    {s.targets.some((t) => t !== 'local') && (
                      <p className="text-label-3 text-footnote mt-1">
                        Aussi pour{' '}
                        {s.targets
                          .filter((t) => t !== 'local')
                          .map((t) => TARGETS[t] ?? t)
                          .join(' et ')}
                      </p>
                    )}
                  </div>
                )}
              </div>
            );
          })
        )}
        <button
          type="button"
          onClick={() => void reload()}
          disabled={busy !== null}
          className="cell-press text-label text-body lg:text-subhead flex min-h-11 w-full items-center gap-3 px-4 py-3 text-left disabled:opacity-50"
        >
          {busy === '*' ? (
            <Loader2 className="text-sys-blue h-4 w-4 animate-spin" />
          ) : (
            <FileCog className="text-sys-blue h-4 w-4" />
          )}
          <span className="flex-1">Relire mcp.yaml</span>
        </button>
      </div>
      <p className="text-label-2 text-footnote mt-2 px-4">
        Outils donnés à l’IA locale, qui tournent sur cette machine. Pour en ajouter un : une entrée
        dans mcp.yaml avec targets: [local], puis « Relire mcp.yaml ».
      </p>
    </section>
  );
}
