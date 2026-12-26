'use client';

import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import {
  AppWindow,
  Bell,
  Cpu,
  History,
  KanbanSquare,
  ListTodo,
  MessageSquare,
  Music2,
  NotebookPen,
  PanelRight,
  Plug,
  Search,
  Smartphone,
  SquarePen,
  Sun,
  Wrench,
} from 'lucide-react';
import { toast } from 'sonner';
import { type Activity } from './ActivityBar';
import { type AnswerQuestion, QuestionCard } from './AgentTrace';
import { AiGuideSection } from './AiGuideSection';
import { ChatThread } from './ChatThread';
import { Composer } from './Composer';
import { ConfirmPanel } from './ConfirmPanel';
import { ConnectorsSection, connectorName } from './ConnectorsSection';
import { ContextSheet, tokens } from './ContextCard';
import { DesktopSleepDialog } from './DesktopSleepDialog';
import { DevicesSection } from './DevicesSection';
import { setReplying, setUnsentMessage } from './DictateButton';
import { FlashPlayer, flashIdFromUrl } from './FlashPlayer';
import { MachinesSheet } from './MachinesSheet';
import { MAINTENANCE_PAGES, MaintenanceSection } from './MaintenanceSection';
import { MiniPlayer, MusicView } from './MusicView';
import {
  NativeAppSection,
  NativePushRegister,
  ShellUpdateDialog,
  novaShell,
} from './NativeAppSection';
import { NotifySection } from './NotifySection';
import { BarActions, DrawerContext, TopBar } from './PageHeader';
import { type SearchHit, SearchPalette } from './SearchPalette';
import { SessionPanel } from './SessionPanel';
import { SettingsSheet } from './SettingsSheet';
import { ShortcutsDialog, useShortcuts } from './Shortcuts';
import { SidebarConversations } from './SidebarConversations';
/** Question d'une IA de code en attente (événement agent_question du backend). */
import { SidebarFooter } from './SidebarFooter';
import { SkillsSheet } from './SkillsSheet';
import { SpotifySection } from './SpotifySection';
import { TabBar } from './TabBar';
import { UpdateBanner, UpdateDialog, refreshUpdate, useUpdateWatch } from './UpdateFlow';
import { type QuestionEvent, agentEventsOf, answerAsMessage, applyAgentEvent } from './agentEvents';
import { type CommandId, type Project, isClaudeSkill, joinBack, plain } from './commands';
import { type Machine, machinesSummary } from './desktopNode';
import { errorText, httpMessage } from './http';
import { NotesView, requestNoteOpen } from './notes/NotesView';
import { noteIdFromHref, pageHref } from './notes/mdEdit';
import { announceBuild, checkBuild } from './offline';
import { refreshProfile, useProfile } from './profile';
import { onReopen } from './reopen';
import { expectsAnswer, speak, stopSpeaking } from './speak';
import { installStreamdownFr } from './streamdownFr';
import {
  AGENT_MODE_OF,
  MODE_OPTIONS,
  PERM_OPTIONS,
  VIEWS,
  type View,
  aboveTabs,
  extractScreenshotUrl,
  isView,
} from './studioOptions';
import {
  type ChatMessage,
  type ConfirmRequest,
  type ConversationSummary,
  type Mode,
  type PermissionMode,
  SUMMARY,
  type StatusPayload,
  type ToolInvocation,
  isSummary,
} from './types';
import { CountBadge, IconButton, afterBack, cx, isCoverEntry, useCovered } from './ui';
import { useAddedMessages } from './useAddedMessages';
import { useConversationList } from './useConversationList';
import { useMachineControls } from './useMachineControls';
import { useMorningMedia } from './useMorningMedia';
import { useSkills } from './useSkills';
import { useVoiceTalk } from './useVoiceTalk';
import { type AiLimit, type AiProvider, AiSessionsView, LimitCard } from './work/AiSessions';
import { TicketSheet, canLeaveTicket } from './work/TicketSheet';
import { TodayView } from './work/TodayView';
import {
  StaleBanner,
  TicketsView,
  TodoView,
  requestNewTicket,
  requestTicketSearch,
} from './work/Workspace';
import { resumePrompt } from './work/agent';
import {
  type TicketCard,
  requestTodoFocus,
  ticketBlocked,
  todoBucket,
  useWorkData,
} from './work/api';
import { syncMacClock } from './work/clock';
import { installNovaHeader } from './work/novaFetch';
import { registerNovaWorker } from './work/push';

const copyOf = (wt: { repo: string; branch: string; state: string }) => ({
  project: wt.repo.split(/[\\/]/).pop() ?? wt.repo,
  branch: wt.branch,
  state: wt.state,
});

/** Résumé demandé par « /compact », fini ou raté. */
type Compacted = {
  conversation_id: string;
  ok: boolean;
  error?: string;
  /** Jetons du contexte, avant et après. */
  before?: number | null;
  after?: number;
  /** Résumé fait par Nova toute seule, quand la place manquait. */
  auto?: boolean;
};

type PendingQuestion = {
  id: string;
  conversation_id: string;
  title?: string;
  questions: QuestionEvent['questions'];
};

installNovaHeader();

