'use client';

import { useEffect, useMemo, useRef, useState } from 'react';
import {
  AlarmClock,
  ArrowRight,
  ChevronLeft,
  ChevronRight,
  CornerDownRight,
  ExternalLink,
  Link2,
  Lock,
  PanelRightOpen,
  Sparkles,
} from 'lucide-react';
import { toast } from 'sonner';
import { profileNow, ticketPrompt } from '../profile';
import {
  ContextMenu,
  MenuGrid,
  MenuItem,
  MenuLabel,
  MenuSeparator,
  SectionHeader,
  cx,
} from '../ui';
import { prSpoken } from './PullRequests';
import { agentActionLabel, agentState, ago } from './agent';
import {
  LABEL_NAME,
  STATUSES,
  STATUS_META,
  type TicketCard,
  type TicketStatus,
  call,
  refLabel,
  reminderPresets,
} from './api';

// Kanban des tickets. Au bureau : une colonne par statut, glisser une carte change son statut.
// Sur téléphone : une seule liste en sections (En cours, Bloqué, À faire, puis Fait replié) ;
// on change le statut d'un ticket depuis sa fiche ou par un appui long. Un ticket ne montre qu'une
// ligne de détail, la plus utile (TicketDetail) ; le reste est dans sa fiche. Les familles restent groupées : un
// sous-ticket (« partie 2 ») suit son parent.

// Un parent d'un autre dépôt ne regroupe rien : son numéro désignerait un autre ticket d'ici.
const familyRoot = (t: TicketCard) => (t.parent && !t.parent.external ? t.parent.number : t.number);

function stamp(iso: string): number {
  const ms = Date.parse(iso);
  return Number.isNaN(ms) ? 0 : ms;
}

/**
 * Familles groupées (le parent, puis ses parties par numéro), et les familles rangées par
 * dernière activité : la date la plus récente de la famille dans la liste d'abord.
 */
function sortFamilies(rows: TicketCard[]): TicketCard[] {
  const latest = new Map<number, number>();
  for (const t of rows) {
    const root = familyRoot(t);
    latest.set(root, Math.max(latest.get(root) ?? 0, stamp(t.updated_at)));
  }
  const key = (t: TicketCard): number[] => {
    const root = familyRoot(t);
    return [-(latest.get(root) ?? 0), -root, t.parent ? 1 : 0, t.number];
  };
  return [...rows].sort((a, b) => {
    const ka = key(a);
    const kb = key(b);
    for (let i = 0; i < ka.length; i++) if (ka[i] !== kb[i]) return ka[i] - kb[i];
    return 0;
  });
}

/** Choix de rappel du menu : les mêmes que la fiche d'une tâche (reminderPresets). */
const reminderChoices = () => reminderPresets();

/** Avancement en anneau : « 2/6 » et sa part, sur une ligne de liste. */
export function StepRing({ done, total }: { done: number; total: number }) {
  if (!total) return null;
  const r = 8.5;
  const length = 2 * Math.PI * r;
  return (
    <span className="text-label-2 text-footnote flex shrink-0 items-center gap-2 tabular-nums">
      {done}/{total}
      <svg viewBox="0 0 22 22" className="h-[22px] w-[22px] -rotate-90" aria-hidden>
        <circle cx="11" cy="11" r={r} fill="none" strokeWidth="3" className="stroke-fill" />
        {done > 0 && (
          <circle
            cx="11"
            cy="11"
            r={r}
            fill="none"
            strokeWidth="3"
            strokeLinecap={done < total ? 'round' : 'butt'}
            strokeDasharray={`${(Math.min(done, total) / total) * length} ${length}`}
            className={done < total ? 'stroke-label' : 'stroke-sys-green'}
          />
        )}
      </svg>
    </span>
  );
}

