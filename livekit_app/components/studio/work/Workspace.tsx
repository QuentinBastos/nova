'use client';

import { memo, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { flushSync } from 'react-dom';
import {
  Bell,
  BellOff,
  CalendarDays,
  Ellipsis,
  Loader2,
  Plus,
  RefreshCw,
  Search,
  WifiOff,
  X,
} from 'lucide-react';
import { toast } from 'sonner';
import { BarActions, PageHeader } from '../PageHeader';
import { errorText } from '../http';
import { TAILSCALE_ANDROID, canOpenTailscale } from '../offline';
import { useProfile } from '../profile';
import {
  GlassMenu,
  IconButton,
  MenuItem,
  MenuLabel,
  MenuSeparator,
  Segmented,
  cx,
  useCovers,
  useSheetDrag,
} from '../ui';
import { Board } from './Board';
import { TodoRail } from './TodoRail';
import {
  type TicketCard,
  type TicketFull,
  type TicketStatus,
  type WorkData,
  call,
  fold,
  ticketBlocked,
  ticketRunning,
  todoBucket,
} from './api';
import { usePushNotifications } from './push';
import { whenRead } from './when';

// Les deux vues du travail (tickets et todo), chacune son entrée dans le menu de gauche :
// Tickets (kanban des GitHub Issues) et Todo (tâches et rappels du Mac). La fiche d'un ticket
// s'ouvre par-dessus (TicketSheet, montée par le Studio pour être ouvrable depuis le chat aussi).

const KINDS = [
  { id: '', label: 'Tout' },
  { id: 'bug', label: 'Bugs' },
  { id: 'enhancement', label: 'Fonctions' },
  { id: 'plan', label: 'Plans' },
];

// Raccourci « N » : la vue Tickets peut ne pas être montée quand on le demande. La demande attend
// qu'elle le soit (montage), ou arrive par l'événement si elle l'est déjà.
let pendingNewTicket = false;
const NEW_TICKET_EVENT = 'nova:new-ticket';
export function requestNewTicket() {
  pendingNewTicket = true;
  window.dispatchEvent(new Event(NEW_TICKET_EVENT));
}
// Raccourci « / » : même attente ; au téléphone le champ est fermé, il s'ouvre d'abord.
let pendingSearch = false;
const SEARCH_EVENT = 'nova:ticket-search';
export function requestTicketSearch() {
  pendingSearch = true;
  window.dispatchEvent(new Event(SEARCH_EVENT));
}

/**
 * Nova ne répond plus mais des données sont à l'écran : on le dit, avec l'heure de ces données,
 * au lieu de les montrer comme fraîches. Rien quand tout va bien ou quand rien n'est encore chargé.
 */
export function StaleBanner({
  data,
  source,
  detail,
}: {
  data: WorkData;
  /** Ce que la vue montre : les tickets (GitHub), la todo (le Mac) ou les deux. */
  source: 'board' | 'todos' | 'both';
  /** Vue sans données gardées sur l'appareil (chat, notes) : ce texte, au lieu de la date des données. */
  detail?: string;
}) {
  const [busy, setBusy] = useState(false);
  const todosDown = source !== 'board' && Boolean(data.todosError && (data.todos || detail));
  const boardDown = source !== 'todos' && Boolean(data.error && data.board);
  if (!todosDown && !boardDown) return null;
  // La todo ne répond pas, ou le tableau échoue faute de réponse de Nova : c'est le Mac (ou le réseau)
  // qui manque. Sinon, seul GitHub refuse (quota, panne) et Nova répond : on ne parle pas de connexion.
  const offline = todosDown || (boardDown && data.boardOffline);
  const title = offline ? 'Hors connexion' : 'GitHub indisponible';
  const at = todosDown ? data.todosAt : data.boardAt;
  const what = todosDown ? 'données' : 'tickets';
  return (
    <div role="status" className="cell rounded-card mb-3 flex items-center gap-3 px-4 py-2.5">
      <WifiOff className="text-sys-orange h-4 w-4 shrink-0" aria-hidden />
      <p className="text-footnote text-label-2 min-w-0 flex-1">
        <span className="text-label font-medium">{title}</span>
        {detail ? ` · ${detail}` : at ? ` · ${what} de ${whenRead(at)}` : ''}
      </p>
      {offline && canOpenTailscale() && (
        <a
          href={TAILSCALE_ANDROID}
          className="text-sys-blue text-footnote hit-44 relative shrink-0 font-semibold"
        >
          Tailscale
        </a>
      )}
      <button
        type="button"
        disabled={busy}
        onClick={async () => {
          setBusy(true);
          await data.reload();
          setBusy(false);
        }}
        className="text-sys-blue text-footnote hit-44 relative shrink-0 font-semibold disabled:opacity-50"
      >
        {busy ? 'Essai…' : 'Réessayer'}
      </button>
    </div>
  );
}

function TicketsViewInner({
  data,
  onOpen,
  onAsk,
  working,
  liveCids,
  onResume,
  onOpenConversation,
}: {
  data: WorkData;
  /** Tickets sur lesquels une session Claude travaille en ce moment. */
  working?: ReadonlySet<number>;
  liveCids?: ReadonlyMap<number, string>;
  onResume?: (conversationId: string, ticket: number) => void;
  onOpenConversation?: (conversationId: string) => void;
  onOpen: (n: number) => void;
  /** « Confier à Claude » depuis le menu d'une carte : envoie la consigne au chat. */
  onAsk?: (prompt: string, ticket?: number) => void;
}) {
  const { board, setBoard, error, reload, write } = data;
  const profile = useProfile();
  const [q, setQ] = useState('');
  const [kind, setKind] = useState('');
  const [creating, setCreating] = useState(false);
  useEffect(() => {
    const take = () => {
      if (!pendingNewTicket) return;
      pendingNewTicket = false;
      setCreating(true);
    };
    take();
    window.addEventListener(NEW_TICKET_EVENT, take);
    return () => window.removeEventListener(NEW_TICKET_EVENT, take);
  }, []);
  // Recherche : derrière la loupe au téléphone, toujours là sur grand écran.
  const [searching, setSearching] = useState(false);
  const searchRef = useRef<HTMLInputElement | null>(null);
  const openSearch = useCallback(() => {
    // Rendu tout de suite : iOS n'ouvre le clavier que si le champ prend le focus dans le geste même.
    flushSync(() => setSearching(true));
    searchRef.current?.focus();
  }, []);
  const closeSearch = () => {
    setSearching(false);
    setQ('');
  };
  useEffect(() => {
    const take = () => {
      if (!pendingSearch) return;
      pendingSearch = false;
      openSearch();
    };
    // Hors de l'effet de montage : flushSync y est refusé.
    const raf = requestAnimationFrame(take);
    window.addEventListener(SEARCH_EVENT, take);
    return () => {
      cancelAnimationFrame(raf);
      window.removeEventListener(SEARCH_EVENT, take);
    };
  }, [openSearch]);
  const [spin, setSpin] = useState(false);
  const refresh = async () => {
    setSpin(true);
    await reload();
    setSpin(false);
  };
  // Le tableau ne garde que 14 jours de tickets fermés : une recherche va aussi chercher les plus
  // anciens sur GitHub (par numéro ou par texte), après une courte pause de frappe.
  const [older, setOlder] = useState<{ number: number; title: string }[]>([]);
  const known = useMemo(() => (board ?? []).map((t) => t.number).join(','), [board]);
  useEffect(() => {
    const needle = q.trim().replace('#', '');
    const onBoard = new Set(known.split(',').filter(Boolean).map(Number));
    const numeric = /^\d+$/.test(needle);
    if ((numeric && onBoard.has(Number(needle))) || (!numeric && needle.length < 3)) {
      setOlder([]);
      return;
    }
    let stale = false;
    const timer = setTimeout(async () => {
      try {
        const found = numeric
          ? [await call<TicketFull>(`/tickets/${needle}`)]
          : await call<TicketCard[]>(`/tickets?state=closed&search=${encodeURIComponent(needle)}`);
        if (!stale) setOlder(found.filter((f) => !onBoard.has(f.number)).slice(0, 6));
      } catch {
        if (!stale) setOlder([]);
      }
    }, 450);
    return () => {
      stale = true;
      clearTimeout(timer);
    };
  }, [q, known]);

  const rows = useMemo(() => {
    const needle = fold(q.trim()).replace('#', '');
    return (board ?? []).filter(
      (t) =>
        (!kind || t.labels.includes(kind)) &&
        (!needle || fold(t.title).includes(needle) || String(t.number) === needle)
    );
  }, [board, q, kind]);

  const move = async (n: number, status: TicketStatus) => {
    setBoard((prev) => prev?.map((t) => (t.number === n ? { ...t, status } : t)) ?? prev);
    try {
      await write(() =>
        call(`/tickets/${n}`, { method: 'PATCH', body: JSON.stringify({ status }) })
      );
    } catch (e) {
      toast.error(`#${n} non déplacé : ${(e as Error).message}`);
    }
    void reload();
  };

  // Un ticket en cours qui attend un autre ticket compte parmi les bloqués, pas deux fois (règle commune, rules.ts).
  const running = board?.filter(ticketRunning).length ?? 0;
  const blocked = board?.filter(ticketBlocked).length ?? 0;

  return (
    <div className="flex min-h-0 flex-1 scroll-pt-16 scroll-pb-28 flex-col overflow-y-auto px-4 lg:scroll-p-0 lg:overflow-visible lg:px-7 lg:pt-6">
      {/* Téléphone : toute la page défile, le grand titre se réduit dans la barre. Grand écran : ce sont les colonnes. */}
      <div className="flex w-full flex-col lg:min-h-0 lg:flex-1">
        <PageHeader
          title="Tickets"
          subtitle={
            board ? (
              <>
                {/* Téléphone : le nom du dépôt tombe, « 1 en cours, 1 bloqué » tient sur une ligne. */}
                {profile.tickets_label && (
                  <span className="hidden sm:inline">{profile.tickets_label} · </span>
                )}
                <span className="whitespace-nowrap">
                  {running} en cours
                  {blocked > 0 && `, ${blocked} bloqué${blocked > 1 ? 's' : ''}`}
                </span>
              </>
            ) : (
              profile.tickets_label
            )
          }
          actions={
            <BarActions>
              <IconButton
                bare
                icon={Search}
                label="Chercher un ticket"
                pressed={searching}
                className="lg:hidden"
                onClick={() => (searching ? closeSearch() : openSearch())}
              />
              <IconButton
                bare
                icon={RefreshCw}
                label="Actualiser"
                spin={spin}
                className="hidden lg:flex"
                onClick={() => void refresh()}
              />
              <IconButton
                bare
                icon={Plus}
                label="Nouveau ticket"
                onClick={() => setCreating(true)}
              />
            </BarActions>
          }
        />
        <StaleBanner data={data} source="board" />

        <div className="flex shrink-0 flex-col gap-3 pb-6 lg:flex-row lg:items-center lg:pb-4">
          <label
            className={cx(
              'bg-fill-3 focus-within:ring-sys-blue/60 h-11 min-w-0 items-center gap-2 rounded-full px-3.5 focus-within:ring-2 lg:flex lg:h-9 lg:w-72',
              searching ? 'flex' : 'hidden'
            )}
          >
            <Search className="text-label-3 h-4 w-4 shrink-0" aria-hidden />
            <input
              ref={searchRef}
              type="search"
              aria-label="Rechercher un ticket"
              value={q}
              onChange={(e) => setQ(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Escape') closeSearch();
              }}
              placeholder="Chercher un ticket, #123…"
              className="placeholder:text-label-3 min-w-0 flex-1 appearance-none bg-transparent text-[16px] outline-none lg:text-[13px] [&::-webkit-search-cancel-button]:hidden"
            />
            {q && (
              <button
                type="button"
                onClick={() => {
                  setQ('');
                  // Le bouton disparaît avec le texte : le focus revient au champ.
                  searchRef.current?.focus();
                }}
                aria-label="Effacer"
                className="bg-fill hit-44 relative flex h-5 w-5 items-center justify-center rounded-full"
              >
                <X className="h-3 w-3" />
              </button>
            )}
          </label>
          <Segmented
            label="Type de ticket"
            value={kind}
            onChange={setKind}
            options={KINDS}
            stretch
            className="lg:w-auto"
          />
        </div>

        {q.trim() && older.length > 0 && (
          <div className="text-footnote mb-3 flex flex-wrap items-center gap-2">
            <span className="text-label-2">Fermés depuis plus de 14 jours :</span>
            {older.map((o) => (
              <button
                key={o.number}
                type="button"
                onClick={() => onOpen(o.number)}
                className="bg-fill-3 hover:bg-fill-2 text-label hit-44 relative flex h-7 max-w-[260px] items-center gap-1.5 rounded-full px-2.5"
              >
                <span className="text-label-2 tabular-nums">#{o.number}</span>
                <span className="truncate">{o.title}</span>
              </button>
            ))}
          </div>
        )}

        <div className="board-page lg:min-h-0 lg:flex-1 lg:pb-5">
          {error && !board ? (
            <p className="text-sys-red text-subhead mt-16 text-center">
              {data.boardOffline ? 'Hors connexion' : 'GitHub injoignable'} : {error}
            </p>
          ) : !board ? (
            <Loader2 className="text-label-3 mx-auto mt-16 h-6 w-6 animate-spin" />
          ) : (
            <Board
              rows={rows}
              onOpen={onOpen}
              onMove={(n, s) => void move(n, s)}
              onAsk={onAsk}
              working={working}
              liveCids={liveCids}
              onResume={onResume}
              onOpenConversation={onOpenConversation}
              filtered={Boolean(q.trim() || kind)}
              footer={
                <button
                  type="button"
                  disabled={spin}
                  onClick={() => void refresh()}
                  className="text-sys-blue text-subhead mx-auto flex min-h-11 items-center px-4 disabled:opacity-50"
                >
                  {spin ? 'Actualisation…' : 'Actualiser'}
                </button>
              }
            />
          )}
        </div>
      </div>

      {creating && (
        <TicketCreate
          onDone={(n) => {
            setCreating(false);
            void reload();
            if (n) onOpen(n);
          }}
        />
      )}
    </div>
  );
}

const TODO_MODE_KEY = 'nova.todo.mode';

function TodoViewInner({ data, onOpen }: { data: WorkData; onOpen: (n: number) => void }) {
  const todos = data.todos ?? [];
  const late = todos.filter((t) => todoBucket(t) === 'retard').length;
  const today = todos.filter((t) => todoBucket(t) === 'aujourdhui').length;
  // Liste (à cocher) ou agenda (les quatorze prochains jours) ; le choix reste sur cet appareil.
  const [mode, setModeState] = useState<'liste' | 'agenda'>('liste');
  useEffect(() => {
    // Lu après le premier rendu (celui du serveur n'a pas le stockage de l'appareil).
    if (localStorage.getItem(TODO_MODE_KEY) === 'agenda') setModeState('agenda');
  }, []);
  const setMode = (m: 'liste' | 'agenda') => {
    setModeState(m);
    try {
      localStorage.setItem(TODO_MODE_KEY, m);
    } catch {
      /* stockage indisponible : le choix ne dure que le temps de la page */
    }
  };
  // Projet affiché (vide : tous). Il se choisit dans le menu, et se lit sous le titre tant qu'il filtre.
  const projects = [...new Set(todos.map((t) => t.project))].sort();
  const [picked, setPicked] = useState('');
  const project = projects.includes(picked) ? picked : '';
  const push = usePushSwitch();
  const agenda = mode === 'agenda';
  return (
    <div className="flex min-h-0 flex-1 scroll-pt-16 scroll-pb-48 flex-col overflow-y-auto px-4 lg:scroll-p-0 lg:px-7 lg:pt-6">
      {/* Colonne qui grandit avec son contenu : c'est le conteneur au-dessus qui défile, et la marge
          du bas passe sous la barre d'onglets du téléphone au lieu d'être coupée. */}
      <div className="mx-auto flex w-full max-w-3xl flex-col">
        <PageHeader
          title="Todo"
          subtitle={
            <>
              {today > 0 ? `${today} aujourd'hui` : "Rien pour aujourd'hui"}
              {late > 0 && `, ${late} en retard`}
            </>
          }
          actions={
            <BarActions>
              <IconButton
                bare
                icon={CalendarDays}
                label="Agenda"
                pressed={agenda}
                onClick={() => setMode(agenda ? 'liste' : 'agenda')}
              />
              {(projects.length > 1 || push) && (
                <GlassMenu
                  align="end"
                  label="Projets et notifications"
                  className="max-h-[calc(100dvh-9.5rem)] w-64 overflow-y-auto overscroll-contain"
                  trigger={(open, toggle) => (
                    <IconButton
                      bare
                      icon={Ellipsis}
                      label="Projets et notifications"
                      popup="menu"
                      expanded={open}
                      onClick={toggle}
                    />
                  )}
                >
                  {(close) => (
                    <>
                      {projects.length > 1 && (
                        <>
                          <MenuLabel>Projet</MenuLabel>
                          {['', ...projects].map((p) => (
                            <MenuItem
                              key={p}
                              label={p || 'Tous'}
                              checked={project === p}
                              onClick={() => {
                                setPicked(p);
                                close();
                              }}
                            />
                          ))}
                        </>
                      )}
                      {projects.length > 1 && push && <MenuSeparator />}
                      {push && (
                        <MenuItem
                          action
                          icon={push.on ? Bell : BellOff}
                          label="Notifications"
                          aside={push.text}
                          title={push.title}
                          onClick={() => {
                            close();
                            void push.toggle();
                          }}
                        />
                      )}
                    </>
                  )}
                </GlassMenu>
              )}
            </BarActions>
          }
        />
        <StaleBanner data={data} source="todos" />
        {project && (
          <button
            type="button"
            onClick={() => setPicked('')}
            aria-label={`Projet ${project}. Toucher pour tout afficher`}
            className="bg-fill-2 text-label text-footnote hit-44 relative mb-4 flex h-[34px] w-fit items-center gap-1.5 rounded-full px-3 font-medium"
          >
            {project}
            <X className="text-label-2 h-3.5 w-3.5" aria-hidden />
          </button>
        )}
        <div className="todo-page lg:pb-8">
          <TodoRail data={data} onOpenTicket={onOpen} mode={mode} project={project} />
        </div>
      </div>
    </div>
  );
}

/** Notifications des rappels sur cet appareil (le téléphone, le navigateur de la machine maison) : leur état et de quoi
 *  les activer ou les couper. null : ce navigateur n'en est pas capable. */
function usePushSwitch() {
  const { state, enable, disable } = usePushNotifications();
  if (state === 'unsupported') return null;
  const on = state === 'on';
  const toggle = async () => {
    if (state === 'busy') return;
    if (state === 'denied') {
      // Bloquées : le navigateur ne redemandera pas, il faut passer par ses réglages.
      toast(
        'Notifications bloquées pour ce site : autorise-les dans les réglages du navigateur, puis recharge la page.'
      );
      return;
    }
    try {
      if (on) {
        await disable();
        toast('Notifications coupées sur cet appareil');
      } else if (await enable()) {
        toast.success('Les rappels arriveront sur cet appareil');
      }
    } catch (e) {
      // Refus du service de notifications du navigateur (DOMException en anglais : « Registration
      // failed - push service error », Brave ou navigateur sans les services Google) : dit en français.
      toast.error(
        `Activation impossible : ${
          e instanceof DOMException
            ? 'le navigateur n’a pas pu s’abonner aux notifications'
            : errorText(e)
        }`
      );
    }
  };
  return {
    on,
    toggle,
    text: state === 'busy' ? '…' : state === 'denied' ? 'Bloquées' : on ? 'Activées' : 'Coupées',
    title:
      state === 'denied'
        ? 'Notifications bloquées dans les réglages du navigateur pour ce site'
        : on
          ? 'Couper les notifications sur cet appareil'
          : 'Recevoir les rappels en notification sur cet appareil',
  };
}

function TicketCreate({ onDone }: { onDone: (n?: number) => void }) {
  const [title, setTitle] = useState('');
  const [body, setBody] = useState('');
  const [steps, setSteps] = useState('');
  const [kind, setKind] = useState<'' | 'bug' | 'enhancement' | 'plan'>('');
  const [parent, setParent] = useState('');
  const [busy, setBusy] = useState(false);
  const formRef = useRef<HTMLFormElement | null>(null);
  useCovers();
  // Échap ferme aussi quand le focus est sorti des champs (clic dans une zone vide de la feuille).
  // Fermer sans créer (Échap, voile touché par erreur) : on demande avant de perdre ce qui est écrit.
  const dirty = [title, body, steps, parent].some((x) => x.trim() !== '');
  const dirtyRef = useRef(dirty);
  dirtyRef.current = dirty;
  // Retour (navigateur, geste d'Android) : une entrée d'historique pour le formulaire, comme la fiche d'un ticket.
  // Le Retour ferme le formulaire (en demandant s'il y a du texte) au lieu de changer de vue et tout perdre.
  const ownsEntry = () => (window.history.state as { ticketCreate?: boolean } | null)?.ticketCreate;
  const leaving = useRef(false);
  const closeThen = useCallback((next: () => void) => {
    if (!ownsEntry()) return next();
    leaving.current = true;
    const fallback = setTimeout(go, 300);
    function go() {
      clearTimeout(fallback);
      window.removeEventListener('popstate', go);
      next();
    }
    window.addEventListener('popstate', go);
    window.history.back();
  }, []);
  const cancel = () => {
    if (!dirty || window.confirm('Abandonner ce nouveau ticket ?')) closeThen(() => onDone());
    // Gardé : tirée vers le bas, la feuille reprend sa place.
    else if (formRef.current) formRef.current.style.transform = '';
  };
  const cancelRef = useRef(cancel);
  cancelRef.current = cancel;
  const drag = useSheetDrag(formRef, cancel);
  const onDoneRef = useRef(onDone);
  onDoneRef.current = onDone;
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !e.defaultPrevented) cancelRef.current();
    };
    window.addEventListener('keydown', onKey);
    if (!ownsEntry()) window.history.pushState({ ...window.history.state, ticketCreate: true }, '');
    const onPop = () => {
      if (leaving.current || ownsEntry()) return;
      if (dirtyRef.current && !window.confirm('Abandonner ce nouveau ticket ?')) {
        window.history.pushState({ ...window.history.state, ticketCreate: true }, '');
        return;
      }
      leaving.current = true;
      onDoneRef.current();
    };
    window.addEventListener('popstate', onPop);
    return () => {
      window.removeEventListener('keydown', onKey);
      window.removeEventListener('popstate', onPop);
    };
  }, []);

  const submit = async () => {
    if (!title.trim()) return;
    // « abc » ou « 12b » : refusé au lieu de créer un ticket sans parent sans rien dire.
    if (parent.trim() && !/^#?\s*\d+$/.test(parent.trim())) {
      toast.error('Numéro du ticket parent invalide : écris par exemple 12 ou #12');
      return;
    }
    setBusy(true);
    try {
      const t = await call<TicketFull & { warning?: string }>('/tickets', {
        method: 'POST',
        body: JSON.stringify({
          title,
          body,
          steps: steps
            .split('\n')
            .map((s) => s.trim())
            .filter(Boolean),
          labels: kind ? [kind] : [],
          parent: Number(parent.replace(/[#\s]/g, '')) || null,
        }),
      });
      // Créé mais pas rattaché au parent (lien refusé par GitHub) : le ticket existe, on le dit sans erreur
      // (un nouvel essai ferait un doublon).
      if (t.warning) toast.warning(t.warning, { duration: 10000 });
      else toast.success(`Ticket #${t.number} créé`);
      closeThen(() => onDone(t.number));
    } catch (e) {
      toast.error(`Création impossible : ${(e as Error).message}`);
      setBusy(false);
    }
  };

  const field =
    'bg-fill-3 w-full rounded-[14px] px-3.5 py-2.5 text-[16px] outline-none placeholder:text-label-3 focus:ring-2 focus:ring-sys-blue/60 lg:text-[13px]';

  return (
    <div
      className="animate-fade fixed inset-0 z-50 flex items-end justify-center lg:items-center"
      role="dialog"
      aria-modal
      aria-labelledby="ticket-create-title"
      onKeyDown={(e) => {
        // Tab tourne dans le formulaire : le focus ne part pas sur la barre latérale derrière.
        if (e.key === 'Tab') {
          const items = Array.from(
            e.currentTarget.querySelectorAll<HTMLElement>(
              'form input, form textarea, form select, form button:not([disabled])'
            )
          );
          if (!items.length) return;
          const i = items.indexOf(document.activeElement as HTMLElement);
          const next = e.shiftKey ? (i <= 0 ? items.length - 1 : i - 1) : (i + 1) % items.length;
          e.preventDefault();
          items[next]?.focus();
        }
      }}
    >
      <button
        tabIndex={-1}
        className="absolute inset-0 bg-black/60"
        onClick={cancel}
        aria-label="Fermer"
      />
      <form
        ref={formRef}
        onSubmit={(e) => {
          e.preventDefault();
          void submit();
        }}
        className="glass-thick animate-sheet-up lg:animate-rise relative max-h-[92dvh] w-full max-w-lg space-y-3 overflow-y-auto overscroll-contain rounded-t-[28px] px-4 pb-[max(1.25rem,env(safe-area-inset-bottom))] lg:rounded-[28px]"
      >
        <div {...drag} className="touch-none lg:touch-auto">
          <div aria-hidden className="bg-fill mx-auto mt-2 h-[5px] w-9 rounded-full lg:hidden" />
          <div className="grid grid-cols-[40px_minmax(0,1fr)_40px] items-center gap-2 pt-2 lg:pt-3">
            <span />
            <h2
              id="ticket-create-title"
              className="text-label text-headline lg:text-subhead truncate text-center font-semibold"
            >
              Nouveau ticket
            </h2>
            <button
              type="button"
              onClick={cancel}
              aria-label="Fermer"
              className="glass glass-press text-label hit-44 relative flex h-10 w-10 items-center justify-center justify-self-end rounded-full lg:h-9 lg:w-9"
            >
              <X className="h-[18px] w-[18px]" aria-hidden />
            </button>
          </div>
        </div>
        <input
          autoFocus
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          placeholder="Titre"
          aria-label="Titre du ticket"
          className={field}
        />
        <div className="flex flex-wrap items-center gap-2">
          <Segmented
            label="Type de ticket"
            value={kind}
            onChange={setKind}
            size="sm"
            options={[
              { id: '', label: 'Tâche' },
              { id: 'bug', label: 'Bug' },
              { id: 'enhancement', label: 'Fonction' },
              { id: 'plan', label: 'Plan' },
            ]}
          />
          <label className="text-label-2 ml-auto flex items-center gap-1.5 text-[13px]">
            Partie de #
            <input
              value={parent}
              onChange={(e) => setParent(e.target.value)}
              aria-label="Partie du ticket numéro"
              inputMode="numeric"
              className="bg-fill-3 text-label focus:ring-sys-blue/60 h-8 w-16 rounded-full px-3 text-[16px] outline-none focus:ring-2 lg:text-[13px]"
            />
          </label>
        </div>
        <textarea
          value={body}
          onChange={(e) => setBody(e.target.value)}
          rows={4}
          placeholder="Contexte, critères de fin…"
          aria-label="Contexte et critères de fin"
          className={field + ' resize-none'}
        />
        <textarea
          value={steps}
          onChange={(e) => setSteps(e.target.value)}
          rows={4}
          placeholder="Étapes du plan, une par ligne (facultatif)"
          aria-label="Étapes du plan, une par ligne"
          className={field + ' resize-none'}
        />
        <button
          type="submit"
          disabled={busy || !title.trim()}
          className="btn-tint text-headline flex h-[50px] w-full items-center justify-center gap-2 rounded-full font-semibold lg:h-10 lg:text-[15px]"
        >
          {busy && <Loader2 className="h-4 w-4 animate-spin" />}
          Créer le ticket
        </button>
      </form>
    </div>
  );
}

/** Mémoïsée : ne se redessine pas à chaque morceau de réponse du chat. */
export const TicketsView = memo(TicketsViewInner);

/** Mémoïsée : ne se redessine pas à chaque morceau de réponse du chat. */
export const TodoView = memo(TodoViewInner);
