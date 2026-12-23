'use client';

// Conversations de la barre latérale et du tiroir, par date. Au doigt, une ligne se balaie pour découvrir
// « Supprimer » ; l'appui long, le clic droit et la corbeille au survol donnent le même choix. La recherche est
// celle de toute l'appli (SearchPalette).
import { useMemo, useState } from 'react';
import { MessageSquare, Trash2 } from 'lucide-react';
import type { Activity } from './ActivityBar';
import { SwipeRow } from './SwipeRow';
import { dayGroup } from './studioOptions';
import type { View } from './studioOptions';
import type { ConversationSummary } from './types';
import { ContextMenu, MenuItem, cx } from './ui';
import { type OpenMenu, usePressMenu } from './usePressMenu';

export function SidebarConversations({
  activeCid,
  activity,
  convLoaded,
  convMoreLoading,
  convNext,
  conversations,
  deleteConv,
  loadMoreConversations,
  openConversation,
  view,
}: {
  activeCid: string | null;
  activity: Record<string, Activity>;
  convLoaded: boolean;
  convMoreLoading: boolean;
  convNext: string | null;
  conversations: ConversationSummary[];
  deleteConv: (cid: string) => void;
  loadMoreConversations: () => Promise<void>;
  openConversation: (cid: string) => Promise<void>;
  view: View;
}) {
  const [menu, setMenu] = useState<{
    conv: ConversationSummary;
    x: number;
    y: number;
    origin: HTMLElement;
  } | null>(null);
  const groups = useMemo(() => {
    const out: { label: string; items: ConversationSummary[] }[] = [];
    for (const c of conversations) {
      const label = dayGroup(c.updated_at);
      if (out[out.length - 1]?.label !== label) out.push({ label, items: [] });
      out[out.length - 1].items.push(c);
    }
    return out;
  }, [conversations]);
  return (
    <div className="min-h-28 flex-1 scrollbar-none overflow-y-auto overscroll-contain px-2 pb-3">
      {convLoaded && conversations.length === 0 && (
        <p className="text-label-2 text-footnote px-3 pt-5">
          Aucune conversation pour l&apos;instant.
        </p>
      )}
      {groups.map((g) => (
        <section key={g.label} aria-label={g.label} className="pt-4">
          <h3 className="text-label-2 text-footnote lg:text-caption px-3 pb-1 font-semibold">
            {g.label}
          </h3>
          <ul>
            {g.items.map((c) => (
              <li key={c.id}>
                <Row
                  conv={c}
                  current={activeCid === c.id && view === 'chat'}
                  running={activity[c.id]?.label}
                  onOpen={() => void openConversation(c.id)}
                  onDelete={() => deleteConv(c.id)}
                  onMenu={(x, y, origin) => setMenu({ conv: c, x, y, origin })}
                />
              </li>
            ))}
          </ul>
        </section>
      ))}
      {convNext && (
        <button
          type="button"
          onClick={() => void loadMoreConversations()}
          disabled={convMoreLoading}
          className="text-sys-blue text-subhead lg:text-footnote flex min-h-11 w-full items-center rounded-[12px] px-3 text-left transition-colors hover:bg-white/[0.06] disabled:opacity-50 lg:min-h-8"
        >
          {convMoreLoading ? 'Chargement…' : 'Afficher plus'}
        </button>
      )}
      {menu && (
        <ContextMenu
          x={menu.x}
          y={menu.y}
          label={`Conversation « ${menu.conv.title} »`}
          returnFocus={menu.origin}
          onClose={() => setMenu(null)}
        >
          {(close) => (
            <>
              <MenuItem
                action
                icon={MessageSquare}
                label="Ouvrir"
                onClick={() => close(() => void openConversation(menu.conv.id))}
              />
              <MenuItem
                action
                icon={Trash2}
                tone="text-sys-red"
                label="Supprimer"
                onClick={() => close(() => deleteConv(menu.conv.id))}
              />
            </>
          )}
        </ContextMenu>
      )}
    </div>
  );
}

function Row({
  conv: c,
  current,
  running,
  onOpen,
  onDelete,
  onMenu,
}: {
  conv: ConversationSummary;
  current: boolean;
  /** Étape de la réponse en cours (« Claude : npm audit »), sinon rien. */
  running?: string;
  onOpen: () => void;
  onDelete: () => void;
  onMenu: OpenMenu;
}) {
  const { press, swallowed } = usePressMenu(onMenu);
  return (
    <SwipeRow
      label={`Supprimer la conversation « ${c.title} »`}
      onDelete={onDelete}
      className="rounded-[12px]"
    >
      <div
        className={cx(
          'group flex min-h-11 items-center rounded-[12px] transition-colors lg:min-h-8',
          current ? 'text-label bg-white/[0.14]' : 'text-label hover:bg-white/[0.06]'
        )}
      >
        <button
          type="button"
          data-focus-key={`conversation-${c.id}`}
          {...press}
          onClick={() => !swallowed() && onOpen()}
          aria-current={current ? 'page' : undefined}
          title={c.title}
          className="flex min-w-0 flex-1 items-center gap-2.5 self-stretch rounded-[12px] px-3 text-left text-[15px] select-none [-webkit-touch-callout:none] focus-visible:-outline-offset-2 lg:text-[13px]"
        >
          {running && (
            // Lue avant le titre, dessinée à droite.
            <span
              role="img"
              aria-label={running}
              title={running}
              className="order-last flex shrink-0 items-center gap-[3px]"
            >
              {[0, 200, 400].map((delay) => (
                <span
                  key={delay}
                  className="bg-sys-blue h-[5px] w-[5px] animate-pulse rounded-full motion-reduce:animate-none"
                  style={{ animationDelay: `${delay}ms` }}
                />
              ))}
            </span>
          )}
          <span className="min-w-0 flex-1 truncate">{c.title}</span>
        </button>
        {/* À la souris seulement : au doigt, la ligne se balaie. */}
        <button
          type="button"
          onClick={onDelete}
          className="text-label-2 hover:text-sys-red mr-1 hidden h-7 w-0 shrink-0 items-center justify-center overflow-hidden rounded-full opacity-0 group-hover:w-7 group-hover:opacity-100 focus-visible:w-7 focus-visible:opacity-100 [@media(hover:hover)]:flex"
          title="Supprimer"
          aria-label={`Supprimer la conversation « ${c.title} »`}
        >
          <Trash2 className="h-3.5 w-3.5 shrink-0" aria-hidden />
        </button>
      </div>
    </SwipeRow>
  );
}
