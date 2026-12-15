'use client';

// Éditeur d'une page en Markdown, façon Notion : on écrit directement, la page s'enregistre toute seule ;
// « / » ouvre la liste des blocs (titre, case à cocher, tableau, image, sous-page…), « [[ » lie une autre page,
// Entrée continue une liste, Tab la décale, ⌘B ⌘I ⌘E ⌘K mettent en forme, une image collée ou déposée est
// rangée avec la page.
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { FileText, Image as ImageIcon } from 'lucide-react';
import { toast } from 'sonner';
import { cx } from '../ui';
import { type EditorHandle, type SaveState, useAutosave } from './autosave';
import {
  type Edit,
  type SlashCommand,
  continueList,
  filterCommands,
  indentLines,
  insertLink,
  linkQuery,
  pageLink,
  replaceRange,
  slashQuery,
  toggleWrap,
} from './mdEdit';

export type PageRef = { id: string; title: string; icon: string };

type Menu = { kind: 'slash' | 'link'; from: number; query: string; index: number };

/** Position du curseur dans la zone de texte (copie invisible du texte jusqu'au curseur). */
function caretTop(area: HTMLTextAreaElement, pos: number): { top: number; left: number } {
  const div = document.createElement('div');
  const style = getComputedStyle(area);
  for (const p of [
    'boxSizing',
    'width',
    'paddingTop',
    'paddingRight',
    'paddingBottom',
    'paddingLeft',
    'borderTopWidth',
    'borderLeftWidth',
    'fontFamily',
    'fontSize',
    'fontWeight',
    'lineHeight',
    'letterSpacing',
    'tabSize',
  ] as const) {
    div.style[p] = style[p];
  }
  div.style.position = 'absolute';
  div.style.visibility = 'hidden';
  div.style.whiteSpace = 'pre-wrap';
  div.style.overflowWrap = 'anywhere';
  div.textContent = area.value.slice(0, pos);
  const mark = document.createElement('span');
  mark.textContent = '​';
  div.appendChild(mark);
  document.body.appendChild(div);
  const out = {
    top: mark.offsetTop + parseFloat(style.lineHeight || '24'),
    left: Math.min(mark.offsetLeft, area.clientWidth - 260),
  };
  div.remove();
  return out;
}

