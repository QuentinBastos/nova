'use client';

import { useEffect, useMemo, useRef, useState } from 'react';
import {
  AlarmClock,
  ArrowRight,
  Bell,
  ChevronLeft,
  ChevronRight,
  CornerDownRight,
  ExternalLink,
  Layers,
  Link2,
  PanelRightOpen,
  Paperclip,
  Sparkles,
} from 'lucide-react';
import { toast } from 'sonner';
import { profileNow, ticketPrompt } from '../profile';
import { ContextMenu, MenuGrid, MenuItem, MenuLabel, MenuSeparator, cx } from '../ui';
import { PrPill, prSpoken } from './PullRequests';
import { RECENT_EXTERNAL_S, agentActionLabel, agentState, ago } from './agent';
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
// on change le statut d'un ticket depuis sa fiche. Les familles restent groupées : un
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

function Card({
  t,
  nested = false,
  onOpen,
  dragging,
  onDragStart,
  onDragEnd,
  onMenu,
  working = false,
}: {
  t: TicketCard;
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
        'cell cell-press group rounded-card relative block px-4 py-3 text-left select-none [-webkit-touch-callout:none] lg:px-3.5',
        nested ? 'ml-4 w-[calc(100%-1rem)]' : 'w-full',
        dragging && 'opacity-40',
        draggable && 'cursor-grab active:cursor-grabbing'
      )}
    >
      {nested && (
        <span className="bg-separator absolute top-3 -left-2.5 h-[calc(100%-1.5rem)] w-px" />
      )}
      <span
        className={cx(
          'text-headline lg:text-subhead line-clamp-2 block font-semibold',
          t.status === 'fait' ? 'text-label-2' : 'text-label'
        )}
      >
        {t.title}
      </span>
      <span className="text-footnote text-label-2 mt-1 flex flex-wrap items-center gap-x-3 gap-y-0.5">
        <span className="tabular-nums">#{t.number}</span>
        {working && (
          <span
            className="text-sys-blue flex items-center gap-1 font-medium"
            title="Claude travaille dessus"
          >
            <span
              aria-hidden
              className="bg-sys-blue h-1.5 w-1.5 animate-pulse rounded-full motion-reduce:animate-none"
            />
            Claude
          </span>
        )}
        {!working && <ActivityLine t={t} />}
        {t.labels.slice(0, 2).map((l) => (
          <span key={l} className="flex items-center gap-1.5">
            <LabelChip name={l} />
          </span>
        ))}
        {t.parent && (
          <span className="flex min-w-0 items-center gap-1" title={t.parent.title}>
            <CornerDownRight className="h-3 w-3 shrink-0" />
            partie de {refLabel(t.parent)}
          </span>
        )}
        {t.children_total > 0 && (
          <span className="flex items-center gap-1" title="Parties terminées">
            <Layers className="h-3 w-3" />
            {t.children_done}/{t.children_total} parties
          </span>
        )}
        {t.pr && <PrPill pr={t.pr} />}
        {t.blocked_by.length > 0 && (
          <span
            className="text-sys-red flex items-center gap-1"
            title={t.blocked_by.map((b) => `${refLabel(b)} ${b.title}`).join('\n')}
          >
            attend {t.blocked_by.map(refLabel).join(', ')}
          </span>
        )}
        {t.files > 0 && (
          <span
            className="flex items-center gap-1"
            title="Fichiers joints"
            aria-label={`${t.files} fichier${t.files > 1 ? 's' : ''} joint${t.files > 1 ? 's' : ''}`}
          >
            <Paperclip className="h-3 w-3" />
            {t.files}
          </span>
        )}
        {t.todos > 0 && (
          <span
            className="text-sys-orange flex items-center gap-1"
            title="Rappels"
            aria-label={`${t.todos} rappel${t.todos > 1 ? 's' : ''}`}
          >
            <Bell className="h-3 w-3" />
            {t.todos}
          </span>
        )}
      </span>
      {t.steps_total > 0 && (
        <span className="mt-2.5 block">
          <Progress done={t.steps_done} total={t.steps_total} wide />
        </span>
      )}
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
}: {
  rows: TicketCard[];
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
  const [showDone, setShowDone] = useState(false);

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
    <div className="relative h-full min-h-0">
      {/* Téléphone : une liste en sections, comme Rappels. Fait se replie en bas. */}
      <div className="h-full min-h-0 space-y-6 overflow-y-auto pb-28 lg:hidden">
        {MOBILE_ORDER.map((status) => {
          const cards = columns.find((c) => c.status === status)?.cards ?? [];
          if (!cards.length && status !== 'en cours') return null;
          const meta = STATUS_META[status];
          const folded = status === 'fait' && !showDone;
          return (
            <section key={status}>
              <button
                type="button"
                onClick={() => status === 'fait' && setShowDone((v) => !v)}
                aria-expanded={status === 'fait' ? !folded : undefined}
                disabled={status !== 'fait'}
                className="text-footnote mb-2 flex min-h-11 w-full items-center gap-2 px-1 font-semibold disabled:cursor-default lg:min-h-0"
              >
                <span className={cx('h-2 w-2 rounded-full', meta.dot)} />
                <span className="text-label">{meta.label}</span>
                <span className="text-label-2 tabular-nums">{cards.length}</span>
                {status === 'fait' && (
                  <span className="text-sys-blue ml-auto font-normal">
                    {folded ? 'Afficher' : 'Masquer'}
                  </span>
                )}
              </button>
              {!folded && (
                <div className="grid gap-2 md:grid-cols-2">
                  {cards.map((t) => (
                    <Card
                      key={t.number}
                      t={t}
                      nested={isNested(t, cards)}
                      onOpen={onOpen}
                      onMenu={menuFor(t)}
                      working={working?.has(t.number)}
                    />
                  ))}
                  {cards.length === 0 && (
                    <p className="cell rounded-card text-label-2 text-subhead px-4 py-3">
                      Aucun ticket en cours.
                    </p>
                  )}
                </div>
              )}
            </section>
          );
        })}
        {rows.length === 0 && <Empty text="Aucun ticket ne correspond." />}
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

/** « Claude Code (terminal) · il y a 4 min » : dernière action d'un autre que toi, depuis moins d'une semaine. */
function ActivityLine({ t }: { t: TicketCard }) {
  const a = t.last_activity;
  if (!a || a.actor === 'studio') return null;
  const age = Date.now() / 1000 - a.at;
  if (age > 7 * 86400) return null;
  const active = a.external && age < RECENT_EXTERNAL_S;
  return (
    <span
      className={cx('flex min-w-0 items-center gap-1', active ? 'text-sys-green font-medium' : '')}
      title={`${a.actor_label} : ${a.action}`}
    >
      {active && <span aria-hidden className="bg-sys-green h-1.5 w-1.5 shrink-0 rounded-full" />}
      <span className="truncate">
        {a.actor_label} · {ago(a.at)}
      </span>
    </span>
  );
}
