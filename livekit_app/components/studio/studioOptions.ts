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
  Shield,
  ShieldAlert,
  ShieldOff,
  TrendingUp,
} from 'lucide-react';
import type { Mode, PermissionMode } from './types';

export type View = 'today' | 'chat' | 'tickets' | 'todo' | 'notes' | 'sessions' | 'music';
// Ligne de progression envoyée par chaque IA de code (outil « claude », « gemini ») : masquée quand la réponse a
// un récit détaillé (agentEvents.ts), qui dit la même chose en mieux.
export const AGENT_PROGRESS = new Set(['claude', 'gemini']);
// Moteur d'une réponse -> mode qui reprend sa session (réponse à une question envoyée comme message suivant).
export const AGENT_MODE_OF: Record<string, Mode | undefined> = {
  'Claude Code': 'claude',
  'Gemini CLI': 'gemini',
};

export const VIEWS: View[] = ['today', 'chat', 'tickets', 'todo', 'notes', 'sessions', 'music'];
export const isView = (v: unknown): v is View => VIEWS.includes(v as View);

export const MODE_OPTIONS: { id: Mode; label: string; hint: string; icon: typeof Cpu }[] = [
  { id: 'auto', label: 'Auto', hint: 'Nova choisit le meilleur cerveau', icon: Route },
  { id: 'mac_only', label: 'Locale', hint: 'IA locale de la machine maison, privée', icon: Cpu },
  { id: 'pc_fixe', label: 'PC GPU', hint: 'IA du PC à GPU, privée, pour le lourd', icon: Monitor },
  { id: 'claude', label: 'Claude', hint: 'Code, navigateur, veille, mails en masse', icon: Globe },
  { id: 'codex', label: 'Codex', hint: 'Code avec le compte OpenAI', icon: Globe },
  { id: 'antigravity', label: 'Antigravity', hint: 'Code avec le compte Google', icon: Globe },
  { id: 'gemini', label: 'Gemini', hint: 'Veille, marketing et gros documents', icon: Globe },
  // Modèle sans filtre du PC (desktop.private_model) : montré seulement quand il est déclaré.
  { id: 'prive', label: 'Privé', hint: 'PC, sans filtre, sans outils', icon: Lock },
];

export const PERM_OPTIONS: {
  id: PermissionMode;
  label: string;
  desc: string;
  icon: typeof Shield;
  tone: string;
}[] = [
  {
    id: 'ask',
    label: 'Demander',
    desc: 'Demande avant chaque action',
    icon: Shield,
    tone: 'text-sys-orange',
  },
  {
    id: 'auto',
    label: 'Auto',
    desc: 'Libre en local, confirme le sensible',
    icon: ShieldAlert,
    tone: 'text-sys-green',
  },
  {
    id: 'unrestricted',
    label: 'Sans limite',
    desc: 'Autonomie totale',
    icon: ShieldOff,
    tone: 'text-sys-red',
  },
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
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  const days = Math.floor((today.getTime() - new Date(d).setHours(0, 0, 0, 0)) / 86400000);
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
