'use client';

import { useEffect, useRef } from 'react';
import { Monitor } from 'lucide-react';
import { type DesktopNode, hasDesktopModel } from './desktopNode';
import { ModalDialog } from './ui';

/** « Mettre le PC en veille ? » : le PC n'a pas été allumé par Nova, ou aucun modèle n'y est chargé (jeu). */
export function DesktopSleepDialog({
  desk,
  label,
  onClose,
  onUnload,
  onSleep,
}: {
  desk: DesktopNode;
  label: string;
  onClose: () => void;
  onUnload: () => void;
  onSleep: () => void;
}) {
  const canUnload = desk.online && hasDesktopModel(desk);
  const mainRef = useRef<HTMLButtonElement | null>(null);
  useEffect(() => {
    mainRef.current?.focus();
  }, []);
  return (
    <ModalDialog back labelledBy="desktop-sleep-title" onClose={onClose} closeLabel="Annuler">
      <div className="flex items-center gap-3">
        <Monitor className="text-sys-indigo h-5 w-5 shrink-0" />
        <h2 id="desktop-sleep-title" className="text-headline text-label font-semibold">
          Mettre le PC en veille ?
        </h2>
      </div>
      <p className="text-subhead text-label-2">
        Quelqu&apos;un l&apos;utilise peut-être.
        {!desk.woken_by_nova && ` ${label} n'a pas été allumé par Nova.`}
        {canUnload && ' Libérer la mémoire vidéo suffit pour jouer.'}
      </p>
      <div className="flex flex-col gap-2.5 pt-2">
        {canUnload && (
          <button
            ref={mainRef}
            type="button"
            onClick={onUnload}
            className="btn-tint text-headline flex h-[50px] items-center justify-center rounded-full font-semibold lg:h-10 lg:text-[15px]"
          >
            Libérer la mémoire vidéo
          </button>
        )}
        <button
          type="button"
          onClick={onSleep}
          className="bg-fill-2 text-sys-red text-headline flex h-[50px] items-center justify-center rounded-full font-semibold lg:h-10 lg:text-[15px]"
        >
          Mettre en veille
        </button>
        <button
          ref={canUnload ? undefined : mainRef}
          type="button"
          onClick={onClose}
          className="text-label-2 text-subhead hover:text-label hit-44 relative mx-auto mt-0.5 min-h-9 px-4 transition-colors"
        >
          Annuler
        </button>
      </div>
    </ModalDialog>
  );
}