export function PageEditor({
  initial,
  pages,
  selfId,
  onSave,
  onUploadImage,
  onCreateSubpage,
  onState,
  onChange,
  autoFocus,
  savedText,
  handle,
}: {
  initial: string;
  /** Texte déjà enregistré (différent de `initial` si un envoi a raté avant de changer de mode). */
  savedText?: string;
  handle?: React.RefObject<EditorHandle | null>;
  /** Pages proposées par « [[ ». */
  pages: PageRef[];
  selfId: string;
  /** Enregistre le texte (appelé ~0,7 s après la dernière frappe, et en quittant la page). */
  onSave: (md: string) => Promise<void>;
  /** Range l'image avec la page et renvoie son chemin relatif (« images/001.png »). */
  onUploadImage: (file: File) => Promise<string>;
  /** Crée une sous-page et renvoie sa référence (pour le lien inséré). */
  onCreateSubpage: (title: string) => Promise<PageRef>;
  onState?: (s: SaveState) => void;
  /** Texte à jour à chaque frappe. */
  onChange?: (md: string) => void;
  autoFocus?: boolean;
}) {
  const [value, setValue] = useState(initial);
  const [menu, setMenu] = useState<Menu | null>(null);
  const [menuPos, setMenuPos] = useState({ top: 0, left: 0 });
  const area = useRef<HTMLTextAreaElement | null>(null);
  const fileRef = useRef<HTMLInputElement | null>(null);
  const pendingSel = useRef<[number, number] | null>(null);
  const insertAt = useRef<[number, number] | null>(null);
  const latest = useRef(initial);
  const changeRef = useRef(onChange);
  useEffect(() => {
    changeRef.current = onChange;
  });
  const save = useAutosave(savedText ?? initial, onSave, onState);
  // Texte repris d'un envoi raté (avant un changement de mode) : renvoyé tout de suite.
  useEffect(() => {
    if (savedText !== undefined && savedText !== initial) save.schedule(initial);
    // Au montage seulement : `initial` et `savedText` ne servent qu'à l'ouverture.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const { flush } = save;
  useEffect(() => {
    if (!handle) return;
    handle.current = {
      text: () => latest.current,
      flush: () => save.flush(),
      discard: save.discard,
      dirty: () => save.pending(latest.current),
    };
    return () => {
      handle.current = null;
    };
  });

  // En quittant la page (autre page, autre onglet du Studio, fermeture) : ce qui reste part tout de suite.
  useEffect(() => {
    // pagehide : rechargement ou départ de la page, où Chrome ne passe pas toujours la page en « hidden ».
    const onHide = (e: Event) => {
      if (e.type === 'pagehide' || document.visibilityState === 'hidden') void flush();
    };
    document.addEventListener('visibilitychange', onHide);
    window.addEventListener('pagehide', onHide);
    return () => {
      document.removeEventListener('visibilitychange', onHide);
      window.removeEventListener('pagehide', onHide);
      void flush();
    };
  }, [flush]);

  const change = (next: string) => {
    setValue(next);
    latest.current = next;
    changeRef.current?.(next);
    save.schedule(next);
  };

  const apply = (e: Edit) => {
    pendingSel.current = [e.start, e.end];
    change(e.value);
  };

  // Hauteur suivant le texte (pas de défilement dans la zone : la page défile) et sélection après une édition.
  useLayoutEffect(() => {
    const el = area.current;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = `${el.scrollHeight}px`;
    if (pendingSel.current) {
      el.setSelectionRange(...pendingSel.current);
      pendingSel.current = null;
      // Texte changé par une commande : le menu suit le nouveau texte (fermé, ou ouvert après « [[ »).
      updateMenuRef.current(el.value, el.selectionStart);
    }
  }, [value]);

  useEffect(() => {
    if (autoFocus) area.current?.focus();
  }, [autoFocus]);

  const updateMenu = (v: string, caret: number) => {
    const link = linkQuery(v, caret);
    const slash = link ? null : slashQuery(v, caret);
    const hit = link
      ? { kind: 'link' as const, ...link }
      : slash
        ? { kind: 'slash' as const, ...slash }
        : null;
    if (!hit) {
      setMenu(null);
      return;
    }
    setMenu((m) => ({
      ...hit,
      index: m && m.kind === hit.kind && m.query === hit.query ? m.index : 0,
    }));
    if (area.current) setMenuPos(caretTop(area.current, hit.from));
  };

  const updateMenuRef = useRef(updateMenu);
  useEffect(() => {
    updateMenuRef.current = updateMenu;
  });

  const commands = useMemo(
    () => (menu?.kind === 'slash' ? filterCommands(menu.query) : []),
    [menu]
  );
  const linkPages = useMemo(() => {
    if (menu?.kind !== 'link') return [];
    const q = menu.query.normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase();
    return pages
      .filter((p) => p.id !== selfId)
      .filter((p) => p.title.normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase().includes(q))
      .slice(0, 8);
  }, [menu, pages, selfId]);
  const count =
    menu?.kind === 'slash' ? commands.length : linkPages.length + (menu?.query.trim() ? 1 : 0);

  const uploadImages = async (files: File[], at: [number, number]) => {
    const images = files.filter((f) => f.type.startsWith('image/'));
    if (!images.length) return false;
    let [from, to] = at;
    for (const f of images) {
      const t = toast.loading('Ajout de l’image…');
      try {
        const before = latest.current;
        const path = await onUploadImage(f);
        const cur = latest.current;
        // Texte modifié pendant l'envoi : l'image va au curseur du moment, sans rien remplacer.
        if (cur !== before) {
          const caret = area.current?.selectionStart ?? cur.length;
          from = to = caret;
        }
        const md = `![${f.name.replace(/\.[^.]+$/, '').replace(/[[\]]/g, '') || 'Image'}](${path})`;
        const e = replaceRange(cur, from, to, `${md}\n¦`, true);
        apply(e);
        from = to = e.start;
        toast.success('Image ajoutée', { id: t });
      } catch (err) {
        toast.error(`Image refusée : ${(err as Error).message}`, { id: t });
      }
    }
    return true;
  };

  const choose = async (i: number) => {
    if (!menu || !area.current) return;
    const el = area.current;
    const caret = el.selectionStart;
    const from = menu.from;
    setMenu(null);
    if (menu.kind === 'link') {
      const p = linkPages[i];
      if (p) {
        apply(replaceRange(value, from, caret, `${pageLink(p.title, p.id)}¦`));
        return;
      }
      // Dernière ligne : « Nouvelle page « … » » (créée en sous-page puis liée), jamais sans titre.
      if (!menu.query.trim()) return;
      try {
        const sub = await onCreateSubpage(menu.query.trim());
        apply(replaceRange(latest.current, from, caret, `${pageLink(sub.title, sub.id)}¦`));
      } catch (e) {
        toast.error((e as Error).message);
      }
      return;
    }
    const c: SlashCommand | undefined = commands[i];
    if (!c) return;
    if (c.snippet !== null) {
      apply(replaceRange(value, from, caret, c.snippet, c.block));
      return;
    }
    if (c.key === 'date') {
      apply(replaceRange(value, from, caret, `${new Date().toLocaleDateString('fr-FR')}¦`));
    } else if (c.key === 'link') {
      apply(replaceRange(value, from, caret, '[[¦'));
    } else if (c.key === 'image') {
      const e = replaceRange(value, from, caret, '¦');
      apply(e);
      insertAt.current = [e.start, e.start];
      fileRef.current?.click();
    } else if (c.key === 'page') {
      try {
        const sub = await onCreateSubpage('');
        apply(
          replaceRange(latest.current, from, caret, `📄 ${pageLink(sub.title, sub.id)}\n¦`, true)
        );
        toast.success('Sous-page créée');
      } catch (e) {
        toast.error((e as Error).message);
      }
    }
  };

  const onKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    const el = e.currentTarget;
    const { selectionStart: s, selectionEnd: t } = el;
    if (menu && count > 0) {
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        e.preventDefault();
        const d = e.key === 'ArrowDown' ? 1 : -1;
        setMenu({ ...menu, index: (menu.index + d + count) % count });
        return;
      }
      if (e.key === 'Enter' || e.key === 'Tab') {
        e.preventDefault();
        void choose(menu.index);
        return;
      }
    }
    if (menu && e.key === 'Escape') {
      e.preventDefault();
      e.stopPropagation();
      setMenu(null);
      return;
    }
    const mod = e.metaKey || e.ctrlKey;
    if (mod && !e.altKey) {
      const k = e.key.toLowerCase();
      const wrap =
        k === 'b'
          ? '**'
          : k === 'i'
            ? '*'
            : k === 'e'
              ? '`'
              : e.shiftKey && k === 'x'
                ? '~~'
                : null;
      if (wrap) {
        e.preventDefault();
        apply(toggleWrap(value, s, t, wrap));
        return;
      }
      if (k === 'k') {
        e.preventDefault();
        apply(insertLink(value, s, t));
        return;
      }
      if (k === 's') {
        e.preventDefault();
        void flush();
        return;
      }
    }
    if (e.key === 'Enter' && !e.shiftKey && !mod && !e.nativeEvent.isComposing) {
      const next = continueList(value, s, t);
      if (next) {
        e.preventDefault();
        apply(next);
      }
      return;
    }
    if (e.key === 'Tab' && !mod) {
      const ls = value.lastIndexOf('\n', s - 1) + 1;
      const line = value.slice(ls, value.indexOf('\n', s) < 0 ? undefined : value.indexOf('\n', s));
      // Tab décale une liste ou plusieurs lignes ; ailleurs, il garde son rôle (aller au bouton suivant).
      if (/^\s*([-*+]|\d+[.)])\s/.test(line) || value.slice(s, t).includes('\n')) {
        e.preventDefault();
        apply(indentLines(value, s, t, e.shiftKey));
      }
      return;
    }
  };

  return (
    <div className="relative">
      <textarea
        ref={area}
        value={value}
        onChange={(e) => {
          const v = e.target.value;
          const c = e.target.selectionStart;
          // « [] » puis espace en début de ligne : une case à cocher, comme dans Notion (lu dans le texte, pas
          // au clavier : les claviers des téléphones n'envoient pas toujours la touche).
          const ls = v.lastIndexOf('\n', c - 1) + 1;
          if (v.slice(ls, c) === '[] ') {
            apply(replaceRange(v, ls, c, '- [ ] ¦'));
            return;
          }
          change(v);
          updateMenu(v, c);
        }}
        onKeyDown={onKeyDown}
        onSelect={(e) => updateMenu(e.currentTarget.value, e.currentTarget.selectionStart)}
        onBlur={() => {
          window.setTimeout(() => setMenu(null), 150);
          void flush();
        }}
        onPaste={(e) => {
          const files = Array.from(e.clipboardData.files);
          if (files.some((f) => f.type.startsWith('image/'))) {
            e.preventDefault();
            const el = e.currentTarget;
            void uploadImages(files, [el.selectionStart, el.selectionEnd]);
          }
        }}
        onDragOver={(e) => {
          if (Array.from(e.dataTransfer.items).some((i) => i.type.startsWith('image/')))
            e.preventDefault();
        }}
        onDrop={(e) => {
          const files = Array.from(e.dataTransfer.files);
          if (files.some((f) => f.type.startsWith('image/'))) {
            e.preventDefault();
            const el = e.currentTarget;
            void uploadImages(files, [el.selectionStart, el.selectionEnd]);
          }
        }}
        spellCheck
        aria-label="Contenu de la page en Markdown"
        placeholder="Écris ici… « / » pour insérer un bloc, « [[ » pour lier une page"
        className="text-label placeholder:text-label-3 block min-h-[40dvh] w-full resize-none overflow-hidden bg-transparent text-[16px] leading-[1.7] outline-none lg:text-[15px]"
      />
      <input
        ref={fileRef}
        type="file"
        accept="image/*"
        multiple
        className="hidden"
        onChange={(e) => {
          const files = Array.from(e.target.files ?? []);
          e.target.value = '';
          const at = insertAt.current ?? [latest.current.length, latest.current.length];
          insertAt.current = null;
          void uploadImages(files, at);
        }}
      />
      {menu && count > 0 && (
        <div
          role="listbox"
          aria-label={menu.kind === 'slash' ? 'Blocs à insérer' : 'Pages à lier'}
          style={{ top: menuPos.top + 4, left: Math.max(0, menuPos.left) }}
          className="glass-menu animate-rise absolute z-50 max-h-72 w-64 overflow-y-auto rounded-[16px] p-1.5"
          onMouseDown={(e) => e.preventDefault()}
        >
          {menu.kind === 'slash'
            ? commands.map((c, i) => (
                <button
                  key={c.key}
                  type="button"
                  role="option"
                  aria-selected={i === menu.index}
                  onClick={() => void choose(i)}
                  onMouseEnter={() => setMenu({ ...menu, index: i })}
                  className={cx(
                    'flex w-full items-center gap-2.5 rounded-[10px] px-2.5 py-1.5 text-left',
                    i === menu.index && 'bg-white/[0.1]'
                  )}
                >
                  <span className="bg-fill-3 text-label-2 flex h-7 w-9 shrink-0 items-center justify-center rounded-md font-mono text-[11px]">
                    {c.key === 'image' ? <ImageIcon className="h-3.5 w-3.5" /> : c.hint}
                  </span>
                  <span className="text-label text-[13px] font-medium">{c.label}</span>
                </button>
              ))
            : [
                ...linkPages.map((p, i) => (
                  <button
                    key={p.id}
                    type="button"
                    role="option"
                    aria-selected={i === menu.index}
                    onClick={() => void choose(i)}
                    onMouseEnter={() => setMenu({ ...menu, index: i })}
                    className={cx(
                      'flex w-full items-center gap-2 rounded-[10px] px-2.5 py-1.5 text-left',
                      i === menu.index && 'bg-white/[0.1]'
                    )}
                  >
                    <span className="w-5 shrink-0 text-center">
                      {p.icon || <FileText className="text-label-3 inline h-4 w-4" />}
                    </span>
                    <span className="text-label truncate text-[13px]">{p.title}</span>
                  </button>
                )),
                menu.query.trim() ? (
                  <button
                    key="new"
                    type="button"
                    role="option"
                    aria-selected={menu.index === linkPages.length}
                    onClick={() => void choose(linkPages.length)}
                    className={cx(
                      'text-sys-blue flex w-full items-center gap-2 rounded-[10px] px-2.5 py-1.5 text-left text-[13px]',
                      menu.index === linkPages.length && 'bg-white/[0.1]'
                    )}
                  >
                    + Nouvelle sous-page « {menu.query.trim()} »
                  </button>
                ) : null,
              ]}
        </div>
      )}
    </div>
  );
}
