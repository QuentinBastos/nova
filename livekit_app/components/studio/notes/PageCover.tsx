'use client';

// Image de couverture, tout en haut d'une page de notes, comme dans Notion. Elle est à la page, pas dans son texte.
// Son menu la change, la repositionne (on la fait glisser, ou les flèches) et la retire.
import { useEffect, useRef, useState } from 'react';
import { Ellipsis, ImagePlus, Loader2, MoveVertical, Trash2 } from 'lucide-react';
import { GlassMenu, IconButton, MenuItem, MenuSeparator, cx } from '../ui';

const clamp = (y: number) => Math.min(100, Math.max(0, y));

export function PageCover({
  src,
  y,
  busy,
  onChange,
  onMove,
  onRemove,
}: {
  src: string;
  /** Partie visible, de haut (0) en bas (100). */
  y: number;
  busy: boolean;
  onChange: () => void;
  /** Finie quand la page est relue, enregistrée ou non. */
  onMove: (y: number) => Promise<void>;
  onRemove: () => void;
}) {
  const box = useRef<HTMLDivElement | null>(null);
  const img = useRef<HTMLImageElement | null>(null);
  // Position essayée pendant le repositionnement, null hors de lui.
  const [draft, setDraft] = useState<number | null>(null);
  const moving = draft !== null;
  const from = useRef<{ at: number; y: number } | null>(null);
  const trigger = useRef<HTMLButtonElement | null>(null);
  const wasMoving = useRef(false);
  useEffect(() => {
    if (moving) box.current?.focus({ preventScroll: true });
    else if (wasMoving.current) trigger.current?.focus({ preventScroll: true });
    wasMoving.current = moving;
  }, [moving]);
  // Pendant l'enregistrement, l'ancienne position ne revient pas ; raté, si.
  const [kept, setKept] = useState<number | null>(null);
  const shown = draft ?? kept ?? y;

  /** Pixels cachés au-dessus et au-dessous : ce que le glissement peut découvrir. */
  const hidden = () => {
    const el = img.current;
    if (!el?.naturalWidth) return 0;
    const scale = Math.max(el.clientWidth / el.naturalWidth, el.clientHeight / el.naturalHeight);
    return el.naturalHeight * scale - el.clientHeight;
  };
  const save = () => {
    if (draft === null) return;
    const at = Math.round(draft);
    setDraft(null);
    if (at === (kept ?? y)) return;
    setKept(at);
    void onMove(at).finally(() => setKept(null));
  };

  return (
    <div className="group/cover relative -mx-4 mb-5 lg:mx-0">
      <div
        ref={box}
        tabIndex={moving ? 0 : undefined}
        role={moving ? 'slider' : undefined}
        aria-label={moving ? 'Position de la couverture' : undefined}
        aria-orientation={moving ? 'vertical' : undefined}
        aria-valuemin={moving ? 0 : undefined}
        aria-valuemax={moving ? 100 : undefined}
        aria-valuenow={moving ? Math.round(shown) : undefined}
        onKeyDown={(e) => {
          if (draft === null) return;
          const step = { ArrowUp: -5, ArrowDown: 5, PageUp: -20, PageDown: 20 }[e.key];
          if (step) setDraft(clamp(draft + step));
          else if (e.key === 'Enter') save();
          else if (e.key === 'Escape') setDraft(null);
          else return;
          e.preventDefault();
          e.stopPropagation();
        }}
        onPointerDown={(e) => {
          if (draft === null || e.button !== 0) return;
          e.preventDefault();
          e.currentTarget.focus({ preventScroll: true });
          e.currentTarget.setPointerCapture(e.pointerId);
          from.current = { at: e.clientY, y: draft };
        }}
        onPointerMove={(e) => {
          const room = hidden();
          if (draft === null || !from.current || room <= 0) return;
          setDraft(clamp(from.current.y - ((e.clientY - from.current.at) / room) * 100));
        }}
        onPointerUp={() => (from.current = null)}
        onPointerCancel={() => (from.current = null)}
        className={cx(
          'bg-fill-3 h-[168px] overflow-hidden outline-none lg:h-[220px] lg:rounded-[22px]',
          moving &&
            'focus-visible:ring-sys-blue/60 cursor-grab touch-none focus-visible:ring-2 active:cursor-grabbing'
        )}
      >
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img
          ref={img}
          src={src}
          alt=""
          draggable={false}
          style={{ objectPosition: `50% ${shown}%` }}
          className="h-full w-full object-cover select-none"
        />
      </div>
      {moving ? (
        <div className="absolute inset-x-0 bottom-3 flex items-center justify-center gap-2 px-4">
          <button
            type="button"
            onClick={() => setDraft(null)}
            className="glass-thick text-label text-subhead lg:text-footnote h-11 rounded-full px-4 font-medium lg:h-9"
          >
            Annuler
          </button>
          <button
            type="button"
            onClick={save}
            className="btn-tint text-subhead lg:text-footnote h-11 rounded-full px-4 font-semibold lg:h-9"
          >
            Enregistrer la position
          </button>
        </div>
      ) : (
        <div className="absolute top-3 right-4 transition-opacity focus-within:opacity-100 lg:right-3 [@media(hover:hover)]:opacity-0 [@media(hover:hover)]:group-hover/cover:opacity-100 [@media(hover:hover)]:has-[[aria-expanded=true]]:opacity-100">
          <GlassMenu
            align="end"
            label="Couverture"
            className="w-60"
            trigger={(open, toggle) => (
              <IconButton
                buttonRef={trigger}
                icon={busy ? Loader2 : Ellipsis}
                spin={busy}
                label="Couverture de la page"
                popup="menu"
                expanded={open}
                onClick={() => !busy && toggle()}
                // Lisible aussi sur une photo claire.
                className="bg-black/55! text-white!"
              />
            )}
          >
            {(close) => (
              <>
                <MenuItem
                  action
                  icon={ImagePlus}
                  label="Changer l’image"
                  onClick={() => {
                    close();
                    onChange();
                  }}
                />
                {hidden() > 1 && (
                  <MenuItem
                    action
                    icon={MoveVertical}
                    label="Repositionner"
                    onClick={() => {
                      close();
                      setDraft(shown);
                    }}
                  />
                )}
                <MenuSeparator />
                <MenuItem
                  action
                  icon={Trash2}
                  tone="text-sys-red"
                  label="Retirer la couverture"
                  onClick={() => {
                    close();
                    onRemove();
                  }}
                />
              </>
            )}
          </GlassMenu>
        </div>
      )}
    </div>
  );
}
