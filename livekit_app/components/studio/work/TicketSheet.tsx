'use client';

import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import {
  Bell,
  Check,
  ChevronDown,
  ChevronRight,
  Circle,
  Copy,
  CornerDownRight,
  Ellipsis,
  ExternalLink,
  FileText,
  Layers,
  Link2,
  ListChecks,
  Loader2,
  Lock,
  Paperclip,
  Pencil,
  Plus,
  Send,
  Sparkles,
  Trash2,
  Upload,
  X,
} from 'lucide-react';
import { toast } from 'sonner';
import { Streamdown } from 'streamdown';
import type { Activity } from '../ActivityBar';
import { BarActions } from '../PageHeader';
import { profileNow, ticketPrompt } from '../profile';
import { ticketRehypePlugins } from '../safeMarkdown';
import {
  GlassMenu,
  IconButton,
  MenuItem,
  MenuSeparator,
  SectionHeader,
  cx,
  smoothScroll,
} from '../ui';
import { LabelChip, Progress } from './Board';
import { ClaudeSessionList, useClaudeSessions, useElsewhereSessions } from './ClaudeSessions';
import { PullRequestList, ciLabel } from './PullRequests';
import { agentActionLabel, agentState, ago } from './agent';
import {
  API,
  HttpError,
  LABEL_NAME,
  STATUSES,
  STATUS_META,
  type TicketCard,
  type TicketFull,
  type TicketRef,
  type TicketStatus,
  type Todo,
  call,
  refLabel,
  shortDate,
  todoWhenLabel,
} from './api';
import { macNow } from './clock';
import { linkWouldCycle, parseLinkTarget, splitTicketBody, withDescription } from './rules';
import { RECUR_LABELS, type Recur, dayClockLabel, parseWhen, stripWhen, whenInstant } from './when';

const LINK_KINDS = [
  ['bloqué par', 'Bloqué par'],
  ['bloque', 'Bloque'],
  ['enfant', 'A pour partie'],
  ['parent', 'Est une partie de'],
] as const;

// Couleurs système par statut : gris à faire, bleu en cours, rouge bloqué, vert fait.
const STATUS_TONE: Record<TicketStatus, string> = {
  'à faire': 'bg-sys-gray',
  'en cours': 'bg-sys-blue',
  bloqué: 'bg-sys-red',
  fait: 'bg-sys-green',
};

/** Ticket ouvert dont un texte n'est pas encore envoyé. */
let openDraft: number | null = null;
/** Une notification va ouvrir autre chose : la fiche ouverte demande avant de perdre ce qui y est écrit. */
export const canLeaveTicket = (to: number) =>
  openDraft === null ||
  openDraft === to ||
  window.confirm('Abandonner ce que tu as écrit dans ce ticket ?');

type AddKind = 'step' | 'part' | 'link' | 'file' | 'reminder';
type FoldId = 'sessions' | 'parts' | 'prs' | 'attached' | 'journal';
/** Plan : au-delà, seules les dernières étapes faites et la suivante se montrent, le reste au toucher. */
const STEPS_SHOWN = 5;

// Feuille : courbe et durée des feuilles d'iOS.
const SHEET_MS = 420;
const SHEET_EASE = 'cubic-bezier(.32,.72,0,1)';
const DISMISS_PX = 120;
const DISMISS_SPEED = 0.5; // px/ms

// Entrée d'historique posée par la feuille : propre à ce chargement de page, pour ne jamais
// confondre avec une entrée laissée par un chargement précédent.
const SHEET_TOKEN = Math.random().toString(36).slice(2);
let mountedSheets = 0;
const ownsHistoryEntry = () =>
  typeof window !== 'undefined' &&
  (window.history.state as { sheetId?: string } | null)?.sheetId === SHEET_TOKEN;

// Rendu Markdown (Streamdown pose text-3xl sur un h1) : titres ramenés à la taille du corps.
const MARKDOWN =
  'text-label-2 max-w-none text-body leading-relaxed lg:text-subhead lg:leading-relaxed [&_a]:text-sys-blue [&_a]:underline-offset-2 [&_strong]:text-label [&_code]:rounded-md [&_code]:bg-fill-3 [&_code]:px-1 [&_:is(h1,h2,h3,h4,h5,h6)]:text-label [&_:is(h1,h2,h3,h4,h5,h6)]:mt-4 [&_:is(h1,h2,h3,h4,h5,h6)]:mb-1 [&_:is(h1,h2,h3,h4,h5,h6)]:font-semibold [&_:is(h1,h2,h3,h4,h5,h6):first-child]:mt-0 [&_h1]:text-headline [&_h2]:text-body [&_:is(h3,h4,h5,h6)]:text-body lg:[&_h1]:text-callout lg:[&_:is(h2,h3,h4,h5,h6)]:text-subhead';

// Champs : 17 px au téléphone (iOS zoome sous 16 px), taille réduite à partir de lg seulement.
const INPUT =
  'text-label placeholder:text-label-3 min-w-0 flex-1 bg-transparent text-body outline-none lg:text-subhead';
const FIELD =
  'bg-fill-3 text-label focus:ring-sys-blue/50 h-11 min-w-0 rounded-full px-3.5 text-body [color-scheme:dark] outline-none focus:ring-2 lg:h-8 lg:text-footnote';
const PILL_BTN =
  'bg-fill-2 text-sys-blue hover:bg-fill flex h-11 shrink-0 items-center gap-1.5 rounded-full px-4 text-subhead font-semibold transition-colors active:scale-[0.97] lg:h-7 lg:px-3 lg:text-footnote';
const TEXT_BTN =
  'text-sys-blue flex h-11 shrink-0 items-center rounded-full px-2 text-subhead transition-opacity hover:opacity-80 lg:h-7 lg:text-footnote';
const HOVER_ONLY =
  'opacity-0 group-hover:opacity-100 focus-visible:opacity-100 [@media(hover:none)]:opacity-100';
const ROW_HOVER = 'transition-colors hover:bg-cell-hover active:bg-cell-2';
// Séparateur en retrait façon iOS : il commence au texte, pas au bord du groupe.
const SEP =
  'relative before:absolute before:top-0 before:right-0 before:h-px before:bg-separator first:before:hidden';

function Section({
  title,
  aside,
  children,
  sectionRef,
}: {
  title: string;
  aside?: React.ReactNode;
  children: React.ReactNode;
  sectionRef?: React.Ref<HTMLElement>;
}) {
  return (
    <section ref={sectionRef} className="mt-7 scroll-mt-4">
      <SectionHeader aside={aside}>
        <span className="text-footnote">{title}</span>
      </SectionHeader>
      {children}
    </section>
  );
}

/** Rubrique d'une ligne dépliée qui en réunit plusieurs (fichiers, liens, rappels). */
function Sub({
  title,
  aside,
  children,
  sectionRef,
}: {
  title: string;
  aside?: React.ReactNode;
  children: React.ReactNode;
  sectionRef?: React.Ref<HTMLElement>;
}) {
  return (
    <section ref={sectionRef} className="scroll-mt-4">
      <div className="flex min-h-9 items-center px-4 pt-2">
        <h4 className="text-label-2 text-footnote flex-1 font-semibold">{title}</h4>
        {aside}
      </div>
      {children}
    </section>
  );
}

/** Ligne de la fiche qui se déplie sur place : son nom, ce qu'il faut en savoir à droite, un chevron. */
function Fold({
  title,
  value,
  open,
  onToggle,
  children,
  sectionRef,
}: {
  title: string;
  value?: React.ReactNode;
  open: boolean;
  onToggle: () => void;
  children: React.ReactNode;
  sectionRef?: React.Ref<HTMLElement>;
}) {
  return (
    <section ref={sectionRef} className={cx(SEP, 'scroll-mt-4 before:left-4')}>
      <h3>
        <button
          type="button"
          onClick={onToggle}
          aria-expanded={open}
          className={cx(
            'flex min-h-[50px] w-full items-center gap-3 px-4 text-left lg:min-h-10',
            ROW_HOVER
          )}
        >
          <span className="text-label text-body lg:text-subhead flex-1">{title}</span>
          {value && (
            <span className="text-label-2 text-body lg:text-subhead shrink-0 tabular-nums">
              {value}
            </span>
          )}
          <ChevronRight
            aria-hidden
            className={cx(
              'text-label-3 h-4 w-4 shrink-0 transition-transform duration-200 motion-reduce:transition-none',
              open && 'rotate-90'
            )}
          />
        </button>
      </h3>
      {open && <div className={cx(SEP, 'pb-1 before:left-4')}>{children}</div>}
    </section>
  );
}

/** Ligne d'ajout en bas d'un groupe : plus bleu, champ nu. */
function AddRow({
  sep,
  onSubmit,
  children,
}: {
  sep: boolean;
  onSubmit: () => void;
  children: React.ReactNode;
}) {
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        onSubmit();
      }}
      className={cx(
        'flex min-h-11 items-center gap-3 px-4 lg:min-h-9',
        sep && cx(SEP, 'before:left-12')
      )}
    >
      <Plus className="text-sys-blue h-5 w-5 shrink-0 lg:h-4 lg:w-4" strokeWidth={2.25} />
      {children}
    </form>
  );
}

/** Case ronde façon Rappels d'iOS : cercle de 20 px, plein une fois cochée. */
function RoundCheck({ done, tone = 'blue' }: { done: boolean; tone?: 'blue' | 'green' }) {
  return (
    <span
      className={cx(
        'flex h-5 w-5 shrink-0 items-center justify-center rounded-full border-2 transition-[background,border-color] duration-200',
        done
          ? tone === 'blue'
            ? 'border-sys-blue bg-sys-blue'
            : 'border-sys-green bg-sys-green'
          : 'border-label-3'
      )}
    >
      {done && (
        <Check
          className={cx('h-3 w-3', tone === 'blue' ? 'text-white' : 'text-black')}
          strokeWidth={3.5}
        />
      )}
    </span>
  );
}

