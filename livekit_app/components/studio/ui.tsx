'use client';

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  useSyncExternalStore,
} from 'react';
import { createPortal } from 'react-dom';
import { Check, Loader2, type LucideIcon } from 'lucide-react';

// Primitives « liquid glass » du Studio. Les matériaux (glass, glass-thick, glass-thin,
// glass-selected, btn-tint) et les couleurs système (sys-*, label-*, fill-*) vivent dans
// styles/globals.css : ces composants ne font que les assembler.

export function cx(...parts: (string | false | null | undefined)[]) {
  return parts.filter(Boolean).join(' ');
}

/** Contrôle segmenté d'iOS : une gélule, la sélection en verre clair. */
export function Segmented<T extends string>({
  value,
  options,
  onChange,
  size = 'md',
  className,
  stretch = false,
  label,
}: {
  value: T;
  options: { id: T; label: string; icon?: LucideIcon; count?: number; title?: string }[];
  onChange: (v: T) => void;
  size?: 'sm' | 'md';
  className?: string;
  stretch?: boolean;
  /** Nom du groupe, lu par les lecteurs d'écran. */
  label?: string;
}) {
  // Groupe radio à la mode ARIA : une seule option dans l'ordre de tabulation, les flèches
  // changent la sélection (et le focus), Début et Fin vont aux extrémités.
  const current = Math.max(
    0,
    options.findIndex((o) => o.id === value)
  );
  const onKeyDown = (e: React.KeyboardEvent<HTMLDivElement>) => {
    const keys: Record<string, number> = {
      ArrowRight: current + 1,
      ArrowDown: current + 1,
      ArrowLeft: current - 1,
      ArrowUp: current - 1,
      Home: 0,
      End: options.length - 1,
    };
    if (!(e.key in keys)) return;
    e.preventDefault();
    const next = (keys[e.key] + options.length) % options.length;
    onChange(options[next].id);
    const buttons = e.currentTarget.querySelectorAll<HTMLButtonElement>('[role="radio"]');
    buttons[next]?.focus();
  };
  return (
    <div
      role="radiogroup"
      aria-label={label}
      onKeyDown={onKeyDown}
      className={cx(
        'bg-fill-3 flex items-center gap-0.5 rounded-full p-[3px] ring-1 ring-white/[0.06]',
        stretch && 'w-full',
        className
      )}
    >
      {options.map((o, i) => {
        const active = o.id === value;
        const Icon = o.icon;
        return (
          <button
            type="button"
            key={o.id || '∅'}
            role="radio"
            aria-checked={active}
            tabIndex={i === current ? 0 : -1}
            title={o.title}
            onClick={() => onChange(o.id)}
            className={cx(
              'hit-44 relative flex items-center justify-center gap-1.5 rounded-full font-medium whitespace-nowrap transition-[background,color,box-shadow] duration-200',
              size === 'sm' ? 'h-7 px-2.5 text-[12px]' : 'h-8 px-3.5 text-[13px]',
              stretch && 'flex-1',
              active ? 'glass-selected' : 'text-label-2 hover:text-label'
            )}
          >
            {Icon && <Icon className="h-3.5 w-3.5" />}
            {o.label}
            {o.count !== undefined && o.count > 0 && (
              <span
                className={cx(
                  'min-w-[1.15rem] rounded-full px-1 text-[11px] leading-[1.15rem] tabular-nums',
                  active ? 'bg-white/20' : 'bg-fill-2'
                )}
              >
                {o.count}
              </span>
            )}
          </button>
        );
      })}
    </div>
  );
}

/** Interrupteur d'iOS. */
export function Switch({
  on,
  onChange,
  disabled,
  label,
  tone = 'green',
}: {
  on: boolean;
  onChange: () => void;
  disabled?: boolean;
  label: string;
  tone?: 'green' | 'blue';
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={on}
      aria-label={label}
      title={label}
      disabled={disabled}
      onClick={onChange}
      className={cx(
        // Taille d'iOS au doigt (51 × 31, bouton de 27), celle de macOS à l'ordinateur (42 × 24, bouton de 20).
        'hit-44 relative h-[31px] w-[51px] shrink-0 rounded-full transition-colors duration-200 disabled:opacity-50 lg:h-[24px] lg:w-[42px]',
        on ? (tone === 'green' ? 'bg-sys-green' : 'bg-sys-blue') : 'bg-fill'
      )}
    >
      <span
        className={cx(
          'absolute top-[2px] left-[2px] h-[27px] w-[27px] rounded-full bg-white shadow-[0_2px_6px_rgb(0_0_0/0.35)] transition-transform duration-200 lg:h-5 lg:w-5',
          on && 'translate-x-[20px] lg:translate-x-[18px]'
        )}
      />
    </button>
  );
}