export function Progress({
  done,
  total,
  wide = false,
}: {
  done: number;
  total: number;
  wide?: boolean;
}) {
  if (!total) return null;
  const pct = (done / total) * 100;
  return (
    <span className="text-caption text-label-2 flex items-center gap-2 tabular-nums">
      <span className={cx('bg-fill-2 h-1 overflow-hidden rounded-full', wide ? 'w-full' : 'w-14')}>
        <span
          className={cx(
            'block h-full rounded-full transition-[width] duration-500',
            pct === 100 ? 'bg-sys-green' : 'bg-sys-blue'
          )}
          style={{ width: `${pct}%` }}
        />
      </span>
      <span className="shrink-0">
        {done}/{total}
      </span>
    </span>
  );
}

const LABEL_DOT: Record<string, string> = {
  bug: 'bg-sys-red',
  enhancement: 'bg-sys-purple',
  plan: 'bg-sys-orange',
};

/** Étiquette d'un ticket : un point de couleur et son nom, sans pastille. */
export function LabelChip({ name }: { name: string }) {
  return (
    <span className="text-label-2 inline-flex items-center gap-1.5">
      <span className={cx('h-1.5 w-1.5 rounded-full', LABEL_DOT[name] ?? 'bg-sys-gray')} />
      {LABEL_NAME[name] ?? name}
    </span>
  );
}

/** La ligne sous le titre : ce qui bloque, sinon qui y travaille, sinon la prochaine étape. */
function TicketDetail({
  t,
  working,
  nested,
}: {
  t: TicketCard;
  working: boolean;
  nested: boolean;
}) {
  const agent = agentState(t, null);
  if (t.blocked_by.length > 0 && t.status !== 'fait')
    return (
      <span
        className="text-sys-red flex items-center gap-1.5"
        title={t.blocked_by.map((b) => `${refLabel(b)} ${b.title}`).join('\n')}
      >
        <Lock className="h-3 w-3 shrink-0" aria-hidden />
        <span className="min-w-0 truncate">Attend {t.blocked_by.map(refLabel).join(', ')}</span>
      </span>
    );
  if (working || (agent.kind === 'external' && t.status !== 'fait'))
    return (
      <span className="text-label flex items-center gap-1.5">
        <span
          aria-hidden
          className="bg-sys-blue h-1.5 w-1.5 shrink-0 animate-pulse rounded-full motion-reduce:animate-none"
        />
        <span className="min-w-0 truncate">
          {working || agent.kind !== 'external' ? 'Claude' : agent.activity.actor_label} y travaille
        </span>
      </span>
    );
  if (agent.kind === 'awaiting')
    return <span className="text-sys-orange block truncate">Claude attend ta réponse</span>;
  return (
    <span className="flex items-center gap-1.5">
      {nested && <CornerDownRight className="h-3 w-3 shrink-0" aria-hidden />}
      <span className="min-w-0 truncate tabular-nums">
        #{t.number}
        {t.next_step && t.status !== 'fait' && `\u2002${t.next_step}`}
      </span>
    </span>
  );
}

