'use client';

// Contexte d'une conversation : ce que le cerveau en cours relit à chaque message, et la place qui lui reste.
// Montré par « /context » et dans le panneau Session.
import { useCallback, useEffect, useRef, useState } from 'react';
import { Loader2 } from 'lucide-react';
import { Sheet } from './Sheet';
import { errorText, httpMessage } from './http';
import type { Mode } from './types';
import { cx } from './ui';

export interface ContextUsage {
  /** Qui répondra au prochain message : le modèle local, ou une IA de code (qui tient son propre contexte). */
  target: 'local' | 'claude' | 'gemini' | 'codex' | 'antigravity';
  engine: string;
  /** null : pas encore mesuré. */
  used: number | null;
  window: number | null;
  /** Modèle local seulement : de quoi il est fait, dans l'ordre. */
  parts: { id: 'system' | 'tools' | 'summary' | 'messages'; tokens: number }[];
  /** Messages qui ne tiennent plus dans le contexte. */
  forgotten: number;
  can_compact: boolean;
}

export function useContextUsage(cid: string | null, mode: Mode, enabled: boolean, busy: boolean) {
  const [usage, setUsage] = useState<ContextUsage | null>(null);
  const [error, setError] = useState<string | null>(null);
  const asked = useRef(0);
  const load = useCallback(async () => {
    const n = ++asked.current;
    if (!cid) {
      setUsage(null);
      return;
    }
    try {
      const r = await fetch(
        `/backend/api/conversations/${encodeURIComponent(cid)}/context?mode=${mode}`,
        { cache: 'no-store' }
      );
      if (!r.ok) throw new Error(httpMessage(r.status, true));
      const data = (await r.json()) as ContextUsage;
      if (n !== asked.current) return;
      setUsage(data);
      setError(null);
    } catch (e) {
      if (n === asked.current) setError(errorText(e, true));
    }
  }, [cid, mode]);
  useEffect(() => {
    setUsage(null);
    setError(null);
  }, [cid, mode]);
  useEffect(() => {
    if (enabled) void load();
  }, [enabled, busy, load]);
  return { usage, error };
}

const PARTS: Record<ContextUsage['parts'][number]['id'], { label: string; color: string }> = {
  system: { label: 'Consigne de Nova', color: 'bg-white/30' },
  tools: { label: 'Outils', color: 'bg-white/50' },
  summary: { label: 'Résumé', color: 'bg-sys-green' },
  messages: { label: 'Messages', color: 'bg-sys-blue' },
};

export const tokens = (n: number) =>
  n >= 1_000_000
    ? `${(n / 1_000_000).toLocaleString('fr-FR', { maximumFractionDigits: 1 })} M`
    : n >= 1000
      ? `${(n / 1000).toLocaleString('fr-FR', { maximumFractionDigits: n >= 10_000 ? 0 : 1 })} k`
      : String(n);

export function ContextCard({
  usage,
  busy,
  onCompact,
}: {
  usage: ContextUsage;
  /** Nova travaille dans cette conversation : pas de résumé en même temps. */
  busy: boolean;
  onCompact?: () => void;
}) {
  const { used, window: size } = usage;
  const percent = used !== null && size ? Math.min(100, Math.round((used / size) * 100)) : null;
  const local = usage.target === 'local';
  return (
    <div className="cell rounded-card space-y-3 px-4 py-3">
      {percent === null || used === null || !size ? (
        <p className="text-label-2 text-footnote">
          {usage.engine} donnera la mesure à son prochain message.
        </p>
      ) : (
        <>
          <p className="text-label text-footnote flex flex-wrap items-baseline gap-x-2">
            <span className="font-semibold tabular-nums">{percent} %</span>
            <span className="text-label-2 tabular-nums">
              {local && 'environ '}
              {tokens(used)} sur {tokens(size)} jetons · {usage.engine}
            </span>
          </p>
          <div
            role="meter"
            aria-label="Contexte utilisé"
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={percent}
            className="bg-fill-2 flex h-1.5 gap-px overflow-hidden rounded-full"
          >
            {local ? (
              usage.parts.map((p) => (
                <span
                  key={p.id}
                  className={cx('h-full', PARTS[p.id].color)}
                  style={{ width: `${(p.tokens / size) * 100}%` }}
                />
              ))
            ) : (
              <span
                className={cx(
                  'h-full rounded-full',
                  percent >= 85 ? 'bg-sys-red' : percent >= 60 ? 'bg-sys-orange' : 'bg-sys-blue'
                )}
                style={{ width: `${percent}%` }}
              />
            )}
          </div>
          {local && (
            <ul className="space-y-1.5">
              {usage.parts.map((p) => (
                <li key={p.id} className="text-footnote flex items-center gap-2.5">
                  <span
                    aria-hidden
                    className={cx('h-2 w-2 shrink-0 rounded-full', PARTS[p.id].color)}
                  />
                  <span className="text-label min-w-0 flex-1">{PARTS[p.id].label}</span>
                  <span className="text-label-2 tabular-nums">{tokens(p.tokens)}</span>
                </li>
              ))}
            </ul>
          )}
        </>
      )}
      {usage.forgotten > 0 && (
        <p className="text-label-2 text-footnote">
          {usage.forgotten > 1
            ? `Les ${usage.forgotten} plus anciens messages ne tiennent plus`
            : 'Le plus ancien message ne tient plus'}{' '}
          : un résumé en rendra l’essentiel.
        </p>
      )}
      {usage.can_compact && onCompact && (
        <button
          type="button"
          onClick={onCompact}
          disabled={busy}
          className="bg-fill-2 text-label hover:bg-fill-3 text-footnote hit-44 relative flex h-9 items-center gap-2 rounded-full px-3.5 font-medium transition-colors disabled:opacity-50"
        >
          {busy && <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden />}
          {busy ? 'Nova travaille…' : 'Résumer la conversation'}
        </button>
      )}
    </div>
  );
}

/** Feuille ouverte par « /context ». */
export function ContextSheet({
  cid,
  mode,
  busy,
  onCompact,
  onClose,
}: {
  cid: string;
  mode: Mode;
  busy: boolean;
  onCompact: () => void;
  onClose: () => void;
}) {
  const { usage, error } = useContextUsage(cid, mode, true, busy);
  return (
    <Sheet label="Contexte" title="Contexte" onClose={onClose}>
      {(close) => (
        <div className="space-y-3">
          {usage ? (
            <ContextCard usage={usage} busy={busy} onCompact={() => close(onCompact)} />
          ) : (
            <p role="status" className="text-label-2 text-footnote px-4 py-3">
              {error ?? 'Mesure en cours…'}
            </p>
          )}
          <p className="text-label-2 text-footnote px-4">
            Le contexte est ce que l’IA relit avant chaque réponse. Un résumé libère de la place, et
            tes messages restent dans la conversation.
          </p>
        </div>
      )}
    </Sheet>
  );
}
