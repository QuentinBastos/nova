'use client';

// Éditeur visuel d'une page, comme Notion : on tape du Markdown et il prend forme tout de suite (« ## » devient un
// sous-titre, « - [ ] » une case, « ``` » un bloc de code…). « / » ou le « + » de la marge ouvre le menu des
// blocs (titres, listes, cases, citation, code, tableau, image, formule, lien vers une page, sous-page), une
// sélection montre la barre de mise en forme, une image collée ou déposée est rangée avec la page.
// Le texte reste du Markdown (Milkdown) : enregistré tel quel dans note.md.
import { useEffect, useRef, useState } from 'react';
import { toast } from 'sonner';
import { Crepe } from '@milkdown/crepe';
import '@milkdown/crepe/theme/common/style.css';
import '@milkdown/crepe/theme/frame-dark.css';
import { editorViewCtx, editorViewOptionsCtx } from '@milkdown/kit/core';
import { TextSelection } from '@milkdown/kit/prose/state';
import type { EditorView } from '@milkdown/kit/prose/view';
import { insert } from '@milkdown/kit/utils';
import { ModalDialog, cx } from '../ui';
import { fold } from '../work/api';
import type { PageRef } from './PageEditor';
import { type EditorHandle, type SaveState, useAutosave } from './autosave';
import { editorToFile, noteIdFromHref, pageLink } from './mdEdit';
import './notes-editor.css';

const LINK_ICON =
  '<svg viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M10 13a5 5 0 0 0 7.5.5l3-3a5 5 0 0 0-7-7l-1.7 1.7"/><path d="M14 11a5 5 0 0 0-7.5-.5l-3 3a5 5 0 0 0 7 7l1.7-1.7"/></svg>';
const PAGE_ICON =
  '<svg viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5"/><path d="M12 12v6M9 15h6"/></svg>';
const DATE_ICON =
  '<svg viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="5" width="18" height="16" rx="2"/><path d="M16 3v4M8 3v4M3 11h18"/></svg>';

type Picker = { mode: 'link' | 'subpage' };

function PagePicker({
  pages,
  selfId,
  onPick,
  onCreate,
  onClose,
}: {
  pages: PageRef[];
  selfId: string;
  onPick: (p: PageRef) => void;
  onCreate: (title: string) => void;
  onClose: () => void;
}) {
  const [q, setQ] = useState('');
  const [index, setIndex] = useState(0);
  const shown = pages
    .filter((p) => p.id !== selfId && (!q.trim() || fold(p.title).includes(fold(q.trim()))))
    .slice(0, 8);
  const total = shown.length + (q.trim() ? 1 : 0);
  const choose = (i: number) => {
    if (i < shown.length) onPick(shown[i]);
    else if (q.trim()) onCreate(q.trim());
  };
  return (
    <ModalDialog back labelledBy="page-pick" onClose={onClose} closeLabel="Annuler">
      <h2 id="page-pick" className="text-title3 font-semibold">
        Lier une page
      </h2>
      <input
        autoFocus
        value={q}
        onChange={(e) => {
          setQ(e.target.value);
          setIndex(0);
        }}
        onKeyDown={(e) => {
          if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
            e.preventDefault();
            if (total) setIndex((i) => (i + (e.key === 'ArrowDown' ? 1 : -1) + total) % total);
          } else if (e.key === 'Enter') {
            e.preventDefault();
            choose(index);
          }
        }}
        placeholder="Titre de la page"
        aria-label="Chercher une page"
        className="bg-fill-3 text-label text-callout w-full rounded-[12px] px-3 py-2.5 outline-none"
      />
      <ul className="max-h-[45dvh] space-y-0.5 overflow-y-auto" role="listbox">
        {shown.map((p, i) => (
          <li key={p.id}>
            <button
              type="button"
              role="option"
              aria-selected={i === index}
              onClick={() => onPick(p)}
              className={cx(
                'flex w-full items-center gap-2.5 rounded-[12px] px-2.5 py-2 text-left',
                i === index ? 'bg-white/[0.1]' : 'hover:bg-fill-3'
              )}
            >
              <span className="w-5 text-center">{p.icon || '📄'}</span>
              <span className="text-label text-subhead truncate">{p.title}</span>
            </button>
          </li>
        ))}
        {q.trim() && (
          <li>
            <button
              type="button"
              role="option"
              aria-selected={index === shown.length}
              onClick={() => onCreate(q.trim())}
              className={cx(
                'text-sys-blue text-subhead flex w-full items-center gap-2.5 rounded-[12px] px-2.5 py-2 text-left',
                index === shown.length ? 'bg-white/[0.1]' : 'hover:bg-fill-3'
              )}
            >
              + Nouvelle sous-page « {q.trim()} »
            </button>
          </li>
        )}
        {!total && <li className="text-label-2 text-footnote px-2.5 py-2">Tape un titre</li>}
      </ul>
    </ModalDialog>
  );
}

