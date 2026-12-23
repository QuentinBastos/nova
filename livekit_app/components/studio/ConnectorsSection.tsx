'use client';

// Réglages > Connecteurs : les serveurs MCP de mcp.yaml (une seule liste pour l'IA locale, Claude et Gemini).
// La liste dit seulement ce qui sort de l'ordinaire ; chaque connecteur a sa page : l'allumer ou le couper, le relancer
// après une panne, ses outils. Le coffre passe en premier, avec son bouton. mcp.yaml se relit sans redémarrer Nova.
import { useCallback, useEffect, useState } from 'react';
import { toast } from 'sonner';
import { ActionRow, Group, InfoRow, OpenRow, type Tone, Waiting } from './SettingsRows';
import { errorText, httpMessage } from './http';
import { Switch } from './ui';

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

const VAULT: Record<string, string> = {
  unlocked: 'Déverrouillé',
  locked: 'Verrouillé',
  unauthenticated: 'Non connecté',
};

/** Nom affiché d'un serveur de mcp.yaml : « bitwarden » se lit « Bitwarden ». */
export const connectorName = (name: string) => name.charAt(0).toUpperCase() + name.slice(1);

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

const others = (s: McpServer) =>
  s.targets
    .filter((t) => t !== 'local')
    .map((t) => TARGETS[t] ?? t)
    .join(' et ');

/** État sur la page du connecteur ; `list` : ce que la liste en montre, rien quand tout est normal. */
function stateText(s: McpServer): { text: string; tone: Tone; list: string } {
  switch (s.state) {
    case 'ready':
      return { text: 'Prêt', tone: 'ok', list: '' };
    case 'idle':
      return { text: 'Au repos, relancé au prochain appel', tone: 'dim', list: '' };
    case 'starting':
      return { text: 'Démarrage…', tone: 'dim', list: 'Démarrage…' };
    case 'error':
      return { text: s.detail || 'En panne', tone: 'bad', list: 'Ne répond pas' };
    case 'off':
      return { text: 'Désactivé', tone: 'dim', list: 'Désactivé' };
    case 'ignored':
      return { text: `Ignoré : ${s.detail}`, tone: 'dim', list: 'Ignoré' };
    default:
      return { text: `Pour ${others(s) || 'personne'}`, tone: 'dim', list: others(s) };
  }
}

export function ConnectorsSection({
  sub,
  onSub,
}: {
  /** Connecteur dont la page est ouverte ; null : la liste. */
  sub: string | null;
  onSub: (name: string) => void;
}) {
  const [servers, setServers] = useState<McpServer[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  // mcp.yaml cassé au démarrage de Nova : aucun serveur, et la raison.
  const [configError, setConfigError] = useState('');
  const [tick, setTick] = useState(0);
  const [busy, setBusy] = useState<string | null>(null);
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
    void load();
  }, [load]);
  // Un serveur qui démarre (npx le télécharge parfois) : l'état se relit jusqu'à ce qu'il soit prêt.
  useEffect(() => {
    if (!servers?.some((s) => s.state === 'starting')) return;
    // `tick` : relu même si la lecture précédente a échoué (sinon « Démarrage… » restait affiché).
    const t = window.setTimeout(() => void load(), 2000);
    return () => window.clearTimeout(t);
  }, [servers, tick, load]);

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
      toast.success('Connecteurs relus');
    });

  if (servers === null)
    return <Waiting error={error ? `Connecteurs illisibles : ${error}` : undefined} />;

  const vaultRows = (s: McpServer) => {
    const state = vault[s.name];
    return (
      <ActionRow
        label={state === 'unlocked' ? 'Verrouiller' : 'Déverrouiller'}
        onClick={() => void (state === 'unlocked' ? lockVault(s) : unlockVault(s))}
        busy={busy === `${s.name}:vault`}
        disabled={busy !== null || state === undefined}
      />
    );
  };
  const vaultState = (s: McpServer) =>
    VAULT[vault[s.name] ?? ''] ?? (vault[s.name] ? 'État inconnu' : 'Lecture…');

  const one = sub ? servers.find((s) => s.name === sub) : undefined;
  if (sub) {
    if (!one) return <Waiting note="Ce connecteur n’est plus dans mcp.yaml." />;
    const st = stateText(one);
    const usable = one.local && one.state !== 'ignored';
    return (
      <>
        <Group label={connectorName(one.name)}>
          {usable && (
            <div className="text-body lg:text-subhead flex min-h-[52px] items-center gap-3 px-4 lg:min-h-11">
              <span className="text-label flex-1">Utilisé par l’IA locale</span>
              <Switch
                on={one.enabled}
                onChange={() => void toggle(one)}
                disabled={busy !== null}
                label={`${one.name} pour l’IA locale`}
              />
            </div>
          )}
          <InfoRow label="État" value={st.text} tone={st.tone} />
          {one.local && others(one) && <InfoRow label="Aussi pour" value={others(one)} />}
          {usable && one.enabled && (
            <ActionRow
              label="Relancer"
              onClick={() => void restart(one)}
              busy={busy === one.name}
              disabled={busy !== null}
            />
          )}
        </Group>
        {one.vault && one.state === 'ready' && (
          <Group title="Coffre">
            <InfoRow label="Coffre" value={vaultState(one)} />
            {vaultRows(one)}
          </Group>
        )}
        {one.tools.length > 0 && (
          <Group title="Outils montrés à l’IA locale">
            {one.tools.map((t) => (
              <InfoRow key={t} label={shortTool(one.name, t)} />
            ))}
          </Group>
        )}
        {!!one.missing?.length && (
          <p className="text-sys-orange text-footnote px-4">
            Inconnus du serveur (à corriger dans expose) : {one.missing.join(', ')}
          </p>
        )}
      </>
    );
  }

  const vaults = servers.filter((s) => s.vault && s.state === 'ready');
  const local = servers.filter((s) => s.local && !vaults.includes(s));
  const elsewhere = servers.filter((s) => !s.local);
  const line = (s: McpServer) => {
    const st = stateText(s);
    return (
      <OpenRow
        key={s.name}
        label={connectorName(s.name)}
        value={st.list}
        tone={st.tone === 'bad' ? 'warn' : 'dim'}
        onClick={() => onSub(s.name)}
      />
    );
  };
  return (
    <>
      {(configError || error) && (
        <p
          role="alert"
          className="cell rounded-card text-sys-red text-footnote px-4 py-3 [overflow-wrap:anywhere]"
        >
          {configError || `Connecteurs illisibles : ${error}`}
        </p>
      )}
      {vaults.map((s) => (
        <Group key={s.name} label={`Coffre ${connectorName(s.name)}`}>
          <OpenRow
            label={`Coffre ${connectorName(s.name)}`}
            value={vaultState(s)}
            onClick={() => onSub(s.name)}
          />
          {vaultRows(s)}
        </Group>
      ))}
      {local.length > 0 && <Group title="Pour l’IA locale">{local.map(line)}</Group>}
      {elsewhere.length > 0 && <Group title="Pour les IA de code">{elsewhere.map(line)}</Group>}
      {servers.length === 0 && !configError && <Waiting note="Aucun connecteur dans mcp.yaml." />}
      <Group
        label="Liste des connecteurs"
        note="Pour en ajouter un : une entrée dans mcp.yaml, puis « Recharger la liste »."
      >
        <ActionRow
          label="Recharger la liste"
          onClick={() => void reload()}
          busy={busy === '*'}
          disabled={busy !== null}
        />
      </Group>
    </>
  );
}
