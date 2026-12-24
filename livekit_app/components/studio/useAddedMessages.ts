'use client';

// Messages envoyés pendant que Nova travaille. Elle les lit entre deux étapes, ou à la fin (backend : add_to_turn) ;
// d'ici là ils attendent sous la réponse, où on peut les reprendre. Un tour arrêté avant de les avoir lus les garde côté
// Nova, qui rend chaque texte une seule fois : à l'écran qui l'a écrit, sinon à celui qui ouvre la conversation.
import { useCallback, useEffect, useRef, useState } from 'react';
import { toast } from 'sonner';
import type { Activity } from './ActivityBar';
import { joinBack } from './commands';
import { errorText, httpMessage } from './http';

export type AddedMessage = { id: string; text: string };
type Mine = AddedMessage & { cid: string; /** Nova l'a reçu. */ sent: boolean; seen: boolean };

/** Redemande un message à Nova. `ok` faux : elle l'a lu, ou un autre écran l'a repris. */
async function claim(cid: string, id: string): Promise<{ ok: boolean; text?: string }> {
  const r = await fetch(`/backend/api/chat/${encodeURIComponent(cid)}/add/${id}`, {
    method: 'DELETE',
  });
  if (!r.ok) throw new Error(httpMessage(r.status));
  return (await r.json()) as { ok: boolean; text?: string };
}