/** Bouton rond en verre, pour les icônes de barre d'outils. */
export function IconButton({
  icon: Icon,
  label,
  onClick,
  className,
  spin,
  expanded,
  buttonRef,
  bare = false,
  popup,
  pressed,
}: {
  icon: LucideIcon;
  label: string;
  onClick?: () => void;
  className?: string;
  spin?: boolean;
  expanded?: boolean;
  buttonRef?: React.Ref<HTMLButtonElement>;
  /** Ce que le bouton ouvre (menu), pour les lecteurs d'écran. */
  popup?: 'menu';
  /** Bouton à deux états (agenda affiché ou non) : bleu quand il est actif. */
  pressed?: boolean;
  /** Sans son propre verre : dans une capsule qui réunit plusieurs actions (BarActions). */
  bare?: boolean;
}) {
  return (
    <button
      ref={buttonRef}
      type="button"
      onClick={onClick}
      aria-expanded={expanded}
      aria-haspopup={popup}
      aria-pressed={pressed}
      aria-label={label}
      title={label}
      className={cx(
        pressed ? 'text-sys-blue' : 'text-label',
        'hit-44 relative flex h-10 w-10 shrink-0 items-center justify-center rounded-full lg:h-9 lg:w-9',
        bare ? 'hover:bg-white/[0.08] active:bg-white/[0.12]' : 'glass glass-press',
        className
      )}
    >
      <Icon className={cx('h-[18px] w-[18px] lg:h-4 lg:w-4', spin && 'animate-spin')} />
    </button>
  );
}

/** Pastille de compteur (badge d'onglet, de ligne de menu). */
export function CountBadge({
  n,
  tone = 'gray',
  label,
}: {
  n?: number;
  tone?: 'gray' | 'red' | 'blue';
  /** Ce que compte la pastille, pour les lecteurs d'écran (« 1 ticket bloqué »). */
  label?: string;
}) {
  if (!n) return null;
  return (
    <>
      <span
        aria-hidden={label ? true : undefined}
        className={cx(
          'min-w-5 rounded-full px-1.5 text-center text-[11px] leading-5 font-semibold tabular-nums',
          // Rouge foncé d'iOS (contraste renforcé) : le blanc sur #ff453a ne passait pas 4,5:1.
          tone === 'red' && 'bg-[#d70015] text-white',
          tone === 'blue' && 'bg-sys-blue-fill text-white',
          tone === 'gray' && 'bg-fill-2 text-label-2'
        )}
      >
        {n}
      </span>
      {label && <span className="sr-only">, {label}</span>}
    </>
  );
}

/** En-tête de section d'une liste groupée (style iOS : petit, sans majuscules forcées). */
export function SectionHeader({
  children,
  aside,
  className,
}: {
  children: React.ReactNode;
  aside?: React.ReactNode;
  className?: string;
}) {
  return (
    <div
      data-section-header
      className={cx(
        'mb-1.5 flex items-center gap-2',
        // Retrait du contenu des cellules ; une marge donnée par l'appelant le remplace (pas d'ordre CSS à deviner).
        /(^|\s)px-/.test(className ?? '') ? null : 'px-4',
        className
      )}
    >
      <h3 className="text-label-2 text-footnote font-semibold lg:text-[12px]">{children}</h3>
      {aside && <span className="ml-auto">{aside}</span>}
    </div>
  );
}

/**
 * Menu flottant en verre ancré sur un déclencheur. S'ouvre vers le haut ou le bas, se ferme
 * au clic à côté et sur Échap.
 */
export function GlassMenu({
  trigger,
  children,
  side = 'bottom',
  align = 'start',
  className,
  label,
}: {
  trigger: (open: boolean, toggle: () => void) => React.ReactNode;
  children: (close: () => void) => React.ReactNode;
  side?: 'top' | 'bottom' | 'auto';
  align?: 'start' | 'end';
  className?: string;
  /** Nom du menu pour les lecteurs d'écran. */
  label?: string;
}) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement | null>(null);
  const menuRef = useRef<HTMLDivElement | null>(null);
  const close = () => {
    setOpen(false);
    // Le focus revient au déclencheur, comme dans un menu natif.
    // Sauf si l'action choisie a déjà placé le focus ailleurs (un champ qui s'ouvre, par exemple).
    requestAnimationFrame(() => {
      const active = document.activeElement;
      if (active && active !== document.body && !menuRef.current?.contains(active)) return;
      ref.current?.querySelector<HTMLElement>('[aria-haspopup]')?.focus();
    });
  };
  useEffect(() => {
    if (!open) return;
    const items = () =>
      Array.from(menuRef.current?.querySelectorAll<HTMLElement>('[role^="menuitem"]') ?? []);
    requestAnimationFrame(() => {
      const list = items();
      (list.find((el) => el.getAttribute('aria-checked') === 'true') ?? list[0])?.focus();
    });
    const onDown = (e: PointerEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.stopPropagation();
        close();
        return;
      }
      if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return;
      const list = items();
      if (!list.length) return;
      e.preventDefault();
      const i = list.indexOf(document.activeElement as HTMLElement);
      const next =
        e.key === 'ArrowDown' ? (i + 1) % list.length : (i - 1 + list.length) % list.length;
      list[next]?.focus();
    };
    document.addEventListener('pointerdown', onDown);
    document.addEventListener('keydown', onKey, true);
    return () => {
      document.removeEventListener('pointerdown', onDown);
      document.removeEventListener('keydown', onKey, true);
    };
  }, [open]);
  return (
    <div ref={ref} className="relative">
      {trigger(open, () => setOpen((o) => !o))}
      {open && (
        <div
          ref={menuRef}
          role="menu"
          aria-label={label}
          className={cx(
            'glass-menu animate-rise absolute z-50 min-w-60 rounded-[18px] p-1.5',
            side === 'top'
              ? 'bottom-full mb-2'
              : side === 'bottom'
                ? 'top-full mt-2'
                : 'bottom-full mb-2 lg:top-full lg:bottom-auto lg:mt-2 lg:mb-0',
            align === 'start' ? 'left-0' : 'right-0',
            className
          )}
        >
          {children(close)}
        </div>
      )}
    </div>
  );
}

