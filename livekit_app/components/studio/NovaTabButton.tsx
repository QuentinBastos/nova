'use client';

import { useRef } from 'react';
import { MessageSquare, Mic } from 'lucide-react';
import { cx } from './ui';

/**
 * Bouton central de la barre du bas : Chat et micro fusionnés. Toucher : ouvre le Chat ; dans le Chat, parle à Nova
 * (comme Siri : elle écoute, fait ce qu'on lui dit, répond, puis se coupe). Appui long, partout : parle à Nova. Pendant
 * l'écoute, rouge : toucher l'arrête.
 */
export function NovaTabButton({
  view,
  talk,
  onChat,
  onTalk,
  onStop,
}: {
  view: string;
  talk: null | 'listening' | 'thinking' | 'speaking';
  onChat: () => void;
  onTalk: () => void;
  onStop: () => void;
}) {
  const timer = useRef<number | null>(null);
  const long = useRef(false);
  const inChat = view === 'chat';
  const Icon = talk || inChat ? Mic : MessageSquare;
  const press = () => {
    long.current = false;
    timer.current = window.setTimeout(() => {
      long.current = true;
      navigator.vibrate?.(12);
      if (!talk) onTalk();
    }, 450);
  };
  const release = () => {
    if (timer.current) window.clearTimeout(timer.current);
    timer.current = null;
  };
  return (
    <button
      type="button"
      aria-label={
        talk ? 'Arrêter Nova' : inChat ? 'Parler à Nova' : 'Chat (appui long : parler à Nova)'
      }
      aria-current={inChat ? 'page' : undefined}
      onPointerDown={press}
      onPointerUp={release}
      onPointerLeave={release}
      onPointerCancel={release}
      onContextMenu={(e) => e.preventDefault()}
      onClick={() => {
        if (long.current) return; // l'appui long a déjà lancé la conversation
        if (talk) onStop();
        else if (inChat) onTalk();
        else onChat();
      }}
      className={cx(
        'mx-1 flex h-11 w-11 shrink-0 touch-none items-center justify-center rounded-full text-white transition-transform select-none active:scale-90',
        talk === 'listening' ? 'bg-sys-red motion-safe:animate-pulse' : 'bg-sys-blue'
      )}
    >
      <Icon className="h-5 w-5" strokeWidth={2.25} />
    </button>
  );
}
