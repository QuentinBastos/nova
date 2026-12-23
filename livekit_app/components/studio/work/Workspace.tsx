'use client';

import { memo, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Bell,
  BellOff,
  ChevronRight,
  ListFilter,
  Loader2,
  Lock,
  Plus,
  RefreshCw,
  Search,
  WifiOff,
  X,
} from 'lucide-react';
import { toast } from 'sonner';
import { errorText } from '../http';
import { TAILSCALE_ANDROID, canOpenTailscale } from '../offline';
import { useProfile } from '../profile';
import { GlassMenu, IconButton, MenuItem, Segmented, cx } from '../ui';
import { AgendaView } from './AgendaView';
import { Board, Progress } from './Board';
import { TodoRail } from './TodoRail';
import {
  STATUS_META,
  type TicketCard,
  type TicketFull,
  type TicketStatus,
  type WorkData,
  call,
  compareTodoWhen,
  fold,
  requestTodoFocus,
  ticketBlocked,
  ticketRunning,
  todoBucket,
  todoWhenLabel,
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

/** Grand titre d'iOS, avec un sous-titre et des actions à droite. */
// Raccourci « N » : la vue Tickets peut ne pas être montée quand on le demande. La demande attend
// qu'elle le soit (montage), ou arrive par l'événement si elle l'est déjà.
let pendingNewTicket = false;
const NEW_TICKET_EVENT = 'nova:new-ticket';
export function requestNewTicket() {
  pendingNewTicket = true;
  window.dispatchEvent(new Event(NEW_TICKET_EVENT));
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

export function PageHeader({
  title,
  subtitle,
  actions,
}: {
  title: string;
  subtitle?: React.ReactNode;
  actions?: React.ReactNode;
}) {
  return (
    <div className="flex items-end gap-3 pb-4">
      <div className="min-w-0 flex-1">
        <h1 className="text-label text-large lg:text-title1 font-bold tracking-tight">{title}</h1>
        {subtitle && (
          <p className="text-label-2 text-subhead lg:text-footnote mt-0.5">{subtitle}</p>
        )}
      </div>
      {actions && <div className="flex shrink-0 items-center gap-2">{actions}</div>}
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
  const [spin, setSpin] = useState(false);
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
    <div className="flex min-h-0 flex-1 flex-col px-4 pt-4 lg:px-7 lg:pt-6">
      <PageHeader
        title="Tickets"
        subtitle={
          board ? (
            <>
              {/* Téléphone : le nom du dépôt tombe, « 1 en cours · 1 bloqué » tient sur une ligne. */}
              {profile.tickets_label && (
                <span className="hidden sm:inline">{profile.tickets_label} · </span>
              )}
              <span className="whitespace-nowrap">{running} en cours</span>
              {blocked > 0 && (
                <span className="text-sys-red whitespace-nowrap">
                  {' '}
                  · {blocked} bloqué{blocked > 1 ? 's' : ''}
                </span>
              )}
            </>
          ) : (
            profile.tickets_label
          )
        }
        actions={
          <>
            <IconButton
              icon={RefreshCw}
              label="Actualiser"
              spin={spin}
              onClick={async () => {
                setSpin(true);
                await reload();
                setSpin(false);
              }}
            />
            <button
              type="button"
              onClick={() => setCreating(true)}
              className="btn-tint flex h-9 items-center gap-1.5 rounded-full pr-4 pl-3 text-[14px] font-semibold lg:text-[13px]"
            >
              <Plus className="h-4 w-4" />
              Ticket
            </button>
          </>
        }
      />
      <StaleBanner data={data} source="board" />

      <div className="flex shrink-0 flex-col gap-2.5 pb-4 sm:flex-row sm:items-center">
        <div className="flex items-center gap-2">
          <label className="glass focus-within:ring-sys-blue/60 flex h-11 min-w-0 flex-1 items-center gap-2 rounded-full px-3.5 focus-within:ring-2 sm:w-72 sm:flex-none lg:h-9">
            <Search className="text-label-3 h-4 w-4 shrink-0" />
            <input
              type="search"
              aria-label="Rechercher un ticket"
              value={q}
              onChange={(e) => setQ(e.target.value)}
              placeholder="Chercher un ticket, #123…"
              className="placeholder:text-label-3 min-w-0 flex-1 appearance-none bg-transparent text-[16px] outline-none lg:text-[13px] [&::-webkit-search-cancel-button]:hidden"
            />
            {q && (
              <button
                type="button"
                onClick={(e) => {
                  setQ('');
                  // Le bouton disparaît avec le texte : le focus revient au champ.
                  (
                    e.currentTarget.parentElement?.querySelector('input') as HTMLInputElement | null
                  )?.focus();
                }}
                aria-label="Effacer"
                className="bg-fill flex h-5 w-5 items-center justify-center rounded-full"
              >
                <X className="h-3 w-3" />
              </button>
            )}
          </label>
          <div className="sm:hidden">
            <GlassMenu
              align="end"
              trigger={(open, toggle) => (
                <button
                  onClick={toggle}
                  type="button"
                  aria-expanded={open}
                  aria-haspopup="menu"
                  aria-label="Filtrer par type"
                  className={cx(
                    'glass flex h-10 w-10 shrink-0 items-center justify-center rounded-full',
                    kind ? 'text-sys-blue' : 'text-label-2'
                  )}
                >
                  <ListFilter className="h-[18px] w-[18px]" />
                </button>
              )}
            >
              {(close) =>
                KINDS.map((k) => (
                  <MenuItem
                    key={k.id || 'all'}
                    label={k.label}
                    checked={kind === k.id}
                    onClick={() => {
                      setKind(k.id);
                      close();
                    }}
                  />
                ))
              }
            </GlassMenu>
          </div>
        </div>
        <div className="hidden sm:block">
          <Segmented
            label="Type de ticket"
            value={kind}
            onChange={setKind}
            options={KINDS}
            size="sm"
          />
        </div>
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

      <div className="min-h-0 flex-1 lg:pb-5">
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
          />
        )}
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
  // Liste (à cocher, modifier) ou agenda (les quatorze prochains jours) ; le choix reste sur cet appareil.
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
  return (
    <div className="flex min-h-0 flex-1 flex-col overflow-y-auto px-4 pt-4 lg:px-7 lg:pt-6">
      {/* Colonne qui grandit avec son contenu : c'est le conteneur au-dessus qui défile, et la marge
          du bas passe sous la barre d'onglets du téléphone au lieu d'être coupée. */}
      <div className="mx-auto flex w-full max-w-3xl flex-col">
        <PageHeader
          title="Todo"
          subtitle={
            <>
              {today > 0 ? `${today} aujourd'hui` : "Rien pour aujourd'hui"}
              {late > 0 && <span className="text-sys-red"> · {late} en retard</span>}
            </>
          }
          actions={<PushToggle />}
        />
        <StaleBanner data={data} source="todos" />
        <div
          role="radiogroup"
          aria-label="Affichage de la Todo"
          className="bg-fill-3 mb-3 flex w-fit gap-0.5 rounded-full p-0.5"
        >
          {(['liste', 'agenda'] as const).map((m) => (
            <button
              key={m}
              type="button"
              role="radio"
              aria-checked={mode === m}
              onClick={() => setMode(m)}
              className={cx(
                'text-footnote h-8 rounded-full px-3.5 font-semibold transition-colors',
                mode === m ? 'bg-fill text-label shadow-sm' : 'text-label-2'
              )}
            >
              {m === 'liste' ? 'Liste' : 'Agenda'}
            </button>
          ))}
        </div>
        <div className="pb-28 lg:pb-8">
          {mode === 'liste' ? (
            <TodoRail data={data} onOpenTicket={onOpen} />
          ) : (
            <AgendaView
              todos={todos}
              onOpen={(id) => {
                requestTodoFocus(id);
                setMode('liste');
              }}
            />
          )}
        </div>
      </div>
    </div>
  );
}

/** Active les notifications des rappels sur cet appareil (le téléphone, le navigateur de la machine maison). */
function PushToggle() {
  const { state, enable, disable } = usePushNotifications();
  if (state === 'unsupported') return null;
  const on = state === 'on';
  return (
    <span className="flex items-center gap-1.5">
      <button
        disabled={state === 'busy'}
        onClick={async () => {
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
        }}
        title={
          state === 'denied'
            ? 'Notifications bloquées dans les réglages du navigateur pour ce site'
            : on
              ? 'Couper les notifications sur cet appareil'
              : 'Recevoir les rappels en notification sur cet appareil'
        }
        className={cx(
          'glass glass-press hit-44 relative flex h-9 items-center gap-1.5 rounded-full px-3.5 text-[14px] font-medium disabled:opacity-50 lg:text-[13px]',
          on ? 'text-sys-orange' : 'text-label-2'
        )}
      >
        {state === 'busy' ? (
          <Loader2 className="h-4 w-4 animate-spin" aria-hidden />
        ) : on ? (
          <Bell className="h-4 w-4" />
        ) : (
          <BellOff className="h-4 w-4" />
        )}
        {state === 'denied' ? 'Notifs bloquées' : on ? 'Notifs activées' : 'Notifs'}
      </button>
    </span>
  );
}

function TicketCreate({ onDone }: { onDone: (n?: number) => void }) {
  const [title, setTitle] = useState('');
  const [body, setBody] = useState('');
  const [steps, setSteps] = useState('');
  const [kind, setKind] = useState<'' | 'bug' | 'enhancement' | 'plan'>('');
  const [parent, setParent] = useState('');
  const [busy, setBusy] = useState(false);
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
  };
  const cancelRef = useRef(cancel);
  cancelRef.current = cancel;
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
      className="fixed inset-0 z-50 flex items-end justify-center sm:items-center"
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
        className="absolute inset-0 bg-black/50 backdrop-blur-[2px]"
        onClick={cancel}
        aria-label="Fermer"
      />
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void submit();
        }}
        className="glass-thick animate-rise relative w-full max-w-lg space-y-3 rounded-t-[28px] p-5 pb-[max(1.25rem,env(safe-area-inset-bottom))] sm:rounded-[28px]"
      >
        <span className="bg-fill mx-auto -mt-2 mb-1 block h-1.5 w-10 rounded-full sm:hidden" />
        <div className="flex items-center justify-between">
          <h2 id="ticket-create-title" className="text-label text-headline font-semibold">
            Nouveau ticket
          </h2>
          <button
            type="button"
            onClick={cancel}
            aria-label="Fermer"
            className="bg-fill-2 text-label-2 hit-44 relative flex h-8 w-8 items-center justify-center rounded-full"
          >
            <X className="h-4 w-4" />
          </button>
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
          className="btn-tint flex h-11 w-full items-center justify-center gap-2 rounded-full text-[15px] font-semibold"
        >
          {busy && <Loader2 className="h-4 w-4 animate-spin" />}
          Créer le ticket
        </button>
      </form>
    </div>
  );
}