/**
 * Menu contextuel en verre, posé au point d'un clic droit ou d'un appui long. Rendu dans
 * document.body, recalé pour rester à 8 px des bords. Se ferme au clic à côté, sur Échap ou
 * Tab (le focus revient alors à `returnFocus`), au défilement et au redimensionnement.
 */
/**
 * Élément qui reprend le focus à la fermeture d'un menu. Si l'action l'a remplacé (une carte
 * déplacée vers une autre colonne est un nouvel élément), on retrouve le nouveau par `data-focus-key`.
 */
function focusTarget(el: HTMLElement | null | undefined): HTMLElement | null {
  if (!el) return null;
  if (el.isConnected) return el;
  const key = el.dataset.focusKey;
  return key ? document.querySelector<HTMLElement>(`[data-focus-key="${CSS.escape(key)}"]`) : null;
}

// Menu affiché en feuille du bas (téléphone, tablette) : les éléments prennent des cibles de doigt.
const MenuSheetContext = createContext(false);

/** Le menu s'ouvre en feuille du bas : écran tactile pas plus large qu'une tablette. */
const SHEET_QUERY = '(pointer: coarse) and (max-width: 1023px)';
const SHEET_EXIT_MS = 220;

/**
 * Menu d'actions. Souris : menu flottant au point du clic. Doigt (téléphone, tablette) : feuille du
 * bas, avec « Annuler », glissement vers le bas pour fermer et le bouton Retour d'Android.
 * `children(close)` : `close(then)` ferme le menu puis lance l'action choisie.
 */
export function ContextMenu({
  x,
  y,
  onClose,
  label,
  returnFocus,
  anchor,
  className,
  children,
}: {
  x: number;
  y: number;
  onClose: () => void;
  /** Nom du menu pour les lecteurs d'écran. */
  label?: string;
  /** Élément qui reprend le focus quand le menu se ferme au clavier ou par une action. */
  returnFocus?: HTMLElement | null;
  /** Bouton qui ouvre et referme le menu : le toucher ne le ferme pas d'abord, il se rouvrirait. */
  anchor?: HTMLElement | null;
  className?: string;
  children: (close: (then?: () => void) => void) => React.ReactNode;
}) {
  const [sheet] = useState(
    () => typeof window !== 'undefined' && window.matchMedia(SHEET_QUERY).matches
  );
  return sheet ? (
    <MenuSheet onClose={onClose} label={label} returnFocus={returnFocus}>
      {children}
    </MenuSheet>
  ) : (
    <FloatingMenu
      x={x}
      y={y}
      onClose={onClose}
      label={label}
      returnFocus={returnFocus}
      anchor={anchor}
      className={className}
    >
      {children}
    </FloatingMenu>
  );
}

/** Flèches, Début et Fin entre les éléments du menu. */
function moveFocus(e: KeyboardEvent, root: HTMLElement | null) {
  const list = Array.from(root?.querySelectorAll<HTMLElement>('[role^="menuitem"]') ?? []);
  if (!list.length) return;
  const i = list.indexOf(document.activeElement as HTMLElement);
  let next = -1;
  if (e.key === 'ArrowDown') next = (i + 1) % list.length;
  else if (e.key === 'ArrowUp') next = (i - 1 + list.length) % list.length;
  else if (e.key === 'Home') next = 0;
  else if (e.key === 'End') next = list.length - 1;
  if (next < 0) return;
  e.preventDefault();
  list[next]?.focus();
}

