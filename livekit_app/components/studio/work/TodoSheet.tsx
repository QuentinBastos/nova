'use client';

// Fiche d'une tâche : son titre et ses notes, le report du rappel en un toucher, puis un réglage par ligne. Tout
// s'enregistre en écrivant ou en quittant le champ ; « Supprimer » est ici aussi, pour qui ne balaie pas la liste.
import { useEffect, useRef, useState } from 'react';
import { ChevronsUpDown, X } from 'lucide-react';
import { toast } from 'sonner';
import { ActionRow, Group, OpenRow } from '../SettingsRows';
import { Sheet } from '../Sheet';
import { cx } from '../ui';
import { type Todo, localStamp, reminderPresets, shortDate, todoBucket } from './api';
import { macNow } from './clock';
import { PageLinkPicker } from './links';
import { RECUR_LABELS, type Recur } from './when';

const PRIORITIES: Record<Todo['priority'], string> = {
  haute: 'Haute',
  normale: 'Normale',
  basse: 'Basse',
};

/**
 * Champ date ou date et heure enregistré quand on le quitte (ou sur Entrée), ou 1,5 s après le dernier
 * changement (sélecteurs du téléphone, qui gardent le champ actif), jamais à chaque frappe : en tapant l'année,
 * le navigateur passe par 0002, 0020, 0202… qui partaient chacune au serveur (et remettaient le rappel à « pas
 * encore donné »). Une valeur incomplète ou hors des années 2000 à 2100 est abandonnée. Non contrôlé, avec la
 * valeur du serveur pour clé : un changement venu d'ailleurs le remet à jour.
 */
function DateField({
  type,
  value,
  onCommit,
  label,
  className,
}: {
  type: 'date' | 'datetime-local';
  value: string;
  onCommit: (v: string) => void;
  label: string;
  className: string;
}) {
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const sent = useRef(value);
  // Valeur changée d'ailleurs (raccourci « Ce soir 18h », autre appareil) : c'est elle qui est enregistrée
  // désormais, sinon revenir à l'ancienne ou vider le champ ne partirait jamais.
  useEffect(() => {
    sent.current = value;
  }, [value]);
  const ok = (el: HTMLInputElement) => {
    const year = Number(el.value.slice(0, 4));
    // Champ à moitié effacé : sa valeur est vide aussi, mais badInput le distingue d'un champ vidé exprès.
    if (el.value === '') return !el.validity.badInput;
    return el.validity.valid && year >= 2000 && year <= 2100;
  };
  const commit = (el: HTMLInputElement, final: boolean) => {
    if (timer.current) clearTimeout(timer.current);
    timer.current = null;
    if (!ok(el)) {
      if (final) el.value = value;
      return;
    }
    if (el.value === sent.current) return;
    sent.current = el.value;
    onCommit(el.value);
  };
  useEffect(
    () => () => {
      if (timer.current) clearTimeout(timer.current);
    },
    []
  );
  return (
    <input
      key={value}
      type={type}
      lang="fr"
      aria-label={label}
      // Toucher la ligne ouvre le sélecteur du système (roue sur iPhone, calendrier ailleurs).
      onClick={(e) => {
        try {
          e.currentTarget.showPicker();
        } catch {
          /* sélecteur indisponible : le champ se remplit au clavier */
        }
      }}
      defaultValue={value}
      onChange={(e) => {
        const el = e.currentTarget;
        if (timer.current) clearTimeout(timer.current);
        timer.current = setTimeout(() => commit(el, false), 1500);
      }}
      onBlur={(e) => commit(e.currentTarget, true)}
      onKeyDown={(e) => e.key === 'Enter' && commit(e.currentTarget, true)}
      className={className}
    />
  );
}

// Reports en un geste, comme dans Rappels d'iOS : dans 1 h, puis les mêmes choix que le menu d'un ticket.
// « Dans 1 h » porte aussi l'instant exact (une heure réelle) : au changement d'heure, l'heure affichée seule
// désignerait parfois l'heure déjà passée et le rappel partirait aussitôt.
function quickTimes(): { label: string; value: string; ts?: number }[] {
  const now = macNow();
  return [
    {
      label: 'Dans 1 h',
      value: localStamp(new Date(now.getTime() + 3600_000)),
      ts: Math.floor(Date.now() / 1000) + 3600,
    },
    ...reminderPresets(now).map((p) => ({ label: p.label, value: p.at })),
  ];
}

