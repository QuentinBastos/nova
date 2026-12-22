'use client';

// Carte d'un outil appelé par l'agent dans le fil du Chat : état, durée, arguments, capture.
import { useState } from 'react';
import { Check, ChevronRight, Loader2, X } from 'lucide-react';
import type { ToolInvocation } from './types';
import { cx } from './ui';

export const RISK_LABEL: Record<string, string> = {
  write_local: 'Modifie la machine maison',
  external_critical: 'Action externe',
  secret: 'Secret',
};

export function ToolCard({ tool }: { tool: ToolInvocation }) {
  const [open, setOpen] = useState(Boolean(tool.screenshotUrl));
  const running = tool.state === 'pending' || tool.state === 'running' || tool.state === 'progress';
  const denied = tool.state === 'denied';
  const cut = tool.state === 'interrupted';
  return (
    <div className="cell rounded-[12px] px-3 py-2">
      <button
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        className="flex min-h-8 w-full items-center justify-between gap-2 text-left"
      >
        <span className="flex min-w-0 items-center gap-2">
          {running ? (
            <Loader2 className="text-sys-blue h-3.5 w-3.5 shrink-0 animate-spin" />
          ) : denied ? (
            <X className="text-sys-red h-3.5 w-3.5 shrink-0" />
          ) : cut ? (
            <X className="text-label-3 h-3.5 w-3.5 shrink-0" />
          ) : (
            <Check className="text-sys-green h-3.5 w-3.5 shrink-0" />
          )}
          <span className="text-label truncate font-mono text-[12px]">{tool.name}</span>
          {tool.text && <span className="text-label-2 text-footnote truncate">{tool.text}</span>}
        </span>
        <span className="text-label-2 text-caption flex shrink-0 items-center gap-1 tabular-nums">
          {denied ? 'refusé' : cut ? 'interrompu' : running ? 'en cours' : `${tool.ms ?? 0} ms`}
          <ChevronRight className={cx('h-3.5 w-3.5 transition-transform', open && 'rotate-90')} />
        </span>
      </button>
      {open && (
        <div className="border-separator mt-2 space-y-2 border-t pt-2">
          {tool.args && (
            <pre className="bg-fill-3 text-label-2 max-h-32 overflow-auto rounded-[8px] p-2 font-mono text-[12px]">
              {JSON.stringify(tool.args, null, 2)}
            </pre>
          )}
          {tool.screenshotUrl && (
            // eslint-disable-next-line @next/next/no-img-element
            <img
              src={tool.screenshotUrl}
              alt="Capture navigateur"
              className="max-h-64 rounded-[10px] object-contain"
            />
          )}
          {tool.preview && !tool.screenshotUrl && (
            <pre className="bg-fill-3 text-label-2 max-h-32 overflow-auto rounded-[8px] p-2 font-mono text-[12px]">
              {tool.preview}
            </pre>
          )}
        </div>
      )}
    </div>
  );
}
