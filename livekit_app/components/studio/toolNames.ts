// Noms lisibles des outils de Nova dans le fil du Chat (« memory_search » : « Mémoire »), avec ce sur quoi ils portent.
import {
  AppWindow,
  FileText,
  FolderSearch,
  Globe,
  HardDrive,
  KeyRound,
  type LucideIcon,
  Mail,
  ScanSearch,
  Search,
  SquareTerminal,
  Wrench,
} from 'lucide-react';

const NAMES: Record<string, [string, LucideIcon]> = {
  files_search: ['Fichiers', FolderSearch],
  files_read_document: ['Lecture', FileText],
  files_move_batch: ['Rangement de fichiers', HardDrive],
  files_trash: ['Mise à la corbeille', HardDrive],
  list_installed_apps: ['Applications installées', AppWindow],
  apps_memory_usage: ['Mémoire vive', AppWindow],
  quit_app: ['Fermeture', AppWindow],
  run_shell: ['Commande', SquareTerminal],
  web_search: ['Web', Globe],
  memory_search: ['Mémoire', Search],
  memory_read: ['Mémoire, lecture', Search],
  memory_write: ['Mémoire, note', Search],
  memory_edit: ['Mémoire, correction', Search],
  explore: ['Sous-agent', ScanSearch],
  delegate_to_claude_code: ['Confié à Claude', Globe],
  delegate_to_gemini: ['Confié à Gemini', Globe],
  claude: ['Claude', Globe],
  gemini: ['Gemini', Globe],
  codex: ['Codex', Globe],
  antigravity: ['Antigravity', Globe],
};
// Outils d'un connecteur : « bitwarden_list » se lit « Bitwarden, list ».
const PREFIXES: [string, string, LucideIcon][] = [
  ['bitwarden_', 'Bitwarden', KeyRound],
  ['thunderbird_', 'Mails', Mail],
  ['playwright_', 'Navigateur', Globe],
];
// Même ordre que la barre d'activité (backend/agent.py, _tool_label).
const DETAILS = ['query', 'path', 'command', 'name', 'item_id_or_name', 'task'];

export function toolTitle(name: string, args?: Record<string, unknown>) {
  const prefix = PREFIXES.find(([p]) => name.startsWith(p));
  const [label, icon] =
    NAMES[name] ??
    (prefix
      ? [`${prefix[1]}, ${name.slice(prefix[0].length).replaceAll('_', ' ')}`, prefix[2]]
      : [name.replaceAll('_', ' '), Wrench]);
  const value = DETAILS.map((k) => args?.[k]).find(
    (v) => v !== undefined && v !== null && v !== ''
  );
  return { label, icon, detail: value === undefined ? '' : String(value).slice(0, 200) };
}
