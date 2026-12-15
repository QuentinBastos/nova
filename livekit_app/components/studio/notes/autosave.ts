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
  const running = useRef<Promise<boolean> | null>(null);
  const timer = useRef<number | null>(null);
  // Texte abandonné (« Prendre l'autre version », page reprise d'ailleurs) : cet éditeur n'envoie plus rien.
  const dropped = useRef(false);
  const cb = useRef({ onSave, onState });
  useEffect(() => {
    cb.current = { onSave, onState };
  });

  // Vrai si tout le texte voulu est enregistré, faux si un envoi a raté (le texte reste en attente).
  const run = useCallback((): Promise<boolean> => {
    if (running.current) return running.current;
    const loop = async (): Promise<boolean> => {
      while (!dropped.current && want.current !== null && want.current !== saved.current) {
        const md = want.current;
        cb.current.onState?.('saving');
        try {
          await cb.current.onSave(md);
          saved.current = md;
        } catch (e) {
          cb.current.onState?.('error');
          if (!(e instanceof QuietSaveError))
            toast.error(`Page non enregistrée : ${(e as Error).message}`);
          return false;
        }
      }
      want.current = null;
      if (!dropped.current) cb.current.onState?.('saved');
      return true;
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
      if (dropped.current) return;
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

  /** Abandonne le texte en attente : rien de cet éditeur ne part plus, même à sa fermeture. */
  const discard = useCallback(() => {
    if (timer.current) window.clearTimeout(timer.current);
    timer.current = null;
    want.current = null;
    dropped.current = true;
  }, []);

  /** Texte voulu pas encore enregistré (en attente, en cours d'envoi ou raté). */
  const pending = useCallback(
    (text: string) => !dropped.current && (running.current !== null || text !== saved.current),
    []
  );

  return { schedule, flush, reset, discard, pending, saved };
}

/**
 * Accès de la page à l'éditeur ouvert : son texte exact du moment, l'envoi de ce qui reste (faux si raté),
 * l'abandon du texte en attente, et s'il reste quelque chose à enregistrer.
 */
export type EditorHandle = {
  text: () => string;
  flush: () => Promise<boolean>;
  discard: () => void;
  dirty: () => boolean;
};
