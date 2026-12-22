'use client';

import {
  Fragment,
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import {
  AppWindow,
  ArrowUp,
  AudioLines,
  Bell,
  Check,
  ChevronDown,
  ChevronRight,
  Cpu,
  FolderSearch,
  Globe,
  HardDrive,
  History,
  KanbanSquare,
  KeyRound,
  LayoutGrid,
  ListTodo,
  Loader2,
  Lock,
  Mail,
  Menu,
  MessageSquare,
  Mic,
  Monitor,
  Music2,
  NotebookPen,
  PanelRight,
  Plug,
  Route,
  Search,
  Server,
  Settings,
  Shield,
  ShieldAlert,
  ShieldOff,
  Smartphone,
  Square,
  SquarePen,
  Sun,
  Trash2,
  TrendingUp,
  Wrench,
  X,
} from 'lucide-react';
import { toast } from 'sonner';
import { Streamdown } from 'streamdown';
import { type Activity, ActivityBar } from './ActivityBar';
import { AgentTimeline, AgentTodos, type AnswerQuestion, QuestionCard } from './AgentTrace';
import { AiGuideSection } from './AiGuideSection';
import { ConnectorsSection } from './ConnectorsSection';
import { DesktopModelRows } from './DesktopModels';
import { DevicesSection } from './DevicesSection';
import { DictateButton, setReplying, setUnsentMessage } from './DictateButton';
import { DockerWarning } from './DockerWarning';
import { FlashPlayer, type FlashRequest, flashIdFromUrl } from './FlashPlayer';
import { LocalModelCard } from './LocalModelCard';
import { MaintenanceSection } from './MaintenanceSection';
import { MemoryPanel } from './MemoryPanel';
import { MiniPlayer, MusicView } from './MusicView';
import {
  NativeAppSection,
  NativePushRegister,
  ShellUpdateDialog,
  novaShell,
  shellDuck,
  shellTalk,
} from './NativeAppSection';
import { NotifySection } from './NotifySection';
import { type SearchHit, SearchPalette } from './SearchPalette';
import { SessionPanel } from './SessionPanel';
import { SettingsSheet } from './SettingsSheet';
import { ShortcutsDialog, useShortcuts } from './Shortcuts';
import { SpotifySection } from './SpotifySection';
import { UpdateBanner, UpdateDialog, refreshUpdate, useUpdateWatch } from './UpdateFlow';
import { type QuestionEvent, agentEventsOf, answerAsMessage, applyAgentEvent } from './agentEvents';
import { NotesView, requestNoteOpen } from './notes/NotesView';
import { noteIdFromHref, pageHref } from './notes/mdEdit';
import { checkBuild } from './offline';
import { refreshProfile, useProfile } from './profile';
import { chatRehypePlugins } from './safeMarkdown';
import { expectsAnswer, speak, stopSpeaking } from './speak';
import { installStreamdownFr } from './streamdownFr';
import type {
  ChatMessage,
  ConfirmRequest,
  ConversationPage,
  ConversationSummary,
  Mode,
  PermissionMode,
  StatusPayload,
  ToolInvocation,
} from './types';
import {
  CountBadge,
  GlassMenu,
  IconButton,
  MenuItem,
  MenuLabel,
  ModalDialog,
  Switch,
  cx,
} from './ui';
import { type AiLimit, type AiProvider, AiSessionsView, LimitCard } from './work/AiSessions';
import { TicketSheet } from './work/TicketSheet';
import { TodayView } from './work/TodayView';
import { StaleBanner, TicketsView, TodoView, WorkStrip, requestNewTicket } from './work/Workspace';
import { resumePrompt } from './work/agent';
import {
  type TicketCard,
  requestTodoFocus,
  ticketBlocked,
  ticketRunning,
  todoBucket,
  useWorkData,
} from './work/api';
import { syncMacClock } from './work/clock';
import { installNovaHeader } from './work/novaFetch';
import { registerNovaWorker } from './work/push';

/** Question d'une IA de code en attente (événement agent_question du backend). */
type PendingQuestion = {
  id: string;
  conversation_id: string;
  title?: string;
  questions: QuestionEvent['questions'];
};

installNovaHeader();

type View = 'today' | 'chat' | 'tickets' | 'todo' | 'notes' | 'sessions' | 'music';
// Ligne de progression envoyée par chaque IA de code (outil « claude », « gemini ») : masquée quand la réponse a
// un récit détaillé (agentEvents.ts), qui dit la même chose en mieux.
const AGENT_PROGRESS = new Set(['claude', 'gemini']);
// Moteur d'une réponse -> mode qui reprend sa session (réponse à une question envoyée comme message suivant).
const AGENT_MODE_OF: Record<string, Mode | undefined> = {
  'Claude Code': 'claude',
  'Gemini CLI': 'gemini',
};

const VIEWS: View[] = ['today', 'chat', 'tickets', 'todo', 'notes', 'sessions', 'music'];
const isView = (v: unknown): v is View => VIEWS.includes(v as View);

const MODE_OPTIONS: { id: Mode; label: string; hint: string; icon: typeof Cpu }[] = [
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

const PERM_OPTIONS: {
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

const QUICK_PROMPTS = [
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

type DesktopNode = StatusPayload['nodes']['desktop'];

/** Un modèle (celui choisi ou un autre) occupe-t-il la mémoire vidéo du PC ? */
function hasDesktopModel(d: DesktopNode): boolean {
  return Boolean(d.model_loaded || d.loaded_models?.length);
}

function gigabytes(bytes: number): string {
  const go = bytes / 2 ** 30;
  return go >= 10 ? `${Math.round(go)} Go` : `${go.toFixed(1).replace('.', ',')} Go`;
}

/** Ce qui suit « Allumé » : IA coupée (Ollama muet), modèle pas chargé, ou modèles en mémoire vidéo. */
function desktopDetail(d: DesktopNode): string {
  if (!d.online) return 'IA coupée';
  const loaded = d.loaded_models ?? [];
  // Backend d'avant les états : le nom du modèle, comme avant.
  if (!d.state) return d.model;
  if (!loaded.length) return 'modèle pas chargé';
  return loaded
    .map((m) => `${m.name} chargé${m.vram_bytes ? ` (${gigabytes(m.vram_bytes)})` : ''}`)
    .join(', ');
}

/** Groupe de date d'une conversation (liste de gauche) : Aujourd'hui, Hier, 7 derniers jours, Plus ancien. */
function dayGroup(updatedAtS: number): string {
  const d = new Date(updatedAtS * 1000);
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  const days = Math.floor((today.getTime() - new Date(d).setHours(0, 0, 0, 0)) / 86400000);
  if (days <= 0) return "Aujourd'hui";
  if (days === 1) return 'Hier';
  if (days < 7) return '7 derniers jours';
  return 'Plus ancien';
}

function extractScreenshotUrl(preview?: string): string | undefined {
  if (!preview) return undefined;
  const match = preview.match(/\/api\/screenshots\/[A-Za-z0-9_.-]+\.png/);
  return match ? `/backend${match[0]}` : undefined;
}

export function NovaStudio() {
  const profile = useProfile();
  useEffect(() => {
    void refreshProfile();
    installStreamdownFr();
  }, []);
  // Sans dépôt de tickets configuré, la vue Tickets disparaît (rien n'est masqué avant de le savoir).
  const ticketsOn = profile.tickets_enabled || !profile.known;
  const ticketsOnRef = useRef(ticketsOn);
  const [settingsOpen, setSettingsOpen] = useState(false);
  // Recherche globale (⌘K / Ctrl+K, loupe de la barre latérale).
  const [searchOpen, setSearchOpen] = useState(false);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && !e.altKey && !e.shiftKey && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        setSearchOpen((o) => !o);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);
  // Rubrique ouverte dans les Réglages (null : la liste) ; refermés, ils rouvrent sur la liste.
  const [settingsPage, setSettingsPage] = useState<string | null>(null);
  const closeSettings = useCallback(() => {
    setSettingsOpen(false);
    setSettingsPage(null);
  }, []);
  // Nouveautés trouvées par la vérification horaire du backend (sans git fetch ici) : pastille sur Réglages,
  // relue toutes les 10 min et à la fermeture des Réglages (après une mise à jour, elle disparaît).
  const [updateCount, setUpdateCount] = useState(0);
  useEffect(() => {
    if (settingsOpen) return;
    const read = async () => {
      if (document.visibilityState !== 'visible') return;
      try {
        const r = await fetch('/backend/api/update?cached=1', { cache: 'no-store' });
        if (!r.ok) return;
        const u = (await r.json()) as {
          supported?: boolean;
          error?: string;
          dirty?: boolean;
          ahead?: number;
          behind?: number;
        };
        setUpdateCount(u.supported && !u.error && !u.dirty && !u.ahead ? (u.behind ?? 0) : 0);
      } catch {
        /* backend coupé */
      }
    };
    void read();
    const timer = window.setInterval(() => void read(), 10 * 60 * 1000);
    return () => window.clearInterval(timer);
  }, [settingsOpen]);
  // Mise à jour en attente ou lancée depuis un autre appareil : le bandeau la montre ici aussi.
  useUpdateWatch();
  ticketsOnRef.current = ticketsOn;
  const [status, setStatus] = useState<StatusPayload | null>(null);
  const [mode, setMode] = useState<Mode>('auto');
  const [permMode, setPermMode] = useState<PermissionMode>('auto');
  const [confirmCritical, setConfirmCritical] = useState<boolean>(true);
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  // Liste reçue au moins une fois : avant, « Aucune pour l'instant » serait faux.
  const [convLoaded, setConvLoaded] = useState(false);
  // Recherche dans les conversations (titres et messages), côté machine maison.
  const [convQuery, setConvQuery] = useState('');
  const [convResults, setConvResults] = useState<ConversationSummary[] | null>(null);
  // Curseurs de la page suivante (liste et recherche) : « Afficher plus » en bas de la liste.
  const [convNext, setConvNext] = useState<string | null>(null);
  const [convResultsNext, setConvResultsNext] = useState<string | null>(null);
  const [convMoreLoading, setConvMoreLoading] = useState(false);
  // Pages plus anciennes déjà chargées : le rafraîchissement de la première page les garde.
  const convExtendedRef = useRef(false);
  useEffect(() => {
    const q = convQuery.trim();
    if (q.length < 2) {
      setConvResults(null);
      setConvResultsNext(null);
      return;
    }
    let alive = true;
    const t = setTimeout(async () => {
      try {
        const r = await fetch(`/backend/api/conversations?paged=1&q=${encodeURIComponent(q)}`);
        if (!alive || !r.ok) return;
        const page: ConversationPage = await r.json();
        setConvResults(page.conversations);
        setConvResultsNext(page.next);
      } catch {
        /* hors connexion : la liste reste celle d'avant */
      }
    }, 250);
    return () => {
      alive = false;
      clearTimeout(t);
    };
  }, [convQuery]);
  const [activeCid, setActiveCid] = useState<string | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState('');
  const [streaming, setStreaming] = useState(false);
  // Conversation menée par une IA de code (ou en Privé) alors que le cerveau choisi est un autre : on propose
  // de reprendre avec elle, sinon la réponse suivante partirait ailleurs, sans la session et son contexte.
  const continueWith = useMemo(() => {
    if (streaming) return null;
    const last = [...messages].reverse().find((m) => m.role === 'assistant' && m.engine);
    const engine = last?.engine ?? '';
    const pick: [string, Mode, string][] = [
      ['Claude Code', 'claude', 'Claude'],
      ['Codex', 'codex', 'Codex'],
      ['Antigravity', 'antigravity', 'Antigravity'],
      ['Gemini CLI', 'gemini', 'Gemini'],
    ];
    const hit = pick.find(([e]) => engine === e);
    if (!hit || hit[1] === mode) return null;
    return { mode: hit[1], label: hit[2] };
  }, [messages, mode, streaming]);
  // Une relance de Nova Studio qui attend la fin d'une dictée attend aussi que son texte soit parti, et la réponse.
  useEffect(() => setUnsentMessage(Boolean(input.trim())), [input]);
  useEffect(() => setReplying(streaming), [streaming]);
  const [activity, setActivity] = useState<Record<string, Activity>>({});
  // Limite d'utilisation atteinte par l'IA de la conversation affichée (carte sous la dernière réponse).
  const [limitState, setLimitState] = useState<{
    cid: string;
    limit: AiLimit;
    resumeAt: number | null;
  } | null>(null);
  // Demandes de validation en attente, par ordre d'arrivée : deux sessions (ticket et chat) peuvent
  // en ouvrir chacune une. La plus ancienne est affichée, les suivantes attendent leur tour.
  const [pendingConfirms, setPendingConfirms] = useState<ConfirmRequest[]>([]);
  // Questions d'une IA de code en attente, d'où qu'elles viennent (flux /api/events) : une session que ce client ne
  // suit pas (lancée depuis une notification, ou avant un rechargement) peut quand même recevoir sa réponse.
  const [pendingQuestions, setPendingQuestions] = useState<PendingQuestion[]>([]);
  const pendingConfirm = pendingConfirms[0] ?? null;
  const addConfirm = (req: ConfirmRequest) =>
    setPendingConfirms((list) => (list.some((c) => c.id === req.id) ? list : [...list, req]));
  const [confirmValues, setConfirmValues] = useState<Record<string, string>>({});
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [machinesOpen, setMachinesOpen] = useState(false);
  // Tiroir du téléphone : il a son entrée d'historique (le retour arrière le ferme), prend le focus
  // à l'ouverture, le rend à son bouton à la fermeture, et se ferme à Échap.
  const drawerTriggerRef = useRef<HTMLButtonElement | null>(null);
  // Le tiroir s'ouvre aussi depuis Aujourd'hui : le focus revient au bouton qui l'a ouvert.
  const drawerReturnRef = useRef<HTMLElement | null>(null);
  const focusDrawerReturn = () => {
    const back = drawerReturnRef.current;
    (back && back.isConnected && back.offsetParent ? back : drawerTriggerRef.current)?.focus();
  };
  const asideRef = useRef<HTMLElement | null>(null);
  const openDrawer = useCallback(() => {
    drawerReturnRef.current = document.activeElement as HTMLElement | null;
    window.history.pushState({ ...(window.history.state ?? {}), drawer: true }, '');
    setSidebarOpen(true);
    requestAnimationFrame(() => asideRef.current?.querySelector<HTMLElement>('button')?.focus());
  }, []);
  const closeDrawer = useCallback(() => {
    setSidebarOpen(false);
    if (window.history.state?.drawer) window.history.back();
    requestAnimationFrame(focusDrawerReturn);
  }, []);
  useEffect(() => {
    if (!sidebarOpen) return;
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && closeDrawer();
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [sidebarOpen, closeDrawer]);
  // Au téléphone, le tiroir fermé sort de l'ordre de tabulation et des lecteurs d'écran.
  const [isDesktop, setIsDesktop] = useState(true);
  useEffect(() => {
    const mq = window.matchMedia('(min-width: 1024px)');
    const sync = () => setIsDesktop(mq.matches);
    sync();
    mq.addEventListener('change', sync);
    return () => mq.removeEventListener('change', sync);
  }, []);
  // Panneau Session : colonne à droite sur ordinateur (ouverte ou non, retenu), feuille au téléphone.
  const [sessionColumn, setSessionColumn] = useState(false);
  const [sessionSheet, setSessionSheet] = useState(false);
  useEffect(() => {
    try {
      setSessionColumn(localStorage.getItem('nova.session') === '1');
    } catch {
      /* navigation privée */
    }
  }, []);
  const toggleSession = useCallback(() => {
    if (!isDesktop) {
      setSessionSheet((o) => !o);
      return;
    }
    setSessionColumn((o) => {
      try {
        localStorage.setItem('nova.session', o ? '0' : '1');
      } catch {
        /* navigation privée */
      }
      return !o;
    });
  }, [isDesktop]);
  const [view, setViewState] = useState<View>('chat');
  // La feuille du téléphone se referme quand on change de conversation ou de vue.
  useEffect(() => setSessionSheet(false), [activeCid, view]);
  const [openTicket, setOpenTicket] = useState<number | null>(null);
  const [workRefresh, setWorkRefresh] = useState(0);
  const [sheetRefresh, setSheetRefresh] = useState(0);
  // Rappels de la fiche ouverte : relus depuis la todo locale, sans requête GitHub.
  const [sheetTodoRefresh, setSheetTodoRefresh] = useState(0);
  const work = useWorkData(workRefresh);
  // Prises de notes : avancement de la transcription et de la rédaction (événement « notes » du backend).
  const [notesRefresh, setNotesRefresh] = useState(0);
  const [notesRecording, setNotesRecording] = useState<string | null>(null);
  // Rechargement du travail à la reconnexion du flux (le bandeau « Hors connexion » part aussitôt).
  const workReload = useRef(work.reload);
  workReload.current = work.reload;
  const urgentTodos = (work.todos ?? []).filter((t) =>
    ['retard', 'aujourdhui'].includes(todoBucket(t))
  ).length;

  // Chaque changement de vue pousse une entrée d'historique : le retour arrière (navigateur,
  // geste d'Android) revient à la vue d'avant au lieu de quitter l'appli.
  const viewRef = useRef<View>('chat');
  const setView = useCallback((v: View, fromHistory = false) => {
    setSidebarOpen(false);
    if (v !== viewRef.current && !fromHistory) {
      // Choisi depuis le tiroir ouvert : la vue remplace l'entrée du tiroir au lieu de s'empiler.
      // Adresse nue : une fiche ouverte juste avant (?ticket=N) ne doit pas coller à la vue.
      const url = window.location.pathname;
      if (window.history.state?.drawer) window.history.replaceState({ view: v }, '', url);
      else window.history.pushState({ view: v }, '', url);
    } else if (window.history.state?.drawer) {
      window.history.back();
    }
    viewRef.current = v;
    setViewState(v);
    try {
      localStorage.setItem('nova.view', v);
    } catch {
      /* navigation privée */
    }
  }, []);
  // La vue mémorisée est posée avant le premier affichage : pas de flash du Chat au lancement.
  const [ready, setReady] = useState(false);
  useLayoutEffect(() => {
    let initial: View = 'chat';
    // Retour arrière depuis une autre page (fichier joint, GitHub) : l'entrée d'historique garde la
    // vue qu'elle montrait, elle l'emporte sur la dernière vue mémorisée (peut-être d'un autre onglet).
    const fromHistory: unknown = window.history.state?.view;
    try {
      const saved = localStorage.getItem('nova.view');
      if (isView(fromHistory)) initial = fromHistory;
      else if (isView(saved)) initial = saved;
      else if (saved === 'work') initial = 'tickets';
      setMachinesOpen(localStorage.getItem('nova.machines') === '1');
    } catch {
      /* navigation privée */
    }
    viewRef.current = initial;
    setViewState(initial);
    window.history.replaceState({ ...(window.history.state ?? {}), view: initial }, '');
    setReady(true);
    const onPop = (e: PopStateEvent) => {
      if (asideRef.current?.contains(document.activeElement)) {
        requestAnimationFrame(focusDrawerReturn);
      }
      setSidebarOpen(false);
      const v: unknown = e.state?.view;
      if (isView(v)) {
        viewRef.current = v;
        setViewState(v);
      }
    };
    window.addEventListener('popstate', onPop);
    return () => window.removeEventListener('popstate', onPop);
  }, []);

  // Liens des notifications et des raccourcis de l'icône : /?ticket=12 ouvre la fiche,
  // /?view=today|chat|tickets|todo une vue (work = ancien nom de la todo), /?new=chat une conversation
  // (&voice=1 : « Parler à Nova », dictée lancée), /?settings=maintenance les Réglages, /?flash=<id> le flash info
  // parlé (flash=new : un bulletin tout frais).
  // openConversation est défini plus bas ; les liens des notifications passent par ce relais stable.
  const openConversationRef = useRef<((cid: string) => Promise<void>) | null>(null);
  const [dictateNow, setDictateNow] = useState(false);
  // Conversation vocale (« Parler à Nova », bouton des écouteurs) : tu parles, le message part quand tu te tais,
  // Nova répond à voix haute, puis écoute de nouveau ; un silence ou « Terminer » y met fin (talkTurn, plus bas).
  const [talk, setTalk] = useState<null | 'listening' | 'thinking' | 'speaking'>(null);
  const talkRef = useRef(false);
  const [talkCancel, setTalkCancel] = useState(0);
  // Pendant toute la conversation (écoute, réflexion, réponse lue) : musique baissée par l'appli Android, comme
  // sous un GPS qui parle ; remise à son niveau à la fin.
  const ducked = useRef(false);
  useEffect(() => {
    if (talk) {
      ducked.current = true;
      shellDuck(true);
    } else if (ducked.current) {
      ducked.current = false;
      shellDuck(false);
    }
  }, [talk]);
  const startTalk = useCallback(() => {
    // Pendant qu'on parle, Nova charge ses modèles (chat, mémoire, voix) : le premier tour n'attend plus ~30 s.
    void fetch('/backend/api/voice/preload', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: '{}',
    }).catch(() => undefined);
    talkRef.current = true;
    setTalk('listening');
    setDictateNow(true);
  }, []);
  // Flash info parlé : lecteur ouvert par sa notification ou le bouton de la vue Aujourd'hui (si la voix de Nova,
  // Kokoro, est installée sur la machine maison).
  const [flashReq, setFlashReq] = useState<FlashRequest | null>(null);
  const [flashVoice, setFlashVoice] = useState(false);
  const closeFlash = useCallback(() => setFlashReq(null), []);
  // Spotify relié (Réglages > Spotify) : mini-lecteur sur les autres vues quand une musique joue.
  const [spotifyLinked, setSpotifyLinked] = useState(false);
  const [miniShown, setMiniShown] = useState(false);
  useEffect(() => {
    fetch('/backend/api/spotify/status', { cache: 'no-store' })
      .then((r) => (r.ok ? r.json() : null))
      .then((d: { linked?: boolean } | null) => setSpotifyLinked(Boolean(d?.linked)))
      .catch(() => undefined);
  }, []);
  const openFlash = useCallback(() => setFlashReq({ n: Date.now() }), []);
  const refreshFlash = useCallback(() => setFlashReq({ fresh: true, n: Date.now() }), []);
  useEffect(() => {
    fetch('/backend/api/flash', { cache: 'no-store' })
      .then((r) => (r.ok ? r.json() : null))
      .then((d: { voice?: boolean } | null) => setFlashVoice(Boolean(d?.voice)))
      .catch(() => undefined);
  }, []);
  // Appli Android : la conversation est menée par l'appli (écran verrouillé, téléphone dans la poche) ; ailleurs,
  // ou si le micro n'y est pas encore autorisé, par la page.
  const talkHere = useCallback(async () => {
    if (await shellTalk()) {
      toast('Nova t’écoute, même écran verrouillé : parle après le bip');
      return;
    }
    startTalk();
  }, [startTalk]);
  const openFromUrl = useCallback(
    (href: string) => {
      const params = new URL(href, window.location.origin).searchParams;
      const ticket = Number(params.get('ticket'));
      const v = params.get('view');
      const conv = params.get('c');
      if (ticket && ticketsOnRef.current) {
        setView('tickets');
        setOpenTicket(ticket);
      } else if (v === 'work') setView('todo');
      else if (isView(v)) setView(v);
      // Notification d'une tâche longue finie ou d'une session qui attend ta réponse : ouvre sa conversation,
      // devant une fiche ou des Réglages restés ouverts.
      if (conv) {
        setOpenTicket(null);
        setSettingsOpen(false);
        void openConversationRef.current?.(conv);
      }
      // Notification « Mise à jour de Nova disponible » : ouvre les Réglages sur la section Entretien.
      if (params.get('settings')) {
        setOpenTicket(null); // une fiche ouverte passerait devant les Réglages
        setSettingsOpen(true);
        // Lien vers une rubrique (?settings=maintenance : « Mise à jour disponible » ; ?settings=spotify : retour de
        // la connexion à Spotify) : elle s'ouvre directement ; sinon la liste.
        const wanted = params.get('settings');
        setSettingsPage(wanted === 'maintenance' || wanted === 'spotify' ? wanted : null);
      }
      // Notification « Notes prêtes » : la note s'ouvre dans la vue Notes.
      // La vue d'abord : la page s'inscrit ensuite dans l'entrée d'historique de la vue Notes (adresse gardée).
      const note = params.get('note');
      if (note && /^[0-9a-z-]{10,80}$/.test(note)) {
        setView('notes');
        requestNoteOpen(note);
      }
      const fl = params.get('flash');
      if (fl) {
        setView('today');
        setFlashReq({ id: flashIdFromUrl(fl) ?? undefined, n: Date.now() });
      }
      if (params.get('new') === 'chat') {
        setView('chat');
        streamOwnerRef.current++;
        setActiveCid(null);
        setMessages([]);
        requestAnimationFrame(() => textareaRef.current?.focus());
        // « Demander à Nova » depuis un partage : la demande attend dans le champ, à relire avant envoi.
        const prompt = params.get('prompt');
        if (prompt) setInput(prompt.slice(0, 4000));
        // « Parler à Nova » (tuile, raccourci et bouton des écouteurs de l'appli Android, raccourci de la PWA) :
        // conversation vocale, le micro écoute aussitôt.
        if (params.get('voice') === '1') void talkHere();
      }
    },
    [setView, talkHere]
  );
  useEffect(() => {
    if (window.location.search) {
      openFromUrl(window.location.href);
      // Page de notes ouverte (?view=notes&note=…) : l'adresse reste, un nouveau rechargement la rouvre.
      const kept = noteIdFromHref(window.location.href);
      if (!kept) window.history.replaceState(window.history.state, '', window.location.pathname);
      else
        window.history.replaceState(
          { ...(window.history.state ?? {}), view: 'notes', note: kept },
          '',
          pageHref(kept)
        );
    }
    void registerNovaWorker();
    if (!('serviceWorker' in navigator)) return;
    const onMsg = (e: MessageEvent) => {
      if (e.data?.type === 'nova-open') openFromUrl(String(e.data.url));
    };
    navigator.serviceWorker.addEventListener('message', onMsg);
    return () => navigator.serviceWorker.removeEventListener('message', onMsg);
  }, [openFromUrl]);
  const [busyService, setBusyService] = useState<string | null>(null);
  // Interrupteur basculé : il montre tout de suite l'état demandé, jusqu'à ce que l'état réel (relu par le
  // backend, parfois plusieurs secondes plus tard) le rejoigne, ou qu'une erreur l'annule.
  const [wanted, setWanted] = useState<Partial<Record<'ollama' | 'voice' | 'desktop', boolean>>>(
    {}
  );
  const want = useCallback((group: 'ollama' | 'voice' | 'desktop', value: boolean | null) => {
    setWanted((w) => {
      const next = { ...w };
      if (value === null) delete next[group];
      else next[group] = value;
      return next;
    });
  }, []);

  const abortRef = useRef<AbortController | null>(null);
  const streamOwnerRef = useRef(0);
  // Demande confiée à Claude pendant que Nova répond : elle part à la fin de la réponse.
  const queuedAskRef = useRef<{ prompt: string; ticket?: number; conversationId?: string }[]>([]);
  // Le dernier envoi a échoué (Mac injoignable) : la file attend au lieu de tout perdre d'un coup.
  const queueFailedRef = useRef(false);
  const [queueKick, setQueueKick] = useState(0);
  // Conversation du flux en cours (et non celle affichée) : c'est elle que « Arrêter » coupe.
  const streamCidRef = useRef<string | null>(null);
  // Même valeur, pour l'affichage : le bouton Arrêter et « réponse en cours » ne valent que pour la conversation
  // qui s'écrit, pas pour celle qu'on regarde pendant ce temps.
  const [streamCid, setStreamCid] = useState<string | null>(null);
  // « Arrêter » touché : l'abandon du flux qui suit est un arrêt voulu, pas une erreur.
  const stoppingRef = useRef(false);
  const activitySeq = useRef(0);
  const scrollRef = useRef<HTMLDivElement | null>(null);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  // Hauteur de la zone de saisie suivie à chaque changement du texte, d'où qu'il vienne (frappe, dictée,
  // texte partagé, message rendu après une erreur, effacement après l'envoi) : jamais de ligne cachée.
  useLayoutEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = `${Math.min(el.scrollHeight, 180)}px`;
  }, [input]);

  // Collé au bas du fil : vrai tant qu'on y est (à 120 px près). Remonter pour relire le décolle, la
  // réponse en cours ne ramène alors plus en bas ; redescendre le recolle.
  const pinnedRef = useRef(true);
  const onChatScroll = useCallback(() => {
    const el = scrollRef.current;
    if (el) pinnedRef.current = el.scrollHeight - el.scrollTop - el.clientHeight < 120;
  }, []);
  const followBottom = useCallback(() => {
    requestAnimationFrame(() => {
      const el = scrollRef.current;
      if (el && pinnedRef.current) el.scrollTop = el.scrollHeight;
    });
  }, []);
  const scrollToBottom = useCallback(() => {
    pinnedRef.current = true;
    requestAnimationFrame(() => {
      if (scrollRef.current) {
        scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
      }
    });
  }, []);

  const loadConversations = useCallback(async () => {
    try {
      const r = await fetch('/backend/api/conversations?paged=1');
      if (!r.ok) return;
      const page: ConversationPage = await r.json();
      if (!convExtendedRef.current || page.next === null) {
        // Tout tient dans la première page, ou rien de plus ancien n'a été demandé.
        convExtendedRef.current = convExtendedRef.current && page.next !== null;
        setConversations(page.conversations);
        setConvLoaded(true);
        setConvNext(page.next);
        return;
      }
      // Pages plus anciennes déjà affichées : la première page est remplacée, la suite gardée.
      const last = page.conversations[page.conversations.length - 1];
      const ids = new Set(page.conversations.map((c) => c.id));
      setConversations((prev) => [
        ...page.conversations,
        ...prev.filter(
          (c) =>
            !ids.has(c.id) &&
            (c.updated_at < last.updated_at || (c.updated_at === last.updated_at && c.id < last.id))
        ),
      ]);
    } catch {
      /* backend hors ligne */
    }
  }, []);

  // « Afficher plus » : page suivante de la liste, ou de la recherche en cours.
  const convQueryRef = useRef(convQuery);
  convQueryRef.current = convQuery;
  const loadMoreConversations = async () => {
    const searching = convResults !== null;
    const cursor = searching ? convResultsNext : convNext;
    if (!cursor || convMoreLoading) return;
    const q = convQuery.trim();
    setConvMoreLoading(true);
    try {
      const params = new URLSearchParams({ paged: '1', before: cursor });
      if (searching) params.set('q', q);
      const r = await fetch(`/backend/api/conversations?${params}`);
      if (!r.ok) throw new Error(String(r.status));
      const page: ConversationPage = await r.json();
      const append = (list: ConversationSummary[]) => {
        const ids = new Set(list.map((c) => c.id));
        return [...list, ...page.conversations.filter((c) => !ids.has(c.id))];
      };
      if (searching) {
        // La recherche a changé pendant le chargement : cette page ne la concerne plus.
        if (convQueryRef.current.trim() !== q) return;
        setConvResults((list) => (list ? append(list) : list));
        setConvResultsNext(page.next);
      } else {
        convExtendedRef.current = true;
        setConversations(append);
        setConvNext(page.next);
      }
    } catch {
      toast.error('Impossible de charger les conversations plus anciennes');
    } finally {
      setConvMoreLoading(false);
    }
  };

  const openConversation = useCallback(
    async (cid: string) => {
      try {
        const r = await fetch(`/backend/api/conversations/${encodeURIComponent(cid)}`);
        if (r.status === 404) {
          // Lien vers une conversation supprimée (notification, tâche, autre appareil) : nouvelle conversation.
          streamOwnerRef.current++;
          setActiveCid(null);
          setMessages([]);
          setLimitState(null);
          setView('chat');
          setConversations((list) => list.filter((c) => c.id !== cid));
          setConvResults((list) => list && list.filter((c) => c.id !== cid));
          toast('Cette conversation n’existe plus', {
            description: 'Elle a sans doute été supprimée. Tu peux en commencer une nouvelle.',
          });
          return;
        }
        if (!r.ok) return;
        const data = await r.json();
        streamOwnerRef.current++;
        setActiveCid(cid);
        setView('chat');
        setMessages(
          (data.messages || []).map((m: Record<string, unknown>, idx: number) => ({
            id: `${cid}-${idx}`,
            role: m.role === 'user' ? 'user' : 'assistant',
            content: String(m.content || ''),
            engine: m.engine ? String(m.engine) : undefined,
            model: m.model ? String(m.model) : undefined,
            tokens_per_s: typeof m.tokens_per_s === 'number' ? m.tokens_per_s : null,
            agent: agentEventsOf(m.agent),
          }))
        );
        setLimitState(
          data.meta?.limit
            ? { cid, limit: data.meta.limit, resumeAt: data.resume_at ?? null }
            : null
        );
        if (window.history.state?.drawer) closeDrawer();
        else setSidebarOpen(false);
        scrollToBottom();
      } catch {
        toast.error('Impossible de charger la conversation');
      }
    },
    [scrollToBottom, setView, closeDrawer]
  );

  // Pastilles des tâches (page de notes, conversation) : ouvrent la page ou la conversation d'où qu'on soit.
  useEffect(() => {
    const onGoto = (e: Event) => {
      const d = (e as CustomEvent<{ view: string; note?: string; conversation?: string }>).detail;
      if (d?.view === 'notes' && d.note) {
        requestNoteOpen(d.note);
        setView('notes');
      } else if (d?.view === 'chat' && d.conversation) {
        void openConversation(d.conversation);
      } else if (d?.view === 'todo') {
        setView('todo');
      }
    };
    window.addEventListener('nova:goto', onGoto);
    return () => window.removeEventListener('nova:goto', onGoto);
  }, [openConversation, setView]);
  // Sauvegarde restaurée (Réglages > Entretien) : la liste des conversations est relue, sinon elle restait
  // celle d'avant jusqu'au prochain rechargement.
  useEffect(() => {
    const onRestored = () => void loadConversations();
    window.addEventListener('nova:restored', onRestored);
    return () => window.removeEventListener('nova:restored', onRestored);
  }, [loadConversations]);
  openConversationRef.current = openConversation;

  // Flux SSE temps réel : statut des nœuds, switches et demandes de confirmation synchronisées
  useEffect(() => {
    void syncMacClock();
    void loadConversations();
    // Le navigateur abandonne un flux SSE pour de bon quand le serveur répond une erreur (backend
    // redémarré derrière le proxy Next) : on le rouvre nous-mêmes, sinon le Studio reste figé
    // (interrupteurs faux, demandes de validation jamais affichées).
    let es: EventSource;
    let retry: ReturnType<typeof setTimeout> | undefined;
    let closed = false;
    let buildChecked = false;
    const onMessage = (ev: MessageEvent) => {
      try {
        const data = JSON.parse(ev.data);
        if (data.type === 'status') {
          setStatus(data);
          setMode(data.mode);
          if (data.permission_mode) setPermMode(data.permission_mode);
          if (typeof data.confirm_critical_external === 'boolean') {
            setConfirmCritical(data.confirm_critical_external);
          }
        } else if (data.type === 'activity') {
          activitySeq.current++;
          setActivity((prev) => {
            const next = { ...prev };
            if (data.active === false) delete next[data.conversation_id];
            else next[data.conversation_id] = data;
            return next;
          });
        } else if (data.type === 'confirm_request') {
          addConfirm(data);
        } else if (data.type === 'agent_question') {
          const q = data as PendingQuestion;
          setPendingQuestions((list) => [...list.filter((x) => x.id !== q.id), q]);
        } else if (data.type === 'agent_question_resolved') {
          setPendingQuestions((list) => list.filter((x) => x.id !== data.id));
        } else if (data.type === 'confirm_resolved') {
          setPendingConfirms((list) => list.filter((c) => c.id !== data.id));
        } else if (data.type === 'notes') {
          setNotesRefresh((n) => n + 1);
        } else if (data.type === 'work') {
          setWorkRefresh((n) => n + 1);
          // Tâches liées affichées ailleurs (bloc « Tâches » d'une page de notes) : relues aussi.
          if (data.kind === 'todo' || data.kind === 'reminder')
            window.dispatchEvent(new Event('nova:todos-changed'));
          // La fiche ouverte refait une lecture GitHub : seulement si un ticket a changé (pas pour un rappel
          // qui part, qui ne touche que la todo).
          if (data.kind === 'todo' || data.kind === 'reminder') setSheetTodoRefresh((n) => n + 1);
          else setSheetRefresh((n) => n + 1);
          if (data.kind === 'reminder' && data.todo) {
            const td = data.todo as { title: string; ticket?: number | null };
            toast(`Rappel : ${td.title}`, {
              duration: 15000,
              action: td.ticket
                ? { label: `#${td.ticket}`, onClick: () => setOpenTicket(td.ticket ?? null) }
                : { label: 'Todo', onClick: () => setView('todo') },
            });
          }
        } else if (data.type === 'notice') {
          // Un avertissement (réveil impossible, PC hors Tailscale…) reste jusqu'à ce qu'on le ferme :
          // il arrive souvent bien après le geste, quand on ne regarde plus l'écran.
          if (data.level === 'warn')
            toast.warning(data.text, { duration: Infinity, closeButton: true });
          else toast.info(data.text);
        } else if (data.type === 'wake_progress') {
          setStatus((prev) =>
            prev
              ? {
                  ...prev,
                  nodes: {
                    ...prev.nodes,
                    desktop: {
                      ...prev.nodes.desktop,
                      waking: data.pct > 0 && data.pct < 100,
                      wake_progress: data.pct,
                      wake_stage: data.stage,
                    },
                  },
                }
              : prev
          );
        }
      } catch {
        /* ignore parse error */
      }
    };
    // Activités en cours, relues en entier à chaque (re)connexion du flux et au retour au premier
    // plan : un « fini » diffusé pendant que le téléphone dormait laisserait sinon « Claude »
    // allumé sur la carte pour toujours.
    // Une liste lue pendant qu'un événement arrivait par le flux est plus vieille que lui : jetée.
    const resyncActivity = () => {
      const seen = activitySeq.current;
      void fetch('/backend/api/activity')
        .then((r) => (r.ok ? r.json() : null))
        .then((list: Activity[] | null) => {
          if (list && seen === activitySeq.current)
            setActivity(Object.fromEntries(list.map((a) => [a.conversation_id, a])));
        })
        .catch(() => undefined);
    };
    const onVisible = () => {
      if (document.visibilityState === 'visible') resyncActivity();
    };
    document.addEventListener('visibilitychange', onVisible);
    const connect = () => {
      retry = undefined;
      es = new EventSource('/backend/api/events');
      // À chaque (re)connexion, le backend renvoie aussitôt toutes les demandes encore ouvertes :
      // on repart de zéro, sinon une demande expirée pendant la veille du téléphone resterait affichée.
      es.onopen = () => {
        setPendingConfirms([]);
        resyncActivity();
        // Studio ouvert pendant une coupure (liste vide) ou conversations lancées ailleurs entre-temps.
        void loadConversations();
        void workReload.current();
        setNotesRefresh((n) => n + 1);
        // Page peut-être ouverte sans réseau, depuis l'appli gardée : l'interface a pu changer depuis.
        if (!buildChecked) {
          buildChecked = true;
          void checkBuild();
        }
      };
      es.onmessage = onMessage;
      es.onerror = () => {
        if (closed || es.readyState !== EventSource.CLOSED) return;
        retry = setTimeout(connect, 3000);
      };
    };
    connect();
    // Filet : si le flux se tait sans erreur (veille du Mac, réseau changé), le statut se relit seul.
    const poll = setInterval(async () => {
      if (document.visibilityState !== 'visible') return;
      try {
        const r = await fetch('/backend/api/status');
        if (r.ok) {
          const data = await r.json();
          setStatus(data);
        }
      } catch {
        /* backend coupé */
      }
      if (es.readyState === EventSource.CLOSED && !retry) connect();
    }, 20000);
    return () => {
      closed = true;
      clearTimeout(retry);
      clearInterval(poll);
      document.removeEventListener('visibilitychange', onVisible);
      es.close();
    };
  }, [loadConversations, setView]);

  const changeMode = async (next: Mode) => {
    setMode(next);
    await fetch('/backend/api/mode', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ mode: next }),
    });
  };

  const changePermission = async (nextPerm?: PermissionMode, nextCritical?: boolean) => {
    if (nextPerm) setPermMode(nextPerm);
    if (typeof nextCritical === 'boolean') setConfirmCritical(nextCritical);
    await fetch('/backend/api/permission', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        permission_mode: nextPerm ?? null,
        confirm_critical_external: typeof nextCritical === 'boolean' ? nextCritical : null,
      }),
    });
  };

  const toggleMacService = async (group: 'ollama' | 'voice', force = false) => {
    // Docker + modèle local ne tiennent pas ensemble en 16 Go : on prévient avant d'allumer l'IA Mac.
    const docker = status?.services?.docker;
    const turningOn = group === 'ollama' && !status?.services?.ollama?.running;
    if (turningOn && docker?.running && !force) {
      toast.custom(
        (id) => (
          <DockerWarning
            dockerGb={docker.memory_gb}
            onKeepOff={() => toast.dismiss(id)}
            onForce={() => {
              toast.dismiss(id);
              void toggleMacService('ollama', true);
            }}
          />
        ),
        { duration: 15000 }
      );
      return;
    }
    setBusyService(group);
    // Allumé seulement si tout le groupe tourne : une voix à moitié lancée (LiveKit sans l'agent) se rallume.
    // Action explicite (on/off) plutôt que /toggle : le backend ne devine pas à partir d'un état périmé.
    const current = Boolean(
      status?.services?.[group]?.all_running ?? status?.services?.[group]?.running
    );
    want(group, !current);
    try {
      const r = await fetch(`/backend/api/services/${group}/${current ? 'off' : 'on'}`, {
        method: 'POST',
      });
      const data = await r.json();
      if (!r.ok) {
        want(group, null);
        toast.error(data.detail || `Erreur switch ${group}`);
      } else {
        toast.success(
          `${group === 'ollama' ? 'IA locale' : 'Voix'} : ${data.enabled ? 'allumée' : 'coupée'}`
        );
      }
    } catch {
      want(group, null);
      toast.error('Backend injoignable');
    } finally {
      setBusyService(null);
    }
  };

  // Interrupteur du PC : son alimentation seulement (le modèle a son propre bouton). L'éteindre quand Nova ne l'a
  // pas réveillé, ou sans modèle chargé, demande confirmation : quelqu'un joue peut-être dessus.
  const [askDesktopSleep, setAskDesktopSleep] = useState(false);
  const [desktopModelBusy, setDesktopModelBusy] = useState(false);
  const toggleDesktop = () => {
    const d = status?.nodes.desktop;
    const on = Boolean(d?.power_on ?? d?.online);
    if (on && (!d?.woken_by_nova || !d?.model_loaded)) {
      setAskDesktopSleep(true);
      return;
    }
    void setDesktopPower(!on);
  };

  const setDesktopPower = async (turnOn: boolean) => {
    const endpoint = turnOn ? '/backend/api/desktop/wake' : '/backend/api/desktop/sleep';
    const online = !turnOn;
    setBusyService('desktop');
    want('desktop', turnOn);
    try {
      const r = await fetch(endpoint, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: online ? JSON.stringify({ force: false }) : undefined,
      });
      const data = await r.json();
      if (data.ok === false && data.error) {
        want('desktop', null);
        toast.error(data.error);
      } else
        toast.info(
          online
            ? `Mise en veille de ${profile.desktop_label} envoyée`
            : `Paquet Wake-on-LAN envoyé à ${profile.desktop_label}`
        );
    } catch {
      want('desktop', null);
      toast.error('Impossible de joindre le backend');
    } finally {
      setBusyService(null);
    }
  };

  // « Charger le modèle » / « Libérer la mémoire vidéo » : le PC reste allumé dans les deux cas.
  const desktopModelAction = async (load: boolean) => {
    const d = status?.nodes.desktop;
    if (!d) return;
    setDesktopModelBusy(true);
    try {
      const r = await fetch(load ? '/backend/api/desktop/warmup' : '/backend/api/desktop/unload', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(load ? { model: d.model } : {}),
      });
      const data = await r.json();
      if (data.ok === false) toast.error(data.error || 'Action refusée');
      else toast.success(load ? `${d.model} chargé` : 'Mémoire vidéo libérée');
    } catch {
      toast.error('Impossible de joindre le backend');
    } finally {
      setDesktopModelBusy(false);
    }
  };

  // Échap refuse la demande de validation (sauf si une fiche ou une feuille est ouverte par-dessus).
  const respondConfirmRef = useRef<(approved: boolean) => void>(() => {});
  useEffect(() => {
    if (!pendingConfirm) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape' || e.defaultPrevented) return;
      if (document.querySelector('[aria-modal="true"], [role="menu"]')) return;
      respondConfirmRef.current(false);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [pendingConfirm]);
  const respondConfirm = async (approved: boolean, alwaysSession = false) => {
    if (!pendingConfirm) return;
    const id = pendingConfirm.id;
    const values = pendingConfirm.fields && approved ? confirmValues : null;
    setPendingConfirms((list) => list.filter((c) => c.id !== id));
    setConfirmValues({});
    // Le backend répond {ok: false} quand la demande n'existe plus (expirée, réglée ailleurs).
    const res = (await fetch(`/backend/api/confirm/${encodeURIComponent(id)}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ approved, always_session: alwaysSession, values }),
    })
      .then((r) => (r.ok ? r.json() : { ok: false }))
      .catch(() => null)) as { ok?: boolean } | null;
    if (!approved) return;
    if (res === null)
      toast.warning('Réponse non transmise (Nova injoignable) : rien n’a été fait.');
    else if (!res.ok) toast.warning('Demande expirée : rien n’a été fait.');
  };
  respondConfirmRef.current = (approved) => void respondConfirm(approved, false);

  // Suppression d'une conversation : elle disparaît tout de suite, et n'est vraiment effacée qu'après
  // 8 s, le temps de toucher « Annuler » (un tap malheureux sur la corbeille ne perd plus rien).
  const deleteConv = (cid: string, e: React.MouseEvent) => {
    e.stopPropagation();
    const removed = conversations.find((c) => c.id === cid);
    const wasOpen = activeCid === cid && view === 'chat';
    setConversations((list) => list.filter((c) => c.id !== cid));
    setConvResults((list) => list && list.filter((c) => c.id !== cid));
    if (activeCid === cid) {
      // Le flux encore ouvert de cette conversation ne la remet plus à l'écran (le message suivant partirait
      // dans une conversation effacée 8 s plus tard).
      streamOwnerRef.current++;
      setActiveCid(null);
      setMessages([]);
    }
    let undone = false;
    const timer = setTimeout(async () => {
      if (undone) return;
      await fetch(`/backend/api/conversations/${encodeURIComponent(cid)}`, { method: 'DELETE' });
      void loadConversations();
    }, 8000);
    toast('Conversation supprimée', {
      description: removed?.title,
      duration: 8000,
      action: {
        label: 'Annuler',
        onClick: () => {
          undone = true;
          clearTimeout(timer);
          void loadConversations();
          // La conversation affichée au moment de la suppression revient à l'écran.
          if (wasOpen) void openConversation(cid);
        },
      },
    });
  };

  // `fresh` : la demande part dans une nouvelle conversation (Confier à Claude depuis un ticket).
  // `mode` : moteur imposé pour cette seule requête, sans toucher au sélecteur.
  // `ticket` : la conversation reste rattachée à ce ticket (sa fiche suit la session).
  const sendMessage = async (
    overrideText?: string,
    opts?: {
      fresh?: boolean;
      mode?: Mode;
      ticket?: number;
      conversationId?: string;
      /** Conversation vocale : réponse courte faite pour être lue (rendue en fin de tour). */
      spoken?: boolean;
    }
  ): Promise<string> => {
    const text = (overrideText ?? input).trim();
    if (!text || streaming) return '';
    const cid = opts?.conversationId ?? (opts?.fresh ? null : activeCid);
    // Un tour tourne encore dans cette conversation (session détachée, lancée ailleurs) : le texte reste dans
    // le champ, rien n'est perdu.
    if (cid && activity[cid]) {
      toast('Une réponse est encore en cours dans cette conversation.');
      return '';
    }
    if (!overrideText) setInput('');
    if (textareaRef.current) textareaRef.current.style.height = 'auto';
    streamCidRef.current = cid;
    setStreamCid(cid);
    runWatch.current.foreign = false; // ce client suit lui-même ce tour par son flux
    // Le flux ne rattache sa conversation à l'écran que si personne n'a changé de conversation depuis.
    const token = ++streamOwnerRef.current;
    if (opts?.fresh) {
      setActiveCid(null);
      setMessages([]);
    }

    const userMsg: ChatMessage = { id: `u-${Date.now()}`, role: 'user', content: text };
    const assistantId = `a-${Date.now()}`;
    const assistantMsg: ChatMessage = {
      id: assistantId,
      role: 'assistant',
      content: '',
      tools: [],
    };
    setMessages((prev) => [...prev, userMsg, assistantMsg]);
    setStreaming(true);
    setLimitState(null);
    stoppingRef.current = false;
    scrollToBottom();
    let gotDone = false;
    let received = false;
    // Texte final de la réponse, rendu à l'appelant (conversation vocale) ; vide si le tour a mal fini.
    let finalText = '';
    let failed = false;
    const finishAs = (status: 'error' | 'interrupted' | 'stopped', errorText?: string) => {
      failed = true;
      setMessages((prev) =>
        prev.map((m) =>
          m.id === assistantId
            ? {
                ...m,
                status,
                errorText,
                retryText: status === 'error' ? text : undefined,
                tools: (m.tools || []).map((tl) =>
                  tl.state === 'pending' || tl.state === 'running' || tl.state === 'progress'
                    ? { ...tl, state: 'interrupted' as const }
                    : tl
                ),
              }
            : m
        )
      );
    };

    const ctrl = new AbortController();
    abortRef.current = ctrl;

    try {
      const resp = await fetch('/backend/api/chat', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          text,
          conversation_id: cid,
          mode: opts?.mode ?? mode,
          ticket: opts?.ticket ?? null,
          spoken: Boolean(opts?.spoken),
        }),
        signal: ctrl.signal,
      });
      if (resp.status === 409)
        throw new Error('une réponse est encore en cours dans cette conversation');
      // Mise à jour de Nova en cours (refus du backend, avec sa raison) : son redémarrage couperait la réponse.
      // Le message revient dans le champ, et le bandeau montre la mise à jour sans attendre sa relecture.
      if (resp.status === 503 && (await resp.json().catch(() => null))?.detail) {
        void refreshUpdate();
        throw new Error('Nova se met à jour et redémarre dans quelques minutes');
      }
      if (!resp.ok || !resp.body)
        throw new Error(
          resp.status >= 500
            ? `erreur du serveur (${resp.status})`
            : `refus du serveur (${resp.status})`
        );

      // Message reçu par Nova : une coupure à partir d'ici n'est plus « message non envoyé » (le réessayer en
      // ferait un doublon), seulement une réponse interrompue, relue quand elle finit.
      received = true;
      const reader = resp.body.getReader();
      const dec = new TextDecoder();
      let buf = '';
      // Texte de la réponse tel qu'affiché, et sa part écrite aux étapes déjà finies (avant les appels d'outils) :
      // une bascule en cours d'étape n'efface que l'étape en cours, comme le backend (full + content).
      let shown = '';
      let stepBase = '';

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buf += dec.decode(value, { stream: true });
        const lines = buf.split('\n\n');
        buf = lines.pop() || '';
        for (const block of lines) {
          const line = block.trim();
          if (!line.startsWith('data:')) continue;
          const ev = JSON.parse(line.slice(5).trim());

          if (ev.conversation_id && !streamCidRef.current)
            streamCidRef.current = ev.conversation_id;
          setStreamCid(ev.conversation_id);
          // Nouvelle conversation, ou celle d'avant supprimée ailleurs (Nova en a ouvert une autre) : l'écran suit
          // la conversation où la réponse s'écrit, sinon chaque message suivant en recréerait une sans historique.
          if (
            ev.conversation_id &&
            ev.conversation_id !== cid &&
            streamOwnerRef.current === token
          ) {
            if (cid)
              toast('Cette conversation a été supprimée : la suite continue dans une nouvelle.');
            streamCidRef.current = ev.conversation_id;
            setStreamCid(ev.conversation_id);
            setActiveCid(ev.conversation_id);
          }

          if (ev.type === 'start' || ev.type === 'engine') {
            setMessages((prev) =>
              prev.map((m) =>
                m.id === assistantId ? { ...m, engine: ev.engine, model: ev.model } : m
              )
            );
          } else if (ev.type === 'fallback') {
            const kept = stepBase;
            const partial = shown.slice(kept.length);
            shown = kept;
            setMessages((prev) =>
              prev.map((m) =>
                m.id === assistantId
                  ? {
                      ...m,
                      content: kept,
                      engine: ev.to,
                      tools: m.tools,
                      // Le début abandonné reste consultable (replié), au lieu de disparaître sans trace.
                      fallback: {
                        from: String(ev.from ?? ''),
                        to: String(ev.to ?? ''),
                        reason: String(ev.reason ?? ''),
                        partial,
                      },
                    }
                  : m
              )
            );
            toast.warning(`Bascule ${ev.from} → ${ev.to}`);
          } else if (ev.type === 'token') {
            shown += String(ev.text ?? '');
            setMessages((prev) =>
              prev.map((m) => (m.id === assistantId ? { ...m, content: m.content + ev.text } : m))
            );
            followBottom();
          } else if (ev.type === 'reply_reset' || ev.type === 'reply_set') {
            // Gemini : le texte écrit avant un appel d'outil devient une note du récit (reply_reset vide la
            // réponse) ; en fin de tour, reply_set remet la réponse quand c'est un texte déjà passé en note.
            const text = ev.type === 'reply_set' ? String(ev.text ?? '') : '';
            shown = text;
            stepBase = '';
            setMessages((prev) =>
              prev.map((m) => (m.id === assistantId ? { ...m, content: text } : m))
            );
            followBottom();
          } else if (ev.type === 'tool') {
            // Appel d'outil : l'étape écrite jusque-là est finie (le backend la garde, suivie d'une ligne vide).
            stepBase = shown && !shown.endsWith('\n\n') ? `${shown}\n\n` : shown;
            setMessages((prev) =>
              prev.map((m) => {
                if (m.id !== assistantId) return m;
                const list = [...(m.tools || [])];
                const idx = list.findIndex(
                  (t) =>
                    t.name === ev.name &&
                    (t.state === 'pending' || t.state === 'running' || t.state === 'progress')
                );
                const item: ToolInvocation = {
                  id: `${ev.name}-${idx >= 0 ? idx : list.length}`,
                  name: ev.name,
                  state: ev.state,
                  args: ev.args ?? (idx >= 0 ? list[idx].args : undefined),
                  risk: ev.risk ?? (idx >= 0 ? list[idx].risk : undefined),
                  ms: ev.ms,
                  text: ev.text,
                  preview: ev.preview,
                  screenshotUrl: extractScreenshotUrl(ev.preview),
                };
                if (idx >= 0 && ev.state !== 'progress') list[idx] = item;
                else if (idx >= 0 && ev.state === 'progress')
                  list[idx] = { ...list[idx], text: ev.text };
                else list.push(item);
                return { ...m, tools: list };
              })
            );
            followBottom();
          } else if (ev.type === 'agent_event') {
            setMessages((prev) =>
              prev.map((m) =>
                m.id === assistantId ? { ...m, agent: applyAgentEvent(m.agent, ev.event) } : m
              )
            );
            followBottom();
          } else if (ev.type === 'confirm_request') {
            addConfirm(ev);
          } else if (ev.type === 'done') {
            gotDone = true;
            if (ev.limit && ev.conversation_id)
              setLimitState({ cid: ev.conversation_id, limit: ev.limit, resumeAt: null });
            setMessages((prev) =>
              prev.map((m) =>
                m.id === assistantId
                  ? {
                      ...m,
                      engine: ev.engine,
                      model: ev.model,
                      tokens_per_s: ev.tokens_per_s,
                      duration_ms: ev.duration_ms,
                      offerWake: Boolean(ev.offer_wake),
                      // La réponse est finie : une étape restée « en cours » (progression de Claude,
                      // qui n'envoie jamais d'état final) l'est aussi.
                      tools: (m.tools || []).map((t) =>
                        t.state === 'pending' || t.state === 'running' || t.state === 'progress'
                          ? { ...t, state: 'done' as const, ms: t.ms ?? ev.duration_ms }
                          : t
                      ),
                    }
                  : m
              )
            );
          } else if (ev.type === 'cancelled') {
            // Arrêtée d'ailleurs (autre appareil, conversation supprimée) : pas une coupure de connexion.
            gotDone = true;
            finishAs('stopped');
          } else if (ev.type === 'error') {
            gotDone = true;
            const why = String(ev.text || '').trim() || 'erreur inattendue';
            setMessages((prev) =>
              prev.map((m) =>
                m.id === assistantId
                  ? { ...m, content: `${m.content}${m.content ? '\n\n' : ''}**Erreur :** ${why}` }
                  : m
              )
            );
            // Outils encore « en cours » : arrêtés avec le tour, et la question peut être renvoyée.
            finishAs('error', why);
          }
        }
      }
      finalText = shown;
      void loadConversations();
      queueFailedRef.current = false;
      // Flux fermé sans « done » : la réponse est restée en route (Mac en veille, réseau coupé). Elle sera relue
      // quand le tour finit (runWatch).
      if (!gotDone) {
        runWatch.current.foreign = true;
        finishAs('interrupted');
      }
    } catch (err) {
      if ((err as Error).name === 'AbortError') {
        finishAs(stoppingRef.current ? 'stopped' : 'interrupted');
      } else if (received) {
        runWatch.current.foreign = true;
        finishAs('interrupted');
      } else {
        const msg =
          (err as Error).name === 'TypeError' ? 'Nova injoignable' : (err as Error).message;
        toast.error(`Erreur : ${msg}`);
        queueFailedRef.current = true;
        finishAs('error', msg);
        // Le texte revient dans le champ (sauf si on a déjà retapé autre chose).
        if (!overrideText) setInput((cur) => cur || text);
      }
    } finally {
      setStreaming(false);
      streamCidRef.current = null;
      setStreamCid(null);
      abortRef.current = null;
    }
    return gotDone && !failed ? finalText : '';
  };

  const endTalk = useCallback((why?: string) => {
    if (!talkRef.current) return;
    talkRef.current = false;
    setTalk(null);
    setTalkCancel((n) => n + 1);
    stopSpeaking();
    if (why) toast(why);
  }, []);
  // Nova passe en arrière-plan (autre appli, écran éteint) pendant une conversation menée par la page : elle s'arrête
  // et rend le micro. Sinon le micro restait ouvert derrière l'autre appli, et Android gardait les écouteurs en mode
  // « appel » : musique muette dans les oreilles alors que Spotify jouait toujours. (Dans l'appli Android, la
  // conversation est menée par l'appli elle-même et continue, écran verrouillé compris.)
  useEffect(() => {
    if (!talk) return;
    const hidden = () => {
      if (document.visibilityState === 'hidden')
        endTalk('Conversation vocale arrêtée : Nova est passée en arrière-plan');
    };
    document.addEventListener('visibilitychange', hidden);
    return () => document.removeEventListener('visibilitychange', hidden);
  }, [talk, endTalk]);
  const talkTurn = async (said: string) => {
    setTalk('thinking');
    const reply = await sendMessage(said, { spoken: true });
    if (!talkRef.current) return;
    if (reply) {
      setTalk('speaking');
      const ok = await speak(reply);
      if (!talkRef.current) return;
      if (!ok) {
        endTalk('Lecture à voix haute indisponible : la réponse reste écrite');
        return;
      }
      // Comme Siri : Nova a fait ce qu'on lui a dit, le micro se coupe. Elle ne réécoute que si elle pose une
      // question (« Je le mets à quelle heure ? »).
      if (!expectsAnswer(reply)) {
        endTalk();
        return;
      }
    }
    setTalk('listening');
    setDictateNow(true);
  };

  const macOnline = Boolean(status?.nodes.mac.online);
  // Ollama répond mais sans le modèle du chat (ou de la mémoire) : dit avant le premier message, avec un bouton
  // pour le télécharger. Seulement dans les modes qui passent par l'IA locale.
  const macModelMissing =
    macOnline &&
    (status?.nodes.mac.model_installed === false || status?.nodes.mac.embed_installed === false);
  const localModelMissing = macModelMissing && (mode === 'mac_only' || mode === 'auto');
  // Ollama peut tourner hors launchd (lancé à la main) : il répond, donc l'interrupteur est allumé.
  const ollamaOn = Boolean(status?.services?.ollama?.running) || macOnline;
  const voiceAll = Boolean(
    status?.services?.voice?.all_running ?? status?.services?.voice?.running
  );
  // Ollama installé hors de Nova (appli officielle, conteneur) ou sans gestionnaire de services : pas d'interrupteur.
  const ollamaManaged = status?.services?.ollama?.manageable !== false;
  // Gemini CLI n'accepte plus les comptes Google perso : sans lui, ni badge ni mode Gemini.
  const geminiOn = Boolean(status?.nodes.gemini?.online);
  const claudeOn = Boolean(status?.nodes.claude?.online);
  const codexOn = Boolean(status?.nodes.codex?.online);
  const antigravityOn = Boolean(status?.nodes.antigravity?.online);
  // Mode Privé : seulement avec un PC configuré et un modèle Privé déclaré (desktop.private_model).
  const privateOn = Boolean(
    status?.nodes.desktop?.configured && status?.nodes.desktop?.private_model
  );
  const realOn = {
    ollama: ollamaOn,
    voice: Boolean(status?.services?.voice?.running),
    desktop: Boolean(
      (status?.nodes.desktop?.power_on ?? status?.nodes.desktop?.online) ||
        status?.nodes.desktop?.waking
    ),
  };
  useEffect(() => {
    for (const g of ['ollama', 'voice', 'desktop'] as const) {
      if (wanted[g] !== undefined && wanted[g] === realOn[g]) want(g, null);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [wanted, realOn.ollama, realOn.voice, realOn.desktop]);
  const wantedKey = Object.keys(wanted).sort().join(',');
  useEffect(() => {
    if (!wantedKey) return;
    // L'état réel n'a pas suivi (réveil du PC raté, service qui ne démarre pas) : l'interrupteur dit la vérité.
    const t = window.setTimeout(() => setWanted({}), 90_000);
    return () => window.clearTimeout(t);
  }, [wantedKey]);
  const aiAvailable = useMemo(
    () => ({ claude: claudeOn, codex: codexOn, antigravity: antigravityOn, gemini: geminiOn }),
    [claudeOn, codexOn, antigravityOn, geminiOn]
  );

  // Sessions des IA de code : ouvrir la conversation avec l'IA de la session, ou passer la main à l'autre IA.
  const openAiConversation = async (cid: string, provider: AiProvider) => {
    if (mode !== provider) await changeMode(provider);
    await openConversation(cid);
  };
  const handoffTo = async (cid: string, prompt: string, to: AiProvider) => {
    if (activeCid !== cid) await openConversation(cid);
    if (mode !== to) await changeMode(to);
    await sendMessage(prompt, { conversationId: cid, mode: to });
  };

  // Réponse à une question d'une IA de code : en direct tant qu'elle l'attend, sinon comme message suivant de la
  // même session (le backend reprend la session de la conversation).
  const answerQuestion =
    (cid: string | null, engine?: string): AnswerQuestion =>
    async (id, answers, waiting) => {
      if (!cid) return false;
      if (waiting) {
        try {
          const r = await fetch('/backend/api/agent-question', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ conversation_id: cid, id, answers }),
          });
          if (r.ok) return true;
          if (r.status !== 409) {
            toast.error('Réponse non envoyée');
            return false;
          }
        } catch {
          toast.error('Nova injoignable');
          return false;
        }
      }
      if (streaming || activity[cid]) {
        toast('L’IA n’attend plus cette réponse. Réessaie quand elle aura fini.');
        return false;
      }
      const provider = AGENT_MODE_OF[engine ?? ''];
      await sendMessage(answerAsMessage(answers), { conversationId: cid, mode: provider });
      return true;
    };

  // Un tour lancé sans ce client (relance d'une session après sa limite) vient de finir dans la conversation
  // affichée : elle est relue pour montrer la réponse. Les tours de ce client se suivent par leur flux.
  const activeRunning = Boolean(activeCid && activity[activeCid]);
  const runWatch = useRef<{ running: boolean; foreign: boolean; cid: string | null }>({
    running: false,
    foreign: false,
    cid: null,
  });
  useEffect(() => {
    const w = runWatch.current;
    // Passé sur une conversation dont la réponse s'écrit (aller-retour, lien d'une tâche) : la copie relue n'a
    // pas encore cette réponse, elle est relue quand le tour finit.
    const switched = w.cid !== null && w.cid !== activeCid;
    if (activeRunning && (!w.running || switched)) w.foreign = w.foreign || !streaming || switched;
    if (!activeRunning && w.running && w.foreign && activeCid && view === 'chat')
      void openConversation(activeCid);
    if (!activeRunning) w.foreign = false;
    w.running = activeRunning;
    w.cid = activeCid;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeRunning, activeCid]);
  // Limite d'utilisation : sa carte d'action se place dans le récit de la réponse qui l'a atteinte (dernière
  // réponse), sinon au-dessus du champ de saisie (session reprise, IA sans récit).
  const limitCard =
    limitState && limitState.cid === activeCid && !streaming && !activeRunning ? (
      <LimitCard
        cid={limitState.cid}
        limit={limitState.limit}
        resumeAt={limitState.resumeAt}
        onResumeAt={(at) => setLimitState((st) => (st ? { ...st, resumeAt: at } : st))}
        onHandoff={handoffTo}
        available={aiAvailable}
      />
    ) : null;
  const lastMsg = messages[messages.length - 1];
  const limitMsgId =
    limitCard && lastMsg?.agent?.some((e) => e.kind === 'usage_limit') ? lastMsg.id : null;
  const streamingHere = streaming && streamCid === activeCid;
  // Question montrée à part : pas celle que la réponse en cours affiche déjà dans le chat.
  const floatingQuestion =
    pendingQuestions.find((q) => !(streamingHere && q.conversation_id === activeCid)) ?? null;
  const isLive = (msg: ChatMessage) => streamingHere && !msg.status && msg.id === lastMsg?.id;
  const desk = status?.nodes.desktop;
  // Même règle que la pastille de l'icône (backend : work.attention_count) : un ticket qui attend un autre ticket
  // ouvert est bloqué, et ne compte plus parmi les « en cours ».
  const runningTickets = (work.board ?? []).filter(ticketRunning).length;
  const blockedTickets = (work.board ?? []).filter(ticketBlocked).length;
  const modeOpt = MODE_OPTIONS.find((o) => o.id === mode) ?? MODE_OPTIONS[0];
  const permOpt = PERM_OPTIONS.find((o) => o.id === permMode) ?? PERM_OPTIONS[1];
  const activeTitle = conversations.find((c) => c.id === activeCid)?.title;

  useEffect(() => {
    if (view === 'chat' && messages.length > 0) scrollToBottom();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [view, scrollToBottom]);

  const newChat = () => {
    streamOwnerRef.current++;
    setActiveCid(null);
    setMessages([]);
    setView('chat');
    requestAnimationFrame(() => textareaRef.current?.focus());
  };
  const toggleMachines = () => {
    setMachinesOpen((o) => {
      try {
        localStorage.setItem('nova.machines', o ? '0' : '1');
      } catch {
        /* navigation privée */
      }
      return !o;
    });
  };

  // « Confier à Claude » (fiche, menu d'une carte) : la demande part à Claude, quel que soit le
  // moteur du sélecteur, dans une nouvelle conversation. Si Nova répond encore, elle attend la fin
  // de la réponse au lieu de la couper, sans toucher au brouillon du champ.
  const askClaude = (prompt: string, ticket?: number) => {
    setOpenTicket(null);
    setView('chat');
    // Après la fermeture du menu ou de la fiche, qui rendent le focus à leur déclencheur.
    setTimeout(() => textareaRef.current?.focus(), 80);
    if (streaming) {
      queuedAskRef.current.push({ prompt, ticket });
      toast(
        queuedAskRef.current.length > 1
          ? `En file (${queuedAskRef.current.length}e) : part à Claude après les demandes en attente.`
          : 'Envoyé à Claude dès que Nova a fini de répondre.'
      );
      return;
    }
    void sendMessage(prompt, { fresh: true, mode: 'claude', ticket });
  };
  // « Reprendre avec Claude » : la dernière session du ticket repart dans SA conversation (Claude y
  // retrouve tout ce qu'il a déjà fait), au lieu d'une nouvelle session qui repartirait de zéro.
  const resumeClaude = async (conversationId: string, ticket: number) => {
    setOpenTicket(null);
    const prompt = resumePrompt(ticket);
    if (streaming) {
      queuedAskRef.current.push({ prompt, ticket, conversationId });
      toast('Reprise envoyée à Claude dès que Nova a fini de répondre.');
      return;
    }
    await openConversation(conversationId);
    setTimeout(() => textareaRef.current?.focus(), 80);
    void sendMessage(prompt, { conversationId, mode: 'claude', ticket });
  };
  const resumeClaudeRef = useRef(resumeClaude);
  resumeClaudeRef.current = resumeClaude;
  const resumeClaudeStable = useCallback(
    (conversationId: string, ticket: number) =>
      void resumeClaudeRef.current(conversationId, ticket),
    []
  );
  // Rappels stables passés aux vues mémoïsées (la dernière version d'askClaude est lue au clic).
  const askClaudeRef = useRef(askClaude);
  askClaudeRef.current = askClaude;
  const askClaudeStable = useCallback(
    (prompt: string, ticket?: number) => askClaudeRef.current(prompt, ticket),
    []
  );
  // Tickets sur lesquels une session Claude travaille (pastille sur la carte du kanban).
  const claudeKey = Object.values(activity)
    .map((a) => a.ticket)
    .filter((n): n is number => typeof n === 'number')
    .sort((a, b) => a - b)
    .join(',');
  const claudeTickets = useMemo(
    () => new Set(claudeKey ? claudeKey.split(',').map(Number) : []),
    [claudeKey]
  );
  // Conversation de la session en cours, par ticket (« Suivre Claude au travail » depuis une carte).
  const liveCidKey = Object.values(activity)
    .filter((a) => typeof a.ticket === 'number')
    .map((a) => `${a.ticket}:${a.conversation_id}`)
    .sort()
    .join(',');
  const liveCids = useMemo(
    () =>
      new Map(
        liveCidKey
          ? liveCidKey.split(',').map((p) => {
              const [n, cid] = p.split(':');
              return [Number(n), cid] as [number, string];
            })
          : []
      ),
    [liveCidKey]
  );
  // Sessions Claude du ticket ouvert : tableau stable tant que rien ne change pour CE ticket (la
  // fiche ne se redessine pas à chaque morceau de réponse du chat).
  const sheetLiveKey = JSON.stringify(
    Object.values(activity)
      .filter((a) => openTicket !== null && a.ticket === openTicket)
      .map((a) => [a.conversation_id, a.label ?? '', a.since ?? 0])
  );
  const sheetLive = useMemo(
    () =>
      (JSON.parse(sheetLiveKey) as [string, string, number][]).map(
        ([conversation_id, label, since]) =>
          ({ conversation_id, label, since, ticket: openTicket }) as Activity
      ),
    [sheetLiveKey, openTicket]
  );
  // Arrête le tour d'une conversation côté serveur (flux de cet onglet ou session détachée).
  const stopConversation = useCallback(async (cid: string) => {
    try {
      const r = await fetch(`/backend/api/chat/${encodeURIComponent(cid)}/stop`, {
        method: 'POST',
      });
      const data = r.ok ? ((await r.json()) as { ok?: boolean }) : null;
      if (!data?.ok) toast('Rien à arrêter : la réponse était déjà finie.');
    } catch {
      toast.error('Arrêt impossible : Nova injoignable');
    }
  }, []);
  // La fiche pousse son état sur la carte du kanban, avant même la réponse du serveur.
  const setBoardRef = useRef(work.setBoard);
  setBoardRef.current = work.setBoard;
  const previewCard = useCallback((n: number, card: Partial<TicketCard>) => {
    setBoardRef.current((b) => {
      if (!b) return b;
      let changed = false;
      const next = b.map((c) => {
        if (c.number !== n) return c;
        const merged = { ...c, ...card };
        changed = (Object.keys(card) as (keyof TicketCard)[]).some(
          (k) => JSON.stringify(c[k]) !== JSON.stringify(merged[k])
        );
        return changed ? merged : c;
      });
      return changed ? next : b;
    });
  }, []);
  const showTickets = useCallback(() => setView('tickets'), [setView]);
  const showTodo = useCallback(() => setView('todo'), [setView]);
  useEffect(() => {
    if (streaming || queuedAskRef.current.length === 0) return;
    if (queueFailedRef.current) {
      const n = queuedAskRef.current.length;
      toast(`${n} demande${n > 1 ? 's' : ''} pour Claude en attente`, {
        duration: 30000,
        action: {
          label: 'Renvoyer',
          onClick: () => {
            queueFailedRef.current = false;
            setQueueKick((k) => k + 1);
          },
        },
      });
      return;
    }
    const { prompt, ticket, conversationId } = queuedAskRef.current.shift()!;
    if (conversationId)
      void openConversation(conversationId).then(() =>
        sendMessage(prompt, { conversationId, mode: 'claude', ticket })
      );
    else void sendMessage(prompt, { fresh: true, mode: 'claude', ticket });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [streaming, queueKick]);

  // Raccourcis clavier (⌘1 à ⌘4, ⌘K, ⌘⇧O, « / », « ? ») et leur aide.
  const [showShortcuts, setShowShortcuts] = useState(false);
  useShortcuts({
    view: (i) => {
      const v = VIEWS.filter((x) => x !== 'tickets' || ticketsOnRef.current)[i];
      if (v) setView(v);
    },
    focusComposer: () => {
      setView('chat');
      requestAnimationFrame(() => textareaRef.current?.focus());
    },
    newChat,
    search: () => {
      if (!ticketsOnRef.current) return;
      if (viewRef.current !== 'tickets') setView('tickets');
      // La vue Tickets peut ne pas être encore montée : on retente quelques images.
      let tries = 0;
      const focus = () => {
        const el = document.querySelector<HTMLInputElement>('main input[type="search"]');
        if (el) el.focus();
        else if (tries++ < 20) requestAnimationFrame(focus);
      };
      requestAnimationFrame(focus);
    },
    help: () => setShowShortcuts(true),
    newTicket: () => {
      if (!ticketsOnRef.current) return;
      if (viewRef.current !== 'tickets') setView('tickets');
      requestNewTicket();
    },
    newTodo: () => {
      if (viewRef.current !== 'todo') setView('todo');
      let tries = 0;
      const focus = () => {
        const el = document.querySelector<HTMLInputElement>('main input[data-new-todo]');
        if (el) el.focus();
        else if (tries++ < 20) requestAnimationFrame(focus);
      };
      requestAnimationFrame(focus);
    },
  });

  // Une vue Tickets mémorisée ou demandée par l'adresse, sans dépôt configuré : Aujourd'hui.
  useEffect(() => {
    if (!ticketsOn && view === 'tickets') setView('today');
  }, [ticketsOn, view, setView]);

  // Pastille sur l'icône de l'appli installée : rappels en retard ou du jour, plus tickets bloqués.
  const attention = urgentTodos + blockedTickets;
  useEffect(() => {
    // Le tableau peut manquer (GitHub injoignable) : la pastille suit quand même les rappels.
    if (work.todos === null) return;
    const nav = navigator as Navigator & {
      setAppBadge?: (n?: number) => Promise<void>;
      clearAppBadge?: () => Promise<void>;
    };
    if (attention > 0) void nav.setAppBadge?.(attention).catch(() => {});
    else void nav.clearAppBadge?.().catch(() => {});
  }, [attention, work.todos, work.board]);

  const NAV_ALL: { id: View; label: string; icon: typeof Cpu; badge?: React.ReactNode }[] = [
    { id: 'today', label: "Aujourd'hui", icon: Sun },
    { id: 'chat', label: 'Chat', icon: MessageSquare },
    {
      id: 'tickets',
      label: 'Tickets',
      icon: KanbanSquare,
      badge: blockedTickets ? (
        <CountBadge
          n={blockedTickets}
          tone="red"
          label={blockedTickets > 1 ? `${blockedTickets} tickets bloqués` : '1 ticket bloqué'}
        />
      ) : (
        <CountBadge n={runningTickets} label={`${runningTickets} en cours`} />
      ),
    },
    {
      id: 'todo',
      label: 'Todo',
      icon: ListTodo,
      badge: (
        <CountBadge
          n={urgentTodos}
          tone="orange"
          label={`${urgentTodos} à faire aujourd'hui ou en retard`}
        />
      ),
    },
    { id: 'notes', label: 'Notes', icon: NotebookPen },
  ];
  const NAV = NAV_ALL.filter((n) => n.id !== 'tickets' || ticketsOn);
  // Barre du bas (téléphone) : le Chat devient le bouton central (Nova), entre deux onglets de chaque côté. Sans
  // les tickets, la Musique prend la quatrième place : la barre reste symétrique.
  const TABS: typeof NAV = NAV.filter((n) => n.id !== 'chat');
  if (TABS.length < 4) TABS.push({ id: 'music', label: 'Musique', icon: Music2 });

  return (
    <div className="lg-wallpaper lg-app text-label flex h-dvh w-full overflow-hidden">
      <div className="titlebar-drag" aria-hidden />
      {/* Voile du tiroir (téléphone) */}
      {sidebarOpen && (
        <div
          className="fixed inset-0 z-30 bg-black/50 backdrop-blur-[2px] lg:hidden"
          onClick={closeDrawer}
        />
      )}

      {/* Barre latérale : navigation, conversations, machines */}
      <aside
        ref={asideRef}
        inert={!isDesktop && !sidebarOpen}
        aria-label="Conversations et machines"
        className={cx(
          'glass-thick fixed top-[max(env(safe-area-inset-top),8px)] bottom-2 left-2 z-40 flex w-[19rem] flex-col rounded-[26px] transition-transform duration-300 ease-[cubic-bezier(0.2,0.8,0.2,1)]',
          'lg:static lg:m-2.5 lg:mr-0 lg:w-[17.5rem] lg:translate-x-0',
          sidebarOpen ? 'translate-x-0' : '-translate-x-[110%]'
        )}
      >
        <div className="flex items-center gap-2.5 px-4 pt-4 pb-3">
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img src="/icons/nova-mark.svg" alt="" className="h-8 w-8" />
          <div className="min-w-0 flex-1">
            <p className="text-label text-[16px] leading-tight font-semibold">Nova</p>
            <p className="text-label-2 text-caption">Studio</p>
          </div>
          <IconButton
            icon={Search}
            label="Rechercher (⌘K)"
            onClick={() => {
              if (sidebarOpen) closeDrawer();
              setSearchOpen(true);
            }}
          />
          <IconButton icon={SquarePen} label="Nouvelle conversation" onClick={newChat} />
          <button
            type="button"
            onClick={closeDrawer}
            className="bg-fill-2 text-label-2 hit-44 relative flex h-9 w-9 items-center justify-center rounded-full lg:hidden"
            aria-label="Fermer"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <nav className="hidden space-y-0.5 px-2.5 pb-2 lg:block">
          {NAV.map(({ id, label, icon: Icon, badge }) => (
            <button
              key={id}
              onClick={() => setView(id)}
              aria-current={ready && view === id ? 'page' : undefined}
              className={cx(
                'flex h-10 w-full items-center gap-3 rounded-[13px] px-3 text-[15px] font-medium transition-colors lg:h-9 lg:text-[14px]',
                ready && view === id
                  ? 'glass-selected'
                  : 'text-label-2 hover:text-label hover:bg-white/[0.06]'
              )}
            >
              <Icon className={cx('h-[18px] w-[18px]', ready && view === id && 'text-sys-blue')} />
              <span className="flex-1 text-left">{label}</span>
              {badge}
            </button>
          ))}
        </nav>

        <div className="bg-separator mx-4 hidden h-px lg:block" />

        {/* Conversations */}
        <div className="min-h-28 flex-1 overflow-y-auto px-2.5 pt-3 pb-2">
          <p className="text-label-2 text-caption mb-1 px-3 font-semibold">Conversations</p>
          {(conversations.length > 5 || convQuery) && (
            <label className="mx-1 mb-1.5 block">
              <span className="sr-only">Chercher dans les conversations</span>
              <input
                type="search"
                value={convQuery}
                onChange={(e) => setConvQuery(e.target.value)}
                onKeyDown={(e) => e.key === 'Escape' && setConvQuery('')}
                placeholder="Chercher…"
                className="bg-fill-2 text-label placeholder:text-label-3 focus-visible:ring-sys-blue h-9 w-full rounded-[10px] px-3 text-[16px] outline-none focus-visible:ring-2 lg:h-8 lg:text-[13px]"
              />
            </label>
          )}
          {convLoaded && conversations.length === 0 && (
            <p className="text-label-2 text-footnote px-3 py-2">Aucune pour l&apos;instant.</p>
          )}
          {convResults && convResults.length === 0 && (
            <p className="text-label-2 text-footnote px-3 py-2">
              Rien trouvé pour « {convQuery.trim()} ».
            </p>
          )}
          <div className="space-y-0.5">
            {(convResults ?? conversations).map((c, i, list) => (
              <div key={c.id}>
                {!convResults &&
                  dayGroup(c.updated_at) !== (i > 0 ? dayGroup(list[i - 1].updated_at) : '') && (
                    <p className="text-label-3 text-caption px-3 pt-2 pb-0.5">
                      {dayGroup(c.updated_at)}
                    </p>
                  )}
                <div
                  className={cx(
                    'group flex min-h-11 items-center rounded-[12px] transition-colors lg:min-h-8',
                    activeCid === c.id && view === 'chat'
                      ? 'glass-selected'
                      : 'text-label-2 hover:text-label hover:bg-white/[0.06]'
                  )}
                >
                  <button
                    type="button"
                    onClick={() => void openConversation(c.id)}
                    aria-current={activeCid === c.id && view === 'chat' ? 'page' : undefined}
                    className="flex min-w-0 flex-1 items-center gap-2 self-stretch rounded-[12px] pl-3 text-left text-[14px] lg:text-[13px]"
                  >
                    {activity[c.id] && (
                      <span
                        className="bg-sys-blue h-2 w-2 shrink-0 rounded-full"
                        title={activity[c.id].label}
                      />
                    )}
                    <span className="min-w-0 flex-1 py-1">
                      <span className="line-clamp-2 block">{c.title}</span>
                      {c.excerpt && (
                        <span className="text-label-3 line-clamp-2 block text-[12px] leading-snug">
                          {c.excerpt}
                        </span>
                      )}
                    </span>
                  </button>
                  <button
                    type="button"
                    onClick={(e) => deleteConv(c.id, e)}
                    className="text-label-2 hover:text-sys-red flex h-10 w-10 shrink-0 items-center justify-center rounded-[12px] opacity-0 transition group-hover:opacity-100 focus-visible:opacity-100 lg:h-8 lg:w-8 [@media(hover:none)]:opacity-100"
                    title="Supprimer"
                    aria-label={`Supprimer la conversation « ${c.title} »`}
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </div>
              </div>
            ))}
          </div>
          {(convResults ? convResultsNext : convNext) && (
            <button
              type="button"
              onClick={() => void loadMoreConversations()}
              disabled={convMoreLoading}
              className="text-sys-blue text-footnote mt-1 flex min-h-10 w-full items-center justify-center rounded-[12px] px-3 transition-colors hover:bg-white/[0.06] disabled:opacity-50 lg:min-h-8"
            >
              {convMoreLoading ? 'Chargement…' : 'Afficher plus'}
            </button>
          )}
        </div>

        {/* Machines : IA locale, PC à GPU, Claude, mémoire */}
        <div className="border-separator border-t px-2.5 pt-2 pb-2.5">
          <button
            type="button"
            onClick={() => {
              setView('music');
              if (window.history.state?.drawer) closeDrawer();
              else setSidebarOpen(false);
            }}
            aria-current={ready && view === 'music' ? 'page' : undefined}
            className={cx(
              'flex h-10 w-full items-center gap-3 rounded-[13px] px-3 text-[14px] font-medium transition-colors lg:h-9 lg:text-[13px]',
              ready && view === 'music'
                ? 'glass-selected text-label'
                : 'text-label-2 hover:text-label hover:bg-white/[0.06]'
            )}
          >
            <Music2
              className={cx('h-[18px] w-[18px]', ready && view === 'music' && 'text-sys-green')}
            />
            <span className="flex-1 text-left">Musique</span>
          </button>
          <button
            type="button"
            onClick={() => {
              setView('sessions');
              if (window.history.state?.drawer) closeDrawer();
              else setSidebarOpen(false);
            }}
            aria-current={ready && view === 'sessions' ? 'page' : undefined}
            className={cx(
              'flex h-10 w-full items-center gap-3 rounded-[13px] px-3 text-[14px] font-medium transition-colors lg:h-9 lg:text-[13px]',
              ready && view === 'sessions'
                ? 'glass-selected text-label'
                : 'text-label-2 hover:text-label hover:bg-white/[0.06]'
            )}
          >
            <History
              className={cx('h-[18px] w-[18px]', ready && view === 'sessions' && 'text-sys-blue')}
            />
            <span className="flex-1 text-left">Sessions des IA</span>
          </button>
          <button
            type="button"
            onClick={() => {
              // Au téléphone, le tiroir se ferme : il restait ouvert derrière la feuille des Réglages.
              if (window.history.state?.drawer) closeDrawer();
              else setSidebarOpen(false);
              setSettingsOpen(true);
            }}
            className="text-label-2 hover:text-label flex h-10 w-full items-center gap-3 rounded-[13px] px-3 text-[14px] font-medium transition-colors hover:bg-white/[0.06] lg:h-9 lg:text-[13px]"
          >
            <Settings className="h-[18px] w-[18px]" />
            <span className="flex-1 text-left">Réglages</span>
            {updateCount > 0 && (
              <span
                className="bg-sys-blue rounded-full px-1.5 text-[11px] leading-[18px] font-semibold text-white"
                aria-label={`${updateCount} nouveauté${updateCount > 1 ? 's' : ''} de Nova à installer`}
                title="Mise à jour de Nova disponible"
              >
                {updateCount}
              </span>
            )}
          </button>
          <button
            onClick={toggleMachines}
            aria-expanded={machinesOpen}
            className="text-label-2 hover:text-label flex h-10 w-full items-center gap-3 rounded-[13px] px-3 text-[14px] font-medium transition-colors hover:bg-white/[0.06] lg:h-9 lg:text-[13px]"
          >
            <Server className="h-[18px] w-[18px]" />
            <span className="flex-1 text-left">Machines</span>
            <span className="flex items-center gap-1" aria-hidden>
              <span
                title="IA locale"
                className={cx(
                  'h-1.5 w-1.5 rounded-full',
                  macOnline ? 'bg-sys-green' : ollamaOn ? 'bg-sys-orange' : 'bg-label-4'
                )}
              />
              <span
                title={profile.desktop_label}
                className={cx(
                  'h-1.5 w-1.5 rounded-full',
                  desk?.online
                    ? 'bg-sys-green'
                    : desk?.waking || desk?.power_on
                      ? 'bg-sys-orange'
                      : 'bg-label-4'
                )}
              />
              <span
                title="Claude Code"
                className={cx('h-1.5 w-1.5 rounded-full', claudeOn ? 'bg-sys-green' : 'bg-label-4')}
              />
            </span>
            <ChevronDown
              className={cx('h-4 w-4 transition-transform', machinesOpen ? '' : '-rotate-90')}
            />
          </button>

          {machinesOpen && (
            <div className="mt-2 max-h-[clamp(7rem,calc(100dvh-36rem),40dvh)] space-y-2.5 overflow-y-auto overscroll-contain px-0.5">
              <div className="glass-thin divide-separator rounded-card divide-y overflow-hidden">
                {/* IA du Mac */}
                <div className="flex min-h-14 items-center gap-3 px-3.5 py-3">
                  <span className="bg-sys-green/15 text-sys-green flex h-8 w-8 shrink-0 items-center justify-center rounded-full">
                    <Cpu className="h-4 w-4" />
                  </span>
                  <div className="min-w-0 flex-1">
                    <p className="text-label text-[14px] font-medium lg:text-[13px]">IA locale</p>
                    <p className="text-label-2 mt-0.5 text-[12px] leading-snug [overflow-wrap:anywhere]">
                      {!status
                        ? 'État inconnu : Nova ne répond pas'
                        : macOnline && status?.nodes.mac.model_installed === false
                          ? `${status?.nodes.mac.model || 'Modèle'} pas encore téléchargé`
                          : macOnline
                            ? `${status?.nodes.mac.model || 'gemma'} · ${status?.nodes.mac.latency_ms ?? '?'} ms`
                            : ollamaOn
                              ? 'Démarrage…'
                              : ollamaManaged
                                ? 'Coupée, 0 Go de RAM'
                                : status?.services?.ollama?.detail || 'Ollama géré hors de Nova'}
                    </p>
                  </div>
                  {ollamaManaged && (
                    <Switch
                      on={wanted.ollama ?? ollamaOn}
                      disabled={busyService === 'ollama'}
                      onChange={() => void toggleMacService('ollama')}
                      label="IA locale"
                    />
                  )}
                </div>

                {/* PC fixe */}
                <div className="px-3.5 py-3">
                  <div className="flex items-center gap-3">
                    <span className="bg-sys-indigo/20 text-sys-indigo flex h-8 w-8 shrink-0 items-center justify-center rounded-full">
                      <Monitor className="h-4 w-4" />
                    </span>
                    <div className="min-w-0 flex-1">
                      <p className="text-label text-[14px] font-medium [overflow-wrap:anywhere] lg:text-[13px]">
                        {profile.desktop_label}
                      </p>
                      {/* Peut tenir sur deux lignes : l'état se lit en entier (« Allumé · gemma4:26b chargé (18 Go) »). */}
                      <p className="text-label-2 mt-0.5 text-[12px] leading-snug [overflow-wrap:anywhere]">
                        {!status ? (
                          'État inconnu : Nova ne répond pas'
                        ) : !desk?.configured ? (
                          'Non configuré'
                        ) : desk.waking ? (
                          <span className="text-sys-orange">Réveil en cours</span>
                        ) : desk.online || desk.power_on ? (
                          <>
                            <span className="text-sys-green">Allumé</span> · {desktopDetail(desk)}
                          </>
                        ) : desk.awake_offline ? (
                          <span className="text-sys-orange">Allumé, hors Tailscale</span>
                        ) : (
                          'En veille'
                        )}
                      </p>
                    </div>
                    {desk?.configured && (
                      <Switch
                        on={
                          wanted.desktop ?? Boolean(desk.power_on ?? (desk.online || desk.waking))
                        }
                        disabled={busyService === 'desktop' || desk.waking}
                        onChange={toggleDesktop}
                        label={profile.desktop_label}
                      />
                    )}
                  </div>
                  {desk?.configured && desk.online && !desk.waking && (
                    <button
                      type="button"
                      disabled={desktopModelBusy || (desk.busy && hasDesktopModel(desk))}
                      onClick={() => void desktopModelAction(!hasDesktopModel(desk))}
                      className="bg-fill-3 text-label hover:bg-fill-2 mt-3 flex min-h-11 w-full items-center justify-center gap-2 rounded-full px-4 py-2 text-[14px] font-medium transition-colors disabled:opacity-50 lg:min-h-8 lg:py-1.5 lg:text-[12px]"
                    >
                      {desktopModelBusy && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                      {hasDesktopModel(desk)
                        ? desktopModelBusy
                          ? 'Libération…'
                          : 'Libérer la mémoire vidéo'
                        : desktopModelBusy
                          ? 'Chargement…'
                          : 'Charger le modèle'}
                    </button>
                  )}
                  {desk?.waking && (
                    // L'étape a toute la largeur, sous la barre : « Attente du PC et d'Ollama… 42 s »
                    // se lit en entier, avec l'avancement en clair.
                    <div className="mt-3" role="status">
                      <div
                        className="bg-fill-2 h-1 w-full overflow-hidden rounded-full"
                        role="progressbar"
                        aria-label={`Réveil de ${profile.desktop_label}`}
                        aria-valuemin={0}
                        aria-valuemax={100}
                        aria-valuenow={desk.wake_progress ?? 0}
                      >
                        <div
                          className="bg-sys-blue h-full rounded-full transition-all"
                          style={{ width: `${Math.max(desk.wake_progress ?? 0, 3)}%` }}
                        />
                      </div>
                      <p className="text-label-2 mt-2 flex items-start justify-between gap-3 text-[12px] leading-snug">
                        <span className="min-w-0 [overflow-wrap:anywhere]">
                          {desk.wake_stage || 'Envoi du paquet de réveil…'}
                        </span>
                        <span className="shrink-0 tabular-nums">{desk.wake_progress ?? 0} %</span>
                      </p>
                    </div>
                  )}
                  {/* Modèles du PC (Nova et Privé) : liste des modèles installés, en feuille, noms lisibles en entier. */}
                  {desk?.configured && <DesktopModelRows desk={desk} />}
                </div>

                {/* Voix (serveur LiveKit et agent vocal, pour un client LiveKit) : installée éteinte par
                    install.sh --voice. La ligne est là dès qu'elle est installée (ou qu'elle tourne),
                    l'interrupteur l'allume et la coupe : ses serveurs tiennent de la RAM. */}
                {(status?.services?.voice?.installed || status?.services?.voice?.running) && (
                  <div className="flex min-h-14 items-center gap-3 px-3.5 py-3">
                    <span className="bg-sys-teal/15 text-sys-teal flex h-8 w-8 shrink-0 items-center justify-center rounded-full">
                      <AudioLines className="h-4 w-4" />
                    </span>
                    <div className="min-w-0 flex-1">
                      <p className="text-label text-[14px] font-medium lg:text-[13px]">Voix</p>
                      <p className="text-label-2 mt-0.5 text-[12px] leading-snug">
                        {voiceAll
                          ? 'Allumée, tient de la RAM'
                          : status.services.voice.running
                            ? 'À moitié lancée : rallume-la pour démarrer le reste'
                            : 'Éteinte (serveur LiveKit et agent vocal)'}
                      </p>
                    </div>
                    <Switch
                      on={wanted.voice ?? voiceAll}
                      disabled={
                        busyService === 'voice' || status.services.voice.manageable === false
                      }
                      onChange={() => void toggleMacService('voice')}
                      label={voiceAll ? 'Couper la voix' : 'Allumer la voix'}
                    />
                  </div>
                )}

                {/* Agents en ligne de commande */}
                <div className="flex min-h-14 items-center gap-3 px-3.5 py-3">
                  <span className="bg-sys-purple/15 text-sys-purple flex h-8 w-8 shrink-0 items-center justify-center rounded-full">
                    <Globe className="h-4 w-4" />
                  </span>
                  <div className="min-w-0 flex-1">
                    <p className="text-label text-[14px] font-medium lg:text-[13px]">
                      Claude Code{geminiOn ? ' et Gemini' : ''}
                    </p>
                    <p
                      className={cx(
                        'mt-0.5 text-[12px] leading-snug',
                        claudeOn ? 'text-sys-green' : 'text-label-2'
                      )}
                    >
                      {!status
                        ? 'État inconnu : Nova ne répond pas'
                        : claudeOn
                          ? 'Prêt'
                          : 'Hors ligne'}
                    </p>
                  </div>
                </div>
              </div>
              <MemoryPanel />
            </div>
          )}
          <UpdateBanner available={updateCount > 0} className="mt-1.5" />
        </div>
      </aside>

      {/* Zone principale */}
      <main
        inert={!isDesktop && sidebarOpen}
        className={cx(
          'relative flex min-w-0 flex-1 flex-col pt-[env(safe-area-inset-top)] lg:pt-0',
          // Mini-lecteur au-dessus des onglets : le bas des listes reste lisible (globals.css).
          miniShown && view !== 'chat' && view !== 'music' && 'mini-player-on',
          !ready && 'invisible'
        )}
      >
        {flashReq && (
          <FlashPlayer request={flashReq} onClose={closeFlash} onRefresh={refreshFlash} />
        )}
        {view === 'today' && (
          <TodayView
            onFlash={flashVoice ? openFlash : undefined}
            data={work}
            onOpen={setOpenTicket}
            onShowTickets={showTickets}
            onShowTodo={showTodo}
            onMenu={openDrawer}
            menuOpen={sidebarOpen}
          />
        )}
        {view === 'tickets' && ticketsOn && (
          <TicketsView
            data={work}
            onOpen={setOpenTicket}
            onAsk={askClaudeStable}
            working={claudeTickets}
            liveCids={liveCids}
            onResume={resumeClaudeStable}
            onOpenConversation={openConversation}
          />
        )}
        {view === 'todo' && <TodoView data={work} onOpen={setOpenTicket} />}
        {/* Pendant un enregistrement, la vue reste montée (cachée) : changer d'onglet ne coupe pas le micro. */}
        {(view === 'notes' || notesRecording !== null) && (
          <div
            className={cx(
              'flex min-h-0 flex-1 flex-col overflow-y-auto px-4 pt-4 pb-28 lg:px-7 lg:pt-6 lg:pb-6',
              view !== 'notes' && 'hidden'
            )}
          >
            <div className="mx-auto flex w-full max-w-3xl flex-col lg:max-w-6xl">
              {view === 'notes' && (
                <StaleBanner data={work} source="todos" detail="notes indisponibles" />
              )}
              <NotesView refresh={notesRefresh} onRecording={setNotesRecording} />
            </div>
          </div>
        )}
        {notesRecording !== null && view !== 'notes' && (
          <button
            type="button"
            onClick={() => setView('notes')}
            className="bg-sys-red fixed top-[max(env(safe-area-inset-top),10px)] left-1/2 z-40 flex h-9 -translate-x-1/2 items-center gap-2 rounded-full px-4 text-[13px] font-semibold whitespace-nowrap text-white shadow-lg"
          >
            <span className="h-2 w-2 shrink-0 animate-pulse rounded-full bg-white" aria-hidden />
            Enregistrement · Revenir
          </button>
        )}
        {view === 'music' && (
          <MusicView
            onMenu={openDrawer}
            menuOpen={sidebarOpen}
            onTalk={() => openFromUrl('/?new=chat&voice=1')}
            onSettings={() => openFromUrl('/?settings=spotify')}
          />
        )}
        {view === 'sessions' && (
          <AiSessionsView
            initial={
              mode === 'gemini' || mode === 'codex' || mode === 'antigravity' ? mode : 'claude'
            }
            available={aiAvailable}
            onOpen={openAiConversation}
            onHandoff={handoffTo}
            onMenu={openDrawer}
          />
        )}

        {/* Le chat reste monté quand on change de vue : une réponse en cours continue de s'écrire. */}
        <div className={cx('relative flex min-h-0 flex-1 flex-col', view !== 'chat' && 'hidden')}>
          <>
            {/* Barre du haut, téléphone */}
            <div className="flex items-center gap-2 px-4 pt-2 pb-1 lg:hidden">
              <IconButton
                icon={Menu}
                label="Conversations et machines"
                onClick={openDrawer}
                expanded={sidebarOpen}
                buttonRef={drawerTriggerRef}
              />
              <p className="text-label text-headline min-w-0 flex-1 truncate text-center font-semibold">
                {activeTitle || 'Nova'}
              </p>
              {activeCid && (
                <IconButton
                  icon={PanelRight}
                  label="Session"
                  onClick={toggleSession}
                  expanded={sessionSheet}
                />
              )}
              <IconButton icon={SquarePen} label="Nouvelle conversation" onClick={newChat} />
            </div>
            {view === 'chat' && (
              <div className="mx-auto w-full max-w-3xl px-4 pt-1 empty:hidden lg:pt-4">
                <StaleBanner data={work} source="todos" detail="Nova ne peut pas répondre" />
              </div>
            )}
            {/* Panneau Session (ordinateur) */}
            {/* Enveloppe positionnée : la classe « relative » du bouton l'emporterait sur « absolute ». */}
            {activeCid && (
              <div className="absolute top-3 right-4 z-10 hidden lg:block">
                <IconButton
                  icon={PanelRight}
                  label={
                    sessionColumn ? 'Masquer le panneau Session' : 'Afficher le panneau Session'
                  }
                  onClick={toggleSession}
                  expanded={sessionColumn}
                />
              </div>
            )}

            {/* Flux de conversation */}
            <div
              ref={scrollRef}
              onScroll={onChatScroll}
              className="flex-1 overflow-y-auto px-4 pt-4 pb-4 lg:px-8 lg:pt-10"
            >
              <div
                role="log"
                aria-live="off"
                aria-label="Conversation"
                className="mx-auto max-w-3xl space-y-6"
              >
                {messages.length === 0 && (
                  <div className="pb-6">
                    <div className="mb-8 text-center lg:mb-10">
                      {/* eslint-disable-next-line @next/next/no-img-element */}
                      <img src="/icons/nova-mark.svg" alt="" className="mx-auto mb-4 h-14 w-14" />
                      <h1 className="text-label text-title1 font-bold tracking-tight">
                        Que veux-tu que je fasse ?
                      </h1>
                      <p className="text-label-2 text-subhead mx-auto mt-2 max-w-md">
                        Fichiers, mails, Bitwarden, navigateur
                        {profile.tickets_label ? `, ${profile.tickets_label}` : ''}. Synchronisé
                        entre tous tes appareils.
                      </p>
                    </div>

                    {localModelMissing && status && (
                      <LocalModelCard
                        model={status.nodes.mac.model}
                        embedModel={status.nodes.mac.embed_model}
                        chatMissing={!status.nodes.mac.model_installed}
                        embedMissing={status.nodes.mac.embed_installed === false}
                      />
                    )}

                    <WorkStrip
                      data={work}
                      onOpen={setOpenTicket}
                      onShowTickets={() => setView('tickets')}
                      onShowTodo={() => setView('todo')}
                    />

                    <p className="text-label-2 text-footnote mb-2 px-1 font-semibold">Raccourcis</p>
                    <div className="cell divide-separator rounded-card divide-y overflow-hidden">
                      {QUICK_PROMPTS.map((q) => {
                        const Icon = q.icon;
                        return (
                          <button
                            key={q.title}
                            onClick={() => {
                              // Raccourci à compléter (« …le sujet : ») : il attend dans le champ, pas envoyé vide.
                              if (q.prompt.trimEnd().endsWith(':')) {
                                setInput(q.prompt);
                                requestAnimationFrame(() => textareaRef.current?.focus());
                              } else void sendMessage(q.prompt);
                            }}
                            className="hover:bg-cell-hover flex w-full items-center gap-3 px-4 py-3 text-left transition-colors"
                          >
                            <span className="bg-sys-blue/15 text-sys-blue flex h-8 w-8 shrink-0 items-center justify-center rounded-full">
                              <Icon className="h-4 w-4" />
                            </span>
                            <span className="min-w-0">
                              <span className="text-label text-body lg:text-subhead block">
                                {q.title}
                              </span>
                              <span className="text-label-2 text-footnote block truncate">
                                {q.prompt}
                              </span>
                            </span>
                          </button>
                        );
                      })}
                    </div>
                  </div>
                )}

                {messages.map((msg) => (
                  <div
                    key={msg.id}
                    className={cx(
                      'flex flex-col',
                      msg.role === 'user' ? 'items-end' : 'items-start'
                    )}
                  >
                    {msg.role === 'user' ? (
                      <div className="bg-sys-blue max-w-[85%] rounded-[20px] rounded-br-[6px] px-4 py-2.5 text-[15px] leading-snug [overflow-wrap:anywhere] whitespace-pre-wrap text-white">
                        {msg.content}
                      </div>
                    ) : (
                      <div className="w-full space-y-3">
                        {msg.engine && (
                          <div className="text-label-2 flex flex-wrap items-center gap-2 text-[12px]">
                            <span className="bg-fill-3 text-label-2 inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 font-medium">
                              {msg.engine === 'Claude Code' ||
                              msg.engine === 'Gemini CLI' ||
                              msg.engine === 'Codex' ||
                              msg.engine === 'Antigravity' ? (
                                <Globe className="text-sys-purple h-3 w-3" />
                              ) : msg.engine.startsWith('Privé') ? (
                                <Lock className="text-sys-orange h-3 w-3" />
                              ) : msg.engine.includes('PC') ? (
                                <Monitor className="text-sys-indigo h-3 w-3" />
                              ) : (
                                <Cpu className="text-sys-green h-3 w-3" />
                              )}
                              {msg.engine}
                            </span>
                            {msg.model && (
                              <span className="min-w-0 font-mono text-[11px] [overflow-wrap:anywhere]">
                                {msg.model}
                              </span>
                            )}
                            {msg.tokens_per_s ? <span>{msg.tokens_per_s} tok/s</span> : null}
                            {/* 0 ms (réponse du routeur) : rien, et surtout pas un « 0 » affiché seul. */}
                            {msg.duration_ms ? (
                              <span>{(msg.duration_ms / 1000).toFixed(1)} s</span>
                            ) : null}
                          </div>
                        )}

                        {msg.fallback && (
                          <div className="text-footnote text-label-2 bg-fill-3 rounded-[12px] px-3 py-2">
                            <p>
                              Réponse reprise par{' '}
                              <span className="text-label">{msg.fallback.to}</span>
                              {msg.fallback.from ? ` : ${msg.fallback.from} n’a pas pu finir` : ''}
                              {msg.fallback.reason ? ` (${msg.fallback.reason})` : ''}.
                            </p>
                            {msg.fallback.partial.trim() && (
                              <details className="mt-1">
                                <summary className="cursor-pointer">Début abandonné</summary>
                                <p className="mt-1 whitespace-pre-wrap opacity-80">
                                  {msg.fallback.partial}
                                </p>
                              </details>
                            )}
                          </div>
                        )}

                        {msg.tools && msg.tools.length > 0 && (
                          <div className="space-y-1.5">
                            {msg.tools
                              // Avec un récit détaillé, la ligne de progression de l'IA de code fait doublon.
                              .filter((t) => !(msg.agent?.length && AGENT_PROGRESS.has(t.name)))
                              .map((t) => (
                                <ToolCard key={t.id} tool={t} />
                              ))}
                          </div>
                        )}

                        {msg.agent && (
                          <AgentTimeline
                            events={msg.agent}
                            answer={msg.content}
                            live={isLive(msg)}
                            onAnswer={answerQuestion(activeCid, msg.engine)}
                            limitCard={msg.id === limitMsgId ? limitCard : null}
                          />
                        )}

                        {!msg.content &&
                          !msg.tools?.length &&
                          !msg.agent?.length &&
                          !msg.status &&
                          streamingHere &&
                          msg.id === messages[messages.length - 1]?.id && (
                            <p
                              role="status"
                              className="text-label-2 text-subhead flex items-center gap-2"
                            >
                              <Loader2 className="text-sys-blue h-4 w-4 animate-spin" aria-hidden />
                              Nova réfléchit…
                            </p>
                          )}

                        {msg.content && (
                          <div className="text-label [&_:is(h1,h2,h3,h4)]:text-label [&_a]:text-sys-blue [&_code]:bg-fill-3 max-w-none text-[15px] leading-relaxed [overflow-wrap:anywhere] lg:text-[14.5px] [&_:is(h1,h2,h3,h4)]:mt-5 [&_:is(h1,h2,h3,h4)]:mb-1.5 [&_:is(h1,h2,h3,h4)]:font-semibold [&_:is(h1,h2,h3,h4):first-child]:mt-0 [&_:is(h3,h4)]:text-[16px] [&_code]:rounded-md [&_code]:px-1 [&_h1]:text-[20px] [&_h2]:text-[18px] [&_li_ol]:pl-5 [&_li_ul]:pl-5 [&_strong]:text-white">
                            <Streamdown rehypePlugins={chatRehypePlugins}>{msg.content}</Streamdown>
                          </div>
                        )}

                        {msg.agent && <AgentTodos events={msg.agent} live={isLive(msg)} />}

                        {/* Modes Privé et PC GPU, PC en veille : rien n'est parti ailleurs, on propose de le réveiller. */}
                        {msg.offerWake && desk?.configured && !desk.online && (
                          <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                            {desk.waking ? (
                              <span
                                role="status"
                                className="text-label-2 text-footnote flex items-center gap-2"
                              >
                                <Loader2
                                  className="text-sys-blue h-4 w-4 animate-spin"
                                  aria-hidden
                                />
                                Réveil de {desk.label} en cours
                                {desk.wake_progress ? ` (${desk.wake_progress} %)` : ''}
                              </span>
                            ) : (
                              <button
                                type="button"
                                onClick={() => void setDesktopPower(true)}
                                disabled={busyService === 'desktop'}
                                className="bg-fill-3 text-sys-blue hit-44 relative inline-flex min-h-8 items-center gap-1.5 rounded-full px-3 py-1 text-[13px] font-medium disabled:opacity-50"
                              >
                                <Monitor className="h-3.5 w-3.5" aria-hidden />
                                Réveiller {desk.label}
                              </button>
                            )}
                          </div>
                        )}

                        {msg.status && (
                          <div
                            className={cx(
                              'text-footnote flex flex-wrap items-center gap-x-3 gap-y-1',
                              msg.status === 'error' ? 'text-sys-red' : 'text-label-2'
                            )}
                          >
                            <span>
                              {msg.status === 'error'
                                ? `Réponse impossible : ${msg.errorText ?? 'erreur'}`
                                : msg.status === 'stopped'
                                  ? 'Réponse arrêtée'
                                  : 'Réponse interrompue (connexion perdue)'}
                            </span>
                            {msg.status === 'error' && msg.retryText && !streaming && (
                              <button
                                type="button"
                                onClick={() => {
                                  const retry = msg.retryText!;
                                  // La paire en échec laisse la place au nouvel envoi.
                                  setMessages((prev) => {
                                    const i = prev.findIndex((m) => m.id === msg.id);
                                    return i > 0
                                      ? [...prev.slice(0, i - 1), ...prev.slice(i + 1)]
                                      : prev;
                                  });
                                  if (input === retry) setInput('');
                                  void sendMessage(retry);
                                }}
                                className="text-sys-blue hit-44 relative font-semibold"
                              >
                                Réessayer
                              </button>
                            )}
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                ))}
              </div>
            </div>
          </>
        </div>

        {/* Mise à jour de Nova prête (téléphone ; sur grand écran, en bas de la barre latérale). Une demande de
            validation, plus pressée, passe devant. */}
        {!pendingConfirm && (
          <UpdateBanner
            available={updateCount > 0}
            className={cx(
              'px-3 lg:hidden',
              view === 'chat' ? 'pb-2' : 'pb-[calc(env(safe-area-inset-bottom)+5.5rem)]'
            )}
          />
        )}

        {/* Demande de validation, visible sur toutes les vues (au-dessus de la barre d'onglets) */}
        {!pendingConfirm && floatingQuestion && (
          <div
            className={cx(
              'px-3 lg:px-8 lg:pb-2',
              view === 'chat' ? 'pb-2' : 'pb-[calc(env(safe-area-inset-bottom)+5.5rem)]'
            )}
          >
            <div
              role="region"
              aria-label="Question de Claude Code"
              className="glass-thick animate-rise mx-auto max-h-[60vh] max-w-3xl overflow-y-auto rounded-[22px] p-4"
            >
              <p className="text-label-2 text-footnote mb-2 flex items-center gap-2">
                <span className="min-w-0 flex-1 truncate">
                  Claude Code attend ta réponse
                  {floatingQuestion.title ? ` · ${floatingQuestion.title}` : ''}
                </span>
                {floatingQuestion.conversation_id !== activeCid && (
                  <button
                    type="button"
                    onClick={() => {
                      setView('chat');
                      void openConversation(floatingQuestion.conversation_id);
                    }}
                    className="text-sys-blue hit-44 relative font-semibold"
                  >
                    Ouvrir
                  </button>
                )}
              </p>
              <QuestionCard
                key={floatingQuestion.id}
                event={{
                  kind: 'question',
                  id: floatingQuestion.id,
                  questions: floatingQuestion.questions,
                  state: 'waiting',
                }}
                live
                onAnswer={answerQuestion(floatingQuestion.conversation_id)}
              />
            </div>
          </div>
        )}
        {pendingConfirm && (
          <div
            className={cx(
              'px-3 lg:px-8 lg:pb-2',
              view === 'chat' ? 'pb-2' : 'pb-[calc(env(safe-area-inset-bottom)+5.5rem)]'
            )}
          >
            <div
              role="region"
              aria-label="Demande de validation"
              className="glass-thick animate-rise mx-auto max-w-3xl rounded-[22px] p-4"
            >
              <div className="flex items-start gap-3">
                <span className="bg-sys-orange/20 text-sys-orange flex h-9 w-9 shrink-0 items-center justify-center rounded-full">
                  <ShieldAlert className="h-4.5 w-4.5" />
                </span>
                <div className="min-w-0 flex-1">
                  {/* Annoncée tout de suite, sans voler le focus de ce qu'on était en train d'écrire. */}
                  <p role="alert" className="text-label text-[15px] font-semibold lg:text-[14px]">
                    {pendingConfirm.reason || `Valider ${pendingConfirm.tool}`}
                  </p>
                  <span className="mt-1 flex flex-wrap items-center gap-1.5">
                    {RISK_LABEL[pendingConfirm.risk] && (
                      <span
                        className={cx(
                          'text-caption rounded-full px-2 py-0.5 font-medium',
                          pendingConfirm.risk === 'external_critical' ||
                            pendingConfirm.risk === 'secret'
                            ? 'bg-sys-red/15 text-sys-red'
                            : 'bg-sys-orange/15 text-sys-orange'
                        )}
                      >
                        {RISK_LABEL[pendingConfirm.risk]}
                      </span>
                    )}
                    <span className="bg-fill-3 text-label-2 inline-block rounded-full px-2 py-0.5 font-mono text-[11px]">
                      {pendingConfirm.tool}
                    </span>
                    {pendingConfirms.length > 1 && (
                      <span className="text-label-2 text-caption">
                        {pendingConfirms.length - 1} autre
                        {pendingConfirms.length > 2 ? 's' : ''} en attente
                      </span>
                    )}
                  </span>
                  {pendingConfirm.fields ? (
                    <form
                      className="mt-3 flex flex-col gap-2"
                      onSubmit={(e) => {
                        e.preventDefault();
                        void respondConfirm(true, false);
                      }}
                    >
                      {pendingConfirm.fields.map((f, i) => (
                        <input
                          key={f.name}
                          autoFocus={i === 0}
                          type={f.secret ? 'password' : 'text'}
                          autoComplete="off"
                          placeholder={f.label}
                          value={confirmValues[f.name] ?? ''}
                          onChange={(e) =>
                            setConfirmValues((v) => ({ ...v, [f.name]: e.target.value }))
                          }
                          className="bg-fill-3 placeholder:text-label-3 focus:ring-sys-orange/60 w-full rounded-[12px] px-3 py-2 text-[16px] outline-none focus:ring-2 lg:text-[14px]"
                        />
                      ))}
                    </form>
                  ) : (
                    <pre className="bg-fill-3 text-label-2 mt-2 max-h-24 overflow-auto rounded-[12px] p-2.5 font-mono text-[11px]">
                      {JSON.stringify(pendingConfirm.args, null, 2)}
                    </pre>
                  )}
                </div>
              </div>
              <div className="mt-3 flex flex-wrap justify-end gap-2">
                <button
                  onClick={() => void respondConfirm(false, false)}
                  className="bg-fill-2 text-label h-11 rounded-full px-4 text-[14px] font-medium lg:h-9"
                >
                  Refuser
                </button>
                {pendingConfirm.risk !== 'external_critical' &&
                  pendingConfirm.risk !== 'secret' &&
                  !pendingConfirm.fields && (
                    <button
                      onClick={() => void respondConfirm(true, true)}
                      className="glass glass-press text-label h-11 rounded-full px-4 text-[14px] font-medium lg:h-9"
                    >
                      Toujours (session)
                    </button>
                  )}
                <button
                  onClick={() => void respondConfirm(true, false)}
                  className="bg-sys-green flex h-11 items-center gap-1.5 rounded-full px-4 text-[14px] font-semibold text-black shadow-[inset_0_1px_0_rgb(255_255_255/0.4)] lg:h-9"
                >
                  <Check className="h-4 w-4" />
                  {pendingConfirm.fields ? 'Envoyer' : 'Autoriser'}
                </button>
              </div>
            </div>
          </div>
        )}

        {/* Zone de saisie, avec le choix du cerveau et des permissions */}
        {
          <div
            className={cx(
              'px-3 pb-[calc(env(safe-area-inset-bottom)+5.5rem)] lg:px-8 lg:pb-5',
              view !== 'chat' && 'hidden'
            )}
          >
            <div className="mx-auto max-w-3xl">
              {!limitMsgId && limitCard}
              {continueWith && (
                <div className="glass-thin text-footnote text-label-2 mb-2 flex w-fit max-w-full flex-wrap items-center gap-x-2 gap-y-1 rounded-[14px] px-3 py-1.5">
                  <span>Cette conversation est avec {continueWith.label}.</span>
                  <button
                    type="button"
                    onClick={() => void changeMode(continueWith.mode)}
                    className="text-sys-blue hit-44 relative font-medium"
                  >
                    Continuer avec {continueWith.label}
                  </button>
                </div>
              )}
              <ActivityBar
                activity={activeCid ? activity[activeCid] : undefined}
                waitingConfirm={Boolean(pendingConfirm)}
              />
              {talk && (
                <div
                  role="status"
                  className="glass-thin text-footnote text-label-2 mb-2 flex items-center gap-3 rounded-[14px] px-3 py-2"
                >
                  <span
                    aria-hidden
                    className={cx(
                      'h-2 w-2 shrink-0 rounded-full motion-safe:animate-pulse',
                      talk === 'listening'
                        ? 'bg-sys-red'
                        : talk === 'speaking'
                          ? 'bg-sys-green'
                          : 'bg-sys-blue'
                    )}
                  />
                  <span className="min-w-0 flex-1">
                    <span className="text-label font-medium">Conversation vocale</span> ·{' '}
                    {talk === 'listening'
                      ? 'je t’écoute, le message part quand tu te tais'
                      : talk === 'thinking'
                        ? 'Nova réfléchit'
                        : 'Nova te répond'}
                  </span>
                  <button
                    type="button"
                    onClick={() => endTalk()}
                    className="text-sys-blue hit-44 relative shrink-0 font-semibold"
                  >
                    Terminer
                  </button>
                </div>
              )}
              <div className="glass rounded-[26px] p-2 transition-shadow focus-within:shadow-[0_0_0_2px_rgb(10_132_255/0.5),0_12px_40px_-12px_rgb(0_0_0/0.55)]">
                <textarea
                  ref={textareaRef}
                  aria-label="Message à Nova"
                  rows={1}
                  value={input}
                  onChange={(e) => {
                    setInput(e.target.value);
                  }}
                  onKeyDown={(e) => {
                    // Entrée qui valide un caractère composé (accents de macOS, japonais, chinois) : pas un envoi.
                    // Sur un écran tactile, Entrée va à la ligne ; on envoie avec le bouton.
                    if (e.nativeEvent.isComposing || e.keyCode === 229) return;
                    if (
                      e.key === 'Enter' &&
                      !e.shiftKey &&
                      !window.matchMedia('(pointer: coarse)').matches
                    ) {
                      e.preventDefault();
                      void sendMessage();
                    }
                  }}
                  placeholder="Demande n'importe quoi à Nova…"
                  className="placeholder:text-label-3 max-h-44 w-full resize-none bg-transparent px-3 pt-2 pb-1 text-[16px] outline-none lg:text-[15px]"
                />
                <div className="flex items-center gap-1.5 px-1 pt-1">
                  <GlassMenu
                    side="top"
                    trigger={(open, toggle) => (
                      <button
                        type="button"
                        onClick={toggle}
                        aria-expanded={open}
                        aria-haspopup="menu"
                        aria-label={`Cerveau : ${modeOpt.label}`}
                        className="bg-fill-3 text-label-2 hover:text-label hit-44 relative flex h-8 items-center gap-1.5 rounded-full px-3 text-[13px] font-medium transition-colors"
                      >
                        <modeOpt.icon
                          className={cx(
                            'h-3.5 w-3.5',
                            modeOpt.id === 'prive' ? 'text-sys-orange' : 'text-sys-blue'
                          )}
                        />
                        {modeOpt.label}
                        <ChevronDown className="h-3.5 w-3.5 opacity-60" />
                      </button>
                    )}
                  >
                    {(close) => (
                      <>
                        <MenuLabel>Cerveau</MenuLabel>
                        {MODE_OPTIONS.filter(
                          (o) =>
                            (o.id !== 'gemini' || geminiOn) &&
                            (o.id !== 'codex' || codexOn) &&
                            (o.id !== 'antigravity' || antigravityOn) &&
                            (o.id !== 'pc_fixe' || profile.desktop_enabled || !profile.known) &&
                            (o.id !== 'prive' || privateOn)
                        ).map((o) => (
                          <MenuItem
                            key={o.id}
                            icon={o.icon}
                            tone={o.id === 'prive' ? 'text-sys-orange' : undefined}
                            label={o.label}
                            hint={o.hint}
                            checked={mode === o.id}
                            onClick={() => {
                              void changeMode(o.id);
                              close();
                            }}
                          />
                        ))}
                      </>
                    )}
                  </GlassMenu>

                  <GlassMenu
                    side="top"
                    trigger={(open, toggle) => (
                      <button
                        type="button"
                        onClick={toggle}
                        aria-expanded={open}
                        aria-haspopup="menu"
                        aria-label={`Permissions : ${permOpt.label}`}
                        className="bg-fill-3 text-label-2 hover:text-label hit-44 relative flex h-8 items-center gap-1.5 rounded-full px-3 text-[13px] font-medium transition-colors"
                      >
                        <permOpt.icon className={cx('h-3.5 w-3.5', permOpt.tone)} />
                        <span className="hidden sm:inline">{permOpt.label}</span>
                        <ChevronDown className="h-3.5 w-3.5 opacity-60" />
                      </button>
                    )}
                  >
                    {(close) => (
                      <>
                        <MenuLabel>Permissions</MenuLabel>
                        {PERM_OPTIONS.map((o) => (
                          <MenuItem
                            key={o.id}
                            icon={o.icon}
                            tone={o.tone}
                            label={o.label}
                            hint={o.desc}
                            checked={permMode === o.id}
                            onClick={() => {
                              void changePermission(o.id);
                              if (o.id !== 'unrestricted') close();
                            }}
                          />
                        ))}
                        {permMode === 'unrestricted' && (
                          <button
                            type="button"
                            role="menuitemcheckbox"
                            aria-checked={confirmCritical}
                            onClick={() => void changePermission(undefined, !confirmCritical)}
                            className="border-separator mt-1 flex w-full items-center gap-3 rounded-b-[12px] border-t px-2.5 pt-2.5 pb-2 text-left hover:bg-white/[0.08]"
                          >
                            <span className="min-w-0 flex-1">
                              <span className="text-label text-footnote block font-medium">
                                Garde-fou
                              </span>
                              <span className="text-label-2 text-caption block">
                                Confirmer quand même mails, publications et suppressions
                              </span>
                            </span>
                            <span
                              aria-hidden
                              className={cx(
                                'relative h-[24px] w-[42px] shrink-0 rounded-full transition-colors',
                                confirmCritical ? 'bg-sys-green' : 'bg-fill'
                              )}
                            >
                              <span
                                className={cx(
                                  'absolute top-[2px] left-[2px] h-5 w-5 rounded-full bg-white transition-transform',
                                  confirmCritical && 'translate-x-[18px]'
                                )}
                              />
                            </span>
                          </button>
                        )}
                      </>
                    )}
                  </GlassMenu>

                  <span className="flex-1" />
                  <DictateButton
                    disabled={streaming}
                    autoStart={dictateNow}
                    onAutoStart={() => setDictateNow(false)}
                    handsFree={talk !== null}
                    cancelKey={talkCancel}
                    onNothing={() => endTalk('Conversation vocale terminée')}
                    onText={(t) => {
                      if (talkRef.current) {
                        void talkTurn(t);
                        return;
                      }
                      setInput((cur) => (cur.trim() ? `${cur.trimEnd()} ${t}` : t));
                      requestAnimationFrame(() => textareaRef.current?.focus());
                    }}
                  />
                  {streamingHere ? (
                    <button
                      onClick={() => {
                        // Le serveur arrête le tour (une session de ticket ne s'arrête plus seule
                        // quand la connexion se coupe), puis on lâche le flux.
                        const target = streamCidRef.current;
                        if (target) void stopConversation(target);
                        stoppingRef.current = true;
                        abortRef.current?.abort();
                      }}
                      className="bg-sys-red/20 text-sys-red hit-44 relative flex h-9 w-9 shrink-0 items-center justify-center rounded-full"
                      title="Arrêter"
                      aria-label="Arrêter"
                    >
                      <Square className="h-3.5 w-3.5 fill-current" />
                    </button>
                  ) : (
                    <button
                      onClick={() => void sendMessage()}
                      disabled={!input.trim() || streaming}
                      className="btn-tint hit-44 relative flex h-9 w-9 shrink-0 items-center justify-center rounded-full"
                      title={
                        streaming
                          ? 'Une réponse s’écrit dans une autre conversation : envoi possible à sa fin'
                          : 'Envoyer'
                      }
                      aria-label="Envoyer"
                    >
                      <ArrowUp className="h-4.5 w-4.5" strokeWidth={2.5} />
                    </button>
                  )}
                </div>
              </div>
            </div>
          </div>
        }

        {/* Mini-lecteur Spotify : au-dessus de la barre d'onglets (téléphone), en bas à droite (ordinateur). */}
        {spotifyLinked && view !== 'chat' && view !== 'music' && (
          <div className="fixed inset-x-4 bottom-[calc(max(env(safe-area-inset-bottom),10px)+62px)] z-20 lg:right-6 lg:bottom-6 lg:left-auto lg:w-[360px]">
            <MiniPlayer enabled onOpen={() => setView('music')} onShown={setMiniShown} />
          </div>
        )}
        {/* Barre d'onglets flottante (téléphone) */}
        <nav
          className="glass fixed inset-x-4 bottom-[max(env(safe-area-inset-bottom),10px)] z-20 flex h-[54px] items-center rounded-full px-1 lg:hidden"
          aria-label="Navigation"
        >
          {TABS.map(({ id, label, icon: Icon, badge }, i) => {
            const active = ready && id === view;
            return (
              <Fragment key={id}>
                {i === Math.floor(TABS.length / 2) && (
                  <NovaTabButton
                    view={view}
                    talk={talk}
                    onChat={() => setView('chat')}
                    onTalk={() => {
                      // Appli Android : l'appli mène la conversation, la page reste où elle est ;
                      // ailleurs, une nouvelle conversation s'ouvre dans le Chat, avec son bandeau.
                      if (novaShell()?.talk) void talkHere();
                      else openFromUrl('/?new=chat&voice=1');
                    }}
                    onStop={() => endTalk()}
                  />
                )}
                <button
                  onClick={() => setView(id)}
                  aria-current={active ? 'page' : undefined}
                  className={cx(
                    'relative flex h-[46px] min-w-0 flex-1 flex-col items-center justify-center gap-[3px] text-[10px] font-medium tracking-tight transition-colors',
                    active ? 'text-sys-blue' : 'text-label-2'
                  )}
                >
                  <Icon className="h-[22px] w-[22px]" strokeWidth={active ? 2.25 : 1.75} />
                  <span className="max-w-full truncate">{label}</span>
                  {badge && (
                    <span className="absolute top-0 left-1/2 ml-1.5 origin-left scale-[0.85]">
                      {badge}
                    </span>
                  )}
                </button>
              </Fragment>
            );
          })}
        </nav>
      </main>

      {view === 'chat' && (
        <SessionPanel
          cid={activeCid}
          open={isDesktop ? sessionColumn : sessionSheet}
          desktop={isDesktop}
          onClose={isDesktop ? toggleSession : () => setSessionSheet(false)}
          messages={messages}
          live={Boolean(lastMsg && isLive(lastMsg))}
          running={streaming || activeRunning}
          onStop={async () => {
            if (!activeCid) return;
            await stopConversation(activeCid);
            if (streaming && streamCidRef.current === activeCid) {
              stoppingRef.current = true;
              abortRef.current?.abort();
            }
          }}
          limitCard={limitCard}
        />
      )}

      {searchOpen && (
        <SearchPalette
          onClose={() => setSearchOpen(false)}
          onPick={(hit: SearchHit) => {
            if (hit.kind === 'todo') {
              requestTodoFocus(hit.id);
              setView('todo');
            } else if (hit.kind === 'note') {
              setView('notes');
              requestNoteOpen(hit.id);
            } else if (hit.kind === 'conversation') {
              setView('chat');
              void openConversation(hit.id);
            } else setOpenTicket(hit.number);
          }}
        />
      )}
      <SettingsSheet
        open={settingsOpen}
        onClose={closeSettings}
        page={settingsPage}
        onPage={setSettingsPage}
        groups={[
          [
            {
              id: 'devices',
              label: 'Appareils',
              icon: Smartphone,
              tint: 'bg-sys-blue',
              render: <DevicesSection open />,
            },
            {
              id: 'notify',
              label: 'Notifications',
              icon: Bell,
              tint: 'bg-sys-red',
              render: <NotifySection open />,
            },
            {
              id: 'spotify',
              label: 'Spotify',
              icon: Music2,
              tint: 'bg-sys-green',
              render: <SpotifySection open />,
            },
          ],
          [
            {
              id: 'native',
              label: 'Appli Nova Studio',
              icon: AppWindow,
              tint: 'bg-sys-indigo',
              render: <NativeAppSection open />,
            },
            {
              id: 'mcp',
              label: 'Connecteurs',
              icon: Plug,
              tint: 'bg-sys-orange',
              render: <ConnectorsSection open />,
            },
            {
              id: 'ai',
              label: 'IA locale',
              icon: Cpu,
              tint: 'bg-sys-purple',
              render: <AiGuideSection open />,
            },
          ],
          [
            {
              id: 'maintenance',
              label: 'Entretien et mises à jour',
              icon: Wrench,
              tint: 'bg-sys-gray',
              render: <MaintenanceSection open />,
            },
          ],
        ]}
      />
      {/* Nova Studio (appli native) : propose sa mise à jour dès qu'il y en a une. */}
      {askDesktopSleep && desk && (
        <DesktopSleepDialog
          desk={desk}
          label={profile.desktop_label}
          onClose={() => setAskDesktopSleep(false)}
          onUnload={() => {
            setAskDesktopSleep(false);
            void desktopModelAction(false);
          }}
          onSleep={() => {
            setAskDesktopSleep(false);
            void setDesktopPower(false);
          }}
        />
      )}
      <ShellUpdateDialog />
      {/* Mise à jour de Nova pendant que Nova travaille : attendre la fin ou mettre à jour quand même. */}
      <UpdateDialog />
      <NativePushRegister onOfflineSent={() => setWorkRefresh((n) => n + 1)} />

      {/* Fiche d'un ticket, ouvrable depuis le tableau, l'accueil du chat ou un rappel */}
      {openTicket !== null && ticketsOn && (
        <TicketSheet
          number={openTicket}
          preview={work.board?.find((x) => x.number === openTicket)}
          refreshKey={sheetRefresh}
          todoRefreshKey={sheetTodoRefresh}
          onClose={() => setOpenTicket(null)}
          onOpen={setOpenTicket}
          onChanged={() => void work.reload()}
          onAsk={askClaude}
          onResume={resumeClaudeStable}
          live={sheetLive}
          onStopSession={(cid) => void stopConversation(cid)}
          onPreview={previewCard}
          onOpenConversation={(cid) => {
            setOpenTicket(null);
            void openConversation(cid);
          }}
        />
      )}

      {showShortcuts && <ShortcutsDialog onClose={() => setShowShortcuts(false)} />}
    </div>
  );
}

// Niveau de risque d'une demande de validation, en clair.
const RISK_LABEL: Record<string, string> = {
  write_local: 'Modifie la machine maison',
  external_critical: 'Action externe',
  secret: 'Secret',
};

function ToolCard({ tool }: { tool: ToolInvocation }) {
  const [open, setOpen] = useState(Boolean(tool.screenshotUrl));
  const running = tool.state === 'pending' || tool.state === 'running' || tool.state === 'progress';
  const denied = tool.state === 'denied';
  const cut = tool.state === 'interrupted';
  return (
    <div className="cell rounded-[12px] px-3 py-2">
      <button
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        className="flex min-h-8 w-full items-center justify-between gap-2 text-left"
      >
        <span className="flex min-w-0 items-center gap-2">
          {running ? (
            <Loader2 className="text-sys-blue h-3.5 w-3.5 shrink-0 animate-spin" />
          ) : denied ? (
            <X className="text-sys-red h-3.5 w-3.5 shrink-0" />
          ) : cut ? (
            <X className="text-label-3 h-3.5 w-3.5 shrink-0" />
          ) : (
            <Check className="text-sys-green h-3.5 w-3.5 shrink-0" />
          )}
          <span className="text-label truncate font-mono text-[12px]">{tool.name}</span>
          {tool.text && <span className="text-label-2 text-footnote truncate">{tool.text}</span>}
        </span>
        <span className="text-label-2 text-caption flex shrink-0 items-center gap-1 tabular-nums">
          {denied ? 'refusé' : cut ? 'interrompu' : running ? 'en cours' : `${tool.ms ?? 0} ms`}
          <ChevronRight className={cx('h-3.5 w-3.5 transition-transform', open && 'rotate-90')} />
        </span>
      </button>
      {open && (
        <div className="border-separator mt-2 space-y-2 border-t pt-2">
          {tool.args && (
            <pre className="bg-fill-3 text-label-2 max-h-32 overflow-auto rounded-[8px] p-2 font-mono text-[12px]">
              {JSON.stringify(tool.args, null, 2)}
            </pre>
          )}
          {tool.screenshotUrl && (
            // eslint-disable-next-line @next/next/no-img-element
            <img
              src={tool.screenshotUrl}
              alt="Capture navigateur"
              className="max-h-64 rounded-[10px] object-contain"
            />
          )}
          {tool.preview && !tool.screenshotUrl && (
            <pre className="bg-fill-3 text-label-2 max-h-32 overflow-auto rounded-[8px] p-2 font-mono text-[12px]">
              {tool.preview}
            </pre>
          )}
        </div>
      )}
    </div>
  );
}

/** « Mettre le PC en veille ? » : le PC n'a pas été allumé par Nova, ou aucun modèle n'y est chargé (jeu). */
function DesktopSleepDialog({
  desk,
  label,
  onClose,
  onUnload,
  onSleep,
}: {
  desk: DesktopNode;
  label: string;
  onClose: () => void;
  onUnload: () => void;
  onSleep: () => void;
}) {
  const canUnload = desk.online && hasDesktopModel(desk);
  const mainRef = useRef<HTMLButtonElement | null>(null);
  useEffect(() => {
    mainRef.current?.focus();
  }, []);
  return (
    <ModalDialog labelledBy="desktop-sleep-title" onClose={onClose} closeLabel="Annuler">
      <div className="flex items-center gap-3">
        <Monitor className="text-sys-indigo h-5 w-5 shrink-0" />
        <h2 id="desktop-sleep-title" className="text-headline text-label font-semibold">
          Mettre le PC en veille ?
        </h2>
      </div>
      <p className="text-subhead text-label-2">
        Quelqu&apos;un l&apos;utilise peut-être.
        {!desk.woken_by_nova && ` ${label} n'a pas été allumé par Nova.`}
        {canUnload && ' Libérer la mémoire vidéo suffit pour jouer.'}
      </p>
      <div className="flex flex-col gap-2.5 pt-2">
        {canUnload && (
          <button
            ref={mainRef}
            type="button"
            onClick={onUnload}
            className="btn-tint text-headline flex h-[50px] items-center justify-center rounded-full font-semibold lg:h-10 lg:text-[15px]"
          >
            Libérer la mémoire vidéo
          </button>
        )}
        <button
          type="button"
          onClick={onSleep}
          className="bg-fill-2 text-sys-red text-headline flex h-[50px] items-center justify-center rounded-full font-semibold lg:h-10 lg:text-[15px]"
        >
          Mettre en veille
        </button>
        <button
          ref={canUnload ? undefined : mainRef}
          type="button"
          onClick={onClose}
          className="text-label-2 text-subhead hover:text-label hit-44 relative mx-auto mt-0.5 min-h-9 px-4 transition-colors"
        >
          Annuler
        </button>
      </div>
    </ModalDialog>
  );
}

/**
 * Bouton central de la barre du bas : Chat et micro fusionnés. Toucher : ouvre le Chat ; dans le Chat, parle à Nova
 * (comme Siri : elle écoute, fait ce qu'on lui dit, répond, puis se coupe). Appui long, partout : parle à Nova. Pendant
 * l'écoute, rouge : toucher l'arrête.
 */
function NovaTabButton({
  view,
  talk,
  onChat,
  onTalk,
  onStop,
}: {
  view: string;
  talk: null | 'listening' | 'thinking' | 'speaking';
  onChat: () => void;
  onTalk: () => void;
  onStop: () => void;
}) {
  const timer = useRef<number | null>(null);
  const long = useRef(false);
  const inChat = view === 'chat';
  const Icon = talk || inChat ? Mic : MessageSquare;
  const press = () => {
    long.current = false;
    timer.current = window.setTimeout(() => {
      long.current = true;
      navigator.vibrate?.(12);
      if (!talk) onTalk();
    }, 450);
  };
  const release = () => {
    if (timer.current) window.clearTimeout(timer.current);
    timer.current = null;
  };
  return (
    <button
      type="button"
      aria-label={
        talk ? 'Arrêter Nova' : inChat ? 'Parler à Nova' : 'Chat (appui long : parler à Nova)'
      }
      aria-current={inChat ? 'page' : undefined}
      onPointerDown={press}
      onPointerUp={release}
      onPointerLeave={release}
      onPointerCancel={release}
      onContextMenu={(e) => e.preventDefault()}
      onClick={() => {
        if (long.current) return; // l'appui long a déjà lancé la conversation
        if (talk) onStop();
        else if (inChat) onTalk();
        else onChat();
      }}
      className={cx(
        'mx-1 flex h-11 w-11 shrink-0 touch-none items-center justify-center rounded-full text-white transition-transform select-none active:scale-90',
        talk === 'listening' ? 'bg-sys-red motion-safe:animate-pulse' : 'bg-sys-blue'
      )}
    >
      <Icon className="h-5 w-5" strokeWidth={2.25} />
    </button>
  );
}
