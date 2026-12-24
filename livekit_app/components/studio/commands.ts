// Commandes du champ du Chat (« / »), avec les noms de Claude Code. Un texte qui commence par « / » sans être une
// commande (un chemin, une commande propre à une IA de code) part comme un message.
import {
  Brain,
  CircleHelp,
  Copy,
  Gauge,
  History,
  type LucideIcon,
  PanelRight,
  Shield,
  Shrink,
  Square,
  SquarePen,
} from 'lucide-react';
import { MODE_OPTIONS, PERM_OPTIONS } from './studioOptions';
import type { Mode, PermissionMode } from './types';

export type CommandId =
  | 'clear'
  | 'compact'
  | 'context'
  | 'model'
  | 'permissions'
  | 'resume'
  | 'session'
  | 'copy'
  | 'stop'
  | 'help';

export interface Command {
  id: CommandId;
  label: string;
  icon: LucideIcon;
  /** Autres noms acceptés. */
  aliases?: string[];
  /** Mots qui la font trouver. */
  words: string;
  /** Ce qui peut suivre : un choix dans une liste, ou un texte libre. */
  arg?: 'mode' | 'permission' | 'text';
  /** Montré à droite du nom. */
  argHint?: string;
}

export const COMMANDS: Command[] = [
  {
    id: 'clear',
    label: 'Nouvelle conversation, celle-ci reste dans la liste',
    icon: SquarePen,
    aliases: ['new', 'reset'],
    words: 'nouvelle vider effacer',
  },
  {
    id: 'compact',
    label: 'Résumer la conversation pour libérer du contexte',
    icon: Shrink,
    words: 'resumer resume alleger',
    arg: 'text',
    argHint: 'ce qu’il faut garder',
  },
  {
    id: 'context',
    label: 'Voir le contexte utilisé',
    icon: Gauge,
    words: 'contexte jetons memoire',
  },
  {
    id: 'model',
    label: 'Choisir le cerveau',
    icon: Brain,
    words: 'cerveau modele ia',
    arg: 'mode',
  },
  {
    id: 'permissions',
    label: 'Choisir ce que Nova fait sans demander',
    icon: Shield,
    words: 'autorisations droits',
    arg: 'permission',
  },
  {
    id: 'resume',
    label: 'Retrouver une conversation',
    icon: History,
    aliases: ['continue'],
    words: 'reprendre rechercher chercher',
  },
  {
    id: 'session',
    label: 'Dossier, tâches et fichiers modifiés',
    icon: PanelRight,
    aliases: ['status'],
    words: 'panneau fichiers',
  },
  { id: 'copy', label: 'Copier la dernière réponse', icon: Copy, words: 'copier' },
  { id: 'stop', label: 'Arrêter la réponse en cours', icon: Square, words: 'arreter' },
  { id: 'help', label: 'Commandes et raccourcis', icon: CircleHelp, words: 'aide raccourcis' },
];

/** Ce qu'une ligne du menu fait : lancer une commande, ou compléter le champ pour en choisir la suite. */
export interface MenuRow {
  key: string;
  name: string;
  label: string;
  icon: LucideIcon;
  argHint?: string;
  checked?: boolean;
  /** Texte mis dans le champ par Tab (et par le choix, quand `run` est absent). */
  fill: string;
  run?: { id: CommandId; arg: string };
}

export const plain = (s: string) =>
  s
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')
    .toLowerCase();

const named = (name: string) =>
  COMMANDS.find((c) => c.id === name || c.aliases?.includes(name)) ?? null;

export interface CommandState {
  mode: Mode;
  permission: PermissionMode;
  available: (m: Mode) => boolean;
  /** Une réponse est en cours dans cette conversation. */
  busy: boolean;
}

const options = (kind: 'mode' | 'permission', s: CommandState) =>
  kind === 'mode'
    ? MODE_OPTIONS.filter((o) => s.available(o.id)).map((o) => ({
        id: o.id as string,
        name: o.label,
        label: o.hint,
        icon: o.icon,
        checked: o.id === s.mode,
      }))
    : PERM_OPTIONS.map((o) => ({
        id: o.id as string,
        name: o.label,
        label: o.desc,
        icon: Shield,
        checked: o.id === s.permission,
      }));

/** Lignes du menu pour ce qui est écrit dans le champ ; vide : pas de menu. */
export function menuRows(input: string, s: CommandState): MenuRow[] {
  const choice = /^\/([a-z]+) +([^\n]*)$/i.exec(input);
  if (choice) {
    const cmd = named(choice[1].toLowerCase());
    if (cmd?.arg !== 'mode' && cmd?.arg !== 'permission') return [];
    const q = plain(choice[2].trim());
    return options(cmd.arg, s)
      .filter((o) => plain(o.name).startsWith(q) || o.id.startsWith(q))
      .map((o) => ({
        key: o.id,
        name: o.name,
        label: o.label,
        icon: o.icon,
        checked: o.checked,
        fill: `/${cmd.id} ${o.name}`,
        run: { id: cmd.id, arg: o.id },
      }));
  }
  const typed = /^\/([\p{L}]*)$/u.exec(input);
  if (!typed) return [];
  const q = plain(typed[1]);
  const shown = COMMANDS.filter((c) => c.id !== 'stop' || s.busy);
  const byName = shown.filter((c) => [c.id, ...(c.aliases ?? [])].some((n) => n.startsWith(q)));
  const byWord = shown.filter(
    (c) => !byName.includes(c) && q && c.words.split(' ').some((w) => w.startsWith(q))
  );
  return [...byName, ...byWord].map((c) => {
    const chooses = c.arg === 'mode' || c.arg === 'permission';
    return {
      key: c.id,
      name: `/${c.id}`,
      label: c.label,
      icon: c.icon,
      argHint: c.argHint,
      fill: c.arg ? `/${c.id} ` : `/${c.id}`,
      run: chooses ? undefined : { id: c.id, arg: '' },
    };
  });
}

/** Commande écrite en entier dans le champ, ou null (le texte part alors comme un message). */
export function parseCommand(
  input: string,
  s: CommandState
): { id: CommandId; arg: string } | null {
  const m = /^\/([a-z]+)(?:\s+([\s\S]+))?$/i.exec(input.trim());
  const cmd = m && named(m[1].toLowerCase());
  if (!cmd) return null;
  const arg = (m[2] ?? '').trim();
  if (!arg || cmd.arg === 'text') return { id: cmd.id, arg };
  if (cmd.arg !== 'mode' && cmd.arg !== 'permission') return null;
  const q = plain(arg);
  const hit = options(cmd.arg, s).find((o) => plain(o.name) === q || o.id === q);
  return hit ? { id: cmd.id, arg: hit.id } : null;
}
