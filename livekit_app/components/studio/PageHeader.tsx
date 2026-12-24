'use client';

// En-tête commun à toutes les vues : au téléphone, une barre collée en haut (menu à gauche, titre au centre, actions à
// droite) et, sous elle, le grand titre, qui se réduit dans la barre quand on défile, comme dans les Réglages d'iOS.
// Sur grand écran (barre latérale toujours là), le titre et les actions tiennent sur une ligne.
import { createContext, useContext, useEffect, useRef, useState } from 'react';
import { Menu } from 'lucide-react';
import { IconButton, cx } from './ui';

/** Tiroir du téléphone (conversations, machines) : chaque vue l'ouvre par le bouton menu de sa barre. */
export const DrawerContext = createContext<{ open: boolean; onOpen: () => void } | null>(null);

function MenuButton({ buttonRef }: { buttonRef?: React.Ref<HTMLButtonElement> }) {
  const drawer = useContext(DrawerContext);
  if (!drawer) return null;
  return (
    <IconButton
      icon={Menu}
      label="Conversations et machines"
      onClick={drawer.onOpen}
      expanded={drawer.open}
      buttonRef={buttonRef}
    />
  );
}

/** Capsule de verre qui réunit les icônes d'action d'une barre (IconButton avec `bare`). */
export function BarActions({ children }: { children: React.ReactNode }) {
  return <div className="glass flex items-center rounded-full">{children}</div>;
}

/** Barre du haut (téléphone). `solid` : du contenu passe dessous, elle prend un fond et un filet. */
export function TopBar({
  title,
  titleShown = true,
  actions,
  leading,
  solid = false,
  menuRef,
  className,
}: {
  title: string;
  /** Faux tant que le grand titre se lit sous la barre. */
  titleShown?: boolean;
  actions?: React.ReactNode;
  /** À gauche, au lieu du bouton menu (retour à la liste). */
  leading?: React.ReactNode;
  solid?: boolean;
  menuRef?: React.Ref<HTMLButtonElement>;
  className?: string;
}) {
  return (
    <div
      data-topbar
      data-solid={solid || undefined}
      className={cx(
        // Le titre est au centre de l'écran tant que les actions lui laissent la place, sinon il se tronque.
        'grid shrink-0 grid-cols-[minmax(max-content,1fr)_minmax(0,auto)_minmax(max-content,1fr)] items-center gap-2 px-4 py-2 transition-[background-color,box-shadow] duration-200',
        solid && 'bg-black/92 shadow-[0_1px_0_var(--color-separator)]',
        className
      )}
    >
      <div className="lg:hidden">{leading ?? <MenuButton buttonRef={menuRef} />}</div>
      <p
        aria-hidden={!titleShown || undefined}
        className={cx(
          'text-label text-headline min-w-0 truncate text-center font-semibold transition-[opacity,transform] duration-200 motion-reduce:transition-none lg:hidden',
          titleShown ? 'opacity-100' : 'translate-y-1 opacity-0'
        )}
      >
        {title}
      </p>
      <div className="flex items-center justify-end gap-2">{actions}</div>
    </div>
  );
}

/** Conteneur qui défile autour d'un élément (null : la page). */
function scrollerOf(el: HTMLElement): HTMLElement | null {
  for (let p = el.parentElement; p; p = p.parentElement)
    if (/(auto|scroll)/.test(getComputedStyle(p).overflowY)) return p;
  return null;
}

/** Le grand titre (`titleRef`) est-il passé sous la barre du haut (dans `barRef`) ? */
export function useTitlePassed<T extends HTMLElement>(ready = true) {
  const titleRef = useRef<T | null>(null);
  const barRef = useRef<HTMLDivElement | null>(null);
  const [passed, setPassed] = useState(false);
  useEffect(() => {
    const el = titleRef.current;
    const bar = barRef.current?.querySelector('[data-topbar]');
    if (!ready || !el || !bar) return;
    // Le grand titre est passé sous la barre : sa hauteur est retirée du haut de la zone observée, et relue quand elle
    // change (tablette tournée, fenêtre redimensionnée).
    let seen: IntersectionObserver | undefined;
    let height = -1;
    const size = new ResizeObserver(() => {
      const h = Math.round(bar.getBoundingClientRect().height);
      if (h === height) return;
      height = h;
      seen?.disconnect();
      seen = new IntersectionObserver(
        ([e]) => setPassed(!e.isIntersecting && e.boundingClientRect.height > 0),
        { root: scrollerOf(el), rootMargin: `-${h}px 0px 0px 0px` }
      );
      seen.observe(el);
    });
    size.observe(bar);
    return () => {
      size.disconnect();
      seen?.disconnect();
    };
  }, [ready]);
  return { titleRef, barRef, passed };
}

/** En-tête d'une vue. À poser en premier dans une colonne à `px-4` sans marge haute au téléphone. */
export function PageHeader({
  title,
  subtitle,
  actions,
}: {
  title: string;
  subtitle?: React.ReactNode;
  actions?: React.ReactNode;
}) {
  const { titleRef, barRef, passed } = useTitlePassed<HTMLHeadingElement>();
  return (
    // « contents » au téléphone : la barre colle en haut de toute la colonne, pas seulement de cet en-tête.
    <div ref={barRef} className="contents lg:flex lg:items-end lg:gap-3 lg:pb-4">
      <TopBar
        title={title}
        titleShown={passed}
        solid={passed}
        actions={actions}
        className="sticky top-0 z-[15] -mx-4 lg:static lg:order-2 lg:mx-0 lg:block lg:bg-transparent lg:p-0 lg:shadow-none"
      />
      <div className="min-w-0 shrink-0 pt-0.5 pb-4 lg:order-1 lg:flex-1 lg:shrink lg:p-0">
        <h1
          ref={titleRef}
          className="text-label text-large lg:text-title1 font-bold tracking-tight"
        >
          {title}
        </h1>
        {subtitle && (
          <p className="text-label-2 text-subhead lg:text-footnote mt-0.5">{subtitle}</p>
        )}
      </div>
    </div>
  );
}
