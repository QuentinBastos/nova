'use client';

// Barre d'onglets flottante du téléphone : cinq boutons, le bouton Nova au milieu.
import { Fragment } from 'react';
import type { LucideIcon } from 'lucide-react';
import { novaShell } from './NativeAppSection';
import { NovaTabButton } from './NovaTabButton';
import type { View } from './studioOptions';
import { cx } from './ui';

export function TabBar({
  TABS,
  endTalk,
  openFromUrl,
  ready,
  setView,
  talk,
  talkHere,
  view,
  waiting,
}: {
  TABS: {
    id: View;
    label: string;
    icon: LucideIcon;
    badge?: React.ReactNode;
  }[];
  endTalk: (why?: string | undefined) => void;
  openFromUrl: (href: string) => void;
  ready: boolean;
  setView: (v: View, fromHistory?: boolean) => void;
  talk: 'listening' | 'thinking' | 'speaking' | null;
  talkHere: () => Promise<void>;
  view: View;
  /** Nova attend une réponse (validation, question) : le bouton central s'efface derrière la demande. */
  waiting: boolean;
}) {
  return (
    <nav
      className="glass-thick fixed inset-x-4 bottom-[max(env(safe-area-inset-bottom),10px)] z-20 flex h-[54px] items-center rounded-full px-1 lg:hidden"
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
                quiet={waiting}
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
  );
}