function Card({
  t,
  row = false,
  nested = false,
  onOpen,
  dragging,
  onDragStart,
  onDragEnd,
  onMenu,
  working = false,
}: {
  t: TicketCard;
  /** Ligne d'une liste groupée (téléphone) ; sinon carte d'une colonne. */
  row?: boolean;
  working?: boolean;
  nested?: boolean;
  onOpen: (n: number) => void;
  dragging?: boolean;
  onDragStart?: () => void;
  onDragEnd?: () => void;
  /** Ouvre le menu contextuel au point (x, y), le focus revient ensuite à `origin`. */
  onMenu?: (x: number, y: number, origin: HTMLElement) => void;
}) {
  const draggable = Boolean(onDragStart);
  // Appui long (tactile) : 450 ms sans bouger de plus de 8 px.
  const press = useRef<{ x: number; y: number; timer: number } | null>(null);
  // Le tap qui suit un appui long ne doit pas ouvrir la fiche.
  const swallowClick = useRef(false);
  const lastPointer = useRef('mouse');
  const keyboardAt = useRef(0);

  const cancelPress = () => {
    if (press.current) window.clearTimeout(press.current.timer);
    press.current = null;
  };
  useEffect(() => cancelPress, []);

  const openAt = (x: number, y: number, el: HTMLElement) => {
    cancelPress();
    onMenu?.(x, y, el);
  };
  const openFromKeyboard = (el: HTMLElement) => {
    keyboardAt.current = Date.now();
    const r = el.getBoundingClientRect();
    openAt(r.left + 16, r.top + Math.min(r.height - 8, 28), el);
  };

  // Nom lu par les lecteurs d'écran : une phrase, au lieu de « Titre#984documentation112/6 ».
  const plural = (n: number, one: string, many: string) => `${n} ${n > 1 ? many : one}`;
  const spoken = [
    t.title,
    `ticket ${t.number}`,
    ...t.labels.slice(0, 2).map((l) => LABEL_NAME[l] ?? l),
    t.parent && `partie de ${refLabel(t.parent).replace('#', ' ')}`,
    t.children_total > 0 && `${t.children_done} parties faites sur ${t.children_total}`,
    t.blocked_by.length > 0 &&
      `attend ${t.blocked_by.map((b) => refLabel(b).replace('#', ' ')).join(', ')}`,
    t.files > 0 && plural(t.files, 'fichier joint', 'fichiers joints'),
    t.todos > 0 && plural(t.todos, 'rappel', 'rappels'),
    t.steps_total > 0 &&
      `${t.steps_done} étape${t.steps_done > 1 ? 's' : ''} faite${t.steps_done > 1 ? 's' : ''} sur ${t.steps_total}`,
    t.pr && prSpoken(t.pr),
    working && 'Claude travaille dessus',
    !working &&
      t.last_activity &&
      t.last_activity.actor !== 'studio' &&
      `${t.last_activity.actor_label} : ${t.last_activity.action}, ${ago(t.last_activity.at)}`,
  ]
    .filter(Boolean)
    .join(', ');

  return (
    <button
      type="button"
      aria-label={spoken}
      data-focus-key={`ticket-${t.number}`}
      draggable={draggable}
      onDragStart={(e) => {
        cancelPress();
        e.dataTransfer.setData('text/plain', String(t.number));
        e.dataTransfer.effectAllowed = 'move';
        onDragStart?.();
      }}
      onDragEnd={onDragEnd}
      onPointerDown={(e) => {
        swallowClick.current = false;
        lastPointer.current = e.pointerType;
        if (!onMenu || e.pointerType === 'mouse' || !e.isPrimary) return;
        const el = e.currentTarget;
        const { clientX, clientY } = e;
        cancelPress();
        press.current = {
          x: clientX,
          y: clientY,
          timer: window.setTimeout(() => {
            press.current = null;
            swallowClick.current = true;
            navigator.vibrate?.(10);
            onMenu(clientX, clientY, el);
          }, 450),
        };
      }}
      onPointerMove={(e) => {
        const p = press.current;
        if (p && Math.hypot(e.clientX - p.x, e.clientY - p.y) > 8) cancelPress();
      }}
      onPointerUp={cancelPress}
      onPointerCancel={cancelPress}
      onPointerLeave={cancelPress}
      onContextMenu={(e) => {
        if (!onMenu) return;
        e.preventDefault();
        // Déjà ouvert par l'appui long, ou par la touche clavier juste avant.
        if (swallowClick.current || Date.now() - keyboardAt.current < 800) return;
        const el = e.currentTarget;
        if (lastPointer.current !== 'mouse') swallowClick.current = true;
        // Un menu ouvert au clavier arrive sans coordonnées utiles.
        if (e.clientX === 0 && e.clientY === 0) openFromKeyboard(el);
        else openAt(e.clientX, e.clientY, el);
      }}
      onKeyDown={(e) => {
        swallowClick.current = false;
        if (!onMenu) return;
        if (e.key === 'ContextMenu' || (e.shiftKey && e.key === 'F10')) {
          e.preventDefault();
          openFromKeyboard(e.currentTarget);
        }
      }}
      onClick={() => {
        if (swallowClick.current) {
          swallowClick.current = false;
          return;
        }
        onOpen(t.number);
      }}
      className={cx(
        'cell-press relative block text-left select-none [-webkit-touch-callout:none]',
        row
          ? cx('w-full py-3 pr-4', nested ? 'pl-9' : 'pl-4')
          : cx('cell rounded-card px-3.5 py-3', nested ? 'ml-4 w-[calc(100%-1rem)]' : 'w-full'),
        dragging && 'opacity-40',
        draggable && 'cursor-grab active:cursor-grabbing'
      )}
    >
      <span className="flex items-start gap-3">
        <span
          className={cx(
            'line-clamp-2 min-w-0 flex-1 [overflow-wrap:anywhere]',
            row ? 'text-body' : 'text-subhead font-medium',
            t.status === 'fait' ? 'text-label-2' : 'text-label'
          )}
        >
          {t.title}
        </span>
        {t.steps_total > 0 && t.status !== 'fait' && (
          <StepRing done={t.steps_done} total={t.steps_total} />
        )}
      </span>
      {/* Sur toute la largeur : dans une colonne étroite, l'anneau ne lui prend pas sa place. */}
      <span className="text-footnote text-label-2 mt-0.5 block">
        <TicketDetail t={t} working={working} nested={nested} />
      </span>
    </button>
  );
}

