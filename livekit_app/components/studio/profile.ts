'use client';

// Ce que l'interface sait de la configuration de la machine maison (prénom, noms des machines, dépôt
// des tickets), lu une fois sur /api/profile et gardé sur l'appareil pour l'ouverture suivante.
import { useSyncExternalStore } from 'react';

export interface Profile {
  user_name: string;
  assistant_name: string;
  machine_label: string;
  desktop_label: string;
  desktop_enabled: boolean;
  tickets_enabled: boolean;
  tickets_label: string;
  tickets_repo: string;
  ticket_project: string;
  projects: string[];
  /** Vrai une fois le profil lu (cache de l'appareil ou machine maison) : avant, rien n'est masqué. */
  known: boolean;
}

const KEY = 'nova.profile';

const DEFAULT: Profile = {
  user_name: '',
  assistant_name: 'Nova',
  machine_label: 'Machine maison',
  desktop_label: 'PC à GPU',
  desktop_enabled: false,
  tickets_enabled: false,
  tickets_label: '',
  tickets_repo: '',
  ticket_project: 'perso',
  projects: ['perso'],
  known: false,
};

let current: Profile = DEFAULT;
let loaded = false;
const listeners = new Set<() => void>();

function emit() {
  for (const fn of listeners) fn();
}

function readCache() {
  if (loaded || typeof window === 'undefined') return;
  loaded = true;
  try {
    const raw = window.localStorage.getItem(KEY);
    if (raw) current = { ...DEFAULT, ...(JSON.parse(raw) as Partial<Profile>), known: true };
  } catch {
    /* cache illisible : défauts */
  }
}

/** Relit le profil sur la machine maison (au lancement, après l'assistant de configuration). */
export async function refreshProfile(): Promise<Profile> {
  readCache();
  try {
    const r = await fetch('/backend/api/profile', { cache: 'no-store' });
    if (r.ok) {
      current = { ...DEFAULT, ...((await r.json()) as Partial<Profile>), known: true };
      try {
        window.localStorage.setItem(KEY, JSON.stringify(current));
      } catch {
        /* stockage plein ou refusé */
      }
      emit();
    }
  } catch {
    /* hors connexion : dernière version connue */
  }
  return current;
}

/** Valeur actuelle, pour les gestionnaires d'événements (sans abonnement). */
export function profileNow(): Profile {
  readCache();
  return current;
}

function subscribe(fn: () => void) {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

export function useProfile(): Profile {
  return useSyncExternalStore(
    subscribe,
    () => {
      readCache();
      return current;
    },
    () => DEFAULT
  );
}

/** Consigne « Confier à Claude » pour un ticket. */
export function ticketPrompt(number: number, title: string): string {
  const label = profileNow().tickets_label;
  return `@claude Reprends le ticket ${label ? `${label} ` : ''}#${number} : ${title}`;
}
