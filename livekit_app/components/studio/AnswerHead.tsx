'use client';

// Une seule ligne grise au-dessus d'une réponse : qui répond, avec combien d'outils. Le travail (outils de Nova, récit
// d'une IA de code) se déplie au toucher. Ce qui attend l'utilisateur (question, limite atteinte) n'est jamais replié.
import { useId, useRef, useState } from 'react';
import { ChevronRight } from 'lucide-react';
import { Streamdown } from 'streamdown';
import type { AnswerQuestion } from './AgentTrace';
import { AgentTimeline, AgentTodos } from './AgentTrace';
import { EnginePill } from './EnginePill';
import { ToolCard } from './ToolCard';
import { timeline } from './agentEvents';
import { chatRehypePlugins } from './safeMarkdown';
import { AGENT_PROGRESS } from './studioOptions';
import type { ChatMessage } from './types';
import { cx } from './ui';

const count = (n: number, one: string, many = `${one}s`) => `${n} ${n > 1 ? many : one}`;

export function AnswerHead({
  msg,
  live,
  onAnswer,
  limitCard,
}: {
  msg: ChatMessage;
  live: boolean;
  onAnswer?: AnswerQuestion;
  limitCard?: React.ReactNode;
}) {
  // null : pas encore touché. Une capture du navigateur ouvre la liste d'office, comme elle ouvrait sa carte.
  const [choice, setChoice] = useState<boolean | null>(null);
  const panel = useId();
  const box = useRef<HTMLDivElement | null>(null);
  const agent = msg.agent ?? [];
  // Avec un récit détaillé, la ligne de progression de l'IA de code fait doublon.
  const tools = (msg.tools ?? []).filter((t) => !(agent.length && AGENT_PROGRESS.has(t.name)));
  const items = timeline(agent, msg.content);
  const work = items.filter((it) => it.type !== 'question' && it.type !== 'limit');
  // La progression d'une IA de code sans récit (Codex, Antigravity) n'est qu'une ligne : elle ne dit pas combien
  // d'outils ont servi.
  const steps =
    agent.filter((e) => e.kind === 'tool').length +
    tools.filter((t) => !AGENT_PROGRESS.has(t.name)).length;
  const hasFiles = agent.some((e) => e.kind === 'files' && e.files.length > 0);
  const hasTodos = agent.some((e) => e.kind === 'todos' && e.items.length > 0);
  const hasWork = tools.length > 0 || work.length > 0 || hasFiles || (hasTodos && !live);
  const denied = tools.filter((t) => t.state === 'denied').length;
  const cut = tools.filter((t) => t.state === 'interrupted').length;
  const failed = live
    ? 0
    : agent.filter((e) => (e.kind === 'tool' || e.kind === 'task') && e.state === 'error').length;
  const open = choice ?? tools.some((t) => t.screenshotUrl);
  // Tant qu'une IA de code n'a pas rendu sa réponse (ou si elle est coupée avant), sa dernière phrase reste lisible.
  const lastNote = !msg.content && !open ? work.findLast((it) => it.type === 'note') : undefined;

  if (!msg.engine && !hasWork && items.length === 0) return null;
  return (
    <>
      <div className="flex min-w-0 items-center gap-3.5">
        <EnginePill msg={msg} />
        {hasWork && (
          <button
            type="button"
            onClick={() => {
              setChoice(!open);
              // Ouvert en bas du fil, le travail passerait sous la saisie : on le montre.
              if (!open)
                requestAnimationFrame(() => box.current?.scrollIntoView({ block: 'nearest' }));
            }}
            aria-expanded={open}
            aria-controls={open ? panel : undefined}
            className="text-label-2 hover:text-label text-footnote hit-44 relative inline-flex min-h-7 shrink-0 items-center gap-1.5"
          >
            {steps > 0 ? count(steps, 'outil') : 'Détails'}
            {denied > 0 && <span className="text-sys-red">{count(denied, 'refusé')}</span>}
            {failed > 0 && <span>{failed} en échec</span>}
            {cut > 0 && <span>{count(cut, 'interrompu')}</span>}
            <ChevronRight
              className={cx('h-3.5 w-3.5 transition-transform', open && 'rotate-90')}
              aria-hidden
            />
          </button>
        )}
      </div>

      {hasWork && open && (
        <div ref={box} id={panel} className="scroll-my-3 space-y-2.5">
          {tools.length > 0 && (
            <div className="cell rounded-card divide-inset overflow-hidden [--sep-inset:44px]">
              {tools.map((t) => (
                <ToolCard key={t.id} tool={t} />
              ))}
            </div>
          )}
          <AgentTimeline items={work} files={agent} live={live} />
          {!live && <AgentTodos events={agent} live={false} />}
        </div>
      )}

      {lastNote?.type === 'note' && (
        <div className="text-label-2 [&_code]:bg-fill-3 text-subhead leading-relaxed [overflow-wrap:anywhere] [&_code]:rounded-md [&_code]:px-1">
          <Streamdown rehypePlugins={chatRehypePlugins}>{lastNote.text}</Streamdown>
        </div>
      )}
      <AgentTimeline
        items={items.filter((it) => it.type === 'question' || it.type === 'limit')}
        live={live}
        onAnswer={onAnswer}
        limitCard={limitCard}
      />
    </>
  );
}
