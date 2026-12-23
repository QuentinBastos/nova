'use client';

// Menu d'une ligne ou d'une carte : appui long au doigt, clic droit à la souris, touche Menu ou Maj+F10 au clavier.
import { useEffect, useRef } from 'react';

export type OpenMenu = (x: number, y: number, origin: HTMLElement) => void;

/** `press` : à poser sur le bouton ; `cancel` : abandonne l'appui (glisser) ; `swallowed` : ce clic finit un appui
 *  long, il n'ouvre rien. */
export function usePressMenu(onMenu?: OpenMenu) {
  // Appui long (tactile) : 450 ms sans bouger de plus de 8 px.
  const held = useRef<{ x: number; y: number; timer: number } | null>(null);
  // Le tap qui suit un appui long ne doit pas ouvrir la fiche.
  const swallow = useRef(false);
  const lastPointer = useRef('mouse');
  const keyboardAt = useRef(0);

  const cancel = () => {
    if (held.current) window.clearTimeout(held.current.timer);
    held.current = null;
  };
  useEffect(() => cancel, []);

  const openAt = (x: number, y: number, el: HTMLElement) => {
    cancel();
    onMenu?.(x, y, el);
  };
  const openFromKeyboard = (el: HTMLElement) => {
    keyboardAt.current = Date.now();
    const r = el.getBoundingClientRect();
    openAt(r.left + 16, r.top + Math.min(r.height - 8, 28), el);
  };
  const swallowed = () => {
    const was = swallow.current;
    swallow.current = false;
    return was;
  };

  const press = {
    onPointerDown: (e: React.PointerEvent<HTMLElement>) => {
      swallow.current = false;
      lastPointer.current = e.pointerType;
      if (!onMenu || e.pointerType === 'mouse' || !e.isPrimary) return;
      const el = e.currentTarget;
      const { clientX, clientY } = e;
      cancel();
      held.current = {
        x: clientX,
        y: clientY,
        timer: window.setTimeout(() => {
          held.current = null;
          swallow.current = true;
          navigator.vibrate?.(10);
          onMenu(clientX, clientY, el);
        }, 450),
      };
    },
    onPointerMove: (e: React.PointerEvent<HTMLElement>) => {
      const p = held.current;
      if (p && Math.hypot(e.clientX - p.x, e.clientY - p.y) > 8) cancel();
    },
    onPointerUp: cancel,
    onPointerCancel: cancel,
    onPointerLeave: cancel,
    onContextMenu: (e: React.MouseEvent<HTMLElement>) => {
      if (!onMenu) return;
      e.preventDefault();
      // Déjà ouvert par l'appui long, ou par la touche clavier juste avant.
      if (swallow.current || Date.now() - keyboardAt.current < 800) return;
      const el = e.currentTarget;
      if (lastPointer.current !== 'mouse') swallow.current = true;
      // Un menu ouvert au clavier arrive sans coordonnées utiles.
      if (e.clientX === 0 && e.clientY === 0) openFromKeyboard(el);
      else openAt(e.clientX, e.clientY, el);
    },
    onKeyDown: (e: React.KeyboardEvent<HTMLElement>) => {
      swallow.current = false;
      if (!onMenu) return;
      if (e.key === 'ContextMenu' || (e.shiftKey && e.key === 'F10')) {
        e.preventDefault();
        openFromKeyboard(e.currentTarget);
      }
    },
  };
  return { press, cancel, swallowed };
}
