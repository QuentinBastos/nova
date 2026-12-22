'use client';

// Conversations de la barre latérale et du tiroir : recherche, groupes par date, suppression, « Afficher plus ».
import { Trash2 } from 'lucide-react';
import type { Activity } from './ActivityBar';
import { dayGroup } from './studioOptions';
import type { View } from './studioOptions';
import type { ConversationSummary } from './types';
import { cx } from './ui';

export function SidebarConversations({
  activeCid,
  activity,
  convLoaded,
  convMoreLoading,
  convNext,
  convQuery,
  convResults,
  convResultsNext,
  conversations,
  deleteConv,
  loadMoreConversations,
  openConversation,
  setConvQuery,
  view,
}: {
  activeCid: string | null;
  activity: Record<string, Activity>;
  convLoaded: boolean;
  convMoreLoading: boolean;
  convNext: string | null;
  convQuery: string;
  convResults: ConversationSummary[] | null;
  convResultsNext: string | null;
  conversations: ConversationSummary[];
  deleteConv: (cid: string, e: React.MouseEvent<Element, MouseEvent>) => void;
  loadMoreConversations: () => Promise<void>;
  openConversation: (cid: string) => Promise<void>;
  setConvQuery: React.Dispatch<React.SetStateAction<string>>;
  view: View;
}) {
  return (
    <div className="min-h-28 flex-1 overflow-y-auto px-2.5 pt-3 pb-2">
      <p className="text-label-2 text-caption mb-1 px-3 font-semibold">Conversations</p>
      {(conversations.length > 5 || convQuery) && (
        <label className="mx-1 mb-1.5 block">
          <span className="sr-only">Chercher dans les conversations</span>
          <input
            type="search"
            value={convQuery}
            onChange={(e) => setConvQuery(e.target.value)}
            onKeyDown={(e) => e.key === 'Escape' && setConvQuery('')}
            placeholder="Chercher…"
            className="bg-fill-2 text-label placeholder:text-label-3 focus-visible:ring-sys-blue h-9 w-full rounded-[10px] px-3 text-[16px] outline-none focus-visible:ring-2 lg:h-8 lg:text-[13px]"
          />
        </label>
      )}
      {convLoaded && conversations.length === 0 && (
        <p className="text-label-2 text-footnote px-3 py-2">Aucune pour l&apos;instant.</p>
      )}
      {convResults && convResults.length === 0 && (
        <p className="text-label-2 text-footnote px-3 py-2">
          Rien trouvé pour « {convQuery.trim()} ».
        </p>
      )}
      <div className="space-y-0.5">
        {(convResults ?? conversations).map((c, i, list) => (
          <div key={c.id}>
            {!convResults &&
              dayGroup(c.updated_at) !== (i > 0 ? dayGroup(list[i - 1].updated_at) : '') && (
                <p className="text-label-3 text-caption px-3 pt-2 pb-0.5">
                  {dayGroup(c.updated_at)}
                </p>
              )}
            <div
              className={cx(
                'group flex min-h-11 items-center rounded-[12px] transition-colors lg:min-h-8',
                activeCid === c.id && view === 'chat'
                  ? 'glass-selected'
                  : 'text-label-2 hover:text-label hover:bg-white/[0.06]'
              )}
            >
              <button
                type="button"
                onClick={() => void openConversation(c.id)}
                aria-current={activeCid === c.id && view === 'chat' ? 'page' : undefined}
                className="flex min-w-0 flex-1 items-center gap-2 self-stretch rounded-[12px] pl-3 text-left text-[14px] lg:text-[13px]"
              >
                {activity[c.id] && (
                  <span
                    className="bg-sys-blue h-2 w-2 shrink-0 rounded-full"
                    title={activity[c.id].label}
                  />
                )}
                <span className="min-w-0 flex-1 py-1">
                  <span className="line-clamp-2 block">{c.title}</span>
                  {c.excerpt && (
                    <span className="text-label-3 line-clamp-2 block text-[12px] leading-snug">
                      {c.excerpt}
                    </span>
                  )}
                </span>
              </button>
              <button
                type="button"
                onClick={(e) => deleteConv(c.id, e)}
                className="text-label-2 hover:text-sys-red flex h-10 w-10 shrink-0 items-center justify-center rounded-[12px] opacity-0 transition group-hover:opacity-100 focus-visible:opacity-100 lg:h-8 lg:w-8 [@media(hover:none)]:opacity-100"
                title="Supprimer"
                aria-label={`Supprimer la conversation « ${c.title} »`}
              >
                <Trash2 className="h-3.5 w-3.5" />
              </button>
            </div>
          </div>
        ))}
      </div>
      {(convResults ? convResultsNext : convNext) && (
        <button
          type="button"
          onClick={() => void loadMoreConversations()}
          disabled={convMoreLoading}
          className="text-sys-blue text-footnote mt-1 flex min-h-10 w-full items-center justify-center rounded-[12px] px-3 transition-colors hover:bg-white/[0.06] disabled:opacity-50 lg:min-h-8"
        >
          {convMoreLoading ? 'Chargement…' : 'Afficher plus'}
        </button>
      )}
    </div>
  );
}
