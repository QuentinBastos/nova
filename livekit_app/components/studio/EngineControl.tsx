'use client';

// Un seul bouton pour deux choix : quel cerveau répond, et ce que Nova a le droit de faire sans demander. Les cerveaux
// sont rangés par ce qui compte vraiment : la demande reste-t-elle à la maison, ou passe-t-elle par internet ?
import { ShieldOff } from 'lucide-react';
import { MODE_OPTIONS, PERM_OPTIONS } from './studioOptions';
import type { Mode, PermissionMode } from './types';
import { GlassMenu, MenuItem, MenuLabel, MenuSeparator, cx } from './ui';

export function EngineControl({
  mode,
  permMode,
  confirmCritical,
  available,
  changeMode,
  changePermission,
  compact = false,
}: {
  mode: Mode;
  permMode: PermissionMode;
  confirmCritical: boolean;
  /** Ce cerveau existe-t-il sur cette installation (IA de code connectée, PC configuré, modèle Privé déclaré) ? */
  available: (m: Mode) => boolean;
  changeMode: (next: Mode) => Promise<void>;
  changePermission: (nextPerm?: PermissionMode, nextCritical?: boolean) => Promise<void>;
  /** Sans son libellé au téléphone : la place va au texte qu'on écrit. */
  compact?: boolean;
}) {
  const current = MODE_OPTIONS.find((o) => o.id === mode) ?? MODE_OPTIONS[0];
  const perm = PERM_OPTIONS.find((o) => o.id === permMode) ?? PERM_OPTIONS[1];
  const free = permMode === 'unrestricted';
  const shown = MODE_OPTIONS.filter((o) => available(o.id));
  const groups = [
    { title: '', items: shown.filter((o) => o.place === 'auto') },
    { title: 'Reste à la maison', items: shown.filter((o) => o.place === 'maison') },
    { title: 'Passe par internet', items: shown.filter((o) => o.place === 'internet') },
  ].filter((g) => g.items.length);
  return (
    <GlassMenu
      side="top"
      label="Cerveau et permissions"
      className="max-h-[calc(100dvh-12rem)] w-[300px] overflow-y-auto overscroll-contain rounded-[22px]"
      trigger={(open, toggle) => (
        <button
          type="button"
          onClick={toggle}
          aria-expanded={open}
          aria-haspopup="menu"
          aria-label={`Cerveau : ${current.label}. Permissions : ${perm.label}`}
          title={`${current.label}, permissions : ${perm.label}`}
          className="bg-fill-2 text-label hit-44 text-footnote relative flex h-[38px] shrink-0 items-center gap-1.5 rounded-full px-3 font-medium whitespace-nowrap transition-colors lg:h-9"
        >
          <current.icon className="h-4 w-4 shrink-0" aria-hidden />
          {/* Écran très étroit : l'icône seule, la consigne du champ garde sa place. */}
          <span className={compact ? 'hidden lg:inline' : 'max-[359px]:hidden'}>
            {current.label}
          </span>
          {free && <ShieldOff className="text-sys-red h-4 w-4 shrink-0" aria-hidden />}
        </button>
      )}
    >
      {(close) => (
        <>
          {groups.map((g) => (
            <div key={g.title} role="group" aria-label={g.title || undefined}>
              {g.title && <MenuLabel>{g.title}</MenuLabel>}
              {g.items.map((o) => (
                <MenuItem
                  key={o.id}
                  icon={o.icon}
                  label={o.label}
                  aside={o.aside}
                  title={o.hint}
                  checked={mode === o.id}
                  onClick={() => {
                    void changeMode(o.id);
                    close();
                  }}
                />
              ))}
            </div>
          ))}
          <MenuSeparator />
          <div role="group" aria-label="Permissions">
            <MenuLabel>Permissions</MenuLabel>
            <div className="bg-fill-3 mx-1.5 flex rounded-full p-[3px]">
              {PERM_OPTIONS.map((o) => (
                <button
                  key={o.id}
                  type="button"
                  role="menuitemradio"
                  aria-checked={permMode === o.id}
                  title={o.desc}
                  onClick={() => void changePermission(o.id)}
                  className={cx(
                    'text-footnote hit-44 relative h-8 flex-1 rounded-full px-1 font-medium whitespace-nowrap transition-colors',
                    permMode === o.id
                      ? o.id === 'unrestricted'
                        ? 'bg-[#d70015] text-white'
                        : 'glass-selected'
                      : 'text-label-2 hover:text-label'
                  )}
                >
                  {o.label}
                </button>
              ))}
            </div>
            <p className="text-label-2 text-footnote px-3 pt-2 pb-1.5">{perm.desc}</p>
            {free && (
              <button
                type="button"
                role="menuitemcheckbox"
                aria-checked={confirmCritical}
                onClick={() => void changePermission(undefined, !confirmCritical)}
                className="flex w-full items-center gap-3 rounded-[14px] px-3 pt-1 pb-2 text-left hover:bg-white/[0.08]"
              >
                <span className="min-w-0 flex-1">
                  <span className="text-label text-footnote block font-medium">Garde-fou</span>
                  <span className="text-label-2 text-caption block">
                    Confirmer quand même mails, publications et suppressions
                  </span>
                </span>
                <span
                  aria-hidden
                  className={cx(
                    'relative h-[24px] w-[42px] shrink-0 rounded-full transition-colors',
                    confirmCritical ? 'bg-sys-green' : 'bg-fill'
                  )}
                >
                  <span
                    className={cx(
                      'absolute top-[2px] left-[2px] h-5 w-5 rounded-full bg-white transition-transform',
                      confirmCritical && 'translate-x-[18px]'
                    )}
                  />
                </span>
              </button>
            )}
          </div>
        </>
      )}
    </GlassMenu>
  );
}