function FloatingMenu({
  x,
  y,
  onClose,
  label,
  returnFocus,
  anchor,
  className,
  children,
}: {
  x: number;
  y: number;
  onClose: () => void;
  label?: string;
  returnFocus?: HTMLElement | null;
  /** Bouton qui ouvre et referme le menu : le toucher ne le ferme pas d'abord, il se rouvrirait. */
  anchor?: HTMLElement | null;
  className?: string;
  children: (close: (then?: () => void) => void) => React.ReactNode;
}) {
  const menuRef = useRef<HTMLDivElement | null>(null);
  const onCloseRef = useRef(onClose);
  const returnRef = useRef(returnFocus);
  const [pos, setPos] = useState<{ left: number; top: number } | null>(null);
  const M = 8;

  useLayoutEffect(() => {
    onCloseRef.current = onClose;
    returnRef.current = returnFocus;
  });

  const finish = useCallback((restore: boolean) => {
    onCloseRef.current();
    if (!restore) return;
    const target = returnRef.current;
    requestAnimationFrame(() => {
      // L'action choisie a peut-être déjà placé le focus ailleurs (une fiche qui s'ouvre).
      const active = document.activeElement;
      if (active && active !== document.body) return;
      focusTarget(target)?.focus({ preventScroll: true });
    });
  }, []);
  const close = useCallback(
    (then?: () => void) => {
      finish(true);
      then?.();
    },
    [finish]
  );

  useLayoutEffect(() => {
    const el = menuRef.current;
    if (!el) return;
    const { width, height } = el.getBoundingClientRect();
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    const left = Math.max(M, Math.min(x, vw - width - M));
    const top = y + height > vh - M ? Math.max(M, Math.min(y - height, vh - height - M)) : y;
    setPos({ left, top: Math.max(M, top) });
  }, [x, y]);

  useEffect(() => {
    const raf = requestAnimationFrame(() =>
      menuRef.current
        ?.querySelector<HTMLElement>('[role^="menuitem"]')
        ?.focus({ preventScroll: true })
    );
    const inside = (t: EventTarget | null) =>
      t instanceof Node && Boolean(menuRef.current?.contains(t));
    const onDown = (e: PointerEvent) => {
      if (!inside(e.target) && !anchor?.contains(e.target as Node)) finish(false);
    };
    const layer = openLayer();
    const onKey = (e: KeyboardEvent) => {
      if (!layer.top()) return;
      if (e.key === 'Escape' || e.key === 'Tab') {
        e.preventDefault();
        e.stopPropagation();
        finish(true);
        return;
      }
      moveFocus(e, menuRef.current);
    };
    const onScroll = (e: Event) => {
      if (inside(e.target)) return;
      // Ce qui défile ailleurs (le fil du Chat pendant qu'une réponse s'écrit) ne déplace pas la ligne visée.
      const from = returnRef.current;
      if (from && e.target instanceof Node && !e.target.contains(from)) return;
      finish(false);
    };
    const onResize = () => finish(false);
    document.addEventListener('pointerdown', onDown, true);
    document.addEventListener('keydown', onKey, true);
    window.addEventListener('scroll', onScroll, true);
    window.addEventListener('resize', onResize);
    return () => {
      cancelAnimationFrame(raf);
      document.removeEventListener('pointerdown', onDown, true);
      document.removeEventListener('keydown', onKey, true);
      window.removeEventListener('scroll', onScroll, true);
      window.removeEventListener('resize', onResize);
      layer.close();
    };
  }, [x, y, finish, anchor]);

  return createPortal(
    <div
      ref={menuRef}
      role="menu"
      aria-label={label}
      onContextMenu={(e) => e.preventDefault()}
      style={pos ? { left: pos.left, top: pos.top } : { left: x, top: y, visibility: 'hidden' }}
      className={cx(
        'glass-menu animate-rise fixed z-[60] max-h-[calc(100dvh-16px)] max-w-[calc(100vw-16px)] min-w-60 overflow-y-auto rounded-[18px] p-1.5',
        className
      )}
    >
      {children(close)}
    </div>,
    document.body
  );
}