function RefRow({
  r,
  kind,
  onOpen,
  onRemove,
}: {
  r: TicketRef;
  kind?: string;
  onOpen: (n: number) => void;
  onRemove?: () => void;
}) {
  const meta = STATUS_META[r.status];
  // Ticket d'un autre dépôt : ouvert sur GitHub (nouvel onglet), jamais comme le ticket du même numéro d'ici.
  const inner = (
    <>
      {kind && <span className="text-label-2 text-footnote block">{kind}</span>}
      <span className="text-label-2 text-footnote mr-1.5 tabular-nums">{refLabel(r)}</span>
      <span
        className={cx(
          'text-body lg:text-subhead',
          r.status === 'fait' ? 'text-label-2 line-through' : 'text-label'
        )}
      >
        {r.title}
      </span>
      {r.external && (
        <ExternalLink
          className="text-label-2 ml-1.5 inline h-3.5 w-3.5 align-[-2px]"
          aria-label="Autre dépôt, s'ouvre sur GitHub"
        />
      )}
    </>
  );
  return (
    <li
      className={cx(
        'group flex min-h-11 items-center gap-2.5 px-4',
        SEP,
        'before:left-[34px]',
        ROW_HOVER
      )}
    >
      <span
        className={cx('h-2 w-2 shrink-0 rounded-full', STATUS_TONE[r.status])}
        title={meta.label}
      />
      {r.external ? (
        <a
          href={r.url}
          target="_blank"
          rel="noopener noreferrer"
          title="Ticket d'un autre dépôt : s'ouvre sur GitHub"
          className="min-w-0 flex-1 py-2.5 text-left lg:py-2"
        >
          {inner}
        </a>
      ) : (
        <button
          type="button"
          onClick={() => onOpen(r.number)}
          className="min-w-0 flex-1 py-2.5 text-left lg:py-2"
        >
          {inner}
        </button>
      )}
      {r.steps_total ? <Progress done={r.steps_done ?? 0} total={r.steps_total} /> : null}
      {onRemove && (
        <button
          type="button"
          onClick={onRemove}
          className={cx(
            'text-label-2 hover:bg-sys-red/15 hover:text-sys-red -mr-2 flex h-11 w-11 shrink-0 items-center justify-center rounded-full transition lg:mr-0 lg:h-7 lg:w-7',
            HOVER_ONLY
          )}
          aria-label="Retirer le lien"
        >
          <X className="h-4 w-4 lg:h-3.5 lg:w-3.5" />
        </button>
      )}
    </li>
  );
}

const fmtSize = (n: number) =>
  n < 1024
    ? `${n} o`
    : n < 1048576
      ? `${Math.round(n / 1024)} Ko`
      : `${(n / 1048576).toFixed(1)} Mo`;
const isImage = (name: string) => /\.(png|jpe?g|gif|webp|avif|heic)$/i.test(name);

function useMedia(query: string) {
  const [match, setMatch] = useState(
    () => typeof window !== 'undefined' && window.matchMedia(query).matches
  );
  useEffect(() => {
    const m = window.matchMedia(query);
    const on = () => setMatch(m.matches);
    on();
    m.addEventListener('change', on);
    return () => m.removeEventListener('change', on);
  }, [query]);
  return match;
}

/** La fiche complète n'a pas pu être lue : la raison et « Réessayer », au lieu d'un chargement sans fin. */
function LoadFailed({ message, onRetry }: { message: string; onRetry: () => void }) {
  return (
    <div role="alert" className="cell rounded-card mt-8 px-4 py-4 text-center">
      <p className="text-body lg:text-subhead text-label font-medium">Fiche non chargée</p>
      <p className="text-footnote text-label-2 mt-1">{message}</p>
      <button
        type="button"
        onClick={onRetry}
        className="btn-tint text-subhead mt-3 inline-flex h-11 items-center rounded-full px-5 font-semibold lg:h-9"
      >
        Réessayer
      </button>
    </div>
  );
}