/** Un sous-ticket ne se met en retrait que sous son parent, dans la même colonne. */
function isNested(t: TicketCard, column: TicketCard[]): boolean {
  return Boolean(
    t.parent && !t.parent.external && column.some((c) => c.number === t.parent!.number)
  );
}

const MOBILE_ORDER: TicketStatus[] = ['en cours', 'bloqué', 'à faire', 'fait'];
/** À faire, au téléphone : les premiers, puis « 7 autres ». */
const TODO_SHOWN = 6;

function Empty({ text }: { text: string }) {
  return <p className="text-label-2 text-subhead px-2 py-10 text-center">{text}</p>;
}

export function Board({
  rows,
  onOpen,
  onMove,
  onAsk,
  working,
  liveCids,
  onResume,
  onOpenConversation,
  filtered = false,
  footer,
}: {
  rows: TicketCard[];
  /** Recherche ou filtre en cours : tout ce qui correspond se voit, rien de replié. */
  filtered?: boolean;
  /** Sous la liste du téléphone (« Actualiser »). */
  footer?: React.ReactNode;
  /** Tickets sur lesquels une session Claude travaille en ce moment. */
  working?: ReadonlySet<number>;
  /** Conversation de la session Claude en cours, par ticket. */
  liveCids?: ReadonlyMap<number, string>;
  /** « Reprendre avec Claude » : relance la dernière session du ticket, dans sa conversation. */
  onResume?: (conversationId: string, ticket: number) => void;
  onOpenConversation?: (conversationId: string) => void;
  onOpen: (n: number) => void;
  onMove: (n: number, status: TicketStatus) => void;
  /** Envoie une consigne au chat (« Confier à Claude »). */
  onAsk?: (prompt: string, ticket?: number) => void;
}) {
  const [drag, setDrag] = useState<number | null>(null);
  const [over, setOver] = useState<TicketStatus | null>(null);
  const [menu, setMenu] = useState<{
    card: TicketCard;
    x: number;
    y: number;
    origin: HTMLElement;
  } | null>(null);
  const menuFor = (card: TicketCard) => (x: number, y: number, origin: HTMLElement) =>
    setMenu({ card, x, y, origin });
  const columns = useMemo(
    () =>
      STATUSES.map((s) => ({
        status: s,
        cards: sortFamilies(rows.filter((r) => r.status === s)),
      })),
    [rows]
  );
  // Sections dépliées au téléphone (« 7 autres », « Fait »).
  const [whole, setWhole] = useState<ReadonlySet<TicketStatus>>(() => new Set());
  const toggleWhole = (s: TicketStatus) =>
    setWhole((prev) => {
      const next = new Set(prev);
      if (!next.delete(s)) next.add(s);
      return next;
    });

  // Colonnes hors champ (1024 à 1280 px) : on sait de quel côté il en reste.
  const colsRef = useRef<HTMLDivElement | null>(null);
  const [edges, setEdges] = useState({ left: false, right: false });
  const measureEdges = () => {
    const el = colsRef.current;
    if (!el) return;
    const left = el.scrollLeft > 4;
    const right = el.scrollLeft + el.clientWidth < el.scrollWidth - 4;
    setEdges((e) => (e.left === left && e.right === right ? e : { left, right }));
  };
  useEffect(() => {
    measureEdges();
    window.addEventListener('resize', measureEdges);
    return () => window.removeEventListener('resize', measureEdges);
  });
  const scrollCols = (dir: 1 | -1) =>
    colsRef.current?.scrollBy({ left: dir * 300, behavior: 'smooth' });

  return (
    <div className="relative lg:h-full lg:min-h-0">
      {/* Téléphone : une liste en sections, comme Rappels, qui défile avec la page. Fait se replie en bas. */}
      <div className="space-y-6 pb-28 lg:hidden">
        {MOBILE_ORDER.map((status) => {
          const cards = columns.find((c) => c.status === status)?.cards ?? [];
          if (!cards.length && (status !== 'en cours' || filtered || !rows.length)) return null;
          const meta = STATUS_META[status];
          const open = filtered || whole.has(status);
          const folded = status === 'fait' && !open;
          // Une seule de plus se montre, plutôt que « 1 autre ».
          const cut = status === 'à faire' && !open && cards.length > TODO_SHOWN + 1;
          const shown = cut ? cards.slice(0, TODO_SHOWN) : cards;
          return (
            <section key={status} aria-label={meta.label}>
              <SectionHeader
                aside={
                  status === 'fait' && !filtered ? (
                    <button
                      type="button"
                      onClick={() => toggleWhole('fait')}
                      aria-expanded={!folded}
                      className="text-sys-blue text-footnote hit-44 relative"
                    >
                      {folded ? `Afficher ${cards.length}` : 'Masquer'}
                    </button>
                  ) : (
                    <span className="text-label-2 text-footnote tabular-nums">{cards.length}</span>
                  )
                }
              >
                <span className="text-footnote flex items-center gap-2">
                  <span aria-hidden className={cx('h-2 w-2 rounded-full', meta.dot)} />
                  {meta.label}
                </span>
              </SectionHeader>
              {!folded && (
                <ul className="cell rounded-card divide-inset overflow-hidden">
                  {shown.map((t) => (
                    <li key={t.number}>
                      <Card
                        t={t}
                        row
                        nested={isNested(t, shown)}
                        onOpen={onOpen}
                        onMenu={menuFor(t)}
                        working={working?.has(t.number)}
                      />
                    </li>
                  ))}
                  {cards.length === 0 && (
                    <li className="text-label-2 text-subhead px-4 py-3">Aucun ticket en cours.</li>
                  )}
                  {cut && (
                    <li>
                      <button
                        type="button"
                        onClick={() => toggleWhole(status)}
                        className="cell-press text-sys-blue text-body flex min-h-11 w-full items-center px-4 text-left"
                      >
                        {cards.length - TODO_SHOWN} autres
                      </button>
                    </li>
                  )}
                </ul>
              )}
            </section>
          );
        })}
        {rows.length === 0 && <Empty text="Aucun ticket ne correspond." />}
        {footer}
      </div>

      {/* Bureau : quatre colonnes, glisser-déposer */}
      <div
        ref={colsRef}
        onScroll={measureEdges}
        className="hidden h-full min-h-0 gap-3 lg:flex lg:overflow-x-auto lg:pb-1 xl:grid xl:grid-cols-4 xl:overflow-visible xl:pb-0"
      >
        {columns.map(({ status, cards }) => {
          const meta = STATUS_META[status];
          const from = drag !== null ? rows.find((r) => r.number === drag)?.status : null;
          const target = drag !== null && from !== status;
          return (
            <section
              key={status}
              onDragOver={(e) => {
                if (!target) return;
                e.preventDefault();
                setOver(status);
              }}
              onDragLeave={() => setOver((o) => (o === status ? null : o))}
              onDrop={(e) => {
                e.preventDefault();
                const n = Number(e.dataTransfer.getData('text/plain'));
                setOver(null);
                setDrag(null);
                if (n && from !== status) onMove(n, status);
              }}
              className={cx(
                'rounded-glass relative flex min-h-0 min-w-0 shrink-0 flex-col overflow-hidden bg-white/[0.03] transition-shadow duration-200 lg:w-72 xl:w-auto xl:shrink',
                over === status && 'ring-sys-blue/70 ring-2'
              )}
            >
              <header className="relative flex items-center gap-2 px-4 pt-3.5 pb-2.5">
                <span className={cx('h-2 w-2 rounded-full', meta.dot)} />
                <h3 className="text-label text-subhead font-semibold">{meta.label}</h3>
                <span className="text-label-2 text-footnote tabular-nums">{cards.length}</span>
                {status === 'fait' && (
                  <span className="text-label-2 text-caption ml-auto hidden whitespace-nowrap xl:inline">
                    14 derniers jours
                  </span>
                )}
              </header>
              <div className="relative min-h-24 flex-1 space-y-2 overflow-y-auto px-2.5 pb-2.5">
                {cards.map((t) => (
                  <Card
                    key={t.number}
                    t={t}
                    nested={isNested(t, cards)}
                    onOpen={onOpen}
                    working={working?.has(t.number)}
                    dragging={drag === t.number}
                    onMenu={menuFor(t)}
                    onDragStart={() => {
                      setMenu(null);
                      setDrag(t.number);
                    }}
                    onDragEnd={() => {
                      setDrag(null);
                      setOver(null);
                    }}
                  />
                ))}
                {cards.length === 0 && <Empty text={target ? 'Dépose ici' : 'Rien ici'} />}
              </div>
            </section>
          );
        })}
      </div>
      {/* Entre 1024 et 1280 px, deux colonnes sortent de l'écran : flèches flottantes pour les montrer. */}
      {(edges.left || edges.right) && (
        <div className="pointer-events-none absolute inset-x-0 top-1/2 hidden -translate-y-1/2 justify-between px-1 lg:flex xl:hidden">
          <span>
            {edges.left && (
              <button
                type="button"
                onClick={() => scrollCols(-1)}
                aria-label="Colonnes précédentes"
                className="glass glass-press text-label pointer-events-auto flex h-10 w-10 items-center justify-center rounded-full"
              >
                <ChevronLeft className="h-5 w-5" />
              </button>
            )}
          </span>
          <span>
            {edges.right && (
              <button
                type="button"
                onClick={() => scrollCols(1)}
                aria-label="Colonnes suivantes"
                className="glass glass-press text-label pointer-events-auto flex h-10 w-10 items-center justify-center rounded-full"
              >
                <ChevronRight className="h-5 w-5" />
              </button>
            )}
          </span>
        </div>
      )}

      {menu && (
        <ContextMenu
          x={menu.x}
          y={menu.y}
          label={`Ticket #${menu.card.number}`}
          returnFocus={menu.origin}
          onClose={() => setMenu(null)}
        >
          {(close) => (
            <CardMenu
              card={menu.card}
              close={close}
              onOpen={onOpen}
              onMove={onMove}
              onAsk={onAsk}
              liveCid={liveCids?.get(menu.card.number) ?? null}
              onResume={onResume}
              onOpenConversation={onOpenConversation}
            />
          )}
        </ContextMenu>
      )}
    </div>
  );
}