function MenuSheet({
  onClose,
  label,
  returnFocus,
  children,
}: {
  onClose: () => void;
  label?: string;
  returnFocus?: HTMLElement | null;
  children: (close: (then?: () => void) => void) => React.ReactNode;
}) {
  const panelRef = useRef<HTMLDivElement | null>(null);
  const menuRef = useRef<HTMLDivElement | null>(null);
  const backdropRef = useRef<HTMLDivElement | null>(null);
  const pressed = useRef(false);
  const onCloseRef = useRef(onClose);
  const returnRef = useRef(returnFocus);
  const closing = useRef(false);
  // Entrée d'historique posée à l'ouverture : Retour (Android) ferme la feuille, pas la vue.
  const token = useRef(`menu-${Math.random().toString(36).slice(2)}`);
  useLayoutEffect(() => {
    onCloseRef.current = onClose;
    returnRef.current = returnFocus;
  });

  const restoreFocus = (panel: HTMLElement | null) => {
    const attempt = () => {
      const active = document.activeElement;
      const lost = !active || active === document.body || Boolean(panel?.contains(active));
      if (lost) focusTarget(returnRef.current)?.focus({ preventScroll: true });
    };
    requestAnimationFrame(attempt);
    // Une action qui redessine la carte (déplacée vers une autre colonne) la remplace après coup.
    window.setTimeout(attempt, 250);
  };

  const ownsEntry = () =>
    (window.history.state as { menuSheet?: string } | null)?.menuSheet === token.current;

  const slideOut = useCallback((then: () => void) => {
    const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    const p = panelRef.current;
    const b = backdropRef.current;
    if (reduced || !p) return then();
    const t = `${SHEET_EXIT_MS}ms cubic-bezier(.32,.72,0,1)`;
    p.style.transition = `transform ${t}`;
    p.style.transform = 'translate3d(0,110%,0)';
    if (b) {
      b.style.transition = `opacity ${t}`;
      b.style.opacity = '0';
    }
    window.setTimeout(then, SHEET_EXIT_MS);
  }, []);

  /** Ferme la feuille (et son entrée d'historique), puis lance `then` (l'action choisie). */
  const finish = useCallback(
    (restore: boolean, then?: () => void) => {
      if (closing.current) return;
      closing.current = true;
      const done = () => {
        // Le focus est encore sur un bouton de la feuille, qui va disparaître : il revient à la
        // carte, sauf si l'action l'a déjà envoyé ailleurs (une fiche qui s'ouvre).
        const panel = panelRef.current;
        releaseInert.current();
        onCloseRef.current();
        then?.();
        if (restore) restoreFocus(panel);
      };
      const afterHistory = () => slideOut(done);
      if (!ownsEntry()) return afterHistory();
      // L'action (ouvrir une fiche, changer de vue) pose sa propre entrée : elle part après le retour.
      const fallback = window.setTimeout(go, 300);
      function go() {
        window.clearTimeout(fallback);
        window.removeEventListener('popstate', go);
        afterHistory();
      }
      window.addEventListener('popstate', go);
      window.history.back();
    },
    [slideOut]
  );
  const close = useCallback((then?: () => void) => finish(true, then), [finish]);

  // Le reste de la page est neutralisé tant que la feuille est ouverte (lecteur d'écran, clavier).
  // Libéré avant de rendre le focus à la carte : un élément inerte ne peut pas le prendre.
  const releaseInert = useRef<() => void>(() => {});
  useEffect(() => {
    const others = Array.from(document.body.children).filter(
      (el): el is HTMLElement =>
        el instanceof HTMLElement && !el.contains(panelRef.current) && !el.inert
    );
    others.forEach((el) => (el.inert = true));
    const release = () => {
      others.forEach((el) => (el.inert = false));
      others.length = 0;
    };
    releaseInert.current = release;
    return release;
  }, []);

  useEffect(() => {
    // Sans adresse : avec une adresse, le routeur de Next réécrit l'entrée et efface la marque de
    // la feuille, qui ne la retrouvait plus pour la défaire (une entrée en trop à chaque menu).
    window.history.pushState({ ...(window.history.state ?? {}), menuSheet: token.current }, '');
    const onPop = () => {
      if (closing.current) return;
      // Retour système : l'entrée est déjà partie.
      closing.current = true;
      const panel = panelRef.current;
      slideOut(() => {
        releaseInert.current();
        onCloseRef.current();
        restoreFocus(panel);
      });
    };
    window.addEventListener('popstate', onPop);
    const raf = requestAnimationFrame(() =>
      menuRef.current
        ?.querySelector<HTMLElement>('[role^="menuitem"]')
        ?.focus({ preventScroll: true })
    );
    const layer = openLayer();
    const onKey = (e: KeyboardEvent) => {
      if (!layer.top()) return;
      if (e.key === 'Escape') {
        e.preventDefault();
        e.stopPropagation();
        finish(true);
        return;
      }
      if (e.key === 'Tab') {
        // Tab tourne dans la feuille : éléments du menu puis « Annuler ».
        const items = Array.from(
          panelRef.current?.querySelectorAll<HTMLElement>('[role^="menuitem"], button') ?? []
        );
        const i = items.indexOf(document.activeElement as HTMLElement);
        e.preventDefault();
        const next = e.shiftKey ? (i <= 0 ? items.length - 1 : i - 1) : (i + 1) % items.length;
        items[next]?.focus();
        return;
      }
      moveFocus(e, menuRef.current);
    };
    document.addEventListener('keydown', onKey, true);
    return () => {
      cancelAnimationFrame(raf);
      window.removeEventListener('popstate', onPop);
      document.removeEventListener('keydown', onKey, true);
      layer.close();
    };
  }, [finish, slideOut]);

  // Glisser vers le bas depuis le haut de la liste : la feuille suit le doigt, au-delà de 80 px elle part.
  const drag = useRef<{ y: number; dy: number } | null>(null);
  const onTouchStart = (e: React.TouchEvent) => {
    if ((menuRef.current?.scrollTop ?? 0) > 0) return;
    drag.current = { y: e.touches[0].clientY, dy: 0 };
    if (panelRef.current) panelRef.current.style.transition = 'none';
  };
  const onTouchMove = (e: React.TouchEvent) => {
    const d = drag.current;
    if (!d || !panelRef.current) return;
    d.dy = Math.max(0, e.touches[0].clientY - d.y);
    panelRef.current.style.transform = `translate3d(0,${d.dy}px,0)`;
  };
  const onTouchEnd = () => {
    const d = drag.current;
    drag.current = null;
    const p = panelRef.current;
    if (!d || !p) return;
    if (d.dy > 80) return finish(false);
    p.style.transition = `transform ${SHEET_EXIT_MS}ms cubic-bezier(.32,.72,0,1)`;
    p.style.transform = 'translate3d(0,0,0)';
  };

  return createPortal(
    <MenuSheetContext.Provider value>
      <div
        role="dialog"
        aria-modal="true"
        aria-label={label}
        className="fixed inset-0 z-[60]"
        onContextMenu={(e) => e.preventDefault()}
      >
        <div
          ref={backdropRef}
          aria-hidden
          // Le doigt levé après l'appui long qui vient d'ouvrir ce menu tombait sur le voile, et le refermait.
          onPointerDown={() => (pressed.current = true)}
          onClick={() => pressed.current && finish(true)}
          className="animate-fade absolute inset-0 bg-black/45"
        />
        <div
          ref={panelRef}
          onTouchStart={onTouchStart}
          onTouchMove={onTouchMove}
          onTouchEnd={onTouchEnd}
          onTouchCancel={onTouchEnd}
          className="animate-sheet-up absolute inset-x-2 bottom-0 flex max-h-[88dvh] flex-col gap-2 pb-[calc(env(safe-area-inset-bottom)+8px)]"
        >
          <div
            ref={menuRef}
            role="menu"
            aria-label={label}
            className="glass-menu min-h-0 overflow-y-auto overscroll-contain rounded-[22px] p-2"
          >
            <div aria-hidden className="bg-label-3/60 mx-auto mt-0.5 mb-2 h-1 w-9 rounded-full" />
            {children(close)}
          </div>
          <button
            type="button"
            onClick={() => finish(true)}
            className="glass-menu text-sys-blue text-headline min-h-14 shrink-0 rounded-[22px] font-semibold"
          >
            Annuler
          </button>
        </div>
      </div>
    </MenuSheetContext.Provider>,
    document.body
  );
}

