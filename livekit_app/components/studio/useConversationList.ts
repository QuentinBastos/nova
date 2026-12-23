'use client';

// Liste des conversations du tiroir et de la barre latérale : première page, « Afficher plus » (pages plus anciennes
// gardées au rafraîchissement). La recherche est dans la palette (SearchPalette).
import { useCallback, useRef, useState } from 'react';
import { toast } from 'sonner';
import type { ConversationPage, ConversationSummary } from './types';

export function useConversationList() {
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  // Liste reçue au moins une fois : avant, « Aucune pour l'instant » serait faux.
  const [convLoaded, setConvLoaded] = useState(false);
  // Curseur de la page suivante : « Afficher plus » en bas de la liste.
  const [convNext, setConvNext] = useState<string | null>(null);
  const [convMoreLoading, setConvMoreLoading] = useState(false);
  // Pages plus anciennes déjà chargées : le rafraîchissement de la première page les garde.
  const convExtendedRef = useRef(false);
  const loadConversations = useCallback(async () => {
    try {
      const r = await fetch('/backend/api/conversations?paged=1');
      if (!r.ok) return;
      const page: ConversationPage = await r.json();
      if (!convExtendedRef.current || page.next === null) {
        // Tout tient dans la première page, ou rien de plus ancien n'a été demandé.
        convExtendedRef.current = convExtendedRef.current && page.next !== null;
        setConversations(page.conversations);
        setConvLoaded(true);
        setConvNext(page.next);
        return;
      }
      // Pages plus anciennes déjà affichées : la première page est remplacée, la suite gardée.
      const last = page.conversations[page.conversations.length - 1];
      const ids = new Set(page.conversations.map((c) => c.id));
      setConversations((prev) => [
        ...page.conversations,
        ...prev.filter(
          (c) =>
            !ids.has(c.id) &&
            (c.updated_at < last.updated_at || (c.updated_at === last.updated_at && c.id < last.id))
        ),
      ]);
    } catch {
      /* backend hors ligne */
    }
  }, []);

  // « Afficher plus » : page suivante de la liste.
  const loadMoreConversations = async () => {
    if (!convNext || convMoreLoading) return;
    setConvMoreLoading(true);
    try {
      const params = new URLSearchParams({ paged: '1', before: convNext });
      const r = await fetch(`/backend/api/conversations?${params}`);
      if (!r.ok) throw new Error(String(r.status));
      const page: ConversationPage = await r.json();
      convExtendedRef.current = true;
      setConversations((list) => {
        const ids = new Set(list.map((c) => c.id));
        return [...list, ...page.conversations.filter((c) => !ids.has(c.id))];
      });
      setConvNext(page.next);
    } catch {
      toast.error('Impossible de charger les conversations plus anciennes');
    } finally {
      setConvMoreLoading(false);
    }
  };

  return {
    conversations,
    setConversations,
    convLoaded,
    convNext,
    convMoreLoading,
    loadConversations,
    loadMoreConversations,
  };
}