function CardMenu({
  card: t,
  close,
  onOpen,
  onMove,
  onAsk,
  liveCid = null,
  onResume,
  onOpenConversation,
}: {
  card: TicketCard;
  close: (then?: () => void) => void;
  onOpen: (n: number) => void;
  onMove: (n: number, status: TicketStatus) => void;
  onAsk?: (prompt: string, ticket?: number) => void;
  liveCid?: string | null;
  onResume?: (conversationId: string, ticket: number) => void;
  onOpenConversation?: (conversationId: string) => void;
}) {
  const agent = agentState(t, liveCid);
  // Le geste qui correspond à la situation : suivre, voir l'activité, reprendre ou confier.
  const agentAction = () => {
    if (agent.kind === 'live') {
      if (agent.conversationId && onOpenConversation) onOpenConversation(agent.conversationId);
      else onOpen(t.number);
    } else if (agent.kind === 'external') onOpen(t.number);
    else if (agent.kind === 'awaiting' && onOpenConversation)
      onOpenConversation(agent.conversationId);
    else if (agent.kind === 'awaiting') onOpen(t.number);
    else if (agent.kind === 'resume' && onResume) onResume(agent.conversationId, t.number);
    else onAsk?.(ticketPrompt(t.number, t.title), t.number);
  };
  // Ferme le menu (et, au doigt, sa feuille et son entrée d'historique), puis lance l'action.
  const run = (fn: () => void) => () => close(fn);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(t.url);
      toast.success('Lien copié');
    } catch {
      toast.error('Copie impossible');
    }
  };
  const remind = async (label: string, at: string) => {
    try {
      await call('/todos', {
        method: 'POST',
        body: JSON.stringify({
          // Sans « #N » dans le titre : le lien au ticket (ticket) l'affiche déjà (« Ticket #12 · … »).
          title: t.title,
          project: profileNow().ticket_project,
          ticket: t.number,
          remind_at: at,
        }),
      });
      toast.success(`Rappel posé : ${label.toLowerCase()}`);
    } catch (e) {
      toast.error(`Rappel non posé : ${(e as Error).message}`);
    }
  };
  return (
    <>
      <MenuLabel>
        <span className="block max-w-64 truncate">
          #{t.number} {t.title}
        </span>
      </MenuLabel>
      <MenuItem action icon={PanelRightOpen} label="Ouvrir" onClick={run(() => onOpen(t.number))} />
      <MenuSeparator />
      <MenuLabel>Déplacer vers</MenuLabel>
      <MenuGrid>
        {STATUSES.filter((s) => s !== t.status).map((s) => (
          <MenuItem
            key={s}
            action
            icon={ArrowRight}
            tone={STATUS_META[s].text}
            label={STATUS_META[s].label}
            onClick={run(() => onMove(t.number, s))}
          />
        ))}
      </MenuGrid>
      <MenuSeparator />
      <MenuLabel>Rappel</MenuLabel>
      <MenuGrid>
        {reminderChoices().map((c) => (
          <MenuItem
            key={c.label}
            action
            icon={AlarmClock}
            label={c.label}
            onClick={run(() => void remind(c.label, c.at))}
          />
        ))}
      </MenuGrid>
      <MenuSeparator />
      {onAsk && (
        <MenuItem
          action
          icon={Sparkles}
          label={agentActionLabel(agent)}
          onClick={run(agentAction)}
        />
      )}
      {/* Copier et ouvrir partent dans le geste même (Safari les refuse hors du clic), puis on ferme. */}
      <MenuItem
        action
        icon={Link2}
        label="Copier le lien"
        onClick={() => {
          void copy();
          close();
        }}
      />
      <MenuItem
        action
        icon={ExternalLink}
        label="Ouvrir sur GitHub"
        onClick={() => {
          window.open(t.url, '_blank', 'noopener');
          close();
        }}
      />
    </>
  );
}