// Fenêtres ouvertes les unes sur les autres (Réglages, puis une fenêtre de choix par-dessus) : seule la dernière
// ouverte répond au clavier. Sans cela, Échap fermait les Réglages sous la fenêtre de choix restée ouverte.
// Une demande de validation (`front`) reste au-dessus de tout, même d'une feuille ouverte après elle.
const layers: { id: symbol; front: boolean }[] = [];
/** Pose une couche au-dessus des autres jusqu'à `close` ; `top` dit si elle est toujours la dernière ouverte. */
export function openLayer(front = false): { top: () => boolean; close: () => void } {
  const id = Symbol('couche');
  const at = front ? -1 : layers.findIndex((l) => l.front);
  layers.splice(at < 0 ? layers.length : at, 0, { id, front });
  return {
    top: () => layers[layers.length - 1]?.id === id,
    close: () => {
      const i = layers.findIndex((l) => l.id === id);
      if (i >= 0) layers.splice(i, 1);
    },
  };
}

/** Feuille du bas (téléphone) : tirée par son en-tête, elle suit le doigt ; au-delà de 90 px, elle se ferme. */
export function useSheetDrag(panel: React.RefObject<HTMLElement | null>, onClose: () => void) {
  const from = useRef<number | null>(null);
  const move = (dy: number, animated: boolean) => {
    const el = panel.current;
    if (!el) return;
    el.style.transition = animated ? 'transform 220ms cubic-bezier(.32,.72,0,1)' : 'none';
    el.style.transform = dy ? `translate3d(0,${dy}px,0)` : '';
  };
  const end = (e: React.TouchEvent) => {
    if (from.current === null) return;
    const dy = e.changedTouches[0].clientY - from.current;
    from.current = null;
    if (e.type === 'touchend' && dy > 90) onClose();
    else move(0, true);
  };
  return {
    onTouchStart: (e: React.TouchEvent) => {
      // Sur grand écran, c'est une fenêtre centrée : elle ne se tire pas.
      if (window.matchMedia('(max-width: 1023px)').matches) from.current = e.touches[0].clientY;
    },
    onTouchMove: (e: React.TouchEvent) => {
      if (from.current !== null) move(Math.max(0, e.touches[0].clientY - from.current), false);
    },
    onTouchEnd: end,
    onTouchCancel: end,
  };
}

const FOCUSABLE =
  'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

/** Tab et Maj+Tab tournent dans une fenêtre modale (`root`) au lieu de passer à la page derrière elle. */
export function trapTab(e: KeyboardEvent, root: HTMLElement | null): void {
  const items = Array.from(root?.querySelectorAll<HTMLElement>(FOCUSABLE) ?? []).filter(
    (el) => el.offsetParent !== null || el === document.activeElement
  );
  if (!items.length) return;
  const i = items.indexOf(document.activeElement as HTMLElement);
  const next = e.shiftKey ? (i <= 0 ? items.length - 1 : i - 1) : (i + 1) % items.length;
  e.preventDefault();
  items[next]?.focus();
}

/** Rend le focus à ce qui a ouvert une fenêtre. Remplacé ou caché entre-temps (bouton du bandeau devenu la ligne
 *  d'attente, bouton d'Entretien caché pendant l'attente), il va au plus proche de ses parents encore affichés :
 *  à ce qui y est marqué data-focus-return (la ligne d'attente, pas son « Annuler »), sinon à son premier élément
 *  focalisable, plutôt que nulle part. */
function returnTo(opener: HTMLElement | null) {
  if (!opener || opener === document.body) return () => {};
  const around: HTMLElement[] = [];
  for (let el = opener.parentElement; el && el !== document.body; el = el.parentElement)
    around.push(el);
  return () => {
    if (opener.isConnected) {
      opener.focus();
      return;
    }
    for (const el of around) {
      const target = el.isConnected
        ? (el.querySelector<HTMLElement>('[data-focus-return]') ??
          el.querySelector<HTMLElement>(FOCUSABLE))
        : null;
      if (target) {
        target.focus();
        return;
      }
    }
  };
}