export function TicketSheet({
  number,
  refreshKey,
  onClose,
  onOpen,
  onChanged,
  onAsk,
  onResume,
  onOpenConversation,
  onStopSession,
  onPreview,
  todoRefreshKey = 0,
  live = [],
  preview,
}: {
  /** Ce que la fiche affiche (tout de suite, avant la réponse du serveur) : le kanban suit sans attendre. */
  onPreview?: (number: number, card: Partial<TicketCard>) => void;
  /** Arrête une session Claude de ce ticket (serveur). */
  onStopSession?: (cid: string) => void;
  /** Change quand une tâche change : les rappels de la fiche sont relus depuis la todo. */
  todoRefreshKey?: number;
  /** Sessions Claude de ce ticket en train de travailler (événements « activity »). */
  live?: Activity[];
  /** Ouvre une conversation du chat (session Claude du ticket). */
  onOpenConversation?: (cid: string) => void;
  /** Carte du kanban déjà connue : affichée tout de suite pendant que la fiche complète arrive. */
  preview?: TicketCard;
  number: number;
  refreshKey: number;
  onClose: () => void;
  onOpen: (n: number) => void;
  onChanged: () => void;
  onAsk: (prompt: string, ticket?: number) => void;
  /** « Reprendre avec Claude » : relance la dernière session du ticket dans sa conversation. */
  onResume?: (conversationId: string, ticket: number) => void;
}) {
  const [t, setT] = useState<TicketFull | null>(null);
  // La fiche vient de se charger (après un « Réessayer ») : la liste des sessions Claude est relue aussi.
  const loadedOnce = t !== null;
  // La carte du kanban reprend l'état de la fiche dès qu'il change (étape cochée, statut, titre),
  // sans attendre la relecture du tableau (3 à 4 s avec GitHub).
  const onPreviewRef = useRef(onPreview);
  onPreviewRef.current = onPreview;
  useEffect(() => {
    if (!t) return;
    const done = t.steps.filter((x) => x.done).length;
    onPreviewRef.current?.(t.number, {
      title: t.title,
      status: t.status,
      labels: t.labels,
      steps_done: done,
      steps_total: t.steps.length,
      next_step: t.steps.find((x) => !x.done)?.text ?? null,
    });
  }, [t]);
  const sessions = useClaudeSessions(number, live, loadedOnce);
  // Jamais mêlées aux précédentes : elles ne décident pas du bouton du bas (autre dépôt, autre ticket).
  const elsewhere = useElsewhereSessions(number, loadedOnce);
  // Qui travaille sur ce ticket : décide du bouton du bas (suivre, voir l'activité, reprendre, confier).
  const lastSession = sessions[0];
  const agent = agentState(
    {
      status: t?.status ?? preview?.status ?? 'à faire',
      last_activity: t?.activity?.[0] ?? preview?.last_activity ?? null,
      session: lastSession
        ? {
            conversation_id: lastSession.conversation_id,
            state: lastSession.state,
            ended_at: lastSession.ended_at,
          }
        : (preview?.session ?? null),
    },
    live[0]?.conversation_id ?? null
  );
  const activityRef = useRef<HTMLDivElement | null>(null);
  const [busy, setBusy] = useState(false);
  const [newStep, setNewStep] = useState('');
  const [newPart, setNewPart] = useState('');
  const [comment, setComment] = useState('');
  const [linkKind, setLinkKind] = useState<(typeof LINK_KINDS)[number][0]>('bloqué par');
  const [linkNum, setLinkNum] = useState('');
  const [remTitle, setRemTitle] = useState('');
  const [remAt, setRemAt] = useState('');
  const [editTitle, setEditTitle] = useState<string | null>(null);
  const [editDesc, setEditDesc] = useState<string | null>(null);
  const [savingDesc, setSavingDesc] = useState(false);
  const [adding, setAdding] = useState<AddKind | null>(null);
  const [hiddenFiles, setHiddenFiles] = useState<Set<string>>(() => new Set());
  const [folds, setFolds] = useState<ReadonlySet<FoldId>>(() => new Set());
  const [allSteps, setAllSteps] = useState(false);
  // Début de la fenêtre du plan, figé au premier appui : l'étape cochée reste sous le doigt.
  const [stepsPin, setStepsPin] = useState<number | null>(null);
  const [descOpen, setDescOpen] = useState(false);
  const [descLong, setDescLong] = useState(false);
  const [dropping, setDropping] = useState(false);

  const fileInput = useRef<HTMLInputElement | null>(null);
  const panelRef = useRef<HTMLDivElement | null>(null);
  const closeBtnRef = useRef<HTMLButtonElement | null>(null);
  const backdropRef = useRef<HTMLButtonElement | null>(null);
  const scrollRef = useRef<HTMLDivElement | null>(null);
  const descRef = useRef<HTMLDivElement | null>(null);
  const sectionRefs = useRef<Partial<Record<AddKind, HTMLElement | null>>>({});
  const cancelEdit = useRef(false);
  const pendingDeletes = useRef(new Map<string, ReturnType<typeof setTimeout>>());

  const isDesktop = useMedia('(min-width: 1024px)');
  const reduced = useMedia('(prefers-reduced-motion: reduce)');
  // Souris et clavier physique : on annonce ⌘ Entrée ; au doigt, ça n'a pas de sens.
  const canHover = useMedia('(hover: hover) and (pointer: fine)');
  const isDesktopRef = useRef(isDesktop);
  const reducedRef = useRef(reduced);
  const numberRef = useRef(number);
  const onCloseRef = useRef(onClose);
  useEffect(() => {
    isDesktopRef.current = isDesktop;
    reducedRef.current = reduced;
    numberRef.current = number;
    onCloseRef.current = onClose;
  });

  const titleId = `ticket-sheet-title-${number}`;
  const keyBlur = useRef(false);

  // ───────────── Position de la feuille (écrite à la main : un geste ne passe pas par React)
  const place = useCallback((transform: string, animate: boolean, backdrop: number) => {
    const anim = animate && !reducedRef.current;
    const p = panelRef.current;
    const b = backdropRef.current;
    if (p) {
      p.style.transition = anim ? `transform ${SHEET_MS}ms ${SHEET_EASE}` : 'none';
      p.style.transform = transform;
    }
    if (b) {
      b.style.transition = anim ? `opacity ${SHEET_MS}ms ${SHEET_EASE}` : 'none';
      b.style.opacity = String(backdrop);
    }
  }, []);
  const offscreen = () =>
    isDesktopRef.current ? 'translate3d(calc(100% + 16px),0,0)' : 'translate3d(0,100%,0)';

  const closingRef = useRef(false);
  const draftRef = useRef(false);
  /** Texte en cours (journal, étape, description…) : on demande avant de le perdre. */
  const confirmDiscard = useCallback(
    () => !draftRef.current || window.confirm('Abandonner ce que tu as écrit dans ce ticket ?'),
    []
  );
  const requestClose = useCallback(
    (after?: () => void) => {
      if (closingRef.current) return;
      if (!confirmDiscard()) {
        place('translate3d(0,0,0)', true, 1); // glissée vers le bas puis annulée : la fiche revient
        return;
      }
      closingRef.current = true;
      place(offscreen(), true, 0);
      const done = after ?? (() => onCloseRef.current());
      if (reducedRef.current) done();
      else setTimeout(done, SHEET_MS);
    },
    [place, confirmDiscard]
  );
  const requestCloseRef = useRef(requestClose);
  /** Autre ticket (parent, partie, lien) : même question que pour fermer, puis brouillons vidés (effet sur number). */
  const openTicket = useCallback(
    (n: number) => {
      if (confirmDiscard()) onOpen(n);
    },
    [confirmDiscard, onOpen]
  );
  requestCloseRef.current = requestClose;

  // Entrée : posée hors écran avant la première peinture, puis glissée en place.
  useLayoutEffect(() => {
    place(offscreen(), false, 0);
    let raf2 = 0;
    const raf1 = requestAnimationFrame(() => {
      raf2 = requestAnimationFrame(() => place('translate3d(0,0,0)', true, 1));
    });
    return () => {
      cancelAnimationFrame(raf1);
      cancelAnimationFrame(raf2);
    };
  }, [place]);

  // Focus : dans la feuille à l'ouverture, rendu à l'élément d'origine à la fermeture.
  useEffect(() => {
    const prev = document.activeElement as HTMLElement | null;
    (closeBtnRef.current ?? panelRef.current)?.focus({ preventScroll: true });
    return () => {
      if (prev && prev !== document.body && document.contains(prev)) {
        prev.focus({ preventScroll: true });
        return;
      }
      // Fiche ouverte par un lien (notification, ?ticket=N) : rien à qui rendre le focus, on le
      // pose sur le titre de la page plutôt que de le laisser tomber sur <body>.
      const heading = document.querySelector<HTMLElement>('main h1');
      if (heading) {
        if (!heading.hasAttribute('tabindex')) heading.tabIndex = -1;
        heading.focus({ preventScroll: true });
      }
    };
  }, []);

  // Retour d'Android et du navigateur : une entrée d'historique pour la feuille, pas une par ticket.
  useEffect(() => {
    mountedSheets++;
    if (!ownsHistoryEntry())
      // L'adresse porte le ticket ouvert : un rechargement rouvre la fiche, le lien se copie.
      window.history.pushState(
        { ticketSheet: numberRef.current, sheetId: SHEET_TOKEN },
        '',
        `?ticket=${numberRef.current}`
      );
    const onPop = () => {
      if (ownsHistoryEntry()) return;
      if (draftRef.current && !window.confirm('Abandonner ce que tu as écrit dans ce ticket ?')) {
        // Retour annulé : l'entrée de la fiche est remise, la fiche reste ouverte avec le texte.
        window.history.pushState(
          { ticketSheet: numberRef.current, sheetId: SHEET_TOKEN },
          '',
          `?ticket=${numberRef.current}`
        );
        return;
      }
      draftRef.current = false; // déjà confirmé
      requestCloseRef.current();
    };
    window.addEventListener('popstate', onPop);
    return () => {
      window.removeEventListener('popstate', onPop);
      mountedSheets--;
      // Différé : un remontage immédiat (mode strict) garde l'entrée au lieu de la défaire.
      setTimeout(() => {
        if (mountedSheets === 0 && ownsHistoryEntry()) window.history.back();
      }, 0);
    };
  }, []);
  useEffect(() => {
    if (ownsHistoryEntry())
      window.history.replaceState(
        { ...window.history.state, ticketSheet: number },
        '',
        `?ticket=${number}`
      );
  }, [number]);
  // Titre de la fenêtre (onglet, sélecteur d'applis) : le ticket ouvert.
  const sheetTitle = t?.title ?? preview?.title;
  useEffect(() => {
    if (!sheetTitle) return;
    const before = document.title;
    document.title = `#${number} ${sheetTitle} · Nova`;
    return () => {
      document.title = before;
    };
  }, [number, sheetTitle]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') requestCloseRef.current();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  // Avant de rendre la main au Studio (qui pousse sa propre entrée de vue), on retire celle de la
  // feuille : sinon elle resterait sous la nouvelle vue, et un retour tomberait dans le vide.
  const leaveHistoryThen = (next: () => void) => {
    if (!ownsHistoryEntry()) return next();
    const fallback = setTimeout(go, 300);
    function go() {
      clearTimeout(fallback);
      window.removeEventListener('popstate', go);
      next();
    }
    window.addEventListener('popstate', go);
    window.history.back();
  };

  // Piège de focus : Tab et Maj+Tab tournent dans la feuille.
  const trapFocus = (e: React.KeyboardEvent) => {
    if (e.key !== 'Tab' || !panelRef.current) return;
    const items = Array.from(
      panelRef.current.querySelectorAll<HTMLElement>(
        'a[href], button:not([disabled]), input:not([disabled]):not([type="hidden"]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'
      )
    ).filter((el) => !el.hidden && el.getClientRects().length > 0);
    if (!items.length) return;
    const first = items[0];
    const last = items[items.length - 1];
    const active = document.activeElement;
    if (e.shiftKey && (active === first || active === panelRef.current)) {
      e.preventDefault();
      last.focus();
    } else if (!e.shiftKey && active === last) {
      e.preventDefault();
      first.focus();
    }
  };

  // ───────────── Glissement vers le bas (téléphone)
  const drag = useRef<{
    id: number;
    x0: number;
    y0: number;
    fromGrip: boolean;
    active: boolean;
    samples: { y: number; t: number }[];
  } | null>(null);
  const justDragged = useRef(false);

  const onPointerDown = (e: React.PointerEvent) => {
    if (isDesktopRef.current || closingRef.current) return;
    if (e.pointerType === 'mouse' && e.button !== 0) return;
    const target = e.target as HTMLElement;
    if (target.closest('input, textarea, select, [contenteditable="true"], [role="menu"]')) return;
    const fromGrip = Boolean(target.closest('[data-sheet-grip]'));
    const scroller = scrollRef.current;
    const inScroll = Boolean(scroller?.contains(target));
    if (!fromGrip && !(inScroll && scroller && scroller.scrollTop <= 0)) return;
    drag.current = {
      id: e.pointerId,
      x0: e.clientX,
      y0: e.clientY,
      fromGrip,
      active: false,
      samples: [],
    };
  };

  const onPointerMove = (e: React.PointerEvent) => {
    const d = drag.current;
    if (!d || e.pointerId !== d.id) return;
    if (!d.active) {
      const dx = e.clientX - d.x0;
      const dy = e.clientY - d.y0;
      if (Math.abs(dx) < 8 && Math.abs(dy) < 8) return;
      const scrolled = (scrollRef.current?.scrollTop ?? 0) > 0;
      if (dy <= 0 || Math.abs(dx) > Math.abs(dy) || (!d.fromGrip && scrolled)) {
        drag.current = null;
        return;
      }
      d.active = true;
      d.y0 = e.clientY;
      panelRef.current?.setPointerCapture(e.pointerId);
    }
    const y = Math.max(0, e.clientY - d.y0);
    const now = performance.now();
    d.samples.push({ y, t: now });
    while (d.samples.length > 2 && now - d.samples[0].t > 100) d.samples.shift();
    const h = panelRef.current?.offsetHeight || window.innerHeight;
    place(`translate3d(0,${y}px,0)`, false, Math.max(0, 1 - y / h));
  };

  const endDrag = (e: React.PointerEvent, cancelled: boolean) => {
    const d = drag.current;
    drag.current = null;
    if (!d || e.pointerId !== d.id || !d.active) return;
    justDragged.current = true;
    setTimeout(() => (justDragged.current = false), 0);
    const y = Math.max(0, e.clientY - d.y0);
    const first = d.samples[0];
    const last = d.samples[d.samples.length - 1];
    const speed = first && last && last.t > first.t ? (last.y - first.y) / (last.t - first.t) : 0;
    if (!cancelled && (y > DISMISS_PX || speed > DISMISS_SPEED)) requestClose();
    else place('translate3d(0,0,0)', true, 1);
  };

  // Le contenu tout en haut tiré vers le bas : on empêche le défilement natif pour que les
  // pointer events continuent (sans cela, le navigateur annule le geste en pointercancel).
  useEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    let start: { y: number; top: boolean } | null = null;
    const onStart = (e: TouchEvent) => {
      start = { y: e.touches[0].clientY, top: el.scrollTop <= 0 };
    };
    const onMove = (e: TouchEvent) => {
      if (isDesktopRef.current || !e.cancelable) return;
      if (drag.current?.active) {
        e.preventDefault();
        return;
      }
      if (start?.top && el.scrollTop <= 0 && e.touches[0].clientY - start.y > 0) e.preventDefault();
    };
    el.addEventListener('touchstart', onStart, { passive: true });
    el.addEventListener('touchmove', onMove, { passive: false });
    return () => {
      el.removeEventListener('touchstart', onStart);
      el.removeEventListener('touchmove', onMove);
    };
  }, []);

  // ───────────── Données
  const [loadError, setLoadError] = useState<string | null>(null);
  // Modifications en attente d'enregistrement (cases cochées à la suite) : une relecture du ticket pendant ce
  // temps montrerait l'état d'avant, puis la case reviendrait.
  // Par ticket : la fiche peut passer à un autre ticket pendant qu'un enregistrement attend encore.
  const pendingRef = useRef(new Map<number, number>());
  const queueRef = useRef<Promise<void>>(Promise.resolve());
  /** Dernière fiche donnée par le serveur (lecture ou écriture) : sa `version` est celle du corps réellement
   * enregistré, même quand l'affichage montre encore une case cochée en attente. */
  const serverRef = useRef<TicketFull | null>(null);
  const failedRef = useRef(false);
  const load = useCallback(async () => {
    try {
      const fresh = await call<TicketFull>(`/tickets/${number}`);
      // La fiche est passée à un autre ticket pendant la lecture : cette réponse n'est plus la sienne.
      if (numberRef.current !== number) return;
      serverRef.current = fresh;
      if ((pendingRef.current.get(number) ?? 0) > 0) return;
      setT(fresh);
      setLoadError(null);
    } catch (e) {
      if (numberRef.current !== number) return;
      // Pas de toast : l'erreur s'affiche dans la fiche, avec « Réessayer ».
      setLoadError((e as Error).message);
    }
  }, [number]);
  const loadRef = useRef(load);
  loadRef.current = load;

  // Rappels du ticket : la todo vit sur le Mac, inutile de relire tout le ticket sur GitHub.
  useEffect(() => {
    if (!todoRefreshKey) return;
    let gone = false;
    void call<Todo[]>('/todos')
      .then((rows) => {
        if (gone) return;
        setT((cur) => (cur ? { ...cur, todo_list: rows.filter((r) => r.ticket === number) } : cur));
      })
      .catch(() => undefined);
    return () => {
      gone = true;
    };
  }, [todoRefreshKey, number]);

  useEffect(() => {
    setT(null);
    setLoadError(null);
    setEditTitle(null);
    setEditDesc(null);
    setAdding(null);
    setDescOpen(false);
    setFolds(new Set());
    setAllSteps(false);
    setStepsPin(null);
    // Brouillons du ticket d'avant : jamais envoyés sur celui-ci.
    setComment('');
    setNewStep('');
    setNewPart('');
    setRemTitle('');
    setRemAt('');
    setLinkNum('');
    scrollRef.current?.scrollTo({ top: 0 });
  }, [number]);
  useEffect(() => {
    void load();
  }, [load, refreshKey]);

  /** Modification du ticket : visible tout de suite (optimistic), enregistrée dans l'ordre des clics. Deux
   * PATCH en même temps se répondraient dans le désordre : ils passent l'un après l'autre, et seule la réponse
   * du dernier remplace l'état affiché. */
  const patch = (body: Record<string, unknown>, optimistic?: (x: TicketFull) => TicketFull) => {
    const forNumber = number;
    const pending = pendingRef.current;
    if (optimistic) setT((cur) => (cur && cur.number === forNumber ? optimistic(cur) : cur));
    pending.set(forNumber, (pending.get(forNumber) ?? 0) + 1);
    setBusy(true);
    const run = queueRef.current.then(async () => {
      try {
        const saved = await call<TicketFull>(`/tickets/${number}`, {
          method: 'PATCH',
          body: JSON.stringify(body),
        });
        // Enregistré, mais la fiche n'a pas pu être relue (GitHub lent) : on le dit, et elle sera relue.
        const partial = saved as Partial<TicketFull> & { saved?: boolean; warning?: string };
        if (partial.saved && partial.title === undefined) {
          toast.warning(partial.warning ?? 'Enregistré, fiche à relire');
          failedRef.current = true;
          return true;
        }
        if (numberRef.current === forNumber) serverRef.current = saved;
        if (pending.get(forNumber) === 1 && numberRef.current === forNumber) setT(saved);
        return true;
      } catch (e) {
        toast.error((e as Error).message);
        failedRef.current = true; // l'état affiché est faux : relu quand la file est vide
        return false;
      } finally {
        const left = (pending.get(forNumber) ?? 1) - 1;
        pending.set(forNumber, left);
        if (left === 0) {
          setBusy(false);
          if (failedRef.current) {
            failedRef.current = false;
            if (numberRef.current === forNumber) void loadRef.current();
          }
          onChanged();
        }
      }
    });
    queueRef.current = run.then(
      () => undefined,
      () => undefined
    );
    return run;
  };

  const createPart = async () => {
    const title = newPart.trim();
    if (!title) return;
    setNewPart('');
    setBusy(true);
    try {
      const child = await call<TicketFull & { warning?: string }>('/tickets', {
        method: 'POST',
        body: JSON.stringify({ title, parent: number, labels: t?.labels ?? [] }),
      });
      if (child.warning) toast.warning(child.warning, { duration: 10000 });
      else toast.success(`Partie #${child.number} créée`);
      await load();
      onChanged();
    } catch (e) {
      toast.error(`Création impossible : ${(e as Error).message}`);
      setNewPart((cur) => cur || title);
    } finally {
      setBusy(false);
    }
  };

  const upload = async (files: FileList | File[]) => {
    const list = Array.from(files);
    if (!list.length) return;
    setBusy(true);
    try {
      for (const f of list) {
        const fd = new FormData();
        fd.append('file', f);
        await call(`/tickets/${number}/files`, { method: 'POST', body: fd });
      }
      toast.success(list.length > 1 ? `${list.length} fichiers joints` : 'Fichier joint');
      await load();
      onChanged();
    } catch (e) {
      toast.error(`Envoi impossible : ${(e as Error).message}`);
    } finally {
      setBusy(false);
    }
  };

  // Suppression différée : le fichier disparaît tout de suite, l'appel ne part qu'après 5 s.
  const removeFile = (name: string) => {
    const n = number;
    const key = `${n}:${name}`;
    if (pendingDeletes.current.has(key)) return;
    const unhide = () =>
      setHiddenFiles((s) => {
        const next = new Set(s);
        next.delete(key);
        return next;
      });
    setHiddenFiles((s) => new Set(s).add(key));
    const timer = setTimeout(async () => {
      pendingDeletes.current.delete(key);
      try {
        await call(`/tickets/${n}/files/${encodeURIComponent(name)}`, { method: 'DELETE' });
        onChanged();
        if (numberRef.current === n) await loadRef.current();
      } catch (e) {
        toast.error(`Suppression impossible : ${(e as Error).message}`);
      } finally {
        unhide();
      }
    }, 5000);
    pendingDeletes.current.set(key, timer);
    toast('Fichier supprimé', {
      duration: 5000,
      action: {
        label: 'Annuler',
        onClick: () => {
          const pending = pendingDeletes.current.get(key);
          if (pending === undefined) return;
          clearTimeout(pending);
          pendingDeletes.current.delete(key);
          unhide();
        },
      },
    });
  };

  const addReminder = async () => {
    const raw = remTitle.trim();
    if (!raw) return;
    // Sans date choisie, la date est lue dans le texte, comme dans la Todo (« relancer Paul demain 9h »).
    const found = remAt ? null : parseWhen(raw, macNow());
    const recur = found?.recur ?? '';
    try {
      const item = await call<Todo>('/todos', {
        method: 'POST',
        body: JSON.stringify({
          title: (found && stripWhen(raw, found.match)) || raw,
          remind_at: remAt || found?.remindAt || '',
          remind_ts: found ? whenInstant(found) : null,
          recur,
          recur_anchor: found?.recurAnchor ?? '',
          ticket: number,
          project: profileNow().ticket_project,
        }),
      });
      if (found && item.remind_at)
        toast.success(
          `Rappel posé : ${shortDate(item.remind_at)}${recur ? `, puis ${RECUR_LABELS[recur as Recur]}` : ''}`
        );
      setRemTitle('');
      setRemAt('');
      setAdding(null);
      await load();
      onChanged();
    } catch (e) {
      toast.error((e as Error).message);
    }
  };

  const toggleTodo = async (id: number, done: boolean) => {
    setT((x) =>
      x ? { ...x, todo_list: x.todo_list.map((y) => (y.id === id ? { ...y, done } : y)) } : x
    );
    try {
      await call(`/todos/${id}`, { method: 'PATCH', body: JSON.stringify({ done }) });
    } catch (e) {
      toast.error(`Tâche non enregistrée : ${(e as Error).message}`);
      void load();
    }
    onChanged();
  };

  const description = useMemo(() => splitTicketBody(t?.body ?? '').description, [t?.body]);
  // Ce qui est écrit et pas encore envoyé : fermer la fiche ou passer à un autre ticket le perdrait.
  draftRef.current = [
    editDesc !== null && editDesc.trim() !== description,
    comment,
    newStep,
    newPart,
    remTitle,
    linkNum,
  ].some((x) => (typeof x === 'string' ? x.trim() !== '' : x));
  useEffect(() => {
    openDraft = draftRef.current ? number : null;
    return () => {
      openDraft = null;
    };
  });

  /** Description modifiée : envoyée avec la version lue ; refusée (409) si le corps a changé entre-temps (étape
   * cochée ailleurs, Claude qui l'a réécrit). Le texte tapé reste alors dans le champ, la fiche est relue. */
  const saveDescription = () => {
    if (editDesc === null || !t || savingDesc) return;
    const sent = editDesc;
    if (sent.trim() === description) {
      setEditDesc(null);
      return;
    }
    const forNumber = number;
    const pending = pendingRef.current;
    pending.set(forNumber, (pending.get(forNumber) ?? 0) + 1);
    setSavingDesc(true);
    // Dans la file des écritures, après les cases cochées encore en route : le corps et la version de base sont
    // ceux que le serveur vient de rendre, pas ceux d'avant ces cases.
    const run = queueRef.current.then(async () => {
      const base = serverRef.current?.number === forNumber ? serverRef.current : t;
      try {
        const saved = await call<TicketFull>(`/tickets/${forNumber}`, {
          method: 'PATCH',
          body: JSON.stringify({
            body: withDescription(base.body, sent),
            expected_version: base.version,
          }),
        });
        if (numberRef.current === forNumber) {
          serverRef.current = saved;
          if (pending.get(forNumber) === 1) setT(saved);
          setEditDesc(null);
        }
        onChanged();
      } catch (e) {
        if (e instanceof HttpError && e.status === 409) {
          toast.error(
            'Le ticket a changé entre-temps : la fiche est relue, ton texte est gardé. Enregistre à nouveau.'
          );
          failedRef.current = true;
        } else toast.error((e as Error).message);
      } finally {
        const left = (pending.get(forNumber) ?? 1) - 1;
        pending.set(forNumber, left);
        if (numberRef.current === forNumber) setSavingDesc(false);
        if (left === 0 && failedRef.current) {
          failedRef.current = false;
          if (numberRef.current === forNumber) void loadRef.current();
        }
      }
    });
    queueRef.current = run.then(
      () => undefined,
      () => undefined
    );
  };

  // Description repliée au-delà de quatre lignes.
  useEffect(() => {
    const el = descRef.current;
    if (!el) return;
    const measure = () => {
      if (!descOpen) setDescLong(el.scrollHeight > el.clientHeight + 2);
    };
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, [description, descOpen]);

  // Un ticket d'un autre dépôt se délie par son nom complet (« autre/depot#3 »), jamais par son seul numéro.
  const unlink = (r: TicketRef, kind: string) =>
    void patch({ link: r.external && r.label ? r.label : r.number, link_kind: kind, unlink: true });

  const startAdding = (kind: AddKind) => {
    setAdding(kind);
    // La rubrique reste ouverte après l'ajout (il s'y voit), et le plan déplié : rien ne bouge sous un clic en cours.
    if (kind === 'step') setAllSteps(true);
    else setFolds((prev) => new Set(prev).add(kind === 'part' ? 'parts' : 'attached'));
    requestAnimationFrame(() =>
      sectionRefs.current[kind]?.scrollIntoView({ block: 'nearest', behavior: smoothScroll() })
    );
  };
  /** Champ d'ajout refermé (Échap, Annuler) : son texte part avec lui, après une question s'il y en avait. Gardé
   * caché, il faisait demander « Abandonner ce que tu as écrit ? » à la fermeture sans rien de visible. */
  const cancelAdding = () => {
    const fields: Partial<Record<AddKind, [string, (v: string) => void]>> = {
      step: [newStep, setNewStep],
      part: [newPart, setNewPart],
      link: [linkNum, setLinkNum],
      reminder: [remTitle, setRemTitle],
    };
    const field = adding ? fields[adding] : undefined;
    if (field && field[0].trim() && !window.confirm('Abandonner ce que tu as écrit ?')) return;
    field?.[1]('');
    if (adding === 'reminder') setRemAt('');
    setAdding(null);
  };
  const stopOnEscape = (e: React.KeyboardEvent) => {
    if (e.key === 'Escape') {
      e.stopPropagation();
      cancelAdding();
    }
  };

  const copyLink = () => {
    if (!t) return;
    navigator.clipboard.writeText(t.url).then(
      () => toast.success('Lien copié'),
      () => toast.error('Copie impossible')
    );
  };

  const files = t ? t.file_list.filter((f) => !hiddenFiles.has(`${number}:${f.name}`)) : [];
  const hasLinks = t ? t.blocked_by_all.length + t.blocking.length > 0 : false;
  const showParts = t ? t.children.length > 0 || adding === 'part' : false;
  const showLinks = hasLinks || adding === 'link';
  const showFiles = files.length > 0 || adding === 'file';
  const showReminders = t ? t.todo_list.length > 0 || adding === 'reminder' : false;
  const attached = t
    ? files.length + t.blocked_by_all.length + t.blocking.length + t.todo_list.length
    : 0;

  /** Rubrique où s'ajoute `adding` : dépliée tant qu'on y écrit. */
  const addingFold: FoldId | null =
    adding === 'part' ? 'parts' : adding && adding !== 'step' ? 'attached' : null;
  // Un texte en cours ne se cache pas : la fermeture de la fiche le demanderait sans rien montrer.
  const isOpen = (id: FoldId) =>
    folds.has(id) || addingFold === id || (id === 'journal' && comment.trim() !== '');
  const toggleFold = (id: FoldId) => {
    if (id === 'journal' && comment.trim()) return;
    if (addingFold === id) cancelAdding();
    const open = isOpen(id);
    setFolds((prev) => {
      const next = new Set(prev);
      if (open) next.delete(id);
      else next.add(id);
      return next;
    });
  };
  const showActivity = () => {
    setFolds((prev) => new Set(prev).add('journal'));
    requestAnimationFrame(() =>
      activityRef.current?.scrollIntoView({ behavior: smoothScroll(), block: 'start' })
    );
  };

  const steps = t?.steps ?? [];
  const stepsDone = steps.filter((s) => s.done).length;
  const nextStep = steps.findIndex((s) => !s.done);
  const stepsFrom = stepsPin ?? (nextStep < 0 ? steps.length : nextStep) - 2;
  const stepsTo = Math.max(stepsFrom + 2, nextStep);
  const shownSteps =
    steps.length <= STEPS_SHOWN || allSteps || adding === 'step'
      ? steps
      : steps.filter((_, i) => i >= stepsFrom && i <= stepsTo);
  const hiddenSteps = steps.length - shownSteps.length;

  const runningSessions = sessions.filter(
    (s) => s.state === 'running' || live.some((a) => a.conversation_id === s.conversation_id)
  ).length;
  const sessionCount = sessions.length + elsewhere.length;
  const confide = () =>
    requestClose(() => leaveHistoryThen(() => onAsk(ticketPrompt(number, t?.title ?? ''), number)));

  return (
    <div
      className="fixed inset-0 z-50 flex items-end justify-center lg:items-stretch lg:justify-end lg:p-2.5"
      role="dialog"
      aria-modal="true"
      {...(t ? { 'aria-labelledby': titleId } : { 'aria-label': `Ticket #${number}` })}
    >
      <button
        ref={backdropRef}
        type="button"
        tabIndex={-1}
        aria-hidden="true"
        className="absolute inset-0 bg-black/50 opacity-0"
        onClick={() => requestClose()}
        aria-label="Fermer"
      />
      <div
        ref={panelRef}
        tabIndex={-1}
        onKeyDown={trapFocus}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={(e) => endDrag(e, false)}
        onPointerCancel={(e) => endDrag(e, true)}
        onClickCapture={(e) => {
          if (justDragged.current) {
            e.preventDefault();
            e.stopPropagation();
          }
        }}
        onDragOver={(e) => {
          if (e.dataTransfer.types.includes('Files')) {
            e.preventDefault();
            setDropping(true);
          }
        }}
        onDragLeave={(e) => e.currentTarget === e.target && setDropping(false)}
        onDrop={(e) => {
          if (!e.dataTransfer.files.length) return;
          e.preventDefault();
          setDropping(false);
          void upload(e.dataTransfer.files);
        }}
        className={cx(
          'glass-thick settings-sheet rounded-t-glass lg:rounded-glass relative flex h-[calc(100dvh-env(safe-area-inset-top)-12px)] w-full flex-col overflow-hidden outline-none lg:h-full lg:w-[560px]',
          dropping && 'ring-sys-blue/70 ring-2'
        )}
      >
        {/* Au-dessus du contenu qui défile : le menu « … » descend dessus. */}
        <div data-sheet-grip className="relative z-10 shrink-0 touch-none lg:touch-auto">
          <span
            aria-hidden
            className="bg-label-3 mx-auto mt-2 block h-[5px] w-9 rounded-full lg:hidden"
          />
          <header className="grid grid-cols-[1fr_auto_1fr] items-center px-4 pt-2 pb-2 lg:px-3.5 lg:pt-3.5">
            <span />
            <span className="text-label-2 text-body lg:text-subhead flex items-center gap-1.5 tabular-nums">
              #{number}
              {busy && <Loader2 className="h-3.5 w-3.5 animate-spin" aria-label="Enregistrement" />}
            </span>
            <div className="justify-self-end">
              <BarActions>
                {t && (
                  <GlassMenu
                    align="end"
                    className="w-72"
                    label="Plus d'actions"
                    trigger={(open, toggle) => (
                      <IconButton
                        bare
                        icon={Ellipsis}
                        label="Plus d'actions"
                        popup="menu"
                        expanded={open}
                        onClick={toggle}
                      />
                    )}
                  >
                    {(close) => (
                      <>
                        {/* Le bouton du bas suit la situation ; repartir de zéro reste possible d'ici. */}
                        {(agent.kind === 'external' ||
                          agent.kind === 'resume' ||
                          agent.kind === 'awaiting') && (
                          <>
                            <MenuItem
                              icon={Sparkles}
                              label={
                                agent.kind === 'external'
                                  ? 'Confier à Claude quand même'
                                  : 'Nouvelle session Claude'
                              }
                              action
                              onClick={() => {
                                close();
                                confide();
                              }}
                            />
                            <MenuSeparator />
                          </>
                        )}
                        <MenuItem
                          icon={Pencil}
                          label="Renommer"
                          action
                          onClick={() => {
                            close();
                            cancelEdit.current = false;
                            setEditTitle(t.title);
                          }}
                        />
                        <MenuItem
                          icon={FileText}
                          label={
                            description ? 'Modifier la description' : 'Ajouter une description'
                          }
                          action
                          onClick={() => {
                            close();
                            // Déjà en cours d'écriture : le texte tapé reste.
                            setEditDesc((cur) => cur ?? description);
                          }}
                        />
                        <MenuItem
                          icon={Paperclip}
                          label="Joindre un fichier"
                          action
                          onClick={() => {
                            close();
                            fileInput.current?.click();
                          }}
                        />
                        <MenuSeparator />
                        <MenuItem
                          icon={Copy}
                          label="Copier le lien"
                          action
                          onClick={() => {
                            close();
                            copyLink();
                          }}
                        />
                        <MenuItem
                          icon={ExternalLink}
                          label="Ouvrir sur GitHub"
                          action
                          onClick={() => {
                            close();
                            window.open(t.url, '_blank', 'noopener,noreferrer');
                          }}
                        />
                      </>
                    )}
                  </GlassMenu>
                )}
                <IconButton
                  bare
                  icon={X}
                  label="Fermer"
                  buttonRef={closeBtnRef}
                  onClick={() => requestClose()}
                />
              </BarActions>
            </div>
          </header>
        </div>

        <input
          ref={fileInput}
          type="file"
          multiple
          hidden
          onChange={(e) => {
            if (e.target.files) void upload(e.target.files);
            e.target.value = '';
          }}
        />

        <div
          ref={scrollRef}
          className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-4 pt-1 pb-[calc(env(safe-area-inset-bottom)+124px)] lg:px-5 lg:pb-28"
        >
          {!t && preview ? (
            <div aria-busy={!loadError}>
              <h2 className="text-label text-title2 font-semibold tracking-[-0.01em]">
                {preview.title}
              </h2>
              {preview.labels.length > 0 && (
                <div className="text-footnote mt-2 flex flex-wrap gap-x-3 gap-y-1">
                  {preview.labels.map((l) => (
                    <LabelChip key={l} name={l} />
                  ))}
                </div>
              )}
              <p className="text-subhead text-label-2 mt-3 flex min-h-11 items-center gap-2 lg:min-h-8">
                <span className={cx('h-2 w-2 rounded-full', STATUS_META[preview.status].dot)} />
                {STATUS_META[preview.status].label}
              </p>
              {preview.next_step && (
                <p className="text-subhead text-label-2 mt-2">
                  <span className="text-label font-medium">Prochaine étape : </span>
                  {preview.next_step}
                </p>
              )}
              {loadError ? (
                <LoadFailed message={loadError} onRetry={() => void load()} />
              ) : (
                <Loader2 className="text-label-2 mx-auto mt-10 h-5 w-5 animate-spin" />
              )}
            </div>
          ) : !t ? (
            loadError ? (
              <LoadFailed message={loadError} onRetry={() => void load()} />
            ) : (
              <Loader2 className="text-label-2 mx-auto mt-16 h-5 w-5 animate-spin" />
            )
          ) : (
            <>
              {t.parent &&
                (t.parent.external ? (
                  <a
                    href={t.parent.url}
                    target="_blank"
                    rel="noopener noreferrer"
                    title="Ticket d'un autre dépôt : s'ouvre sur GitHub"
                    className="text-label-2 hover:text-label text-footnote mb-1 flex min-h-11 max-w-full items-center gap-1.5 transition-colors lg:min-h-7"
                  >
                    <CornerDownRight className="h-3.5 w-3.5 shrink-0" />
                    <span className="truncate">
                      Partie de {refLabel(t.parent)} · {t.parent.title}
                    </span>
                    <ExternalLink className="h-3.5 w-3.5 shrink-0" />
                  </a>
                ) : (
                  <button
                    type="button"
                    onClick={() => openTicket(t.parent!.number)}
                    className="text-label-2 hover:text-label text-footnote mb-1 flex min-h-11 max-w-full items-center gap-1.5 transition-colors lg:min-h-7"
                  >
                    <CornerDownRight className="h-3.5 w-3.5 shrink-0" />
                    <span className="truncate">
                      Partie de #{t.parent.number} · {t.parent.title}
                    </span>
                  </button>
                ))}
              {editTitle === null ? (
                <h2
                  id={titleId}
                  tabIndex={-1}
                  onClick={() => {
                    cancelEdit.current = false;
                    setEditTitle(t.title);
                  }}
                  className="text-label text-title2 cursor-text font-semibold tracking-[-0.01em]"
                  title="Toucher pour renommer"
                >
                  {t.title}
                </h2>
              ) : (
                <input
                  id={titleId}
                  autoFocus
                  aria-label="Titre du ticket"
                  value={editTitle}
                  onChange={(e) => setEditTitle(e.target.value)}
                  onBlur={() => {
                    if (!cancelEdit.current && editTitle.trim() && editTitle !== t.title)
                      void patch({ title: editTitle.trim() }, (x) => ({
                        ...x,
                        title: editTitle.trim(),
                      }));
                    cancelEdit.current = false;
                    setEditTitle(null);
                    // Validé ou annulé au clavier : le focus revient sur le titre, pas sur la page.
                    if (keyBlur.current) {
                      keyBlur.current = false;
                      requestAnimationFrame(() => document.getElementById(titleId)?.focus());
                    }
                  }}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') {
                      keyBlur.current = true;
                      e.currentTarget.blur();
                    }
                    if (e.key === 'Escape') {
                      e.stopPropagation();
                      cancelEdit.current = true;
                      keyBlur.current = true;
                      e.currentTarget.blur();
                    }
                  }}
                  className="bg-fill-3 text-label text-title2 focus:ring-sys-blue/50 -mx-2 w-[calc(100%+16px)] rounded-[12px] px-2 py-1 font-semibold outline-none focus:ring-2"
                />
              )}
              <div className="mt-3 flex flex-wrap items-center gap-2">
                <GlassMenu
                  label="Statut"
                  trigger={(open, toggle) => (
                    <button
                      type="button"
                      onClick={toggle}
                      aria-haspopup="menu"
                      aria-expanded={open}
                      aria-label={`Statut : ${STATUS_META[t.status].label}`}
                      className="bg-fill-2 hover:bg-fill text-label text-footnote hit-44 relative flex h-[34px] items-center gap-2 rounded-full pr-2.5 pl-3.5 font-medium transition-colors active:scale-[0.97] lg:h-8"
                    >
                      <span className={cx('h-2 w-2 rounded-full', STATUS_TONE[t.status])} />
                      {STATUS_META[t.status].label}
                      <ChevronDown className="text-label-2 h-4 w-4 lg:h-3.5 lg:w-3.5" />
                    </button>
                  )}
                >
                  {(close) =>
                    STATUSES.map((s) => (
                      <MenuItem
                        key={s}
                        icon={Circle}
                        tone={STATUS_META[s].text}
                        label={STATUS_META[s].label}
                        checked={s === t.status}
                        onClick={() => {
                          close();
                          if (s !== t.status)
                            void patch({ status: s }, (x) => ({ ...x, status: s }));
                        }}
                      />
                    ))
                  }
                </GlassMenu>
                {t.labels.map((l) => (
                  <span
                    key={l}
                    className="bg-fill-3 text-label-2 text-footnote flex h-[34px] items-center rounded-full px-3.5 lg:h-8"
                  >
                    {LABEL_NAME[l] ?? l}
                  </span>
                ))}
              </div>

              {t.blocked_by.length > 0 && (
                <p className="text-sys-red text-subhead lg:text-footnote mt-3 flex items-center gap-2">
                  <Lock className="h-4 w-4 shrink-0 lg:h-3.5 lg:w-3.5" />
                  Attend {t.blocked_by.map(refLabel).join(', ')} avant de pouvoir avancer.
                </p>
              )}

              {editDesc !== null ? (
                <div className="mt-5">
                  <textarea
                    autoFocus
                    aria-label="Description du ticket"
                    value={editDesc}
                    onChange={(e) => setEditDesc(e.target.value)}
                    readOnly={savingDesc}
                    onKeyDown={(e) => {
                      // Saisie en cours dans une méthode d'entrée (japonais, chinois…) : Échap et Entrée sont à elle.
                      if (e.nativeEvent.isComposing || e.keyCode === 229) return;
                      if (e.key === 'Escape') {
                        e.stopPropagation();
                        if (
                          editDesc.trim() === description ||
                          window.confirm('Abandonner les changements de la description ?')
                        )
                          setEditDesc(null);
                      }
                      if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) saveDescription();
                    }}
                    rows={Math.min(16, Math.max(5, editDesc.split('\n').length + 1))}
                    placeholder="Contexte, objectif, liens… (Markdown)"
                    className="bg-fill-3 text-label placeholder:text-label-3 focus:ring-sys-blue/50 text-body lg:text-subhead w-full resize-y rounded-[12px] px-3 py-2 leading-relaxed outline-none focus:ring-2"
                  />
                  <p className="text-label-3 text-footnote lg:text-caption1 mt-1">
                    Le plan se modifie avec ses cases, plus bas.
                  </p>
                  <div className="mt-2 flex gap-2">
                    <button
                      type="button"
                      disabled={savingDesc}
                      onClick={() => saveDescription()}
                      className="bg-sys-blue-fill text-body lg:text-footnote flex min-h-11 items-center rounded-full px-4 font-semibold text-white disabled:opacity-50 lg:min-h-8"
                    >
                      {savingDesc ? 'Enregistrement…' : 'Enregistrer'}
                    </button>
                    <button
                      type="button"
                      disabled={savingDesc}
                      onClick={() => setEditDesc(null)}
                      className="text-sys-blue text-body lg:text-footnote flex min-h-11 items-center rounded-full px-3 disabled:opacity-50 lg:min-h-8"
                    >
                      Annuler
                    </button>
                  </div>
                </div>
              ) : description ? (
                <div className="mt-5">
                  <div
                    ref={descRef}
                    className={cx(
                      MARKDOWN,
                      !descOpen &&
                        'max-h-[4lh] overflow-hidden [&_:is(p,ul,ol)]:my-0 [&_:is(p,ul,ol)+:is(p,ul,ol)]:mt-[1lh]'
                    )}
                  >
                    <Streamdown rehypePlugins={ticketRehypePlugins}>{description}</Streamdown>
                  </div>
                  <div className="flex flex-wrap gap-x-3">
                    {(descLong || descOpen) && (
                      <button
                        type="button"
                        onClick={() => setDescOpen((o) => !o)}
                        aria-expanded={descOpen}
                        className="text-sys-blue text-body lg:text-subhead -ml-1 flex min-h-11 items-center px-1 lg:min-h-8"
                      >
                        {descOpen ? 'Moins' : 'Plus'}
                      </button>
                    )}
                  </div>
                </div>
              ) : null}

              <Section
                title="Plan"
                sectionRef={(el) => {
                  sectionRefs.current.step = el;
                }}
                aside={
                  steps.length > 0 && (
                    <span className="text-label-2 text-footnote tabular-nums">
                      {stepsDone} sur {steps.length}
                    </span>
                  )
                }
              >
                {/* Sans overflow-hidden : le menu « Ajouter… » de la dernière ligne en sort. */}
                <div className="cell rounded-card">
                  <div className="rounded-t-card overflow-hidden">
                    {steps.length > 0 && (
                      <ul>
                        {shownSteps.map((s) => (
                          <li key={s.index} className={cx(SEP, 'before:left-12')}>
                            <button
                              type="button"
                              role="checkbox"
                              aria-checked={s.done}
                              aria-label={s.text}
                              // Cochée tout de suite ; les enregistrements passent dans l'ordre (patch).
                              onClick={() => {
                                setStepsPin(stepsFrom);
                                // Le texte accompagne l'index : si le plan a changé ailleurs entre-temps,
                                // le serveur refuse au lieu de cocher une autre étape.
                                void patch(
                                  { step: s.index, step_text: s.text, step_done: !s.done },
                                  (x) => ({
                                    ...x,
                                    steps: x.steps.map((y) =>
                                      y.index === s.index ? { ...y, done: !s.done } : y
                                    ),
                                  })
                                );
                              }}
                              className={cx(
                                'flex min-h-11 w-full items-start gap-3 px-4 py-3 text-left lg:min-h-9 lg:py-2',
                                ROW_HOVER
                              )}
                            >
                              <span className="pt-px">
                                <RoundCheck done={s.done} tone="green" />
                              </span>
                              <span
                                className={cx(
                                  'text-body lg:text-subhead',
                                  s.done ? 'text-label-2' : 'text-label'
                                )}
                              >
                                {s.text}
                              </span>
                            </button>
                          </li>
                        ))}
                      </ul>
                    )}
                    {steps.length > STEPS_SHOWN &&
                      (hiddenSteps > 0 || allSteps) &&
                      adding !== 'step' && (
                        <button
                          type="button"
                          onClick={() => {
                            setStepsPin(null);
                            setAllSteps((v) => !v);
                          }}
                          aria-expanded={allSteps}
                          className={cx(
                            'text-sys-blue text-body lg:text-subhead flex min-h-11 w-full items-center px-4 text-left before:left-12 lg:min-h-9',
                            SEP,
                            ROW_HOVER
                          )}
                        >
                          {allSteps
                            ? 'Réduire le plan'
                            : `${hiddenSteps} autre${hiddenSteps > 1 ? 's' : ''} étape${hiddenSteps > 1 ? 's' : ''}`}
                        </button>
                      )}
                    {adding === 'step' && (
                      <AddRow
                        sep={t.steps.length > 0}
                        onSubmit={() => {
                          if (!newStep.trim()) return;
                          const text = newStep.trim();
                          // L'étape apparaît tout de suite ; le serveur rend ensuite la liste exacte.
                          const forNumber = number;
                          void patch({ add_steps: [text] }, (x) => ({
                            ...x,
                            steps: [
                              ...x.steps,
                              {
                                index: x.steps.length,
                                text,
                                done: false,
                              },
                            ],
                          })).then((ok) => {
                            if (!ok && numberRef.current === forNumber)
                              setNewStep((cur) => cur || text);
                          });
                          setNewStep('');
                        }}
                      >
                        <input
                          autoFocus
                          value={newStep}
                          onChange={(e) => setNewStep(e.target.value)}
                          onKeyDown={stopOnEscape}
                          onBlur={() => !newStep.trim() && setAdding(null)}
                          placeholder="Nouvelle étape"
                          aria-label="Nouvelle étape"
                          className={INPUT}
                        />
                      </AddRow>
                    )}
                  </div>
                  <GlassMenu
                    label="Ajouter"
                    trigger={(open, toggle) => (
                      <button
                        type="button"
                        onClick={toggle}
                        aria-haspopup="menu"
                        aria-expanded={open}
                        className={cx(
                          'text-sys-blue text-body lg:text-subhead rounded-b-card flex min-h-11 w-full items-center px-4 text-left lg:min-h-9',
                          steps.length > 0 || adding === 'step'
                            ? 'before:bg-separator relative before:absolute before:top-0 before:right-0 before:left-4 before:h-px'
                            : 'rounded-t-card',
                          ROW_HOVER
                        )}
                      >
                        Ajouter…
                      </button>
                    )}
                  >
                    {(close) => (
                      <>
                        <MenuItem
                          icon={ListChecks}
                          label="Une étape"
                          action
                          onClick={() => {
                            close();
                            startAdding('step');
                          }}
                        />
                        <MenuItem
                          icon={Layers}
                          label="Une partie"
                          action
                          hint={`Sous-ticket de #${number}`}
                          onClick={() => {
                            close();
                            startAdding('part');
                          }}
                        />
                        <MenuItem
                          icon={Link2}
                          label="Un lien"
                          action
                          hint="Bloqué par, bloque, partie"
                          onClick={() => {
                            close();
                            startAdding('link');
                          }}
                        />
                        <MenuItem
                          icon={Paperclip}
                          label="Un fichier"
                          action
                          hint="Capture, log, maquette"
                          onClick={() => {
                            close();
                            fileInput.current?.click();
                            startAdding('file');
                          }}
                        />
                        <MenuItem
                          icon={Bell}
                          label="Un rappel"
                          action
                          onClick={() => {
                            close();
                            startAdding('reminder');
                          }}
                        />
                      </>
                    )}
                  </GlassMenu>
                </div>
              </Section>

              <div className="cell rounded-card mt-7 overflow-hidden">
                {sessionCount > 0 && onOpenConversation && (
                  <Fold
                    title="Sessions Claude"
                    value={runningSessions > 0 ? `${runningSessions} en cours` : sessionCount}
                    open={isOpen('sessions')}
                    onToggle={() => toggleFold('sessions')}
                  >
                    {sessions.length > 0 && (
                      <ClaudeSessionList
                        sessions={sessions}
                        live={live}
                        onStop={onStopSession}
                        onOpen={(cid) =>
                          requestClose(() => leaveHistoryThen(() => onOpenConversation(cid)))
                        }
                      />
                    )}
                    {elsewhere.length > 0 && onOpenConversation && (
                      <Sub title="Autres dépôts">
                        <ClaudeSessionList
                          sessions={elsewhere}
                          live={[]}
                          showRepo
                          onOpen={(cid) =>
                            requestClose(() => leaveHistoryThen(() => onOpenConversation(cid)))
                          }
                        />
                      </Sub>
                    )}
                  </Fold>
                )}
                {showParts && (
                  <Fold
                    title="Parties"
                    value={
                      t.children.length > 0 &&
                      `${t.children.filter((c) => c.status === 'fait').length} sur ${t.children.length}`
                    }
                    open={isOpen('parts')}
                    onToggle={() => toggleFold('parts')}
                    sectionRef={(el) => {
                      sectionRefs.current.part = el;
                    }}
                  >
                    <div>
                      {t.children.length > 0 && (
                        <ul>
                          {t.children.map((c) => (
                            <RefRow
                              key={refLabel(c)}
                              r={c}
                              onOpen={openTicket}
                              onRemove={() => unlink(c, 'enfant')}
                            />
                          ))}
                        </ul>
                      )}
                      {adding === 'part' && (
                        <AddRow sep={t.children.length > 0} onSubmit={() => void createPart()}>
                          <input
                            autoFocus
                            value={newPart}
                            onChange={(e) => setNewPart(e.target.value)}
                            onKeyDown={stopOnEscape}
                            onBlur={() => !newPart.trim() && setAdding(null)}
                            placeholder={`Nouvelle partie (sous-ticket de #${number})`}
                            aria-label="Nouvelle partie"
                            className={INPUT}
                          />
                        </AddRow>
                      )}
                    </div>
                  </Fold>
                )}
                {(t.prs?.length ?? 0) > 0 && (
                  <Fold
                    title="Pull requests"
                    value={[t.prs.length, ciLabel(t.prs)].filter(Boolean).join(', ')}
                    open={isOpen('prs')}
                    onToggle={() => toggleFold('prs')}
                  >
                    <PullRequestList prs={t.prs} />
                  </Fold>
                )}
                {(showLinks || showFiles || showReminders) && (
                  <Fold
                    title="Fichiers, liens et rappels"
                    value={attached > 0 && attached}
                    open={isOpen('attached')}
                    onToggle={() => toggleFold('attached')}
                  >
                    {showFiles && (
                      <Sub
                        title="Fichiers"
                        sectionRef={(el) => {
                          sectionRefs.current.file = el;
                        }}
                        aside={
                          <button
                            type="button"
                            onClick={() => fileInput.current?.click()}
                            className={PILL_BTN}
                          >
                            <Upload className="h-4 w-4 lg:h-3.5 lg:w-3.5" />
                            Joindre
                          </button>
                        }
                      >
                        {files.length === 0 ? (
                          <button
                            type="button"
                            onClick={() => fileInput.current?.click()}
                            className="rounded-card border-label-3 text-label-2 hover:text-label text-subhead lg:text-footnote mx-4 mb-3 w-[calc(100%-2rem)] border border-dashed px-4 py-5 text-center transition-colors"
                          >
                            Dépose une capture, un log, une maquette… (gardé sur la machine maison,
                            lisible par Claude)
                          </button>
                        ) : (
                          <ul className="grid grid-cols-2 gap-2 px-4 pt-1 pb-3">
                            {files.map((f) => {
                              const href = `${API}/tickets/${number}/files/${encodeURIComponent(f.name)}`;
                              return (
                                <li
                                  key={f.name}
                                  className="bg-cell-2 overflow-hidden rounded-[14px]"
                                >
                                  <a
                                    href={href}
                                    target="_blank"
                                    rel="noreferrer"
                                    aria-label={`Ouvrir ${f.name}`}
                                    className="cell-press block"
                                  >
                                    {isImage(f.name) ? (
                                      // eslint-disable-next-line @next/next/no-img-element
                                      <img
                                        src={href}
                                        alt={f.name}
                                        className="h-24 w-full object-cover"
                                      />
                                    ) : (
                                      <span className="bg-fill-3 flex h-24 items-center justify-center">
                                        <FileText className="text-label-2 h-7 w-7" />
                                      </span>
                                    )}
                                  </a>
                                  <div className="flex items-center gap-1 py-1 pr-1 pl-3">
                                    <span className="min-w-0 flex-1">
                                      <span className="text-label text-footnote block truncate">
                                        {f.name}
                                      </span>
                                      <span className="text-label-2 text-caption tabular-nums">
                                        {fmtSize(f.size)}
                                      </span>
                                    </span>
                                    <button
                                      type="button"
                                      onClick={() => removeFile(f.name)}
                                      className="text-label-2 hover:bg-sys-red/15 hover:text-sys-red flex h-11 w-11 shrink-0 items-center justify-center rounded-full transition lg:h-7 lg:w-7"
                                      aria-label={`Supprimer ${f.name}`}
                                    >
                                      <Trash2 className="h-4 w-4 lg:h-3.5 lg:w-3.5" />
                                    </button>
                                  </div>
                                </li>
                              );
                            })}
                          </ul>
                        )}
                      </Sub>
                    )}
                    {showLinks && (
                      <Sub
                        title="Liens"
                        sectionRef={(el) => {
                          sectionRefs.current.link = el;
                        }}
                      >
                        <div>
                          {hasLinks && (
                            <ul>
                              {t.blocked_by_all.map((r) => (
                                <RefRow
                                  key={`b${refLabel(r)}`}
                                  r={r}
                                  kind="Bloqué par"
                                  onOpen={openTicket}
                                  onRemove={() => unlink(r, 'bloqué par')}
                                />
                              ))}
                              {t.blocking.map((r) => (
                                <RefRow
                                  key={`k${refLabel(r)}`}
                                  r={r}
                                  kind="Bloque"
                                  onOpen={openTicket}
                                  onRemove={() => unlink(r, 'bloque')}
                                />
                              ))}
                            </ul>
                          )}
                          {adding === 'link' && (
                            <form
                              onSubmit={(e) => {
                                e.preventDefault();
                                const target = parseLinkTarget(linkNum);
                                if (target === null) {
                                  toast.error('Numéro attendu : 12, #12 ou propriétaire/dépôt#12');
                                  return;
                                }
                                if (target === number) {
                                  toast.error('Un ticket ne se lie pas à lui-même');
                                  return;
                                }
                                // Boucle visible depuis la fiche (#7 attend déjà ce ticket) : refusée tout de suite.
                                // Les boucles plus longues, le backend les refuse avec le chemin complet.
                                if (linkWouldCycle(t, target, linkKind)) {
                                  toast.error(
                                    `Lien refusé : il créerait une boucle de blocages avec #${target}. Retire d'abord l'autre lien.`
                                  );
                                  return;
                                }
                                setLinkNum('');
                                void patch({ link: target, link_kind: linkKind });
                              }}
                              onKeyDown={stopOnEscape}
                              className={cx(
                                'flex flex-wrap items-center gap-2 px-3 py-2',
                                hasLinks && cx(SEP, 'before:left-4')
                              )}
                            >
                              <select
                                value={linkKind}
                                onChange={(e) => setLinkKind(e.target.value as typeof linkKind)}
                                aria-label="Type de lien"
                                className={cx(FIELD, 'shrink-0')}
                              >
                                {LINK_KINDS.map(([id, label]) => (
                                  <option key={id} value={id}>
                                    {label}
                                  </option>
                                ))}
                              </select>
                              <input
                                autoFocus
                                value={linkNum}
                                onChange={(e) => setLinkNum(e.target.value)}
                                placeholder="#123 ou dépôt#12"
                                aria-label="Numéro du ticket"
                                className={cx(FIELD, 'w-24 flex-1 lg:w-44 lg:flex-none')}
                              />
                              <button type="submit" className={PILL_BTN}>
                                Lier
                              </button>
                              <button type="button" onClick={cancelAdding} className={TEXT_BTN}>
                                Annuler
                              </button>
                            </form>
                          )}
                        </div>
                      </Sub>
                    )}
                    {showReminders && (
                      <Sub
                        title="Rappels"
                        sectionRef={(el) => {
                          sectionRefs.current.reminder = el;
                        }}
                      >
                        <div>
                          {t.todo_list.length > 0 && (
                            <ul>
                              {t.todo_list.map((td) => (
                                <li
                                  key={td.id}
                                  className={cx(
                                    'flex min-h-11 items-center gap-1 pr-4 pl-1.5 lg:min-h-9',
                                    SEP,
                                    'before:left-12',
                                    ROW_HOVER
                                  )}
                                >
                                  <button
                                    type="button"
                                    role="checkbox"
                                    aria-checked={td.done}
                                    onClick={() => void toggleTodo(td.id, !td.done)}
                                    className="flex h-11 w-11 shrink-0 items-center justify-center active:scale-90 lg:h-9 lg:w-9"
                                    aria-label={td.title}
                                  >
                                    <RoundCheck done={td.done} tone="green" />
                                  </button>
                                  {/* Téléphone : la date passe sous le titre, qui garde toute la largeur. */}
                                  <span className="min-w-0 flex-1 py-2.5">
                                    <span
                                      className={cx(
                                        'text-body lg:text-subhead block',
                                        td.done ? 'text-label-2 line-through' : 'text-label'
                                      )}
                                    >
                                      {td.title}
                                    </span>
                                    {(td.remind_at || td.due) && (
                                      <span className="text-label-2 text-footnote mt-0.5 flex items-center gap-1 tabular-nums lg:hidden">
                                        <Bell className="h-3 w-3" />
                                        {todoWhenLabel(td).text}
                                      </span>
                                    )}
                                  </span>
                                  {(td.remind_at || td.due) && (
                                    <span className="text-label-2 text-footnote hidden shrink-0 items-center gap-1 tabular-nums lg:flex">
                                      <Bell className="h-3 w-3" />
                                      {todoWhenLabel(td).text}
                                    </span>
                                  )}
                                </li>
                              ))}
                            </ul>
                          )}
                          {adding === 'reminder' && (
                            <form
                              onSubmit={(e) => {
                                e.preventDefault();
                                void addReminder();
                              }}
                              onKeyDown={stopOnEscape}
                              className={cx(
                                'flex flex-wrap items-center gap-2 px-3 py-2',
                                t.todo_list.length > 0 && cx(SEP, 'before:left-4')
                              )}
                            >
                              <input
                                autoFocus
                                value={remTitle}
                                onChange={(e) => setRemTitle(e.target.value)}
                                placeholder="Me rappeler de…"
                                aria-label="Rappel"
                                className={cx(
                                  INPUT,
                                  'min-h-11 basis-full px-1 sm:basis-auto lg:min-h-8'
                                )}
                              />
                              <input
                                type="datetime-local"
                                lang="fr"
                                value={remAt}
                                onChange={(e) => setRemAt(e.target.value)}
                                aria-label="Date du rappel"
                                className={cx(
                                  FIELD,
                                  'flex-1 sm:flex-none',
                                  remAt ? 'text-label' : 'text-label-2'
                                )}
                              />
                              <button type="submit" className={PILL_BTN}>
                                Ajouter
                              </button>
                              <button type="button" onClick={cancelAdding} className={TEXT_BTN}>
                                Annuler
                              </button>
                            </form>
                          )}
                        </div>
                      </Sub>
                    )}
                  </Fold>
                )}
                <Fold
                  title="Activité et journal"
                  value={
                    t.comments.length > 0 &&
                    `${t.comments.length} note${t.comments.length > 1 ? 's' : ''}`
                  }
                  open={isOpen('journal')}
                  onToggle={() => toggleFold('journal')}
                >
                  {(t.activity?.length ?? 0) > 0 && (
                    <div ref={activityRef}>
                      <Sub title="Activité">
                        <div>
                          {t.activity!.slice(0, 8).map((a, i) => (
                            <div key={i} className={cx('px-4 py-2.5', SEP, 'before:left-4')}>
                              <p className="text-subhead text-label">
                                <span className="font-semibold">{a.actor_label}</span>
                                {' · '}
                                {a.action}
                              </p>
                              <p className="text-label-2 text-footnote">{ago(a.at)}</p>
                            </div>
                          ))}
                        </div>
                      </Sub>
                    </div>
                  )}
                  <Sub title="Journal">
                    {t.comments.length > 0 && (
                      <div>
                        {t.comments.map((c, i) => (
                          <div key={i} className={cx('px-4 py-3', SEP, 'before:left-4')}>
                            <p className="text-label-2 text-footnote">
                              {c.author && <span className="font-semibold">{c.author}</span>}
                              {c.author && ' · '}
                              {dayClockLabel(new Date(c.at))}
                            </p>
                            <div className={cx(MARKDOWN, 'mt-1')}>
                              <Streamdown rehypePlugins={ticketRehypePlugins}>{c.body}</Streamdown>
                            </div>
                          </div>
                        ))}
                      </div>
                    )}
                    <form
                      onSubmit={(e) => {
                        e.preventDefault();
                        if (!comment.trim()) return;
                        const text = comment.trim();
                        const forNumber = number;
                        setComment('');
                        // Échec : la note revient dans le champ (si rien d'autre n'y a été tapé entre-temps).
                        void patch({ comment: text }).then((ok) => {
                          if (!ok && numberRef.current === forNumber)
                            setComment((cur) => cur || text);
                        });
                      }}
                      className="bg-fill-3 focus-within:ring-sys-blue/40 mx-3 mt-2 mb-2 flex items-end gap-2 rounded-[22px] py-1 pr-1 pl-4 transition-shadow focus-within:ring-2"
                    >
                      <textarea
                        value={comment}
                        onChange={(e) => setComment(e.target.value)}
                        onKeyDown={(e) => {
                          if (e.key === 'Enter' && (e.metaKey || e.ctrlKey))
                            e.currentTarget.form?.requestSubmit();
                        }}
                        rows={2}
                        placeholder={`Note d'avancement, décision…${canHover ? ' (⌘ Entrée)' : ''}`}
                        aria-label="Note au journal"
                        className={cx(INPUT, 'resize-none py-2')}
                      />
                      <button
                        type="submit"
                        disabled={!comment.trim()}
                        className="btn-tint flex h-11 w-11 shrink-0 items-center justify-center rounded-full lg:h-8 lg:w-8"
                        aria-label="Ajouter au journal"
                      >
                        <Send className="h-4 w-4 lg:h-3.5 lg:w-3.5" />
                      </button>
                    </form>
                  </Sub>
                </Fold>
              </div>
            </>
          )}
        </div>

        {t && (
          <div className="border-separator absolute inset-x-0 bottom-0 border-t bg-[#0b0b0d] px-4 pt-3 pb-[calc(env(safe-area-inset-bottom)+12px)] lg:px-5 lg:pb-4">
            {/* Le geste suit la situation : suivre la session en cours, voir l'activité d'un agent hors de
                l'appli (pas de doublon), reprendre la dernière session, ou confier le ticket à Claude. */}
            {agent.kind === 'external' && (
              <p className="text-footnote text-label-2 mb-2 text-center">
                <span className="text-label font-medium">{agent.activity.actor_label}</span>
                {' · '}
                {agent.activity.action} · {ago(agent.activity.at)}
              </p>
            )}
            {agent.kind === 'awaiting' && (
              <p className="text-footnote text-sys-orange mb-2 text-center">
                Claude attend ta réponse
                {agent.session.ended_at ? ` · ${ago(agent.session.ended_at)}` : ''}
              </p>
            )}
            <button
              type="button"
              onClick={() => {
                if (agent.kind === 'external') {
                  showActivity();
                  return;
                }
                requestClose(() =>
                  leaveHistoryThen(() => {
                    if (agent.kind === 'live' && agent.conversationId && onOpenConversation)
                      onOpenConversation(agent.conversationId);
                    else if (agent.kind === 'awaiting' && onOpenConversation)
                      onOpenConversation(agent.conversationId);
                    else if (agent.kind === 'resume' && onResume)
                      onResume(agent.conversationId, number);
                    else onAsk(ticketPrompt(number, t.title), number);
                  })
                );
              }}
              className="btn-tint text-headline lg:text-subhead flex h-[50px] w-full items-center justify-center rounded-full font-semibold lg:h-10"
            >
              {agentActionLabel(agent)}
            </button>
          </div>
        )}

        {dropping && (
          <div className="border-sys-blue/60 bg-sys-blue/10 text-sys-blue text-subhead pointer-events-none absolute inset-3 flex items-center justify-center rounded-[18px] border-2 border-dashed font-medium">
            Lâche pour joindre au ticket #{number}
          </div>
        )}
      </div>
    </div>
  );
}
