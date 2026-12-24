// Réglages fixes du Studio : vues, modes de réponse, politiques de permission, raccourcis du Chat, et deux
// petites aides de la liste des conversations et des cartes d'outils.
import {
  Cpu,
  FolderSearch,
  Globe,
  HardDrive,
  KeyRound,
  LayoutGrid,
  Lock,
  Mail,
  Monitor,
  Route,
  TrendingUp,
} from 'lucide-react';
import type { Mode, PermissionMode } from './types';

export type View = 'today' | 'chat' | 'tickets' | 'todo' | 'notes' | 'sessions' | 'music';
// Ligne de progression envoyée par chaque IA de code (outil « claude », « gemini ») : masquée quand la réponse a
// un récit détaillé (agentEvents.ts), qui dit la même chose en mieux.
export const AGENT_PROGRESS = new Set(['claude', 'gemini', 'codex', 'antigravity']);
// Moteur d'une réponse -> mode qui reprend sa session (réponse à une question envoyée comme message suivant).
export const AGENT_MODE_OF: Record<string, Mode | undefined> = {
  'Claude Code': 'claude',
  'Gemini CLI': 'gemini',
};

export const VIEWS: View[] = ['today', 'chat', 'tickets', 'todo', 'notes', 'sessions', 'music'];
export const isView = (v: unknown): v is View => VIEWS.includes(v as View);

/** `place` : où part la demande, qui range les cerveaux dans le menu. `aside` : précision visible à droite. */
export const MODE_OPTIONS: {
  id: Mode;
  label: string;
  hint: string;
  icon: typeof Cpu;
  place: 'auto' | 'maison' | 'internet';
  aside?: string;
}[] = [
  {
    id: 'auto',
    label: 'Auto',
    hint: 'Nova choisit le meilleur cerveau',
    icon: Route,
    place: 'auto',
    aside: 'Nova choisit',
  },
  {
    id: 'mac_only',
    label: 'IA locale',
    hint: 'IA locale de la machine maison, privée',
    icon: Cpu,
    place: 'maison',
  },
  {
    id: 'pc_fixe',
    label: 'PC à GPU',
    hint: 'IA du PC à GPU, privée, pour le lourd',
    icon: Monitor,
    place: 'maison',
  },
  // Modèle sans filtre du PC (desktop.private_model) : montré seulement quand il est déclaré.
  {
    id: 'prive',
    label: 'Privé',
    hint: 'PC, sans filtre, sans outils',
    icon: Lock,
    place: 'maison',
    aside: 'Sans filtre ni outils',
  },
  {
    id: 'claude',
    label: 'Claude',
    hint: 'Code, navigateur, veille, mails en masse',
    icon: Globe,
    place: 'internet',
  },
  {
    id: 'codex',
    label: 'Codex',
    hint: 'Code avec le compte OpenAI',
    icon: Globe,
    place: 'internet',
  },
  {
    id: 'antigravity',
    label: 'Antigravity',
    hint: 'Code avec le compte Google',
    icon: Globe,
    place: 'internet',
  },
  {
    id: 'gemini',
    label: 'Gemini',
    hint: 'Veille, marketing et gros documents',
    icon: Globe,
    place: 'internet',
  },
];

// « Équilibré » et non « Auto », qui est déjà le nom d'un cerveau dans le même menu.
export const PERM_OPTIONS: { id: PermissionMode; label: string; desc: string }[] = [
  { id: 'ask', label: 'Demander', desc: 'Demande avant chaque action.' },
  { id: 'auto', label: 'Équilibré', desc: 'Libre en local, confirme le sensible.' },
  { id: 'unrestricted', label: 'Sans limite', desc: 'Autonomie totale.' },
];

export const QUICK_PROMPTS = [
  {
    icon: FolderSearch,
    title: 'Retrouver un document',
    prompt:
      'Cherche sur la machine mes derniers documents PDF (factures, contrats, fiches de paie) et résume-les.',
  },
  {
    icon: HardDrive,
    title: 'Trier Téléchargements',
    prompt:
      'Analyse ~/Downloads et propose un plan de tri propre par catégories avant de déplacer.',
  },
  {
    icon: LayoutGrid,
    title: 'Applications',
    prompt: 'Liste les applications installées sur la machine et repère les doublons ou inutiles.',
  },
  {
    icon: Mail,
    title: 'Lire mes mails',
    prompt: 'Vérifie mes comptes mail configurés et affiche les derniers e-mails non lus.',
  },
  {
    icon: KeyRound,
    title: 'Coffre Bitwarden',
    prompt: 'Vérifie l’état de mon coffre Bitwarden.',
  },
  {
    icon: TrendingUp,
    title: 'Veille sur un sujet',
    prompt:
      '@claude Fais une veille rapide sur le sujet que je te donne et résume les nouveautés : ',
  },
];

/** Groupe de date d'une conversation (liste de gauche) : Aujourd'hui, Hier, 7 derniers jours, Plus ancien. */
export function dayGroup(updatedAtS: number): string {
  const d = new Date(updatedAtS * 1000);
  // Arrondi : un jour de changement d'heure dure 23 ou 25 h.
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  const days = Math.round((today.getTime() - new Date(d).setHours(0, 0, 0, 0)) / 86400000);
  if (days <= 0) return "Aujourd'hui";
  if (days === 1) return 'Hier';
  if (days < 7) return '7 derniers jours';
  return 'Plus ancien';
}

export function extractScreenshotUrl(preview?: string): string | undefined {
  if (!preview) return undefined;
  const match = preview.match(/\/api\/screenshots\/[A-Za-z0-9_.-]+\.png/);
  return match ? `/backend${match[0]}` : undefined;
}

/** Marge sous un bandeau posé en bas d'une vue (téléphone) : au-dessus des onglets, et du champ d'ajout dans la Todo
 *  (TodoRail publie --toast-bottom). */
export const aboveTabs = (view: View) =>
  view === 'chat'
    ? 'pb-2'
    : view === 'todo'
      ? 'above-add pb-[var(--toast-bottom,calc(env(safe-area-inset-bottom)+5.5rem))]'
      : 'pb-[calc(env(safe-area-inset-bottom)+5.5rem)]';