// Feuilles et fenêtres ouvertes par-dessus la page : une demande de validation passe devant elles (NovaStudio).
let covers = 0;
const coverWatchers = new Set<() => void>();
const countCover = (d: 1 | -1) => {
  covers += d;
  for (const fn of coverWatchers) fn();
};
/** Compte ce composant parmi ce qui couvre la page, tant qu'il est monté (et `active`). */
export function useCovers(active = true) {
  useEffect(() => {
    if (!active) return;
    countCover(1);
    return () => countCover(-1);
  }, [active]);
}
export const useCovered = () =>
  useSyncExternalStore(
    (fn) => {
      coverWatchers.add(fn);
      return () => coverWatchers.delete(fn);
    },
    () => covers > 0,
    () => false
  );

/** Défilement doux, sauf pour qui a demandé moins d'animations. */
export const smoothScroll = (): ScrollBehavior =>
  window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth';

/** Entrée d'historique posée par ce qui couvre la page (feuille, fenêtre, Réglages, fiche d'un ticket, tiroir) : une vue ou une page
 *  ouverte par-dessus prend sa place, au lieu de s'empiler sur une feuille refermée. */
export const isCoverEntry = (state: unknown) => {
  const s = state as Record<string, unknown> | null;
  return Boolean(s && (s.drawer || s.sheet || s.modal || s.settings || s.sheetId));
};

/** Bas d'une fenêtre de confirmation : l'action, puis « Annuler », assez grands pour le pouce. */
export function DialogButtons({
  label,
  onAction,
  onCancel,
  danger = false,
  disabled = false,
  busy = false,
}: {
  label: string;
  onAction: () => void;
  onCancel: () => void;
  /** Suppression : rouge plein, et le focus part sur « Annuler ». */
  danger?: boolean;
  disabled?: boolean;
  busy?: boolean;
}) {
  return (
    <div className="flex flex-col gap-2.5 pt-2">
      <button
        type="button"
        disabled={disabled || busy}
        onClick={onAction}
        className={cx(
          'text-headline flex h-[50px] items-center justify-center gap-2 rounded-full px-5 font-semibold disabled:opacity-50 lg:h-10 lg:text-[15px]',
          danger ? 'bg-[#d70015] text-white' : 'btn-tint'
        )}
      >
        {busy && <Loader2 className="h-4 w-4 animate-spin" aria-hidden />}
        {label}
      </button>
      <button
        type="button"
        autoFocus={danger}
        disabled={busy}
        onClick={onCancel}
        className="text-label-2 text-subhead hover:text-label hit-44 relative mx-auto min-h-9 px-4 transition-colors disabled:opacity-50"
      >
        Annuler
      </button>
    </div>
  );
}

/** Fenêtre de choix au-dessus de tout (Réglages compris) : feuille du bas au téléphone, centrée ailleurs. Le voile
 *  et Échap la ferment (onClose) ; Tab tourne dans la fenêtre, et le focus revient à ce qui l'a ouverte. */
/** Lance `then` une fois la fenêtre (`back`) fermée et son entrée d'historique partie : ouvrir une vue ou une fiche
 *  pose la sienne, qui se mêlerait sinon à ce retour. */
export function afterModal(then: () => void) {
  if (!window.history.state?.modal) return then();
  afterBack(then);
}

/** Lance `then` au prochain retour arrière : ce qui se ferme retire d'abord ses entrées d'historique. */
export function afterBack(then: () => void) {
  const go = () => {
    window.clearTimeout(fallback);
    window.removeEventListener('popstate', go);
    then();
  };
  const fallback = window.setTimeout(go, 300);
  window.addEventListener('popstate', go);
}

