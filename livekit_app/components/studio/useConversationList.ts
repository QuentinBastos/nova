'use client';

// Liste des conversations du tiroir et de la barre latérale : première page, « Afficher plus » (pages plus anciennes
// gardées au rafraîchissement) et recherche dans les titres et les messages, côté machine maison.
import { useCallback, useEffect, useRef, useState } from 'react';
import { toast } from 'sonner';
import type { ConversationPage, ConversationSummary } from './types';

export function useConversationList() {
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  // Liste reçue au moins une fois : avant, « Aucune pour l'instant » serait faux.
  const [convLoaded, setConvLoaded] = useState(false);
  // Recherche dans les conversations (titres et messages), côté machine maison.
  const [convQuery, setConvQuery] = useState('');
  const [convResults, setConvResults] = useState<ConversationSummary[] | null>(null);
  // Curseurs de la page suivante (liste et recherche) : « Afficher plus » en bas de la liste.
  const [convNext, setConvNext] = useState<string | null>(null);
  const [convResultsNext, setConvResultsNext] = useState<string | null>(null);
  const [convMoreLoading, setConvMoreLoading] = useState(false);
  // Pages plus anciennes déjà chargées : le rafraîchissement de la première page les garde.
  const convExtendedRef = useRef(false);
  useEffect(() => {
    const q = convQuery.trim();
    if (q.length < 2) {
      setConvResults(null);
      setConvResultsNext(null);
      return;
    }
    let alive = true;
    const t = setTimeout(async () => {
      try {
        const r = await fetch(`/backend/api/conversations?paged=1&q=${encodeURIComponent(q)}`);
        if (!alive || !r.ok) return;
        const page: ConversationPage = await r.json();
        setConvResults(page.conversations);
        setConvResultsNext(page.next);
      } catch {
        /* hors connexion : la liste reste celle d'avant */
      }
    }, 250);
    return () => {
      alive = false;
      clearTimeout(t);
    };
  }, [convQuery]);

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

  // « Afficher plus » : page suivante de la liste, ou de la recherche en cours.
  const convQueryRef = useRef(convQuery);
  convQueryRef.current = convQuery;
  const loadMoreConversations = async () => {
    const searching = convResults !== null;
    const cursor = searching ? convResultsNext : convNext;
    if (!cursor || convMoreLoading) return;
    const q = convQuery.trim();
    setConvMoreLoading(true);
    try {
      const params = new URLSearchParams({ paged: '1', before: cursor });
      if (searching) params.set('q', q);
      const r = await fetch(`/backend/api/conversations?${params}`);
      if (!r.ok) throw new Error(String(r.status));
      const page: ConversationPage = await r.json();
      const append = (list: ConversationSummary[]) => {
        const ids = new Set(list.map((c) => c.id));
        return [...list, ...page.conversations.filter((c) => !ids.has(c.id))];
      };
      if (searching) {
        // La recherche a changé pendant le chargement : cette page ne la concerne plus.
        if (convQueryRef.current.trim() !== q) return;
        setConvResults((list) => (list ? append(list) : list));
        setConvResultsNext(page.next);
      } else {
        convExtendedRef.current = true;
        setConversations(append);
        setConvNext(page.next);
      }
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
    convQuery,
    setConvQuery,
    convResults,
    setConvResults,
    convNext,
    convResultsNext,
    convMoreLoading,
    loadConversations,
    loadMoreConversations,
  };
}