export function NovaStudio() {
  const profile = useProfile();
  useEffect(() => {
    void refreshProfile();
    installStreamdownFr();
  }, []);
  // Sans dépôt de tickets configuré, la vue Tickets disparaît (rien n'est masqué avant de le savoir).
  const ticketsOn = profile.tickets_enabled || !profile.known;
  const ticketsOnRef = useRef(ticketsOn);
  const covered = useCovered();
  const [settingsOpen, setSettingsOpen] = useState(false);
  // Recherche globale (⌘K / Ctrl+K, loupe de la barre latérale).
  const [searchOpen, setSearchOpen] = useState(false);
  /** Bouton menu du téléphone, si elle vient du tiroir : il reprend le focus. */
  const searchOpener = useRef<HTMLElement | null>(null);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && !e.altKey && !e.shiftKey && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        // Pas par-dessus une feuille ou une fenêtre : le résultat s'ouvrirait derrière elle.
        const modal = document.querySelector('[aria-modal="true"]');
        setSearchOpen((o) => !o && !modal);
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
  // Mode connu (premier état du backend reçu, ou choisi ici) : avant, un message part sans mode et le backend prend
  // le sien. Sinon un message envoyé à l'ouverture partait en Auto (valeur de départ), même en Privé ou Locale.
  const modeKnown = useRef(false);
  const [permMode, setPermMode] = useState<PermissionMode>('auto');
  const [confirmCritical, setConfirmCritical] = useState<boolean>(true);
  const {
    conversations,
    setConversations,
    convLoaded,
    convNext,
    convMoreLoading,
    loadConversations,
    loadMoreConversations,
  } = useConversationList();
  const [activeCid, setActiveCid] = useState<string | null>(null);
  // Conversation ouverte par un lien ou la recherche, trop ancienne pour la liste chargée : elle y est quand même (son
  // titre, « Supprimer »). Celles qu'on vient de supprimer n'y reviennent pas pendant le délai d'« Annuler ».
  const [openedConv, setOpenedConv] = useState<ConversationSummary | null>(null);
  const [deletedCids, setDeletedCids] = useState<ReadonlySet<string>>(() => new Set());
  /** Suppressions pas encore parties, avec de quoi les annuler. */
  const pendingDeletes = useRef(new Map<string, () => void>());
  const shownConversations = useMemo(() => {
    const list = conversations.filter((c) => !deletedCids.has(c.id));
    if (!openedConv || deletedCids.has(openedConv.id)) return list;
    if (list.some((c) => c.id === openedConv.id)) return list;
    return [...list, openedConv].sort((a, b) => b.updated_at - a.updated_at);
  }, [conversations, openedConv, deletedCids]);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState('');
  const [streaming, setStreaming] = useState(false);
  const [streamCid, setStreamCid] = useState<string | null>(null);
  // Conversation menée par une IA de code (ou en Privé) alors que le cerveau choisi est un autre : on propose
  // de reprendre avec elle, sinon la réponse suivante partirait ailleurs, sans la session et son contexte.
  const continueWith = useMemo(() => {
    if (streaming && streamCid === activeCid) return null;
    const last = [...messages]
      .reverse()
      .find((m) => m.role === 'assistant' && m.engine && !isSummary(m));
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
  }, [messages, mode, streaming, streamCid, activeCid]);
  // Une relance de Nova Studio qui attend la fin d'une dictée attend aussi que son texte soit parti, et la réponse.
  useEffect(() => setUnsentMessage(Boolean(input.trim())), [input]);
  useEffect(() => setReplying(streaming), [streaming]);
  const [activity, setActivity] = useState<Record<string, Activity>>({});
  const onActivityRef = useRef<(a: Activity) => void>(() => {});
  const compactedRef = useRef<(e: Compacted) => void>(() => {});
  const reclaimRef = useRef<(cid: string, ids: string[]) => void>(() => {});
  // Début du champ pendant une dictée (Composer) : ses mots s'écrivent à la suite.
  const dictationBase = useRef<string | null>(null);
  // Copie de travail de la conversation affichée (« /worktree »).
  const [copy, setCopy] = useState<({ cid: string } & ReturnType<typeof copyOf>) | null>(null);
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
    // Le premier affiché : la loupe n'est là que sur grand écran.
    requestAnimationFrame(() =>
      Array.from(asideRef.current?.querySelectorAll<HTMLElement>('button') ?? [])
        .find((b) => b.offsetParent)
        ?.focus()
    );
  }, []);
  const closeDrawer = useCallback(() => {
    setSidebarOpen(false);
    if (window.history.state?.drawer) window.history.back();
    requestAnimationFrame(focusDrawerReturn);
  }, []);
  const drawer = useMemo(
    () => ({ open: sidebarOpen, onOpen: openDrawer }),
    [sidebarOpen, openDrawer]
  );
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
  const [notesHalted, setNotesHalted] = useState(false);
  const onNotesRecording = useCallback((title: string | null, halted: boolean) => {
    setNotesRecording(title);
    setNotesHalted(halted);
  }, []);
  // Rechargement du travail à la reconnexion du flux (le bandeau « Hors connexion » part aussitôt).
  const workReload = useRef(work.reload);
  workReload.current = work.reload;
  const urgentTodos = (work.todos ?? []).filter((t) =>
    ['retard', 'aujourdhui'].includes(todoBucket(t))
  ).length;
  const lateTodos = (work.todos ?? []).filter((t) => todoBucket(t) === 'retard').length;

  // Chaque changement de vue pousse une entrée d'historique : le retour arrière (navigateur,
  // geste d'Android) revient à la vue d'avant au lieu de quitter l'appli.
  const viewRef = useRef<View>('chat');
  const setView = useCallback((v: View, fromHistory = false) => {
    setSidebarOpen(false);
    if (v !== viewRef.current && !fromHistory) {
      // Choisi depuis le tiroir ou une feuille : la vue remplace leur entrée au lieu de s'empiler dessus.
      // Adresse nue : une fiche ouverte juste avant (?ticket=N) ne doit pas coller à la vue.
      const url = window.location.pathname;
      if (isCoverEntry(window.history.state)) window.history.replaceState({ view: v }, '', url);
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
    } catch {
      /* navigation privée */
    }
    viewRef.current = initial;
    setViewState(initial);
    // Page rechargée Réglages ouverts (fin d'une mise à jour) : ils sont refermés, leurs entrées d'historique partent.
    const { settings, settingsPage, settingsParent, settingsDepth, ...state } =
      window.history.state ?? {};
    void settingsPage;
    void settingsParent;
    window.history.replaceState({ ...state, view: initial }, '');
    if (settings) window.history.go(-(settingsDepth ?? 0) - 1 - (state.modal ? 1 : 0));
    setReady(true);
    const onPop = (e: PopStateEvent) => {
      // Le menu d'une conversation se referme : on revient à l'entrée du tiroir, il reste ouvert.
      if (!e.state?.drawer) {
        if (asideRef.current?.contains(document.activeElement))
          requestAnimationFrame(focusDrawerReturn);
        setSidebarOpen(false);
      }
      const v: unknown = e.state?.view;
      if (isView(v)) {
        viewRef.current = v;
        setViewState(v);
      }
    };
    window.addEventListener('popstate', onPop);
    return () => window.removeEventListener('popstate', onPop);
  }, []);

  // Dans le Chat, les messages passagers s'affichent au-dessus de tout ce qui est en bas (saisie, activité, demande
  // d'accord) : posés dessus, ils cachaient le champ et « Envoyer ». Ailleurs : au-dessus de la barre d'onglets.
  const threadRef = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    const el = threadRef.current;
    if (!el || view !== 'chat') return;
    const root = document.documentElement;
    const place = () =>
      root.style.setProperty(
        '--toast-bottom',
        `${Math.round(root.clientHeight - el.getBoundingClientRect().bottom) + 8}px`
      );
    place();
    // Le bas grandit (demande d'accord, message sur plusieurs lignes) : si on lisait la fin du fil, elle reste visible.
    const watch = new ResizeObserver(() => {
      place();
      const fil = scrollRef.current;
      if (fil && pinnedRef.current) fil.scrollTop = fil.scrollHeight;
    });
    watch.observe(el);
    return () => {
      watch.disconnect();
      root.style.removeProperty('--toast-bottom');
    };
  }, [view, ready]);

  // Hauteur de ce qui est posé au-dessus des onglets (mise à jour, question, demande) : le micro des Notes se met
  // plus haut, au lieu de couvrir leurs boutons.
  const panels = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    const el = panels.current;
    if (!el) return;
    const root = document.documentElement;
    const watch = new ResizeObserver(() =>
      root.style.setProperty('--panel-h', `${el.offsetHeight}px`)
    );
    watch.observe(el);
    return () => {
      watch.disconnect();
      root.style.removeProperty('--panel-h');
    };
  }, []);

  // Liens des notifications et des raccourcis de l'icône : /?ticket=12 ouvre la fiche,
  // /?view=today|chat|tickets|todo une vue (work = ancien nom de la todo), /?new=chat une conversation
  // (&voice=1 : « Parler à Nova », dictée lancée), /?settings=maintenance les Réglages, /?flash=<id> le flash info
  // parlé (flash=new : un bulletin tout frais).
  // openConversation est défini plus bas ; les liens des notifications passent par ce relais stable.
  const openConversationRef = useRef<((cid: string) => Promise<void>) | null>(null);
  const [dictateNow, setDictateNow] = useState(false);
  const { talk, setTalk, talkRef, talkCancel, setTalkCancel, talkHere } =
    useVoiceTalk(setDictateNow);
  const {
    flashReq,
    setFlashReq,
    openFlash,
    refreshFlash,
    closeFlash,
    flashVoice,
    spotifyLinked,
    miniShown,
    setMiniShown,
  } = useMorningMedia();
  const [contextOpen, setContextOpen] = useState(false); // « /context »
  const [skillsOpen, setSkillsOpen] = useState(false); // « /skills »
  const { skills, load: loadSkills } = useSkills();
  const pickedSkill = useRef(''); // dernier nom mis dans le champ par la feuille des skills
  const coveringRef = useRef({
    ticket: false,
    settings: false,
    machines: false,
    search: false,
    context: false,
  });
  useEffect(() => {
    coveringRef.current = {
      ticket: openTicket !== null,
      settings: settingsOpen,
      machines: machinesOpen,
      search: searchOpen,
      context: contextOpen || skillsOpen,
    };
  });
  const openFromUrl = useCallback(
    (href: string) => {
      const params = new URL(href, window.location.origin).searchParams;
      const ticket = Number(params.get('ticket'));
      const v = params.get('view');
      const conv = params.get('c');
      const wanted = params.get('settings');
      const note = params.get('note');
      const fl = params.get('flash');
      const open = () => {
        if (ticket && ticketsOnRef.current) {
          setView('tickets');
          setOpenTicket(ticket);
        } else if (v === 'work') setView('todo');
        else if (isView(v)) setView(v);
        if ((ticket || v === 'tickets') && !ticketsOnRef.current) {
          // Le profil gardé sur cet appareil dit « pas de tickets », mais il peut dater d'avant leur activation : on le
          // relit avant de laisser tomber le lien (notification touchée sur un téléphone pas rouvert depuis).
          void refreshProfile().then((p) => {
            if (!p.tickets_enabled) return;
            setView('tickets');
            if (ticket) setOpenTicket(ticket);
          });
        }
        // Notification d'une tâche longue finie ou d'une session qui attend ta réponse : ouvre sa conversation.
        if (conv) void openConversationRef.current?.(conv);
        // Notification « Mise à jour de Nova disponible » : ouvre les Réglages sur la section Entretien.
        if (wanted) {
          setSettingsOpen(true);
          // Lien vers une rubrique (?settings=maintenance : « Mise à jour disponible » ; ?settings=spotify : retour de
          // la connexion à Spotify) : elle s'ouvre directement ; sinon la liste.
          setSettingsPage(wanted === 'maintenance' || wanted === 'spotify' ? wanted : null);
        }
        // Notification « Notes prêtes » : la note s'ouvre dans la vue Notes.
        // La vue d'abord : la page s'inscrit ensuite dans l'entrée d'historique de la vue Notes (adresse gardée).
        if (note && /^[0-9a-z-]{10,80}$/.test(note)) {
          setView('notes');
          requestNoteOpen(note);
        }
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
      };
      if (!(ticket || v || conv || wanted || note || fl || params.get('new') === 'chat')) return;
      // Ce qui s'ouvre passe devant : une fiche, les Réglages ou une feuille restés ouverts le cacheraient. Leurs
      // entrées d'historique partent d'abord, sinon elles resteraient dessous, ou emporteraient la nouvelle.
      if (!canLeaveTicket(ticket)) return;
      const over = coveringRef.current;
      const closing =
        (over.ticket && !ticket) ||
        (over.settings && !wanted) ||
        over.machines ||
        over.search ||
        over.context;
      if (!ticket) setOpenTicket(null);
      if (!wanted) closeSettings();
      setMachinesOpen(false);
      setSearchOpen(false);
      setContextOpen(false);
      setSkillsOpen(false);
      if (closing && isCoverEntry(window.history.state)) afterBack(open);
      else open();
    },
    [setView, talkHere, setFlashReq, closeSettings]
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
  const {
    busyService,
    wanted,
    setWanted,
    want,
    toggleMacService,
    askDesktopSleep,
    setAskDesktopSleep,
    desktopModelBusy,
    toggleDesktop,
    setDesktopPower,
    desktopModelAction,
  } = useMachineControls(status, profile.desktop_label);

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
  // « Arrêter » touché : l'abandon du flux qui suit est un arrêt voulu, pas une erreur.
  const stoppingRef = useRef(false);
  /** Réponses que cet écran ne suit plus : Nova les finit seule, dans leur conversation. */
  const letGo = useRef(new WeakSet<AbortController>());
  /** Celle qu'il suit est bien reçue par Nova, et peut être laissée. */
  const canLetGo = useRef(false);
  /** Copie de travail en préparation, et la conversation affichée quand on l'a demandée. */
  const copying = useRef<{ from: string | null } | null>(null);
  const activitySeq = useRef(0);
  const scrollRef = useRef<HTMLDivElement | null>(null);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  // Hauteur de la zone de saisie suivie à chaque changement du texte, d'où qu'il vienne (frappe, dictée,
  // texte partagé, message rendu après une erreur, effacement après l'envoi) : jamais de ligne cachée.
  const fitField = useCallback(() => {
    const el = textareaRef.current;
    // Champ caché (autre vue, conversation vocale) : il ne se mesure pas, sa hauteur est relue quand il revient.
    if (!el || !el.offsetParent) return;
    el.style.height = 'auto';
    el.style.height = `${Math.min(el.scrollHeight, 180)}px`;
  }, []);
  useLayoutEffect(fitField, [input, fitField]);
  // Le champ partage sa rangée avec des boutons qui changent de largeur (cerveau, dictée) : relu avec la sienne.
  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    let width = el.clientWidth;
    const watch = new ResizeObserver(() => {
      if (el.clientWidth === width) return;
      width = el.clientWidth;
      fitField();
    });
    watch.observe(el);
    return () => watch.disconnect();
  }, [fitField]);

  // Collé au bas du fil : vrai tant qu'on y est (à 120 px près). Remonter pour relire le décolle, la
  // réponse en cours ne ramène alors plus en bas ; redescendre le recolle.
  const pinnedRef = useRef(true);
  const lastTop = useRef(0);
  // Du texte passe sous la barre du haut (téléphone) : elle prend un filet.
  const [chatScrolled, setChatScrolled] = useState(false);
  const onChatScroll = useCallback(() => {
    const el = scrollRef.current;
    if (!el) return;
    // Seul un défilement vers le haut décolle : le texte qui s'ajoute éloigne aussi le bas, sans qu'on ait rien fait.
    const up = el.scrollTop < lastTop.current - 1;
    lastTop.current = el.scrollTop;
    if (el.scrollHeight - el.scrollTop - el.clientHeight < 120) pinnedRef.current = true;
    else if (up) pinnedRef.current = false;
    setChatScrolled(el.scrollTop > 4);
  }, []);
  const followBottom = useCallback(() => {
    requestAnimationFrame(() => {
      const el = scrollRef.current;
      if (el && pinnedRef.current) el.scrollTop = el.scrollHeight;
    });
  }, []);
  // Une conversation ouverte finit de s'écrire après coup (Markdown rendu par morceaux) : pendant 3 s, le bas du fil
  // est suivi. Ensuite, déplier des outils ne fait plus bouger la page.
  const settleUntil = useRef(0);
  useEffect(() => {
    const fil = scrollRef.current;
    const content = fil?.querySelector('[role="log"]');
    if (!fil || !content) return;
    const watch = new ResizeObserver(() => {
      if (pinnedRef.current && performance.now() < settleUntil.current)
        fil.scrollTop = fil.scrollHeight;
    });
    watch.observe(content);
    return () => watch.disconnect();
  }, []);
  const scrollToBottom = useCallback(() => {
    settleUntil.current = performance.now() + 3000;
    pinnedRef.current = true;
    requestAnimationFrame(() => {
      if (scrollRef.current) {
        scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
      }
    });
  }, []);

  const openConversation = useCallback(
    async (cid: string) => {
      // Rouverte (recherche, lien) pendant le délai d'« Annuler » : elle n'est plus supprimée.
      pendingDeletes.current.get(cid)?.();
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
          setOpenedConv((o) => (o?.id === cid ? null : o));
          toast('Cette conversation n’existe plus', {
            description: 'Elle a sans doute été supprimée. Tu peux en commencer une nouvelle.',
          });
          return;
        }
        if (!r.ok) return;
        const data = await r.json();
        streamOwnerRef.current++;
        if (data.title)
          setOpenedConv({ id: cid, title: data.title, updated_at: data.updated_at ?? 0 });
        // Sa réponse s'écrit encore : l'écran vient d'être remplacé, elle sera relue à la fin (runWatch).
        if (streamCidRef.current === cid) runWatch.current.foreign = true;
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
        reclaimRef.current(
          cid,
          ((data.meta?.unread ?? []) as { id: string }[]).map((m) => m.id)
        );
        setCopy(data.meta?.worktree ? { cid, ...copyOf(data.meta.worktree) } : null);
        setLimitState(
          data.meta?.limit
            ? { cid, limit: data.meta.limit, resumeAt: data.resume_at ?? null }
            : null
        );
        // setView a déjà fermé le tiroir et repris son entrée d'historique : un second retour arrière menait à la
        // vue d'avant le Chat (Tickets, Todo…) au lieu de la conversation.
        scrollToBottom();
      } catch {
        toast.error('Impossible de charger la conversation');
      }
    },
    [scrollToBottom, setView, setConversations]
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
          modeKnown.current = true;
          if (data.permission_mode) setPermMode(data.permission_mode);
          if (typeof data.confirm_critical_external === 'boolean') {
            setConfirmCritical(data.confirm_critical_external);
          }
        } else if (data.type === 'skills') {
          window.dispatchEvent(new Event('nova:skills'));
        } else if (data.type === 'worktree') {
          window.dispatchEvent(new CustomEvent('nova:worktree', { detail: data.conversation_id }));
        } else if (data.type === 'compacted') {
          compactedRef.current(data);
        } else if (data.type === 'activity') {
          activitySeq.current++;
          onActivityRef.current(data);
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
          if (!list || seen !== activitySeq.current) return;
          // Messages ajoutés, lus pendant la coupure.
          list.forEach((a) => onActivityRef.current(a));
          setActivity(Object.fromEntries(list.map((a) => [a.conversation_id, a])));
        })
        .catch(() => undefined);
    };
    const onVisible = () => {
      if (document.visibilityState === 'visible') resyncActivity();
    };
    document.addEventListener('visibilitychange', onVisible);
    // Appli rouverte sans que la page se recharge (Android la garde en mémoire) : l'interface a pu changer depuis.
    const stopReopen = onReopen(60_000, () => void checkBuild());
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
        window.dispatchEvent(new Event('nova:skills')); // « / » tapé pendant la coupure : la liste manque
        // Page peut-être ouverte sans réseau, depuis l'appli gardée : l'interface a pu changer depuis.
        if (!buildChecked) {
          buildChecked = true;
          announceBuild();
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
      stopReopen();
      es.close();
    };
  }, [loadConversations, setView]);

  const changeMode = async (next: Mode) => {
    setMode(next);
    modeKnown.current = true;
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
  const deleteConv = (cid: string) => {
    if (pendingDeletes.current.has(cid)) return;
    const removed = shownConversations.find((c) => c.id === cid);
    const hide = (hidden: boolean) =>
      setDeletedCids((prev) => {
        const next = new Set(prev);
        if (hidden) next.add(cid);
        else next.delete(cid);
        return next;
      });
    const wasOpen = activeCid === cid && view === 'chat';
    hide(true);
    if (activeCid === cid) {
      // Le flux encore ouvert de cette conversation ne la remet plus à l'écran (le message suivant partirait
      // dans une conversation effacée 8 s plus tard).
      streamOwnerRef.current++;
      setActiveCid(null);
      setMessages([]);
    }
    const timer = setTimeout(async () => {
      pendingDeletes.current.delete(cid);
      // Le message peut durer plus que ce délai (souris dessus, appli en arrière-plan) : « Annuler » mentirait.
      toast.dismiss(toastId);
      try {
        const r = await fetch(`/backend/api/conversations/${encodeURIComponent(cid)}`, {
          method: 'DELETE',
        });
        if (!r.ok && r.status !== 404) {
          // Sa copie de travail contient des modifications : Nova dit quoi faire.
          const detail = ((await r.json().catch(() => null)) as { detail?: unknown } | null)
            ?.detail;
          throw new Error(typeof detail === 'string' ? detail : httpMessage(r.status));
        }
        // Retirée des pages déjà chargées, que la relecture garde.
        setConversations((list) => list.filter((c) => c.id !== cid));
        setOpenedConv((o) => (o?.id === cid ? null : o));
      } catch (e) {
        toast.error(`Suppression impossible : ${errorText(e)}`);
      }
      hide(false);
      void loadConversations();
    }, 8000);
    const undo = () => {
      clearTimeout(timer);
      pendingDeletes.current.delete(cid);
      toast.dismiss(toastId);
      hide(false);
      void loadConversations();
    };
    pendingDeletes.current.set(cid, undo);
    const toastId = toast('Conversation supprimée', {
      description: removed?.title,
      duration: 8000,
      action: {
        label: 'Annuler',
        onClick: () => {
          if (!pendingDeletes.current.has(cid)) return void toast('Conversation déjà supprimée');
          undo();
          // La conversation affichée au moment de la suppression revient à l'écran.
          if (wasOpen) void openConversation(cid);
        },
      },
    });
  };

  // `fresh` : la demande part dans une nouvelle conversation (Confier à Claude depuis un ticket).
  // `mode` : moteur imposé pour cette seule requête, sans toucher au sélecteur.
  // `ticket` : la conversation reste rattachée à ce ticket (sa fiche suit la session).
  // Messages envoyés pendant que Nova travaille (useAddedMessages.ts).
  const [late, setLate] = useState<{ cid: string; text: string } | null>(null);
  // Texte non parti d'une conversation quittée entre-temps : remis dans le champ quand on y revient.
  const [held, setHeld] = useState<{ cid: string; text: string }[]>([]);
  const giveBack = (cid: string, text: string) => {
    if (cid !== activeCid) {
      setHeld((h) => [...h, { cid, text }]);
      toast('Message pas envoyé', { description: 'Il t’attend dans sa conversation.' });
      return;
    }
    const before = (cur: string) => (cur.trim() ? joinBack([text, cur]) : text);
    // Une dictée réécrit le champ à partir de ce début à chaque mot : le message rendu y entre aussi.
    if (dictationBase.current !== null) dictationBase.current = before(dictationBase.current);
    setInput(before);
  };
  useEffect(() => {
    const mine = held.filter((h) => h.cid === activeCid);
    if (!mine.length) return;
    setHeld((h) => h.filter((x) => !mine.includes(x)));
    giveBack(mine[0].cid, joinBack(mine.map((m) => m.text)));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [held, activeCid]);
  const {
    waitingIn,
    add: addMessage,
    takeBack,
    readByNova,
    onActivity,
    settle: settleAdded,
    reclaim,
  } = useAddedMessages({
    activity,
    onScreen: (cid) => cid === activeCid,
    ownTurn: (cid) => streamCidRef.current === cid,
    restore: (cid, text) => giveBack(cid, text),
    resend: (cid, text) =>
      setLate((l) => {
        if (l && l.cid !== cid) setHeld((h) => [...h, l]);
        return { cid, text: l?.cid === cid ? joinBack([l.text, text]) : text };
      }),
  });
  onActivityRef.current = onActivity;
  reclaimRef.current = reclaim;
  // Le tour venait de finir quand le message est arrivé : il part dès que l'écran le sait aussi.
  useEffect(() => {
    if (!late || followed(late.cid) || activity[late.cid]) return;
    setLate(null);
    if (late.cid === activeCid) void sendMessage(late.text, { conversationId: late.cid });
    else giveBack(late.cid, late.text);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [late, streaming, activity, activeCid]);

  /** Cet écran suit-il lui-même la réponse de cette conversation ? */
  function followed(cid: string | null) {
    return streaming && cid !== null && streamCidRef.current === cid;
  }
  const sendMessage = async (
    overrideText?: string,
    opts?: {
      fresh?: boolean;
      mode?: Mode;
      ticket?: number;
      conversationId?: string;
      /** Conversation vocale : réponse courte faite pour être lue (rendue en fin de tour). */
      spoken?: boolean;
      /** Question déjà affichée, restée sans réponse (PC muet) : confiée à une autre IA, elle n'est pas répétée. */
      again?: boolean;
    }
  ): Promise<string> => {
    const text = (overrideText ?? input).trim();
    if (!text) return '';
    const cid = opts?.conversationId ?? (opts?.fresh ? null : activeCid);
    // « /worktree » vient de partir : ce message est pour la copie, pas pour la conversation encore affichée.
    if (!opts && copying.current?.from === cid && copying.current) {
      toast('La copie se prépare', { description: 'Envoie ton message dès qu’elle est prête.' });
      if (overrideText) setInput((cur) => cur || text);
      return '';
    }
    // Pendant un résumé, rien ne se lit en route : le texte reste dans le champ.
    if (cid && activity[cid]?.stage === 'compact') {
      toast('Nova résume la conversation', {
        description: 'Envoie ton message dès qu’elle a fini.',
      });
      if (overrideText) giveBack(cid, text); // « Réessayer », raccourci : il n'était pas dans le champ
      return '';
    }
    // Une skill de Claude part toujours seule, en tête de sa demande : ajoutée à une réponse en cours, elle pourrait être
    // lue par une autre IA, qui ne la connaît pas. Elle attend donc dans le champ.
    const isSkill = isClaudeSkill(text, { mode, skills });
    if (isSkill && cid && (activity[cid] || followed(cid))) {
      toast('Une skill se lance seule', { description: 'Envoie-la dès que Nova a fini.' });
      if (overrideText) giveBack(cid, text);
      return '';
    }
    // Elle part à Claude quel que soit le cerveau choisi. Jamais tant que le mode n'est pas connu : c'est peut-être Privé.
    const toClaude = isSkill && !opts?.mode && !opts?.spoken && modeKnown.current;
    // Nova travaille dans cette conversation (ici, ou lancée ailleurs) : le message lui est ajouté en route.
    if (!opts && cid && (activity[cid] || (streaming && streamCidRef.current === cid))) {
      if (!overrideText) setInput('');
      scrollToBottom();
      void addMessage(cid, text);
      return '';
    }
    if (streaming) {
      const ctrl = abortRef.current;
      // Une réponse s'écrit ailleurs : Nova la finit sans cet écran, qui la relira en y revenant. Sauf à la voix
      // (couper son flux coupe la parole à Nova), et tant que Nova n'a pas reçu le message d'avant.
      if ((cid && streamCidRef.current === cid) || !ctrl || !canLetGo.current) {
        toast('Le message d’avant est encore en route', {
          description: 'Réessaie dans un instant.',
        });
        if (overrideText && cid) giveBack(cid, text);
        return '';
      }
      letGo.current.add(ctrl);
      ctrl.abort();
    }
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
    let assistantId = `a-${Date.now()}`;
    // Dernier message auquel la réponse en cours répond (un message ajouté en route change la donne).
    let asked = text;
    const assistantMsg: ChatMessage = {
      id: assistantId,
      role: 'assistant',
      content: '',
      tools: [],
    };
    setMessages((prev) => [...prev, ...(opts?.again ? [] : [userMsg]), assistantMsg]);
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
      const [aid, retry] = [assistantId, asked];
      const retryAgain = status === 'error' && Boolean(opts?.again) && asked === text;
      setMessages((prev) =>
        prev.map((m) =>
          m.id === aid
            ? {
                ...m,
                status,
                errorText,
                retryText: status === 'error' ? retry : undefined,
                retryAgain,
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
    canLetGo.current = false;

    try {
      const resp = await fetch('/backend/api/chat', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          text,
          conversation_id: cid,
          mode: opts?.mode ?? (modeKnown.current ? mode : undefined),
          skill: toClaude,
          again: Boolean(opts?.again),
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
      if (!resp.ok || !resp.body) throw new Error(httpMessage(resp.status));

      // Message reçu par Nova : une coupure à partir d'ici n'est plus « message non envoyé » (le réessayer en
      // ferait un doublon), seulement une réponse interrompue, relue quand elle finit.
      received = true;
      if (abortRef.current === ctrl) canLetGo.current = !opts?.spoken;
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
          const aid = assistantId; // les changements d'état ci-dessous s'appliquent plus tard

          if (ev.conversation_id && !streamCidRef.current)
            streamCidRef.current = ev.conversation_id;
          // Seuls le début et la fin disent la conversation : au premier mot, on la perdait, et « Arrêter » avec.
          if (ev.conversation_id) setStreamCid(ev.conversation_id);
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
              prev.map((m) => (m.id === aid ? { ...m, engine: ev.engine, model: ev.model } : m))
            );
          } else if (ev.type === 'fallback') {
            const kept = stepBase;
            const partial = shown.slice(kept.length);
            shown = kept;
            setMessages((prev) =>
              prev.map((m) =>
                m.id === aid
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
            toast.warning(
              ev.from === ev.to ? `${ev.to} : nouvel essai` : `Bascule ${ev.from} → ${ev.to}`
            );
          } else if (ev.type === 'token') {
            shown += String(ev.text ?? '');
            setMessages((prev) =>
              prev.map((m) => (m.id === aid ? { ...m, content: m.content + ev.text } : m))
            );
            followBottom();
          } else if (ev.type === 'reply_reset' || ev.type === 'reply_set') {
            // Gemini : le texte écrit avant un appel d'outil devient une note du récit (reply_reset vide la
            // réponse) ; en fin de tour, reply_set remet la réponse quand c'est un texte déjà passé en note.
            const text = ev.type === 'reply_set' ? String(ev.text ?? '') : '';
            shown = text;
            stepBase = '';
            setMessages((prev) => prev.map((m) => (m.id === aid ? { ...m, content: text } : m)));
            followBottom();
          } else if (ev.type === 'tool') {
            // Appel d'outil : l'étape écrite jusque-là est finie (le backend la garde, suivie d'une ligne vide).
            stepBase = shown && !shown.endsWith('\n\n') ? `${shown}\n\n` : shown;
            setMessages((prev) =>
              prev.map((m) => {
                if (m.id !== aid) return m;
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
                m.id === aid ? { ...m, agent: applyAgentEvent(m.agent, ev.event) } : m
              )
            );
            followBottom();
          } else if (ev.type === 'user_added') {
            // Nova vient de lire ce qu'on a ajouté : sa réponse jusque-là s'arrête là, la suite va dans une nouvelle.
            const added = (ev.items ?? []) as { id: string; text: string }[];
            const nextId = `${added[0]?.id ?? Date.now()}-suite`;
            assistantId = nextId;
            asked = added.map((m) => m.text).join('\n\n');
            shown = '';
            stepBase = '';
            gotDone = false;
            readByNova(added.map((m) => m.id));
            setMessages((prev) => {
              const i = prev.findIndex((m) => m.id === aid);
              if (i < 0) return prev; // autre conversation à l'écran
              const now = prev[i];
              const kept = {
                ...now,
                tools: (now.tools ?? []).map((tl) =>
                  tl.state === 'pending' || tl.state === 'running' || tl.state === 'progress'
                    ? { ...tl, state: 'done' as const }
                    : tl
                ),
              };
              const empty = !now.content.trim() && !kept.tools.length && !now.agent?.length;
              return [
                ...prev.slice(0, i),
                ...(empty ? [] : [kept]),
                ...added.map((m) => ({ id: m.id, role: 'user' as const, content: m.text })),
                {
                  id: nextId,
                  role: 'assistant' as const,
                  content: '',
                  tools: [],
                  engine: now.engine,
                  model: now.model,
                },
                ...prev.slice(i + 1),
              ];
            });
            followBottom();
          } else if (ev.type === 'confirm_request') {
            addConfirm(ev);
          } else if (ev.type === 'done') {
            gotDone = true;
            if (ev.limit && ev.conversation_id)
              setLimitState({ cid: ev.conversation_id, limit: ev.limit, resumeAt: null });
            const toAsk = ev.offer_claude ? asked : undefined;
            setMessages((prev) =>
              prev.map((m) =>
                m.id === aid
                  ? {
                      ...m,
                      engine: ev.engine,
                      model: ev.model,
                      tokens_per_s: ev.tokens_per_s,
                      duration_ms: ev.duration_ms,
                      offerWake: Boolean(ev.offer_wake),
                      offerClaude: toAsk,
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
                m.id === aid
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
      if (letGo.current.has(ctrl)) {
        failed = true;
        void loadConversations(); // peut-être une nouvelle conversation : elle rejoint la liste
      } else if ((err as Error).name === 'AbortError') {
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
      // Laissée à Nova : la suite de l'écran appartient déjà au message suivant.
      if (abortRef.current === ctrl) {
        setStreaming(false);
        const own = streamCidRef.current;
        streamCidRef.current = null;
        setStreamCid(null);
        abortRef.current = null;
        if (own) settleAdded(own);
      }
    }
    return gotDone && !failed ? finalText : '';
  };

  const endTalk = useCallback(
    (why?: string) => {
      if (!talkRef.current) return;
      talkRef.current = false;
      setTalk(null);
      setTalkCancel((n) => n + 1);
      stopSpeaking();
      if (why) toast(why);
    },
    [setTalk, setTalkCancel, talkRef]
  );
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
  }, [wantedKey, setWanted]);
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
      if (followed(cid) || activity[cid]) {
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
  const stale = useRef<string | null>(null);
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
    if (activeRunning && (!w.running || switched))
      w.foreign = w.foreign || !followed(activeCid) || switched;
    if (!activeRunning && w.running && w.foreign && activeCid) {
      if (view === 'chat') void openConversation(activeCid);
      else stale.current = activeCid;
    }
    if (!activeRunning) w.foreign = false;
    w.running = activeRunning;
    w.cid = activeCid;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeRunning, activeCid]);
  // Fini pendant qu'on était sur une autre vue : relue en revenant au Chat.
  useEffect(() => {
    if (view !== 'chat' || !stale.current) return;
    const cid = stale.current;
    stale.current = null;
    if (cid === activeCid && !activeRunning) void openConversation(cid);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [view, activeCid]);
  // Message ajouté, lu par un tour que cet écran ne suit pas : la conversation est relue, il y est à sa place.
  const waitingAdded = waitingIn(activeCid);
  const addedCount = useRef({ cid: activeCid, n: 0 });
  useEffect(() => {
    const before = addedCount.current;
    const n = activeCid ? (activity[activeCid]?.queued?.length ?? 0) : 0;
    addedCount.current = { cid: activeCid, n };
    if (activeCid && before.cid === activeCid && n < before.n && activeRunning)
      if (runWatch.current.foreign && view === 'chat') void openConversation(activeCid);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activity, activeCid]);
  // Limite d'utilisation : sa carte d'action se place dans le récit de la réponse qui l'a atteinte (dernière
  // réponse), sinon au-dessus du champ de saisie (session reprise, IA sans récit).
  const limitCard =
    limitState && limitState.cid === activeCid && !followed(activeCid) && !activeRunning ? (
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
    pendingQuestions.find(
      (q) =>
        !(
          view === 'chat' &&
          streamingHere &&
          q.conversation_id === activeCid &&
          lastMsg?.agent?.some((e) => e.kind === 'question' && e.id === q.id)
        )
    ) ?? null;
  // Capsule du flash info, hors d'Aujourd'hui : en haut si le bas est pris, sinon au-dessus des onglets.
  const flashTop = view === 'chat' || Boolean(pendingConfirm || floatingQuestion);
  const flashBottom = flashReq !== null && view !== 'today' && !flashTop;
  const isLive = (msg: ChatMessage) => streamingHere && !msg.status && msg.id === lastMsg?.id;
  const desk = status?.nodes.desktop;
  // Même règle que la pastille de l'icône (backend : work.attention_count) : un ticket qui attend un autre ticket
  // ouvert est bloqué, et ne compte plus parmi les « en cours ».
  const blockedTickets = (work.board ?? []).filter(ticketBlocked).length;
  const activeTitle = shownConversations.find((c) => c.id === activeCid)?.title;

  useEffect(() => {
    if (view === 'chat' && messages.length > 0) scrollToBottom();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [view, scrollToBottom]);

  // Commandes « / » du champ (commands.ts).
  // Résumés demandés ici, avec ce qu'il fallait garder.
  const compactAsked = useRef(new Map<string, string>());
  // Par une référence : la réponse arrive tard, l'écran a pu changer de conversation ou le champ se remplir.
  const compactFailed = useRef<(cid: string, error: string) => void>(() => {});
  compactFailed.current = (cid, error) => {
    const focus = compactAsked.current.get(cid);
    if (!compactAsked.current.delete(cid)) return; // déjà dit
    const typed = `/compact ${focus}`;
    if (!focus) toast.error(error);
    else if (cid === activeCid && !input.trim()) {
      toast.error(error);
      giveBack(cid, typed);
    } else
      toast.error(error, {
        description: typed,
        action: {
          label: 'Copier',
          onClick: () =>
            void navigator.clipboard.writeText(typed).catch(() => toast.error('Copie impossible')),
        },
      });
  };
  // Résumée toute seule : seul le repère s'ajoute, le fil affiché ne bouge pas.
  const shownCid = useRef(activeCid);
  shownCid.current = activeCid;
  const shownMessages = useRef(messages);
  shownMessages.current = messages;
  const showMark = async (cid: string) => {
    try {
      const r = await fetch(`/backend/api/conversations/${encodeURIComponent(cid)}`);
      if (!r.ok) return;
      const all = (await r.json()).messages as { role: string; content: string; engine?: string }[];
      const last = all.at(-1);
      // Une réponse a commencé, ou une autre conversation est à l'écran : il sera là à la prochaine lecture.
      if (last?.engine !== SUMMARY || shownCid.current !== cid || streamCidRef.current === cid)
        return;
      // Écran en retard (téléphone sorti de veille) : des échanges manquent au-dessus, tout est relu.
      const asked = (l: { role: string }[]) => l.filter((m) => m.role === 'user').length;
      if (asked(all) > asked(shownMessages.current)) {
        if (viewRef.current === 'chat') void openConversation(cid);
        else stale.current = cid;
        return;
      }
      const mark: ChatMessage = {
        id: `resume-${Date.now()}`,
        role: 'assistant',
        content: last.content,
        engine: SUMMARY,
      };
      setMessages((prev) => (prev.at(-1)?.engine === SUMMARY ? prev : [...prev, mark]));
    } catch {
      /* Nova injoignable : relu avec la conversation */
    }
  };
  compactedRef.current = (e) => {
    window.dispatchEvent(new Event('nova:compacted'));
    if (e.auto) {
      if (e.conversation_id === activeCid) void showMark(activeCid);
      return;
    }
    if (!e.ok) compactFailed.current(e.conversation_id, e.error ?? 'Le résumé a échoué');
    else if (compactAsked.current.delete(e.conversation_id))
      toast.success('Conversation résumée', {
        description:
          e.before && e.after
            ? `Contexte : ${tokens(e.before)} jetons avant, ${tokens(e.after)} maintenant.`
            : undefined,
      });
  };
  const compact = async (focus = '') => {
    const cid = activeCid;
    if (!cid || !messages.length) {
      toast('Rien à résumer : la conversation n’a pas commencé');
      return;
    }
    if (followed(cid) || activity[cid]) {
      toast('Nova travaille', { description: 'Relance /compact quand elle aura fini.' });
      if (focus) giveBack(cid, `/compact ${focus}`);
      return;
    }
    compactAsked.current.set(cid, focus);
    try {
      const r = await fetch(`/backend/api/conversations/${encodeURIComponent(cid)}/compact`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ mode, focus: focus.slice(0, 2000) }),
      });
      if (!r.ok) {
        const detail = ((await r.json().catch(() => null)) as { detail?: unknown } | null)?.detail;
        throw new Error(typeof detail === 'string' ? detail : httpMessage(r.status, true));
      }
    } catch (e) {
      compactFailed.current(cid, errorText(e, true));
    }
  };
  // « /worktree » : nouvelle conversation, dans une copie du projet sur sa propre branche.
  const openCopy = async (wanted: string) => {
    if (copying.current) return;
    copying.current = { from: activeCid };
    const wait = toast.loading('Préparation de la copie…');
    try {
      let project = wanted;
      if (!/^[~/]|^[A-Za-z]:\\/.test(wanted)) {
        const known = await fetch('/backend/api/projects', { cache: 'no-store' });
        if (!known.ok) throw new Error(httpMessage(known.status, true));
        const hit = ((await known.json()) as Project[]).find(
          (p) => plain(p.name) === plain(wanted)
        );
        if (!hit) throw new Error('Projet inconnu : écris son dossier, par exemple ~/mon-projet');
        project = hit.path;
      }
      const r = await fetch('/backend/api/worktrees', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ project }),
      });
      const data = (await r.json().catch(() => null)) as {
        detail?: unknown;
        conversation_id?: string;
        project?: string;
        left_out?: number;
      } | null;
      if (!r.ok || !data?.conversation_id)
        throw new Error(
          typeof data?.detail === 'string' ? data.detail : httpMessage(r.status, true)
        );
      await openConversation(data.conversation_id);
      void loadConversations();
      toast.success(`Copie de ${data.project} prête`, {
        id: wait,
        description: data.left_out
          ? 'Elle part du dernier commit : tes modifications pas encore commitées n’y sont pas.'
          : 'L’original ne changera que si tu fusionnes.',
      });
      requestAnimationFrame(() => textareaRef.current?.focus());
    } catch (e) {
      toast.error(errorText(e, true), { id: wait });
      setInput((cur) => (cur.trim() ? cur : `/worktree ${wanted}`));
      void loadConversations(); // coupée en route, la copie a pu être créée quand même
    } finally {
      copying.current = null;
    }
  };
  // Copie fusionnée, jetée ou reprise (ici ou sur un autre appareil) : la conversation le raconte.
  useEffect(() => {
    const onCopy = (e: Event) => {
      const cid = (e as CustomEvent<string>).detail;
      if (cid !== activeCid) return;
      if (view === 'chat') void openConversation(cid);
      else stale.current = cid;
    };
    window.addEventListener('nova:worktree', onCopy);
    return () => window.removeEventListener('nova:worktree', onCopy);
  }, [activeCid, view, openConversation]);
  const runCommand = (id: CommandId, arg: string) => {
    if (id === 'clear') newChat();
    else if (id === 'compact') void compact(arg);
    else if (id === 'context') {
      if (activeCid && messages.length) setContextOpen(true);
      else toast('Contexte vide : la conversation n’a pas commencé');
    } else if (id === 'model') {
      void changeMode(arg as Mode);
      toast(`Cerveau : ${MODE_OPTIONS.find((o) => o.id === arg)?.label ?? arg}`);
    } else if (id === 'permissions') {
      void changePermission(arg as PermissionMode);
      toast(`Permissions : ${PERM_OPTIONS.find((o) => o.id === arg)?.label ?? arg}`);
    } else if (id === 'resume') setSearchOpen(true);
    else if (id === 'session') {
      if (activeCid) toggleSession();
      else toast('Pas encore de session : la conversation n’a pas commencé');
    } else if (id === 'worktree') void openCopy(arg);
    else if (id === 'skills') setSkillsOpen(true);
    else if (id === 'help') setShowShortcuts(true);
    else if (id === 'copy') {
      const said = messages.findLast((m) => m.role === 'assistant' && m.content && !isSummary(m));
      if (!said) toast('Aucune réponse à copier');
      else
        navigator.clipboard.writeText(said.content).then(
          () => toast('Réponse copiée'),
          () => toast.error('Copie impossible')
        );
    }
  };

  const newChat = () => {
    streamOwnerRef.current++;
    setActiveCid(null);
    setMessages([]);
    setView('chat');
    requestAnimationFrame(() => textareaRef.current?.focus());
  };
  /** Quitte le tiroir (son entrée d'historique partie), puis ouvre une feuille : la sienne se poserait sinon juste
   *  avant ce retour arrière, qui la refermerait. Sur grand écran, tout de suite. */
  const leaveDrawer = (then: () => void) => {
    setSidebarOpen(false);
    if (!window.history.state?.drawer) return then();
    const go = () => {
      window.clearTimeout(fallback);
      window.removeEventListener('popstate', go);
      // Le bouton menu reprend le focus : la feuille le lui rendra en se fermant.
      focusDrawerReturn();
      then();
    };
    const fallback = window.setTimeout(go, 300);
    window.addEventListener('popstate', go);
    window.history.back();
  };
  const voice = status?.services?.voice;
  const machineList: Machine[] = [
    {
      label: 'IA locale',
      on: macOnline,
      off: ollamaOn ? 'en démarrage' : 'coupée',
      warn: ollamaOn && !macOnline,
    },
    ...(desk?.configured
      ? [
          {
            label: profile.desktop_label,
            on: desk.online,
            off: desk.power_on
              ? 'allumé, IA coupée'
              : desk.awake_offline
                ? 'hors Tailscale'
                : desk.here
                  ? 'hors de portée'
                  : desk.sleep_asked
                    ? 'en veille'
                    : desk.unreachable
                      ? 'injoignable'
                      : 'ne répond pas',
            warn: Boolean(desk.power_on || desk.awake_offline || desk.unreachable || desk.here),
          },
        ]
      : []),
    ...(voice?.running
      ? [{ label: 'Serveur vocal', on: voiceAll, off: 'à moitié lancé', warn: true }]
      : []),
    { label: 'Claude Code', on: claudeOn, off: 'hors ligne' },
  ];
  const machinesLine = !status
    ? 'État inconnu'
    : desk?.waking
      ? `Réveil de ${profile.desktop_label}`
      : machinesSummary(machineList);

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
  const showToday = useCallback(() => setView('today'), [setView]);
  // Place du lecteur du flash info dans la carte d'Aujourd'hui (posée quand elle s'affiche).
  const [flashSlot, setFlashSlot] = useState<HTMLElement | null>(null);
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

  // Raccourcis clavier (⌘1 à ⌘5, ⌘⇧O, « / », « N », « T », « ? ») et leur aide ; ⌘K est plus haut.
  const [showShortcuts, setShowShortcuts] = useState(false);
  useShortcuts({
    view: (i) => {
      const v = VIEWS.filter((x) => x !== 'tickets' || ticketsOnRef.current)[i];
      if (v) setView(v);
    },
    newChat,
    search: () => {
      if (!ticketsOnRef.current) return;
      if (viewRef.current !== 'tickets') setView('tickets');
      requestTicketSearch();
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
      // Pastilles : seulement ce qui alerte. Les compteurs ordinaires sont dans Aujourd'hui et dans chaque vue.
      badge: (
        <CountBadge
          n={blockedTickets}
          tone="red"
          label={blockedTickets > 1 ? `${blockedTickets} tickets bloqués` : '1 ticket bloqué'}
        />
      ),
    },
    {
      id: 'todo',
      label: 'Todo',
      icon: ListTodo,
      badge: <CountBadge n={lateTodos} tone="red" label={`${lateTodos} en retard`} />,
    },
    { id: 'notes', label: 'Notes', icon: NotebookPen },
  ];
  const NAV = NAV_ALL.filter((n) => n.id !== 'tickets' || ticketsOn);
  // Barre latérale : toutes les vues ; le tiroir du téléphone ne garde que celles que la barre du bas n'a pas.
  const SIDE: ((typeof NAV)[number] & { phone?: boolean })[] = [
    ...NAV,
    { id: 'music', label: 'Musique', icon: Music2, phone: ticketsOn },
    { id: 'sessions', label: 'Sessions des IA', icon: History, phone: true },
  ];
  // Barre du bas (téléphone) : le Chat devient le bouton central (Nova), entre deux onglets de chaque côté. Sans
  // les tickets, la Musique prend la quatrième place : la barre reste symétrique.
  const TABS: typeof NAV = NAV.filter((n) => n.id !== 'chat');
  if (TABS.length < 4) TABS.push({ id: 'music', label: 'Musique', icon: Music2 });

  const page = (
    <div className="lg-wallpaper lg-app text-label flex h-dvh w-full overflow-hidden">
      <div className="titlebar-drag" aria-hidden />
      {/* Voile du tiroir (téléphone) */}
      {sidebarOpen && (
        <button
          type="button"
          aria-label="Fermer le tiroir"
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
          'glass-thick fixed top-[max(env(safe-area-inset-top),8px)] bottom-2 left-2 z-40 flex w-[19rem] max-w-[calc(100vw-60px)] scrollbar-none flex-col overflow-y-auto overscroll-contain rounded-[26px] transition-transform duration-300 ease-[cubic-bezier(0.2,0.8,0.2,1)] motion-reduce:transition-none lg:max-w-none',
          'lg:static lg:m-2.5 lg:mr-0 lg:w-[17.5rem] lg:translate-x-0',
          sidebarOpen ? 'translate-x-0' : '-translate-x-[110%]'
        )}
      >
        <div className="flex items-center gap-2.5 px-4 pt-4 pb-3 lg:pr-2.5">
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img src="/icons/nova-mark.svg" alt="" className="h-[30px] w-[30px] lg:h-7 lg:w-7" />
          <p className="text-label text-headline min-w-0 flex-1 font-semibold">Nova</p>
          <IconButton
            bare
            icon={Search}
            label="Rechercher (⌘K)"
            className="hidden lg:flex"
            onClick={() => setSearchOpen(true)}
          />
          <IconButton
            icon={SquarePen}
            label="Nouvelle conversation"
            onClick={newChat}
            className="lg:border-transparent lg:bg-transparent lg:shadow-none lg:[backdrop-filter:none]"
          />
        </div>
        {/* Une seule recherche : tâches, pages, conversations et tickets. */}
        <button
          type="button"
          onClick={() => {
            // Dans le geste même : iOS n'ouvre le clavier qu'ainsi. La recherche reprend l'entrée du tiroir.
            searchOpener.current = drawerReturnRef.current;
            setSearchOpen(true);
            setSidebarOpen(false);
          }}
          className="bg-fill-2 text-label-2 text-body mx-3.5 mb-2 flex h-11 shrink-0 items-center gap-2.5 rounded-full px-3.5 text-left lg:hidden"
        >
          <Search className="h-[18px] w-[18px] shrink-0" aria-hidden />
          Rechercher partout
        </button>

        <nav aria-label="Vues" className="px-2 lg:pb-1">
          {SIDE.map(({ id, label, icon: Icon, badge, phone }) => (
            <button
              key={id}
              type="button"
              onClick={() => setView(id)}
              aria-current={ready && view === id ? 'page' : undefined}
              className={cx(
                'text-label text-body h-11 w-full items-center gap-3 rounded-[13px] px-3 transition-colors lg:flex lg:h-9 lg:text-[14px]',
                // Au téléphone, les autres vues sont dans la barre du bas.
                phone ? 'flex' : 'hidden',
                ready && view === id ? 'bg-white/[0.14]' : 'hover:bg-white/[0.06]'
              )}
            >
              <Icon
                className={cx(
                  'h-[18px] w-[18px] shrink-0',
                  ready && view === id ? 'text-sys-blue' : 'text-label-2'
                )}
                aria-hidden
              />
              <span className="flex-1 text-left">{label}</span>
              {badge}
            </button>
          ))}
        </nav>

        <SidebarConversations
          activeCid={activeCid}
          activity={activity}
          convLoaded={convLoaded}
          convMoreLoading={convMoreLoading}
          convNext={convNext}
          conversations={shownConversations}
          deleteConv={deleteConv}
          loadMoreConversations={loadMoreConversations}
          openConversation={openConversation}
          view={view}
        />

        <SidebarFooter
          machines={machinesLine}
          onMachines={() => leaveDrawer(() => setMachinesOpen(true))}
          onSettings={() => leaveDrawer(() => setSettingsOpen(true))}
          updateCount={updateCount}
        />
      </aside>

      {/* Zone principale */}
      <main
        inert={!isDesktop && sidebarOpen}
        className={cx(
          'relative flex min-w-0 flex-1 flex-col pt-[env(safe-area-inset-top)] lg:pt-0',
          // Mini-lecteur au-dessus des onglets : le bas des listes reste lisible (globals.css).
          view !== 'chat' &&
            (miniShown || flashBottom) &&
            (miniShown && flashBottom ? 'mini-player-on two-bars' : 'mini-player-on'),
          !ready && 'invisible'
        )}
      >
        {flashReq && (
          <FlashPlayer
            request={flashReq}
            onClose={closeFlash}
            onRefresh={refreshFlash}
            slot={view === 'today' ? flashSlot : null}
            onShow={showToday}
            // En bas, elle couvrirait les boutons d'une demande.
            place={flashTop ? 'top' : miniShown ? 'above-mini' : 'bottom'}
            lower={notesRecording !== null && view !== 'notes'}
          />
        )}
        {view === 'today' && (
          <TodayView
            onFlash={flashVoice ? openFlash : undefined}
            flashOpen={flashReq !== null}
            flashSlot={setFlashSlot}
            data={work}
            onOpen={setOpenTicket}
            onShowTickets={showTickets}
            onShowTodo={showTodo}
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
              'flex min-h-0 flex-1 scroll-pt-16 flex-col overflow-y-auto px-4 pb-28 lg:scroll-pt-0 lg:px-7 lg:pt-6 lg:pb-6',
              view !== 'notes' && 'hidden'
            )}
          >
            <div className="mx-auto flex w-full max-w-3xl flex-col lg:max-w-6xl">
              {view === 'notes' && (
                <div className="pt-3 empty:hidden lg:pt-0">
                  <StaleBanner data={work} source="todos" detail="notes indisponibles" />
                </div>
              )}
              <NotesView
                refresh={notesRefresh}
                shown={view === 'notes'}
                onRecording={onNotesRecording}
              />
            </div>
          </div>
        )}
        {notesRecording !== null && view !== 'notes' && (
          <button
            type="button"
            onClick={() => {
              setView('notes');
              window.dispatchEvent(new Event('nova:recorder'));
            }}
            className="hit-44 relative order-first my-1.5 flex h-9 shrink-0 items-center gap-2 self-center rounded-full bg-[#d70015] px-4 text-[13px] font-semibold whitespace-nowrap text-white shadow-lg lg:fixed lg:top-2.5 lg:left-1/2 lg:z-20 lg:-translate-x-1/2"
          >
            <span
              className={cx(
                'h-2 w-2 shrink-0 rounded-full bg-white',
                !notesHalted && 'animate-pulse motion-reduce:animate-none'
              )}
              aria-hidden
            />
            {notesHalted ? 'Enregistrement arrêté' : 'Enregistrement en cours'}
          </button>
        )}
        {view === 'music' && (
          <MusicView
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
          />
        )}

        {/* Le chat reste monté quand on change de vue : une réponse en cours continue de s'écrire. */}
        <div
          ref={threadRef}
          className={cx('relative flex min-h-0 flex-1 flex-col', view !== 'chat' && 'hidden')}
        >
          <>
            {/* Barre du haut, téléphone */}
            <TopBar
              className="lg:hidden"
              title={activeTitle || 'Nova'}
              solid={chatScrolled}
              menuRef={drawerTriggerRef}
              actions={
                <BarActions>
                  {activeCid && (
                    <IconButton
                      bare
                      icon={PanelRight}
                      label="Session"
                      onClick={toggleSession}
                      expanded={sessionSheet}
                    />
                  )}
                  <IconButton
                    bare
                    icon={SquarePen}
                    label="Nouvelle conversation"
                    onClick={newChat}
                  />
                </BarActions>
              }
            />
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
            <ChatThread
              activeCid={activeCid}
              activeRunning={activeRunning}
              answerQuestion={answerQuestion}
              busyService={busyService}
              desk={desk}
              input={input}
              isLive={isLive}
              limitCard={limitCard}
              limitMsgId={limitMsgId}
              localModelMissing={localModelMissing}
              messages={messages}
              onChatScroll={onChatScroll}
              scrollRef={scrollRef}
              sendMessage={sendMessage}
              setDesktopPower={setDesktopPower}
              setInput={setInput}
              setMessages={setMessages}
              status={status}
              streamingHere={streamingHere}
              talking={talk !== null}
              textareaRef={textareaRef}
              added={waitingAdded}
              readLater={
                AGENT_MODE_OF[activity[activeCid ?? '']?.engine ?? '']
                  ? activity[activeCid ?? '']?.engine
                  : undefined
              }
              takeBack={(id) => activeCid && void takeBack(activeCid, id)}
            />
          </>
        </div>

        {/* Mise à jour de Nova prête (téléphone ; sur grand écran, en bas de la barre latérale). Une demande de
            validation, plus pressée, passe devant. */}
        <div ref={panels} className="shrink-0">
          {!pendingConfirm && (
            <UpdateBanner
              available={updateCount > 0}
              className={cx('above-tabs px-4 lg:hidden', aboveTabs(view))}
            />
          )}

          {/* Demande de validation, visible sur toutes les vues (au-dessus de la barre d'onglets) */}
          {!pendingConfirm && floatingQuestion && (
            <div className={cx('above-tabs px-4 lg:px-8 lg:pb-2', aboveTabs(view))}>
              <div
                role="region"
                aria-label="Question de Claude Code"
                className="glass-thick animate-rise mx-auto max-h-[60vh] max-w-3xl overflow-y-auto rounded-[28px] p-4"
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
            <ConfirmPanel
              key={pendingConfirm.id}
              over={settingsOpen || openTicket !== null || covered}
              confirmValues={confirmValues}
              pendingConfirm={pendingConfirm}
              pendingConfirms={pendingConfirms}
              respondConfirm={respondConfirm}
              setConfirmValues={setConfirmValues}
              view={view}
            />
          )}
        </div>

        {/* Zone de saisie, avec le choix du cerveau et des permissions */}
        <Composer
          abortRef={abortRef}
          activeCid={activeCid}
          activity={activity}
          antigravityOn={antigravityOn}
          changeMode={changeMode}
          changePermission={changePermission}
          codexOn={codexOn}
          confirmCritical={confirmCritical}
          continueWith={continueWith}
          copy={copy && copy.cid === activeCid && copy.state === 'open' ? copy : null}
          onCopy={() => {
            if (!(isDesktop ? sessionColumn : sessionSheet)) toggleSession();
          }}
          dictateNow={dictateNow}
          dictationBase={dictationBase}
          endTalk={endTalk}
          geminiOn={geminiOn}
          input={input}
          limitCard={limitCard}
          limitMsgId={limitMsgId}
          mode={mode}
          pendingConfirm={pendingConfirm}
          permMode={permMode}
          privateOn={privateOn}
          profile={profile}
          runCommand={runCommand}
          skills={skills}
          loadSkills={loadSkills}
          sendMessage={sendMessage}
          setDictateNow={setDictateNow}
          setInput={setInput}
          stopConversation={stopConversation}
          stoppingRef={stoppingRef}
          streamCidRef={streamCidRef}
          streaming={streaming}
          streamingHere={streamingHere}
          talk={talk}
          talkCancel={talkCancel}
          talkRef={talkRef}
          talkTurn={talkTurn}
          textareaRef={textareaRef}
          view={view}
        />

        {/* Mini-lecteur Spotify : au-dessus de la barre d'onglets (téléphone), en bas à droite (ordinateur). */}
        {spotifyLinked && view !== 'chat' && view !== 'music' && (
          <div className="fixed inset-x-4 bottom-[calc(max(env(safe-area-inset-bottom),10px)+62px)] z-20 lg:right-6 lg:bottom-6 lg:left-auto lg:w-[360px]">
            <MiniPlayer enabled onOpen={() => setView('music')} onShown={setMiniShown} />
          </div>
        )}
        {/* Barre d'onglets flottante (téléphone) */}
        <TabBar
          TABS={TABS}
          endTalk={endTalk}
          openFromUrl={openFromUrl}
          ready={ready}
          setView={setView}
          talk={talk}
          talkHere={talkHere}
          view={view}
          waiting={Boolean(pendingConfirm || floatingQuestion)}
        />
      </main>

      {view === 'chat' && (
        <SessionPanel
          cid={activeCid}
          mode={mode}
          onCompact={() => void compact()}
          onAsk={(text) => void sendMessage(text)}
          open={isDesktop ? sessionColumn : sessionSheet}
          desktop={isDesktop}
          onClose={isDesktop ? toggleSession : () => setSessionSheet(false)}
          messages={messages}
          live={Boolean(lastMsg && isLive(lastMsg))}
          running={streamingHere || activeRunning}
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

      {skillsOpen && (
        <SkillsSheet
          skills={skills}
          load={loadSkills}
          claudeOn={mode !== 'prive'}
          onUse={(name) => {
            // Le champ peut contenir un message que Nova vient d'y remettre : il suit le nom, il n'est pas effacé. Seul un
            // nom déjà choisi ici, resté tel quel, est remplacé.
            const before = pickedSkill.current;
            pickedSkill.current = `/${name} `;
            setInput((cur) => (cur === before ? `/${name} ` : `/${name} ${cur}`));
            setTimeout(() => textareaRef.current?.focus(), 80);
          }}
          onClose={() => setSkillsOpen(false)}
        />
      )}
      {contextOpen && activeCid && (
        <ContextSheet
          cid={activeCid}
          mode={mode}
          busy={streamingHere || activeRunning}
          onCompact={() => void compact()}
          onClose={() => setContextOpen(false)}
        />
      )}
      {searchOpen && (
        <SearchPalette
          opener={searchOpener.current ?? undefined}
          onClose={() => {
            setSearchOpen(false);
            searchOpener.current = null;
          }}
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
      {machinesOpen && (
        <MachinesSheet
          busyService={busyService}
          claudeOn={claudeOn}
          desk={desk}
          desktopModelAction={desktopModelAction}
          desktopModelBusy={desktopModelBusy}
          geminiOn={geminiOn}
          macOnline={macOnline}
          ollamaManaged={ollamaManaged}
          ollamaOn={ollamaOn}
          onClose={() => setMachinesOpen(false)}
          profile={profile}
          status={status}
          toggleDesktop={toggleDesktop}
          toggleMacService={toggleMacService}
          voiceAll={voiceAll}
          wanted={wanted}
        />
      )}
      <SettingsSheet
        open={settingsOpen}
        onClose={closeSettings}
        page={settingsPage}
        onPage={setSettingsPage}
        groups={[
          {
            title: 'Nova',
            pages: [
              {
                id: 'ai',
                label: 'IA locale',
                icon: Cpu,
                tint: 'bg-sys-purple',
                render: <AiGuideSection open />,
              },
              {
                id: 'mcp',
                label: 'Connecteurs',
                icon: Plug,
                tint: 'bg-sys-orange',
                value: (s) => s.connectors,
                subTitle: connectorName,
                render: (sub, open) => <ConnectorsSection sub={sub} onSub={open} />,
              },
              {
                id: 'devices',
                label: 'Appareils',
                icon: Smartphone,
                tint: 'bg-sys-blue',
                value: (s) => s.devices,
                render: <DevicesSection open />,
              },
            ],
          },
          {
            title: 'Services',
            pages: [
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
                value: (s) => s.spotify && 'Relié',
                render: <SpotifySection open />,
              },
            ],
          },
          {
            title: 'Système',
            pages: [
              {
                id: 'native',
                label: 'Appli Nova Studio',
                icon: AppWindow,
                tint: 'bg-sys-indigo',
                value: () => novaShell()?.version,
                render: <NativeAppSection open />,
              },
              {
                id: 'maintenance',
                label: 'Entretien et mises à jour',
                icon: Wrench,
                tint: 'bg-sys-gray',
                value: ({ news = 0 }) =>
                  news > 0 && (
                    <CountBadge
                      n={news}
                      tone="blue"
                      label={`${news} nouveauté${news > 1 ? 's' : ''}`}
                    />
                  ),
                title: 'Entretien',
                subTitle: (sub) => MAINTENANCE_PAGES[sub] ?? sub,
                render: (sub, open) => <MaintenanceSection sub={sub} onSub={open} />,
              },
            ],
          },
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

      {showShortcuts && (
        <ShortcutsDialog tickets={ticketsOn} onClose={() => setShowShortcuts(false)} />
      )}
    </div>
  );
  return <DrawerContext.Provider value={drawer}>{page}</DrawerContext.Provider>;
}

// Niveau de risque d'une demande de validation, en clair.