// Boutons de la barre d'outils de Milkdown 7.25, dans leur ordre d'affichage (toutes les fonctions activées).
const TOP_BAR_LABELS = [
  'Gras',
  'Italique',
  'Barré',
  'Code',
  'Liste à puces',
  'Liste numérotée',
  'Liste de cases',
  'Lien',
  'Image',
  'Tableau',
  'Bloc de code',
  'Formule',
  'Citation',
  'Séparateur',
];

/** Fait défiler la page si le curseur est sous la barre d'outils flottante du téléphone. Vrai : c'est fait. */
function showCaret(view: EditorView, root: HTMLElement | null): boolean {
  const bar = root?.querySelector<HTMLElement>('.milkdown-top-bar');
  if (!bar || getComputedStyle(bar).position !== 'fixed') return false;
  const over =
    view.coordsAtPos(view.state.selection.head).bottom + 12 - bar.getBoundingClientRect().top;
  if (over <= 0) return false;
  for (let p = root!.parentElement; p; p = p.parentElement)
    if (/(auto|scroll)/.test(getComputedStyle(p).overflowY)) {
      p.scrollTop += over;
      return true;
    }
  return false;
}

export function RichEditor({
  noteId,
  initial,
  pages,
  onSave,
  onChange,
  onUploadImage,
  onCreateSubpage,
  onOpenPage,
  onState,
  readOnly = false,
  autoFocus = false,
  savedText,
  handle,
}: {
  noteId: string;
  initial: string;
  /** Texte déjà enregistré (différent de `initial` si un envoi a raté avant de changer de mode). */
  savedText?: string;
  /** Rempli avec l'accès au texte exact du moment et à l'envoi immédiat. */
  handle?: React.RefObject<EditorHandle | null>;
  pages: PageRef[];
  onSave: (md: string) => Promise<void>;
  /** Texte à jour à chaque frappe (pour passer au mode Markdown sans rien perdre). */
  onChange?: (md: string) => void;
  /** Range l'image avec la page et renvoie son chemin relatif (« images/001.png »). */
  onUploadImage: (file: File) => Promise<string>;
  onCreateSubpage: (title: string) => Promise<PageRef>;
  onOpenPage: (id: string) => void;
  onState?: (s: SaveState) => void;
  readOnly?: boolean;
  autoFocus?: boolean;
}) {
  const root = useRef<HTMLDivElement | null>(null);
  const crepeRef = useRef<Crepe | null>(null);
  const [picker, setPicker] = useState<Picker | null>(null);
  const [ready, setReady] = useState(false);
  const files = `/backend/api/notes/${noteId}/files/`;
  // Chemins relatifs dans le fichier (« images/001.png »), adresse servie par Nova dans l'éditeur.
  const toView = (md: string) =>
    md.replace(/\]\(images\/(\d{3,5}\.(?:jpg|png|webp|gif))/g, `](${files}$1`);
  const toFile = (md: string) => editorToFile(md, files);

  const latest = useRef({ onChange, onUploadImage, onCreateSubpage, onOpenPage });
  useEffect(() => {
    latest.current = { onChange, onUploadImage, onCreateSubpage, onOpenPage };
  });
  const save = useAutosave(savedText ?? initial, onSave, onState);
  // Texte repris d'un envoi raté (avant un changement de mode) : renvoyé tout de suite.
  useEffect(() => {
    if (savedText !== undefined && savedText !== initial) save.schedule(initial);
    // Au montage seulement : `initial` et `savedText` ne servent qu'à l'ouverture.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  // Texte exact du moment : l'éditeur ne prévient de chaque frappe que 200 ms plus tard.
  // Modifiée par la personne depuis l'ouverture : une page seulement consultée n'est jamais réécrite au format
  // de l'éditeur.
  // L'éditeur ne signale une frappe qu'après 200 ms sans taper : on compare aussi au texte d'ouverture tel que
  // l'éditeur l'écrit, pour qu'une frappe toute récente ne se perde pas (changement de mode, de page, sortie).
  const touched = useRef(false);
  const baseline = useRef<string | null>(null);
  const changed = () => {
    const crepe = crepeRef.current;
    if (!crepe) return false;
    if (!touched.current && baseline.current !== null && crepe.getMarkdown() !== baseline.current)
      touched.current = true;
    return touched.current;
  };
  const current = () => {
    const crepe = crepeRef.current;
    return crepe && changed() ? toFile(crepe.getMarkdown()) : initial;
  };
  const flushNow = () => {
    if (changed()) save.schedule(current());
    return save.flush();
  };
  const flushRef = useRef(flushNow);
  flushRef.current = flushNow;
  useEffect(() => {
    if (!handle) return;
    handle.current = {
      text: () => current(),
      flush: () => flushRef.current(),
      discard: save.discard,
      dirty: () => save.pending(current()),
    };
    return () => {
      handle.current = null;
    };
  });

  const insertMarkdown = (md: string) => {
    const crepe = crepeRef.current;
    if (!crepe) return;
    crepe.editor.action(insert(md, true));
    crepe.editor.action((ctx) => ctx.get(editorViewCtx).focus());
  };

  useEffect(() => {
    if (!root.current) return;
    const crepe = new Crepe({
      root: root.current,
      defaultValue: toView(initial),
      features: { [Crepe.Feature.TopBar]: true, [Crepe.Feature.AI]: false },
      featureConfigs: {
        [Crepe.Feature.Placeholder]: {
          text: 'Écris, ou tape « / » pour insérer un bloc',
          mode: 'block',
        },
        [Crepe.Feature.TopBar]: {
          headingOptions: [
            { label: 'Texte', level: null },
            { label: 'Titre 1', level: 1 },
            { label: 'Titre 2', level: 2 },
            { label: 'Titre 3', level: 3 },
          ],
        },
        [Crepe.Feature.Toolbar]: {
          boldLabel: 'Gras',
          italicLabel: 'Italique',
          strikethroughLabel: 'Barré',
          codeLabel: 'Code',
          linkLabel: 'Lien',
          latexLabel: 'Formule',
        },
        [Crepe.Feature.LinkTooltip]: {
          inputPlaceholder: 'Colle un lien…',
          onCopyLink: () => toast.success('Lien copié'),
        },
        [Crepe.Feature.ImageBlock]: {
          onUpload: async (file: File) => {
            const t = toast.loading('Ajout de l’image…');
            try {
              const rel = await latest.current.onUploadImage(file);
              toast.success('Image ajoutée', { id: t });
              return rel.replace(/^images\//, files);
            } catch (e) {
              toast.error(`Image refusée : ${(e as Error).message}`, { id: t });
              throw e;
            }
          },
          inlineUploadButton: 'Envoyer',
          inlineUploadPlaceholderText: 'ou colle un lien',
          inlineConfirmButton: 'OK',
          blockUploadButton: 'Envoyer une image',
          blockUploadPlaceholderText: 'ou colle un lien',
          blockConfirmButton: 'OK',
          blockCaptionPlaceholderText: 'Légende de l’image',
        },
        [Crepe.Feature.CodeMirror]: {
          searchPlaceholder: 'Chercher un langage',
          noResultText: 'Aucun résultat',
          copyText: 'Copier',
          previewToggleText: (previewOnly: boolean) => (previewOnly ? 'Modifier' : 'Masquer'),
          previewLabel: 'Aperçu',
          onCopy: () => toast.success('Code copié'),
        },
        [Crepe.Feature.Latex]: { inlineEditConfirm: 'OK' },
        [Crepe.Feature.BlockEdit]: {
          textGroup: {
            label: 'Texte',
            text: { label: 'Texte' },
            h1: { label: 'Titre 1' },
            h2: { label: 'Titre 2' },
            h3: { label: 'Titre 3' },
            h4: null,
            h5: null,
            h6: null,
            quote: { label: 'Citation' },
            divider: { label: 'Séparateur' },
          },
          listGroup: {
            label: 'Listes',
            bulletList: { label: 'Liste à puces' },
            orderedList: { label: 'Liste numérotée' },
            taskList: { label: 'Cases à cocher' },
          },
          advancedGroup: {
            label: 'Blocs',
            image: { label: 'Image' },
            codeBlock: { label: 'Code' },
            table: { label: 'Tableau' },
            math: { label: 'Formule' },
          },
          buildMenu: (builder) => {
            builder
              .addGroup('nova', 'Pages')
              .addItem('page-link', {
                label: 'Lien vers une page',
                icon: LINK_ICON,
                onRun: () => {
                  clearSlash();
                  setPicker({ mode: 'link' });
                },
              })
              .addItem('subpage', {
                label: 'Sous-page',
                icon: PAGE_ICON,
                onRun: () => {
                  clearSlash();
                  void latest.current
                    .onCreateSubpage('')
                    .then((p) => {
                      insertMarkdown(`📄 ${pageLink(p.title, p.id)}`);
                      toast.success('Sous-page créée');
                    })
                    .catch((e: Error) => toast.error(e.message));
                },
              })
              .addItem('date', {
                label: 'Date du jour',
                icon: DATE_ICON,
                onRun: () => {
                  clearSlash();
                  insertMarkdown(new Date().toLocaleDateString('fr-FR'));
                },
              });
          },
        },
      },
    });
    // Texte « /filtre » tapé pour ouvrir le menu : retiré avant d'insérer (comme les blocs du menu).
    const clearSlash = () => {
      crepe.editor.action((ctx) => {
        const view = ctx.get(editorViewCtx);
        const { $from } = view.state.selection;
        const before = $from.parent.textBetween(0, $from.parentOffset, undefined, '￼');
        const m = /\/[^\s/]*$/.exec(before);
        if (m) view.dispatch(view.state.tr.delete($from.pos - m[0].length, $from.pos));
      });
    };
    crepe.on((listener) => {
      listener.markdownUpdated((_ctx, md) => {
        const text = toFile(md);
        touched.current = true;
        latest.current.onChange?.(text);
        save.schedule(text);
      });
    });
    // Téléphone : la barre d'outils flotte au-dessus du clavier, la ligne qu'on écrit ne doit pas passer dessous.
    crepe.editor.config((ctx) => {
      ctx.update(editorViewOptionsCtx, (prev) => ({
        ...prev,
        handleScrollToSelection: (view) => showCaret(view, root.current),
      }));
    });
    let alive = true;
    void crepe.create().then(() => {
      if (!alive) return;
      crepeRef.current = crepe;
      baseline.current = crepe.getMarkdown();
      crepe.setReadonly(readOnly);
      setReady(true);
      if (autoFocus) crepe.editor.action((ctx) => ctx.get(editorViewCtx).focus());
    });
    return () => {
      alive = false;
      // Le texte est lu avant de détruire l'éditeur (les dernières frappes n'ont pas encore été signalées).
      if (changed()) {
        const text = toFile(crepe.getMarkdown());
        latest.current.onChange?.(text);
        save.schedule(text);
      }
      void save.flush();
      crepeRef.current = null;
      void crepe.destroy();
    };
    // L'éditeur se crée une fois par page (la clé du composant change avec la page).
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    crepeRef.current?.setReadonly(readOnly);
  }, [readOnly]);

  // Barre d'outils de Milkdown : boutons sans nom et seulement à la souris. On les nomme en français (lecteur
  // d'écran, bulle au survol) et Entrée ou Espace les déclenchent, comme un clic.
  useEffect(() => {
    const el = root.current;
    if (!el || !ready) return;
    const label = () => {
      const bar = el.querySelector('.milkdown-top-bar');
      if (!bar) return;
      const heading = bar.querySelector<HTMLButtonElement>('.top-bar-heading-button');
      if (heading && !heading.title) {
        heading.title = 'Style du texte';
        heading.setAttribute('aria-label', 'Style du texte');
      }
      bar.querySelectorAll<HTMLButtonElement>('.top-bar-item').forEach((b, i) => {
        const name = TOP_BAR_LABELS[i];
        if (name && b.title !== name) {
          b.title = name;
          b.setAttribute('aria-label', name);
        }
      });
    };
    label();
    const seen = new MutationObserver(label);
    seen.observe(el, { childList: true, subtree: true });
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Enter' && e.key !== ' ') return;
      const b = (e.target as HTMLElement).closest?.(
        '.milkdown-top-bar .top-bar-item, .milkdown-top-bar .top-bar-heading-button, .milkdown-top-bar .top-bar-heading-option'
      );
      if (!b) return;
      e.preventDefault();
      b.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true, cancelable: true }));
    };
    // Au doigt, la barre défile : Milkdown agit dès que le doigt se pose, un balayage mettait donc en gras. L'appui
    // attend d'être un vrai toucher.
    const BUTTONS = '.top-bar-item, .top-bar-heading-button, .top-bar-heading-option';
    let held: Element | null = null;
    const buttonOf = (e: Event) => (e.target as HTMLElement).closest?.(BUTTONS) ?? null;
    const onDown = (e: PointerEvent) => {
      if (!e.isTrusted || e.pointerType !== 'touch') return;
      held = buttonOf(e);
      if (held) e.stopPropagation();
    };
    const keepFocus = (e: MouseEvent) => {
      if ((e.target as HTMLElement).closest?.('.milkdown-top-bar')) e.preventDefault();
    };
    const onTap = (e: MouseEvent) => {
      const b = buttonOf(e);
      if (!b || b !== held) return;
      held = null;
      b.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true, cancelable: true }));
    };
    const onCancel = () => (held = null);
    el.addEventListener('keydown', onKey);
    el.addEventListener('pointerdown', onDown, true);
    el.addEventListener('mousedown', keepFocus, true);
    el.addEventListener('click', onTap, true);
    el.addEventListener('pointercancel', onCancel, true);
    return () => {
      seen.disconnect();
      el.removeEventListener('keydown', onKey);
      el.removeEventListener('pointerdown', onDown, true);
      el.removeEventListener('mousedown', keepFocus, true);
      el.removeEventListener('click', onTap, true);
      el.removeEventListener('pointercancel', onCancel, true);
    };
  }, [ready]);

  // Téléphone : la barre d'outils se pose au-dessus du clavier, qui recouvre la page sans la réduire.
  useEffect(() => {
    const vv = window.visualViewport;
    if (!vv) return;
    const html = document.documentElement;
    const place = () =>
      html.style.setProperty(
        '--clavier',
        `${Math.max(0, Math.round(window.innerHeight - vv.height - vv.offsetTop))}px`
      );
    const moved = () => {
      place();
      // Clavier qui s'ouvre : la ligne touchée peut se retrouver sous la barre.
      const crepe = crepeRef.current;
      if (!crepe || !root.current?.contains(document.activeElement)) return;
      crepe.editor.action((ctx) => showCaret(ctx.get(editorViewCtx), root.current));
    };
    place();
    vv.addEventListener('resize', moved);
    vv.addEventListener('scroll', place);
    return () => {
      vv.removeEventListener('resize', moved);
      vv.removeEventListener('scroll', place);
      html.style.removeProperty('--clavier');
    };
  }, []);

  // Quitter la page ou l'appli : ce qui reste part tout de suite.
  useEffect(() => {
    // pagehide : rechargement ou départ de la page, où Chrome ne passe pas toujours la page en « hidden ».
    const onHide = (e: Event) => {
      if (e.type === 'pagehide' || document.visibilityState === 'hidden') void flushRef.current();
    };
    document.addEventListener('visibilitychange', onHide);
    window.addEventListener('pagehide', onHide);
    return () => {
      document.removeEventListener('visibilitychange', onHide);
      window.removeEventListener('pagehide', onHide);
    };
  }, []);

  return (
    <>
      <div
        ref={root}
        // Raccourcis lus après chaque saisie (les claviers des téléphones n'envoient pas toujours la touche) :
        // « [[ » choisit une page à lier, « [] » en début de ligne devient une case à cocher, comme dans Notion.
        onInput={() => {
          crepeRef.current?.editor.action((ctx) => {
            const view = ctx.get(editorViewCtx);
            const { state } = view;
            const { $from, empty } = state.selection;
            if (!empty || view.composing || $from.parent.type.name !== 'paragraph') return;
            // Ni dans un tableau, ni dans du code : « a[[0]] » ou « [] » y restent du texte.
            for (let d = $from.depth; d > 0; d--) {
              if (/^table/.test($from.node(d).type.name)) return;
            }
            if ($from.marks().some((m) => m.type.name === 'inlineCode')) return;
            const before = $from.parent.textBetween(0, $from.parentOffset, undefined, '\ufffc');
            if (before.endsWith('[[')) {
              view.dispatch(state.tr.delete($from.pos - 2, $from.pos));
              setPicker({ mode: 'link' });
              return;
            }
            const inList = $from.depth > 1 && $from.node($from.depth - 1).type.name === 'list_item';
            if (/^\[ ?\] $/.test(before) && !inList) {
              const { bullet_list: list, list_item: item, paragraph } = state.schema.nodes;
              if (!list || !item) return;
              const rest = $from.parent.content.cut($from.parentOffset);
              const node = list.create(
                null,
                item.create({ checked: false }, paragraph.create(null, rest))
              );
              const start = $from.before();
              const tr = state.tr.replaceWith(start, $from.after(), node);
              view.dispatch(tr.setSelection(TextSelection.create(tr.doc, start + 3)));
            }
          });
        }}
        // Lien vers une autre page : il l'ouvre (les liens du web gardent leur bulle de modification).
        onClickCapture={(e) => {
          const a = (e.target as HTMLElement).closest('a');
          const id = a && noteIdFromHref(a.getAttribute('href') ?? '');
          if (id) {
            e.preventDefault();
            e.stopPropagation();
            void flushRef.current();
            latest.current.onOpenPage(id);
          }
        }}
        className={cx('nova-editor', !ready && 'min-h-[40dvh]')}
      />
      {picker && (
        <PagePicker
          pages={pages}
          selfId={noteId}
          onClose={() => setPicker(null)}
          onPick={(p) => {
            setPicker(null);
            window.setTimeout(() => insertMarkdown(pageLink(p.title, p.id)), 0);
          }}
          onCreate={(title) => {
            setPicker(null);
            void latest.current
              .onCreateSubpage(title)
              .then((p) => insertMarkdown(pageLink(p.title, p.id)))
              .catch((e: Error) => toast.error(e.message));
          }}
        />
      )}
    </>
  );
}
