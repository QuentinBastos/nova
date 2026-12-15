'use client';

// Enregistrement d'une page au fil de la frappe, commun aux deux éditeurs (visuel et Markdown) :
// - un seul envoi à la fois, dans l'ordre (un texte plus ancien ne passe jamais après un plus récent) ;
// - le dernier texte voulu est toujours celui qui finit enregistré, même s'il revient au texte de départ ;
// - un envoi raté garde le texte en attente (renvoyé à la prochaine frappe, à la sortie ou par ⌘S).
import { useCallback, useEffect, useRef } from 'react';
import { toast } from 'sonner';

export type SaveState = 'saved' | 'saving' | 'dirty' | 'error';

/** Erreur déjà montrée autrement (conflit avec un autre appareil) : pas de bulle « Page non enregistrée ». */
export class QuietSaveError extends Error {}

export function useAutosave(
  initialSaved: string,
  onSave: (md: string) => Promise<void>,
  onState?: (s: SaveState) => void,
  delay = 700
) {
  const saved = useRef(initialSaved);
  const want = useRef<string | null>(null);
  const running = useRef<Promise<void> | null>(null);
  const timer = useRef<number | null>(null);
  const cb = useRef({ onSave, onState });
  useEffect(() => {
    cb.current = { onSave, onState };
  });

  const run = useCallback((): Promise<void> => {
    if (running.current) return running.current;
    const loop = async () => {
      while (want.current !== null && want.current !== saved.current) {
        const md = want.current;
        cb.current.onState?.('saving');
        try {
          await cb.current.onSave(md);
          saved.current = md;
        } catch (e) {
          cb.current.onState?.('error');
          if (!(e instanceof QuietSaveError))
            toast.error(`Page non enregistrée : ${(e as Error).message}`);
          return;
        }
      }
      want.current = null;
      cb.current.onState?.('saved');
    };
    running.current = loop().finally(() => {
      running.current = null;
    });
    return running.current;
  }, []);

  const flush = useCallback(() => {
    if (timer.current) {
      window.clearTimeout(timer.current);
      timer.current = null;
    }
    return run();
  }, [run]);

  /** Nouveau texte à l'écran : enregistré après `delay` sans frappe. */
  const schedule = useCallback(
    (md: string) => {
      want.current = md;
      if (timer.current) window.clearTimeout(timer.current);
      timer.current = null;
      if (md === saved.current) {
        if (!running.current) cb.current.onState?.('saved');
        return;
      }
      cb.current.onState?.('dirty');
      timer.current = window.setTimeout(() => void run(), delay);
    },
    [delay, run]
  );

  /** Texte enregistré par ailleurs (page rechargée) : plus rien d'ancien à envoyer. */
  const reset = useCallback((md: string) => {
    if (timer.current) window.clearTimeout(timer.current);
    timer.current = null;
    saved.current = md;
    want.current = null;
  }, []);

  return { schedule, flush, reset, saved };
}

/** Accès de la page à l'éditeur ouvert : son texte exact du moment, et l'envoi de ce qui reste. */
export type EditorHandle = { text: () => string; flush: () => Promise<void> };
