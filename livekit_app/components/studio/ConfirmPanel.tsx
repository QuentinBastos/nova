'use client';

// Demande de validation d'une action de l'agent, visible sur toutes les vues (au-dessus de la barre d'onglets) : une
// question, deux réponses. Ce qui va être lancé se lit toujours sans rien déplier.
import { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { ChevronRight } from 'lucide-react';
import type { View } from './studioOptions';
import type { ConfirmRequest } from './types';
import { cx, openLayer, trapTab } from './ui';

const RISK_LABEL: Record<string, string> = {
  write_local: 'Modifie la machine maison',
  external_critical: 'Action externe',
  secret: 'Secret',
};

// Arguments d'une commande montrés à part, ou sans effet sur ce qu'elle fait.
const SHOWN = new Set(['command', 'cwd', 'description', 'max_seconds', 'timeout']);
/** Boutons sans effet juste après l'arrivée d'une demande : un double toucher répondait aussi à la suivante. */
const SETTLE_MS = 400;
// La réponse d'avant a été donnée au clavier dans ce panneau, remplacé depuis par celui de la demande suivante.
let refocus = false;
// Ce qui avait le focus avant la première demande d'une série : il le retrouve après la dernière.
let origin: HTMLElement | null = null;
const inPanel = (el: Element | null) => Boolean(el?.closest('[data-confirm]'));

const BUTTON =
  'text-headline lg:text-subhead h-[50px] rounded-full px-4 font-semibold transition-transform active:scale-[0.98] lg:h-10';

export function ConfirmPanel({
  confirmValues,
  pendingConfirm,
  pendingConfirms,
  respondConfirm,
  setConfirmValues,
  view,
  over,
}: {
  confirmValues: Record<string, string>;
  pendingConfirm: ConfirmRequest;
  pendingConfirms: ConfirmRequest[];
  respondConfirm: (approved: boolean, alwaysSession?: boolean) => Promise<void>;
  setConfirmValues: React.Dispatch<React.SetStateAction<Record<string, string>>>;
  view: View;
  /** Une feuille (Réglages, fiche d'un ticket) est ouverte : la demande passe devant elle, au lieu d'attendre cachée
   *  derrière (le mot de passe du coffre se demande depuis les Réglages). */
  over: boolean;
}) {
  const { args, destructive, fields, risk, tool } = pendingConfirm;
  const [ready, setReady] = useState(false);
  const box = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    if (refocus) box.current?.focus();
    refocus = false;
    const timer = window.setTimeout(() => setReady(true), SETTLE_MS);
    return () => window.clearTimeout(timer);
  }, []);
  // Lu au rendu, avant que le champ d'une saisie ne prenne le focus.
  useState(() => {
    const el = document.activeElement as HTMLElement | null;
    if (el && el !== document.body && !inPanel(el)) origin = el;
  });
  useEffect(
    () => () => {
      window.setTimeout(() => {
        if (document.querySelector('[data-confirm]')) return;
        if (document.activeElement === document.body && origin?.isConnected) origin.focus();
        origin = null;
      });
    },
    []
  );
  const answer = (approved: boolean, always = false) => {
    if (!ready) return;
    refocus = pendingConfirms.length > 1;
    void respondConfirm(approved, always);
  };
  const answerRef = useRef(answer);
  useEffect(() => {
    answerRef.current = answer;
  });
  useEffect(() => {
    if (!over) return;
    // Après la feuille, qui prend le focus en s'ouvrant : la demande est devant, le clavier est à elle.
    const raf = requestAnimationFrame(() => {
      if (!box.current?.contains(document.activeElement))
        (box.current?.querySelector('input') ?? box.current)?.focus();
    });
    const layer = openLayer(true);
    const onKey = (e: KeyboardEvent) => {
      if (!layer.top()) return;
      if (e.key === 'Escape') {
        e.preventDefault();
        // Immédiat : la demande partie, la feuille derrière redevient la première et prendrait ce même Échap.
        e.stopImmediatePropagation();
        answerRef.current(false);
      }
      if (e.key === 'Tab') trapTab(e, box.current);
    };
    // Sur window, comme les feuilles, et avant elles (capture) : Échap refuse au lieu de fermer la feuille derrière.
    window.addEventListener('keydown', onKey, true);
    return () => {
      cancelAnimationFrame(raf);
      window.removeEventListener('keydown', onKey, true);
      layer.close();
    };
  }, [over]);
  const command = typeof args.command === 'string' ? args.command : '';
  const sensitive = risk === 'external_critical' || risk === 'secret';
  // Sans dossier donné, run_shell travaille dans le dossier personnel (macos_tools.py).
  const cwd = typeof args.cwd === 'string' ? args.cwd : tool === 'run_shell' ? '~' : '';
  // Destinataire d'un mail, fichier à écrire, argument inconnu : les détails sont ouverts d'office.
  const [choice, setChoice] = useState<boolean | null>(null);
  const open = choice ?? (!command || Object.keys(args).some((k) => !SHOWN.has(k)));
  const others = pendingConfirms.length - 1;
  const hasArgs = Object.keys(args).length > 0;
  const card = (
    <div
      ref={box}
      tabIndex={-1}
      data-confirm
      role={over ? 'dialog' : 'region'}
      aria-modal={over || undefined}
      aria-label="Demande de validation"
      className={cx(
        'animate-rise mx-auto max-h-[70dvh] w-full overflow-y-auto overscroll-contain rounded-[28px] p-5 outline-none',
        over ? 'glass-menu max-w-lg' : 'glass-thick max-w-3xl lg:p-4'
      )}
    >
      <p className="text-label-2 text-footnote flex justify-between gap-3">
        {/* Le nom de l'outil vient de Nova, pas de lui : on sait toujours qui demande. */}
        <span className="min-w-0 [overflow-wrap:anywhere]">
          <span className={cx(destructive ? 'text-sys-red' : sensitive && 'text-sys-orange')}>
            {destructive ? 'Perte de données possible' : (RISK_LABEL[risk] ?? 'À valider')}
          </span>
          , {tool}
        </span>
        {others > 0 && (
          <span className="shrink-0">
            {others} autre{others > 1 ? 's' : ''} en attente
          </span>
        )}
      </p>
      {/* Annoncée tout de suite, sans voler le focus de ce qu'on était en train d'écrire. */}
      <p
        role="alert"
        className="text-label text-title3 lg:text-headline mt-1 font-semibold [overflow-wrap:anywhere]"
      >
        {pendingConfirm.reason || `Valider ${tool} ?`}
      </p>
      {fields ? (
        <form
          className="mt-3 flex flex-col gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            answer(true);
          }}
        >
          {fields.map((f, i) => (
            <input
              key={f.name}
              autoFocus={i === 0}
              type={f.secret ? 'password' : 'text'}
              autoComplete="off"
              aria-label={f.label}
              placeholder={f.label}
              value={confirmValues[f.name] ?? ''}
              onChange={(e) => setConfirmValues((v) => ({ ...v, [f.name]: e.target.value }))}
              className="bg-fill-2 placeholder:text-label-3 focus:ring-sys-blue/60 h-12 w-full rounded-[14px] px-3.5 text-[16px] outline-none focus:ring-2 lg:h-10 lg:text-[14px]"
            />
          ))}
        </form>
      ) : (
        <>
          {command && (
            <pre className="bg-fill-2 text-label mt-3 max-h-28 overflow-auto rounded-[12px] p-3 font-mono text-[13px] leading-[18px] [overflow-wrap:anywhere] whitespace-pre-wrap">
              {command}
            </pre>
          )}
          {cwd && (
            <p className="text-label-2 text-footnote mt-1.5 [overflow-wrap:anywhere]">
              Dans le dossier <span className="text-label font-mono text-[12px]">{cwd}</span>
            </p>
          )}
          <button
            type="button"
            onClick={() => setChoice(!open)}
            aria-expanded={open}
            className="text-label-2 hover:text-label text-footnote hit-44 relative mt-1 flex min-h-11 items-center gap-1 lg:min-h-8"
          >
            Détails
            <ChevronRight
              className={cx('h-3.5 w-3.5 transition-transform', open && 'rotate-90')}
              aria-hidden
            />
          </button>
          {open && (
            <div className="bg-fill-3 text-label-2 mb-1 max-h-40 overflow-auto rounded-[12px] p-3 font-mono text-[12px] leading-[17px] [overflow-wrap:anywhere] whitespace-pre-wrap">
              {hasArgs ? JSON.stringify(args, null, 2) : 'Aucun argument.'}
            </div>
          )}
        </>
      )}
      <div className="mt-3 grid grid-cols-2 gap-2.5">
        <button
          type="button"
          disabled={!ready}
          onClick={() => answer(false)}
          className={cx(BUTTON, 'bg-fill-2 text-label')}
        >
          Refuser
        </button>
        <button
          type="button"
          disabled={!ready}
          onClick={() => answer(true)}
          className={cx(BUTTON, 'bg-sys-blue-fill text-white')}
        >
          {fields ? 'Envoyer' : 'Autoriser'}
        </button>
        {/* Jamais pour une action externe ni un secret : chacune se valide à part. */}
        {!sensitive && !fields && (
          <button
            type="button"
            disabled={!ready}
            onClick={() => answer(true, true)}
            className={cx(BUTTON, 'bg-fill-2 text-label col-span-2')}
          >
            Toujours, dans cette session
          </button>
        )}
      </div>
    </div>
  );
  if (over)
    return createPortal(
      <div
        className={cx(
          'animate-fade fixed inset-0 z-[70] flex justify-center bg-black/50 px-4 pb-[max(env(safe-area-inset-bottom),16px)] lg:items-center lg:pb-0',
          // Une saisie ouvre le clavier du téléphone : la fenêtre se tient au-dessus de lui.
          fields ? 'items-start pt-[18dvh] lg:pt-0' : 'items-end'
        )}
      >
        {card}
      </div>,
      document.body
    );
  return (
    <div
      className={cx(
        'px-4 lg:px-8 lg:pb-2',
        view === 'chat' ? 'pb-2' : 'pb-[calc(env(safe-area-inset-bottom)+5.5rem)]'
      )}
    >
      {card}
    </div>
  );
}