export function ModalDialog({
  labelledBy,
  onClose,
  closeLabel,
  opener,
  back = false,
  children,
}: {
  labelledBy: string;
  onClose: () => void;
  /** Ce que fait le voile, pour les lecteurs d'écran (« Plus tard », « Fermer »). */
  closeLabel: string;
  /** Ce qui a ouvert la fenêtre, noté avant une demande qui le désactive (un bouton désactivé perd le focus, qui
   *  part sur la page). Par défaut, l'élément qui a le focus au premier rendu. */
  opener?: HTMLElement | null;
  /** Retour (Android, navigateur) ferme cette fenêtre, pas ce qui est dessous. */
  back?: boolean;
  children: React.ReactNode;
}) {
  useCovers();
  const panelRef = useRef<HTMLDivElement | null>(null);
  const [token] = useState(() => `modal-${Math.random().toString(36).slice(2)}`);
  const mounted = useRef(0);
  const onCloseRef = useRef(onClose);
  useEffect(() => {
    onCloseRef.current = onClose;
  });
  useEffect(() => {
    if (!back) return;
    const owns = () => (window.history.state as { modal?: string } | null)?.modal === token;
    mounted.current++;
    if (!owns()) {
      const state = window.history.state ?? {};
      const entry = { ...state, drawer: undefined, modal: token };
      // Ouverte depuis le tiroir : elle prend son entrée, au lieu d'en poser une pendant qu'il défait la sienne.
      if (state.drawer) window.history.replaceState(entry, '');
      else window.history.pushState(entry, '');
    }
    const onPop = () => !owns() && onCloseRef.current();
    window.addEventListener('popstate', onPop);
    return () => {
      window.removeEventListener('popstate', onPop);
      mounted.current--;
      // Différé : un remontage immédiat (mode strict) garde l'entrée au lieu de la défaire.
      setTimeout(() => {
        // eslint-disable-next-line react-hooks/exhaustive-deps
        if (mounted.current === 0 && owns()) window.history.back();
      }, 0);
    };
  }, [back, token]);
  // Lu au rendu, avant les effets des enfants (qui posent le focus sur leur bouton principal).
  const [giveBack] = useState(() =>
    typeof document === 'undefined'
      ? () => {}
      : returnTo(opener ?? (document.activeElement as HTMLElement | null))
  );
  useEffect(() => {
    const layer = openLayer();
    const onKey = (e: KeyboardEvent) => {
      if (!layer.top()) return;
      if (e.key === 'Escape') {
        e.preventDefault();
        e.stopPropagation();
        onCloseRef.current();
        return;
      }
      if (e.key === 'Tab') trapTab(e, panelRef.current);
    };
    document.addEventListener('keydown', onKey, true);
    return () => {
      document.removeEventListener('keydown', onKey, true);
      layer.close();
      giveBack();
    };
  }, [giveBack]);

  return (
    <div
      className="fixed inset-0 z-[60] flex items-end justify-center lg:items-center"
      role="dialog"
      aria-modal="true"
      aria-labelledby={labelledBy}
    >
      <button
        type="button"
        tabIndex={-1}
        className="absolute inset-0 bg-black/50 backdrop-blur-[2px]"
        onClick={onClose}
        aria-label={closeLabel}
      />
      <div
        ref={panelRef}
        className="glass-thick animate-sheet-up lg:animate-rise relative max-h-[90dvh] w-full max-w-md space-y-4 overflow-y-auto overscroll-contain rounded-t-[28px] px-6 pt-6 pb-[max(1.5rem,env(safe-area-inset-bottom))] lg:rounded-[28px]"
      >
        {children}
      </div>
    </div>
  );
}

/** Groupe de choix courts (statuts, rappels) : en grille de deux dans la feuille du bas. */
export function MenuGrid({ children }: { children: React.ReactNode }) {
  const sheet = useContext(MenuSheetContext);
  return sheet ? <div className="grid grid-cols-2 gap-1">{children}</div> : <>{children}</>;
}

/** Trait de séparation entre deux groupes d'un menu. */
export function MenuSeparator() {
  return <div role="separator" className="bg-separator mx-2.5 my-1 h-px" />;
}

/** Titre de groupe dans un menu (présentation seule). */
export function MenuLabel({ children }: { children: React.ReactNode }) {
  return (
    <div role="presentation" className="text-label-2 text-footnote px-3 pt-2 pb-1 font-semibold">
      {children}
    </div>
  );
}

/** Ligne de menu : icône, libellé, détail, coche. */
export function MenuItem({
  icon: Icon,
  label,
  hint,
  aside,
  title,
  checked,
  onClick,
  tone,
  action = false,
}: {
  icon?: LucideIcon;
  label: string;
  hint?: string;
  /** Précision courte à droite du libellé. */
  aside?: string;
  /** Infobulle (souris). */
  title?: string;
  checked?: boolean;
  onClick: () => void;
  tone?: string;
  /** Une action (« Ouvrir sur GitHub ») plutôt qu'un choix parmi plusieurs. */
  action?: boolean;
}) {
  const sheet = useContext(MenuSheetContext);
  return (
    <button
      type="button"
      role={action ? 'menuitem' : 'menuitemradio'}
      aria-checked={action ? undefined : Boolean(checked)}
      title={title}
      onClick={onClick}
      className={cx(
        'flex w-full items-center text-left transition-colors hover:bg-white/[0.08] active:bg-white/[0.12]',
        sheet
          ? 'min-h-12 gap-3 rounded-[14px] px-3 py-2.5'
          : 'min-h-11 gap-3 rounded-[14px] px-3 py-1.5 lg:min-h-9 lg:gap-2.5'
      )}
    >
      {Icon && (
        <Icon className={cx('shrink-0', sheet ? 'h-5 w-5' : 'h-4 w-4', tone ?? 'text-label-2')} />
      )}
      <span className="min-w-0 flex-1">
        <span
          className={cx('text-label block', sheet ? 'text-body' : 'text-subhead lg:text-[13px]')}
        >
          {label}
        </span>
        {hint && <span className="text-label-3 block text-[11px] leading-tight">{hint}</span>}
      </span>
      {aside && <span className="text-label-2 text-footnote shrink-0">{aside}</span>}
      {checked && <Check className="text-sys-blue h-4 w-4 shrink-0" aria-hidden />}
    </button>
  );
}