/** Bandeau de l'accueil du chat : ce qui est en cours, bloqué, et les rappels du jour. */
export function WorkStrip({
  data,
  onOpen,
  onShowTickets,
  onShowTodo,
}: {
  data: WorkData;
  onOpen: (n: number) => void;
  onShowTickets: () => void;
  onShowTodo: () => void;
}) {
  const { board, todos } = data;
  // En cours d'abord, bloqués ensuite (le titre le dit).
  const active = (board ?? [])
    .filter((t) => ticketRunning(t) || ticketBlocked(t))
    .sort((a, z) => Number(ticketBlocked(a)) - Number(ticketBlocked(z)));
  // En retard d'abord, puis du jour, chacun par heure : comme la vue Aujourd'hui.
  const due = (todos ?? [])
    .filter((t) => ['retard', 'aujourdhui'].includes(todoBucket(t)))
    .sort(
      (a, z) =>
        Number(todoBucket(a) !== 'retard') - Number(todoBucket(z) !== 'retard') ||
        compareTodoWhen(a, z)
    );
  if (!board && !todos) return null;

  return (
    <div className="mb-6 space-y-4">
      {active.length > 0 && (
        <div>
          <button
            onClick={onShowTickets}
            className="text-label-2 hover:text-label hit-44 relative mb-2 flex items-center gap-1 px-1 text-[13px] font-semibold"
          >
            En cours et bloqués <ChevronRight className="h-3.5 w-3.5" />
          </button>
          <div className="grid gap-2.5 sm:grid-cols-2">
            {active.slice(0, 4).map((t) => (
              <button
                key={t.number}
                onClick={() => onOpen(t.number)}
                className="cell cell-press rounded-card px-4 py-3 text-left"
              >
                <span className="text-label-2 text-footnote flex items-center gap-1.5">
                  <span className={cx('h-2 w-2 rounded-full', STATUS_META[t.status].dot)} />
                  {STATUS_META[t.status].label} · #{t.number}
                  {t.blocked_by.length > 0 && <Lock className="text-sys-red h-3 w-3" />}
                </span>
                <span className="text-label text-headline lg:text-subhead mt-1 line-clamp-2 block font-semibold">
                  {t.title}
                </span>
                {t.steps_total > 0 && (
                  <span className="mt-2 block">
                    <Progress done={t.steps_done} total={t.steps_total} wide />
                  </span>
                )}
              </button>
            ))}
          </div>
        </div>
      )}
      {due.length > 0 && (
        <div>
          <button
            onClick={onShowTodo}
            className="text-label-2 hover:text-label hit-44 relative mb-2 flex items-center gap-1 px-1 text-[13px] font-semibold"
          >
            Rappels du jour <ChevronRight className="h-3.5 w-3.5" />
          </button>
          <div className="cell divide-separator rounded-card divide-y overflow-hidden">
            {due.slice(0, 4).map((t) => (
              <button
                key={`t${t.id}`}
                onClick={() => {
                  if (t.ticket) return onOpen(t.ticket);
                  requestTodoFocus(t.id);
                  onShowTodo();
                }}
                className="hover:bg-cell-hover flex w-full items-center gap-3 px-3.5 py-3 text-left transition-colors"
              >
                <span className="bg-sys-orange/20 text-sys-orange flex h-7 w-7 shrink-0 items-center justify-center rounded-full">
                  <Bell className="h-3.5 w-3.5" />
                </span>
                <span className="min-w-0 flex-1">
                  <span className="text-label text-body lg:text-subhead line-clamp-2 block">
                    {t.title}
                  </span>
                  <span
                    className={cx(
                      'text-[12px]',
                      todoBucket(t) === 'retard' ? 'text-sys-red' : 'text-label-2'
                    )}
                  >
                    {todoBucket(t) === 'retard' ? 'En retard · ' : ''}
                    {todoWhenLabel(t).text}
                    {t.ticket ? ` · #${t.ticket}` : ''}
                  </span>
                </span>
                <ChevronRight className="text-label-4 h-4 w-4 shrink-0" />
              </button>
            ))}
            {due.length > 4 && (
              <button
                onClick={onShowTodo}
                className="text-sys-blue hover:bg-cell-hover text-footnote flex min-h-11 w-full items-center px-3.5 text-left font-medium transition-colors"
              >
                {due.length - 4} autre{due.length - 4 > 1 ? 's' : ''} dans la Todo
              </button>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

/** Mémoïsée : ne se redessine pas à chaque morceau de réponse du chat. */
export const TicketsView = memo(TicketsViewInner);

/** Mémoïsée : ne se redessine pas à chaque morceau de réponse du chat. */
export const TodoView = memo(TodoViewInner);
