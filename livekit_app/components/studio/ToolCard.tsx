'use client';

// Ligne d'un outil appelé par Nova, dans la liste dépliée au-dessus de sa réponse : ce qu'il a fait, son état ; au
// toucher, ses arguments, son résultat, sa durée et la capture du navigateur.
import { useState } from 'react';
import { Check, Loader2, Minus } from 'lucide-react';
import { toolTitle } from './toolNames';
import type { ToolInvocation } from './types';

export const isRunning = (t: ToolInvocation) =>
  t.state === 'pending' || t.state === 'running' || t.state === 'progress';

export function ToolCard({ tool }: { tool: ToolInvocation }) {
  const [open, setOpen] = useState(Boolean(tool.screenshotUrl));
  const { label, icon: Icon, detail } = toolTitle(tool.name, tool.args);
  const facts = [tool.name, tool.ms ? `${tool.ms.toLocaleString('fr-FR')} ms` : ''].filter(Boolean);
  return (
    <div>
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        className="hover:bg-cell-hover text-subhead flex min-h-11 w-full items-center gap-3 px-4 py-2 text-left transition-colors lg:min-h-9 lg:text-[13px]"
      >
        <Icon className="text-label-2 h-4 w-4 shrink-0" aria-hidden />
        <span className="text-label min-w-0 flex-1 truncate">
          {label}
          {(tool.text || detail) && (
            <span className="text-label-2">
              {' : '}
              {isRunning(tool) && tool.text ? tool.text : detail || tool.text}
            </span>
          )}
        </span>
        {isRunning(tool) ? (
          <Loader2 className="text-sys-blue h-4 w-4 shrink-0 animate-spin" aria-label="en cours" />
        ) : tool.state === 'denied' ? (
          <span className="text-sys-red text-footnote shrink-0">Refusé</span>
        ) : tool.state === 'interrupted' ? (
          <Minus className="text-label-2 h-4 w-4 shrink-0" aria-label="interrompu" />
        ) : (
          <Check className="text-label-2 h-4 w-4 shrink-0" aria-label="fait" />
        )}
      </button>
      {open && (
        <div className="space-y-2 px-4 pb-3">
          {tool.args && Object.keys(tool.args).length > 0 && (
            <pre className="bg-fill-3 text-label-2 max-h-32 overflow-auto rounded-[10px] p-2.5 font-mono text-[12px] [overflow-wrap:anywhere] whitespace-pre-wrap">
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
            <pre className="bg-fill-3 text-label-2 max-h-32 overflow-auto rounded-[10px] p-2.5 font-mono text-[12px] [overflow-wrap:anywhere] whitespace-pre-wrap">
              {tool.preview}
            </pre>
          )}
          <p className="text-label-2 text-caption tabular-nums">{facts.join(', ')}</p>
        </div>
      )}
    </div>
  );
}