/** Ligne d'un réglage : libellé, valeur, et par-dessus le champ natif, invisible tant qu'on n'y écrit pas. */
function FieldRow({
  label,
  value,
  tone,
  clear,
  children,
}: {
  label: string;
  value: string;
  tone?: string;
  /** Retire la valeur (rappel, échéance). */
  clear?: { label: string; onClick: () => void };
  children: React.ReactNode;
}) {
  return (
    <div
      data-clear={clear ? '' : undefined}
      className="text-body lg:text-subhead hover:bg-cell-hover first:rounded-t-card relative flex min-h-11 items-center gap-3 px-4 transition-colors lg:min-h-10"
    >
      {/* Au-dessus du champ qui couvre la ligne : actif, il cacherait à quoi il sert. */}
      <span className="text-label pointer-events-none relative z-10 flex-1">{label}</span>
      <span aria-hidden className={cx('min-w-0 truncate', tone ?? 'text-label-2')}>
        {value}
      </span>
      {!clear && <ChevronsUpDown className="text-label-3 h-4 w-4 shrink-0" aria-hidden />}
      {children}
      {clear && (
        <button
          type="button"
          onClick={clear.onClick}
          aria-label={clear.label}
          className="bg-fill-2 text-label-2 hover:text-label hit-44 relative z-10 flex h-6 w-6 shrink-0 items-center justify-center rounded-full"
        >
          <X className="h-3.5 w-3.5" aria-hidden />
        </button>
      )}
    </div>
  );
}
/** Champ à la hauteur de son texte. Le mesurer le replie un instant : la feuille défilée y perdait sa position, et le
 *  toucher en cours tombait à côté du bouton visé. */
function fitHeight(el: HTMLTextAreaElement | null) {
  if (!el) return;
  const page = el.closest('[data-sheet-body]');
  const top = page?.scrollTop ?? 0;
  el.style.height = 'auto';
  el.style.height = `${el.scrollHeight}px`;
  if (page) page.scrollTop = top;
}

// Le champ couvre la ligne : on touche n'importe où. Au clavier, il se montre pour qu'on voie ce qu'on écrit.
const OVER =
  'absolute inset-0 h-full w-full cursor-pointer bg-transparent px-4 text-right text-[16px] opacity-0 outline-none [color-scheme:dark] focus:bg-cell-2 focus:opacity-100 [[data-clear]_&]:pr-12 lg:text-[15px]';

