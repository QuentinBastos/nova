'use client';

import { useRef } from 'react';
import { AudioLines, MessageSquare, Square } from 'lucide-react';
import { cx } from './ui';

/**
 * Bouton central de la barre du bas. Hors du Chat, une bulle neutre l'ouvre ; dans le Chat, des ondes bleues : parle à
 * Nova (comme Siri : elle écoute, fait ce qu'on lui dit, répond, puis se coupe). Appui long, partout : parle à Nova.
 * Pendant toute la conversation vocale, un carré rouge l'arrête. Le micro du champ de saisie, lui, ne sert qu'à dicter.
 */
export function NovaTabButton({
  view,
  talk,
  quiet,
  onChat,
  onTalk,
  onStop,
}: {
  view: string;
  talk: null | 'listening' | 'thinking' | 'speaking';
  /** Une demande de Nova attend au-dessus : le bleu est pour elle, pas pour ce bouton. */
  quiet: boolean;
  onChat: () => void;
  onTalk: () => void;
  onStop: () => void;
}) {
  const timer = useRef<number | null>(null);
  const long = useRef(false);
  const inChat = view === 'chat';
  const Icon = talk ? Square : inChat ? AudioLines : MessageSquare;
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
        'mx-1.5 flex h-11 w-11 shrink-0 touch-none items-center justify-center rounded-full transition-[transform,background-color] select-none active:scale-90',
        talk
          ? cx('bg-[#d70015] text-white', talk === 'listening' && 'motion-safe:animate-pulse')
          : inChat && !quiet
            ? 'bg-sys-blue-fill text-white'
            : 'bg-fill text-label'
      )}
    >
      <Icon
        className={talk ? 'h-4 w-4 fill-current' : 'h-[22px] w-[22px]'}
        strokeWidth={2}
        aria-hidden
      />
    </button>
  );
}