export function useAddedMessages({
  activity,
  onScreen,
  ownTurn,
  restore,
  resend,
}: {
  activity: Record<string, Activity>;
  /** Conversation affichée ? Un message pas lu d'une autre l'y attend, il ne se mêle pas à ce qu'on écrit ici. */
  onScreen: (cid: string) => boolean;
  /** Cet écran suit-il lui-même la réponse en cours dans cette conversation ? */
  ownTurn: (cid: string) => boolean;
  /** Message pas lu : son texte revient dans le champ. */
  restore: (cid: string, text: string) => void;
  /** Le tour venait de finir : le message part comme les autres. */
  resend: (cid: string, text: string) => void;
}) {
  const [mine, setMine] = useState<Mine[]>([]);
  // Lu et changé d'un évènement à l'autre, sans attendre le rendu : deux arrivent parfois ensemble.
  const items = useRef<Mine[]>([]);
  const live = useRef({ activity, onScreen, ownTurn, restore, resend });
  useEffect(() => {
    live.current = { activity, onScreen, ownTurn, restore, resend };
  });
  const change = useCallback((next: Mine[]) => {
    items.current = next;
    setMine(next);
  }, []);
  // Conversations où Nova travaille, d'après les évènements reçus (l'état ci-dessus a un rendu de retard).
  const running = useRef(new Set<string>());

  /** Rend au champ ceux que Nova n'a pas lus. `known` : textes écrits ici, si la demande n'aboutit pas. */
  const giveBack = useCallback(async (cid: string, ids: string[], known: AddedMessage[] = []) => {
    const texts = await Promise.all(
      ids.map(async (id) => {
        const own = known.find((m) => m.id === id)?.text;
        try {
          const reply = await claim(cid, id);
          return reply.ok ? (own ?? reply.text) : undefined;
        } catch {
          return own;
        }
      })
    );
    const text = joinBack(texts.filter((t) => t !== undefined && t !== '') as string[]);
    if (text) live.current.restore(cid, text);
  }, []);

  /** Tour fini : ce qu'il n'a pas lu revient dans le champ. */
  const settle = useCallback(
    (cid: string) => {
      if (running.current.has(cid) || live.current.ownTurn(cid)) return;
      const left = items.current.filter((m) => m.cid === cid && m.sent);
      if (!left.length) return;
      change(items.current.filter((m) => !left.includes(m)));
      if (live.current.onScreen(cid))
        void giveBack(
          cid,
          left.map((m) => m.id),
          left
        );
    },
    [change, giveBack]
  );

  /** Conversation ouverte avec des messages jamais lus : l'écran qui les a écrits passe d'abord. */
  const reclaim = useCallback(
    (cid: string, ids: string[]) => {
      if (ids.length) window.setTimeout(() => void giveBack(cid, ids), 1000);
    },
    [giveBack]
  );

  const read = useCallback(
    (ids: string[]) => change(items.current.filter((m) => !ids.includes(m.id))),
    [change]
  );

  const onActivity = useCallback(
    (a: Activity) => {
      const cid = a.conversation_id;
      if (a.active === false) {
        running.current.delete(cid);
        settle(cid);
        return;
      }
      running.current.add(cid);
      const waiting = new Set((a.queued ?? []).map((m) => m.id));
      // Vu en attente puis plus là : Nova l'a lu. Jamais vu : cet évènement date d'avant lui.
      change(
        items.current
          .filter((m) => m.cid !== cid || !m.seen || waiting.has(m.id))
          .map((m) => (waiting.has(m.id) && !m.seen ? { ...m, seen: true } : m))
      );
    },
    [change, settle]
  );

  const add = useCallback(
    async (cid: string, text: string) => {
      const id = `add-${Array.from(crypto.getRandomValues(new Uint8Array(8)), (b) => b.toString(16).padStart(2, '0')).join('')}`;
      change([...items.current, { id, cid, text, sent: false, seen: false }]);
      try {
        const r = await fetch(`/backend/api/chat/${encodeURIComponent(cid)}/add`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ id, text }),
        });
        if (r.status === 409) {
          read([id]);
          live.current.resend(cid, text);
          return;
        }
        if (!r.ok) throw new Error(httpMessage(r.status));
        change(items.current.map((m) => (m.id === id ? { ...m, sent: true } : m)));
        settle(cid);
      } catch (e) {
        read([id]);
        live.current.restore(cid, text);
        toast.error(`Message non envoyé : ${errorText(e, true)}`);
      }
    },
    [change, read, settle]
  );

  /** Repris avant d'être lu : son texte revient dans le champ. */
  const takeBack = useCallback(
    async (cid: string, id: string) => {
      const own = items.current.find((m) => m.id === id);
      try {
        const reply = await claim(cid, id);
        if (!reply.ok) {
          toast('Nova l’a déjà lu.');
          return;
        }
        // Seule la réponse de Nova compte : l'état diffusé arrive souvent avant, et l'a déjà sorti de la liste.
        read([id]);
        const text = own?.text ?? reply.text;
        if (text) live.current.restore(cid, text);
      } catch (e) {
        toast.error(errorText(e, true));
      }
    },
    [read]
  );

  // Fin du tour manquée (réseau coupé, page en veille) : l'état relu dit que Nova ne travaille plus.
  useEffect(() => {
    running.current = new Set(Object.keys(activity));
    const cids = new Set(mine.filter((m) => m.sent && !activity[m.cid]).map((m) => m.cid));
    if (!cids.size) return;
    const timer = window.setTimeout(() => cids.forEach(settle), 1500);
    return () => window.clearTimeout(timer);
  }, [activity, mine, settle]);

  // Lus d'après la réponse que cet écran suit : l'état diffusé peut arriver un peu après.
  const readHere = useRef(new Set<string>());
  /** Messages en attente dans cette conversation, ceux d'un autre appareil compris. */
  const waitingIn = (cid: string | null): AddedMessage[] => {
    if (!cid) return [];
    const own = mine.filter((m) => m.cid === cid);
    const others = (activity[cid]?.queued ?? []).filter((q) => !own.some((m) => m.id === q.id));
    return [...others.filter((q) => !readHere.current.has(q.id)), ...own];
  };
  const readByNova = useCallback(
    (ids: string[]) => {
      ids.forEach((id) => readHere.current.add(id));
      read(ids);
    },
    [read]
  );

  return { waitingIn, add, takeBack, readByNova, onActivity, settle, reclaim };
}