export function TodoSheet({
  todo,
  onSave,
  onToggle,
  onDelete,
  onClose,
  onOpenTicket,
  onOpenNote,
  onOpenConversation,
}: {
  todo: Todo;
  /** Vrai une fois enregistré (un message de réussite ne part qu'à ce moment-là). */
  onSave: (b: Partial<Todo>) => Promise<boolean>;
  /** Faite, ou de nouveau à faire. */
  onToggle: () => void;
  onDelete: () => void;
  onClose: () => void;
  onOpenTicket: (n: number) => void;
  onOpenNote: (id: string) => void;
  onOpenConversation: (id: string) => void;
}) {
  const [notes, setNotes] = useState(todo.notes);
  // Enregistrées en tapant (après une courte pause) et à la sortie du champ : un rechargement ou une fermeture
  // de l'onglet sans clic ailleurs les perdait.
  const savedNotes = useRef(todo.notes);
  const saveNotes = (value: string) => {
    if (value === savedNotes.current) return;
    savedNotes.current = value;
    onSave({ notes: value });
  };
  const saveRef = useRef(saveNotes);
  saveRef.current = saveNotes;
  useEffect(() => {
    const timer = window.setTimeout(() => saveRef.current(notes), 700);
    return () => window.clearTimeout(timer);
  }, [notes]);
  const notesRef = useRef(notes);
  notesRef.current = notes;
  useEffect(() => {
    const flush = () => saveRef.current(notesRef.current);
    window.addEventListener('pagehide', flush);
    return () => {
      window.removeEventListener('pagehide', flush);
      flush();
    };
  }, []);
  const late = todoBucket(todo) === 'retard';
  return (
    <Sheet label={`Tâche : ${todo.title}`} onClose={onClose}>
      {(close) => (
        <div className="space-y-6">
          <div className="px-1">
            <textarea
              // Entrée ou sortie du champ enregistre ; Échap annule d'abord le changement, puis ferme la fiche.
              key={`title-${todo.title}`}
              ref={(el) => {
                fitHeight(el);
              }}
              rows={1}
              defaultValue={todo.title}
              aria-label="Titre de la tâche"
              maxLength={500}
              onInput={(e) => {
                fitHeight(e.currentTarget);
              }}
              onKeyDown={(e) => {
                if (e.nativeEvent.isComposing) return;
                if (e.key === 'Enter') {
                  e.preventDefault();
                  e.currentTarget.blur();
                } else if (e.key === 'Escape' && e.currentTarget.value !== todo.title) {
                  e.preventDefault();
                  e.currentTarget.value = todo.title;
                }
              }}
              onBlur={(e) => {
                const v = e.target.value.replace(/\s+/g, ' ').trim();
                if (!v) e.target.value = todo.title;
                else if (v !== todo.title) void onSave({ title: v });
              }}
              className="text-label text-title2 lg:text-title3 block w-full resize-none overflow-hidden rounded-[8px] bg-transparent font-semibold outline-none"
            />
            <textarea
              value={notes}
              onChange={(e) => setNotes(e.target.value)}
              onBlur={() => saveNotes(notes)}
              // La hauteur suit le texte affiché, retours à la ligne automatiques compris.
              ref={(el) => {
                fitHeight(el);
              }}
              rows={1}
              placeholder="Ajouter une note…"
              aria-label="Notes"
              className="text-label-2 placeholder:text-label-3 text-callout lg:text-subhead mt-1.5 block max-h-48 w-full resize-none overflow-y-auto rounded-[8px] bg-transparent outline-none"
            />
          </div>

          {!todo.done && (
            <div
              role="group"
              aria-label="Reporter le rappel"
              className="-mx-4 flex scrollbar-none gap-2 overflow-x-auto px-4"
            >
              {quickTimes().map((q) => (
                <button
                  key={q.label}
                  type="button"
                  onClick={() => {
                    void onSave(
                      q.ts ? { remind_at: q.value, remind_ts: q.ts } : { remind_at: q.value }
                    ).then((ok) => ok && toast.success(`Rappel : ${shortDate(q.value)}`));
                  }}
                  className="bg-fill-2 text-label hover:bg-fill text-footnote hit-44 relative h-[34px] shrink-0 rounded-full px-3.5 font-medium whitespace-nowrap transition-colors"
                >
                  {q.label}
                </button>
              ))}
            </div>
          )}

          <Group label="Quand">
            <FieldRow
              label="Rappel"
              value={todo.remind_at ? shortDate(todo.remind_at) : 'Aucun'}
              tone={late && todo.remind_at ? 'text-sys-red' : undefined}
              clear={
                todo.remind_at
                  ? { label: 'Retirer le rappel', onClick: () => void onSave({ remind_at: '' }) }
                  : undefined
              }
            >
              <DateField
                type="datetime-local"
                label="Rappel"
                value={todo.remind_at}
                onCommit={(v) => void onSave({ remind_at: v })}
                className={OVER}
              />
            </FieldRow>
            <FieldRow
              label="Répéter"
              value={todo.recur ? (RECUR_LABELS[todo.recur as Recur] ?? todo.recur) : 'Jamais'}
            >
              <select
                value={todo.recur ?? ''}
                onChange={(e) => {
                  if (e.target.value && !todo.remind_at) {
                    toast.error("Pose d'abord un rappel : c'est la première fois de la répétition");
                    return;
                  }
                  void onSave({ recur: e.target.value });
                }}
                className={OVER}
                aria-label="Répéter le rappel"
              >
                <option value="">Jamais</option>
                {(Object.keys(RECUR_LABELS) as Recur[]).map((r) => (
                  <option key={r} value={r}>
                    {RECUR_LABELS[r]}
                  </option>
                ))}
              </select>
            </FieldRow>
            <FieldRow
              label="Échéance"
              value={todo.due ? shortDate(todo.due) : 'Aucune'}
              clear={
                todo.due
                  ? { label: 'Retirer l’échéance', onClick: () => void onSave({ due: '' }) }
                  : undefined
              }
            >
              <DateField
                type="date"
                label="Échéance"
                value={todo.due}
                onCommit={(v) => void onSave({ due: v })}
                className={OVER}
              />
            </FieldRow>
          </Group>

          <Group label="Rangement" clip={false}>
            <FieldRow label="Priorité" value={PRIORITIES[todo.priority]}>
              <select
                value={todo.priority}
                onChange={(e) => void onSave({ priority: e.target.value as Todo['priority'] })}
                className={OVER}
                aria-label="Priorité"
              >
                {Object.entries(PRIORITIES).map(([id, text]) => (
                  <option key={id} value={id}>
                    {text}
                  </option>
                ))}
              </select>
            </FieldRow>
            <TextRow
              label="Projet"
              value={todo.project}
              onCommit={(v) => v && void onSave({ project: v.toLowerCase() })}
            />
            <TextRow
              label="Ticket"
              value={todo.ticket ? String(todo.ticket) : ''}
              placeholder="Aucun"
              numeric
              onCommit={(v) => void onSave({ ticket: Number(v.replace('#', '')) || 0 })}
            />
            <div className="text-body lg:text-subhead flex min-h-11 items-center gap-3 pr-1 pl-4 lg:min-h-10">
              <span className="text-label flex-1">Page de notes</span>
              <PageLinkPicker
                value={
                  todo.note
                    ? {
                        id: todo.note,
                        title: todo.note_title ?? 'Page supprimée',
                        icon: todo.note_icon ?? '',
                        parent: null,
                      }
                    : null
                }
                onChange={(p) =>
                  void onSave({
                    note: p?.id ?? '',
                    note_title: p?.title ?? null,
                    note_icon: p?.icon ?? '',
                  })
                }
                side="top"
                align="end"
                empty="Aucune"
              />
            </div>
          </Group>

          {(todo.ticket || (todo.note && todo.note_title) || todo.conversation) && (
            <Group label="Ouvrir">
              {todo.ticket ? (
                <OpenRow
                  label={`Ouvrir le ticket ${todo.ticket}`}
                  onClick={() => close(() => onOpenTicket(todo.ticket!))}
                />
              ) : null}
              {todo.note && todo.note_title && (
                <OpenRow
                  label={`Ouvrir la page ${todo.note_title}`}
                  onClick={() => close(() => onOpenNote(todo.note!))}
                />
              )}
              {todo.conversation && todo.conversation_title && (
                <OpenRow
                  label={`Ouvrir la conversation ${todo.conversation_title}`}
                  onClick={() => close(() => onOpenConversation(todo.conversation!))}
                />
              )}
            </Group>
          )}

          <Group label="Actions">
            <ActionRow
              label={todo.done ? 'Remettre à faire' : 'Marquer comme faite'}
              onClick={() => close(onToggle)}
            />
            <ActionRow danger label="Supprimer la tâche" onClick={() => close(onDelete)} />
          </Group>
        </div>
      )}
    </Sheet>
  );
}

/** Ligne avec un petit champ à droite : enregistré en le quittant ou à Entrée. */
function TextRow({
  label,
  value,
  placeholder,
  numeric = false,
  onCommit,
}: {
  label: string;
  value: string;
  placeholder?: string;
  numeric?: boolean;
  onCommit: (v: string) => void;
}) {
  return (
    <label className="text-body lg:text-subhead hover:bg-cell-hover flex min-h-11 items-center gap-3 px-4 transition-colors lg:min-h-10">
      <span className="text-label flex-1">{label}</span>
      <input
        // Valeur refusée (ticket introuvable) : le champ revient à celle enregistrée.
        key={value}
        defaultValue={value}
        placeholder={placeholder}
        inputMode={numeric ? 'numeric' : undefined}
        onKeyDown={(e) => e.key === 'Enter' && e.currentTarget.blur()}
        onBlur={(e) => {
          const v = e.target.value.trim();
          if (v !== value) onCommit(v);
          if (!v && !numeric) e.target.value = value;
        }}
        className="text-label-2 focus:text-label placeholder:text-label-3 w-40 bg-transparent text-right outline-none"
      />
    </label>
  );
}
