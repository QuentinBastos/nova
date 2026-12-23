'use client';

// Ce que la liste des Réglages dit sans ouvrir une rubrique : coffre verrouillé, connecteur en panne, nombre
// d'appareils, Spotify relié. Une lecture ratée laisse la ligne sans valeur, jamais une valeur fausse.
import { useEffect, useState } from 'react';

export type SettingsSummary = {
  /** Connecteurs : ce qui sort de l'ordinaire, vide si tout va bien. */
  connectors?: string;
  devices?: number;
  spotify?: boolean;
  /** Nouveautés prêtes à installer (dernière vérification connue, sans en lancer une). */
  news?: number;
};

type Update = {
  supported?: boolean;
  error?: string;
  dirty?: boolean;
  ahead?: number;
  behind?: number;
};
type Server = { name: string; local: boolean; state: string; enabled: boolean; vault?: boolean };

const read = async <T>(path: string): Promise<T | null> => {
  try {
    const r = await fetch(`/backend/api/${path}`, { cache: 'no-store' });
    return r.ok ? ((await r.json()) as T) : null;
  } catch {
    return null;
  }
};

async function connectors(): Promise<string | undefined> {
  const data = await read<{ servers: Server[]; error?: string }>('mcp');
  if (!data) return undefined;
  if (data.error) return 'Liste illisible';
  const broken = data.servers.filter((s) => s.local && s.enabled && s.state === 'error');
  if (broken.length) return broken.length > 1 ? `${broken.length} en panne` : 'Un en panne';
  const vault = data.servers.find((s) => s.vault && s.state === 'ready');
  if (!vault) return undefined;
  const state = await read<{ status: string }>(`mcp/${encodeURIComponent(vault.name)}/vault`);
  return state?.status === 'locked' ? 'Coffre verrouillé' : undefined;
}

export function useSettingsSummary(on: boolean): SettingsSummary {
  const [summary, setSummary] = useState<SettingsSummary>({});
  useEffect(() => {
    if (!on) return;
    let gone = false;
    const add = (part: SettingsSummary) => !gone && setSummary((s) => ({ ...s, ...part }));
    void connectors().then((c) => add({ connectors: c }));
    void read<{ devices: unknown[] }>('devices').then((d) => add({ devices: d?.devices?.length }));
    void read<{ linked?: boolean }>('spotify/status').then((s) => add({ spotify: s?.linked }));
    void read<Update>('update?cached=1').then((u) =>
      add({
        news: u?.supported && !u.error && !u.dirty && !u.ahead ? (u.behind ?? 0) : 0,
      })
    );
    return () => {
      gone = true;
    };
  }, [on]);
  return summary;
}
