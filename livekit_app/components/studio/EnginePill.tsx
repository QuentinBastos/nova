'use client';

// Qui a répondu, en une puce grise au-dessus de la réponse. Le modèle, sa vitesse et la durée se lisent au toucher.
import { useEffect, useId, useRef, useState } from 'react';
import { Cpu, Globe, Lock, type LucideIcon, Monitor } from 'lucide-react';
import type { ChatMessage } from './types';

const ONLINE = new Set(['Claude Code', 'Gemini CLI', 'Codex', 'Antigravity']);
// Pour ces IA de code, le backend range dans `model` le dossier où elles ont travaillé (agent.py, finish).
const FOLDER = new Set(['Claude Code', 'Codex', 'Antigravity']);
// Messages écrits par Nova elle-même (règles, reprise d'une session), sans modèle.
const NO_AI = new Set(['Nova', 'Routeur', 'Règles locales']);

/** Icône et phrase d'un moteur : ce qui compte est de savoir si l'IA tourne à la maison ou passe par internet. */
export function engineInfo(engine: string): { icon: LucideIcon; where: string } {
  if (ONLINE.has(engine)) return { icon: Globe, where: 'Cette IA passe par internet.' };
  if (engine === 'Erreur') return { icon: Cpu, where: 'La réponse n’est pas allée au bout.' };
  if (NO_AI.has(engine)) return { icon: Cpu, where: 'Réponse de Nova, sans IA.' };
  const where = 'Cette IA tourne à la maison.';
  if (engine.startsWith('Privé')) return { icon: Lock, where };
  return { icon: engine.includes('PC') ? Monitor : Cpu, where };
}

const fr = (n: number, digits = 1) => n.toLocaleString('fr-FR', { maximumFractionDigits: digits });

export function EnginePill({
  msg,
}: {
  msg: Pick<ChatMessage, 'engine' | 'model' | 'tokens_per_s' | 'duration_ms'>;
}) {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLSpanElement | null>(null);
  const card = useRef<HTMLSpanElement | null>(null);
  const id = useId();
  useEffect(() => {
    if (!open) return;
    // En bas du fil, la fiche passerait sous la saisie : on la montre.
    card.current?.scrollIntoView({ block: 'nearest' });
    const onDown = (e: PointerEvent) => {
      if (!box.current?.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return;
      // Échap ferme la fiche, et rien d'autre (il refuse aussi une demande de validation).
      e.preventDefault();
      e.stopPropagation();
      setOpen(false);
    };
    document.addEventListener('pointerdown', onDown);
    document.addEventListener('keydown', onKey, true);
    return () => {
      document.removeEventListener('pointerdown', onDown);
      document.removeEventListener('keydown', onKey, true);
    };
  }, [open]);

  if (!msg.engine) return null;
  const { icon: Icon, where } = engineInfo(msg.engine);
  // 0 ms (réponse du routeur) : rien, et surtout pas un « 0 » affiché seul.
  const speed = [
    msg.tokens_per_s ? `${fr(msg.tokens_per_s)} tokens/s` : '',
    msg.duration_ms ? `${fr(msg.duration_ms / 1000)} s` : '',
  ].filter(Boolean);
  return (
    <span ref={box} className="relative inline-flex min-w-0">
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        aria-label={`Moteur : ${msg.engine}, détails`}
        className="text-label-2 hover:text-label text-footnote hit-44 relative inline-flex min-h-7 min-w-0 items-center gap-1.5"
      >
        <Icon className="h-[15px] w-[15px] shrink-0" aria-hidden />
        <span className="truncate">{msg.engine}</span>
      </button>
      {open && (
        <span
          ref={card}
          id={id}
          role="group"
          aria-label="Détails de la réponse"
          className="glass-menu animate-rise absolute top-full left-0 z-30 mt-1.5 block w-[min(20rem,calc(100vw-2rem))] scroll-my-3 rounded-[22px] px-4 py-3.5"
        >
          <span className="text-label text-subhead block font-semibold">{msg.engine}</span>
          <span className="text-label-2 text-footnote block">{where}</span>
          {msg.model && (
            <span className="mt-2.5 block">
              {FOLDER.has(msg.engine) && msg.model.includes('/') && (
                <span className="text-label-2 text-footnote block">Dossier de travail</span>
              )}
              <span className="text-label-2 block font-mono text-[12px] leading-[17px] [overflow-wrap:anywhere] select-text">
                {msg.model}
              </span>
            </span>
          )}
          {speed.length > 0 && (
            <span className="text-label-2 text-footnote mt-2.5 block tabular-nums">
              {speed.join(', ')}
            </span>
          )}
        </span>
      )}
    </span>
  );
}
