'use client';

// Ce que fait une IA de code pendant une réponse, à la façon de Claude Code : notes, appels d'outils groupés,
// sous-agents et tâches de fond, questions, fichiers modifiés, et la liste des tâches épinglée sous la réponse.
import { useRef, useState } from 'react';
import {
  Bot,
  Check,
  ChevronRight,
  Circle,
  CircleCheck,
  FilePen,
  Loader2,
  MessageCircleQuestion,
  SquareTerminal,
  X,
} from 'lucide-react';
import { Streamdown } from 'streamdown';
import {
  type AgentEvent,
  type AgentState,
  type QuestionEvent,
  type TaskEvent,
  type TimelineItem,
  type ToolEvent,
  groupSummary,
} from './agentEvents';
import { chatRehypePlugins } from './safeMarkdown';
import { cx } from './ui';

/** Envoie la réponse à une question ; vrai si elle est partie (en direct ou comme message suivant). */
export type AnswerQuestion = (
  id: string,
  answers: Record<string, string>,
  waiting: boolean
) => Promise<boolean>;

// Hors du tour en cours, ce qui « tourne » encore ne tourne plus (réponse coupée, récit relu).
const stateOf = (state: AgentState, live: boolean): AgentState =>
  state === 'running' && !live ? 'stopped' : state;

function StateIcon({ state }: { state: AgentState }) {
  if (state === 'running')
    return <Loader2 className="text-sys-blue h-3.5 w-3.5 shrink-0 animate-spin" aria-hidden />;
  if (state === 'error') return <X className="text-sys-red h-3.5 w-3.5 shrink-0" aria-hidden />;
  if (state === 'stopped') return <X className="text-label-3 h-3.5 w-3.5 shrink-0" aria-hidden />;
  return <Check className="text-sys-green h-3.5 w-3.5 shrink-0" aria-hidden />;
}

const STATE_LABEL: Record<AgentState, string> = {
  running: 'en cours',
  done: 'terminé',
  error: 'échec',
  stopped: 'arrêté',
};

function ToolRow({ tool, live }: { tool: ToolEvent; live: boolean }) {
  const state = stateOf(tool.state, live);
  return (
    <li className="flex min-w-0 items-start gap-2.5 py-1">
      <span className="mt-[3px]">
        <StateIcon state={state} />
      </span>
      <span
        className={cx(
          'min-w-0 flex-1 [overflow-wrap:anywhere]',
          tool.category === 'command' ? 'font-mono text-[12px] leading-[18px]' : 'text-footnote',
          state === 'error' ? 'text-sys-red' : 'text-label-2'
        )}
      >
        {tool.summary}
        <span className="sr-only"> ({STATE_LABEL[state]})</span>
      </span>
    </li>
  );
}

function ToolGroup({ tools, live }: { tools: ToolEvent[]; live: boolean }) {
  const [open, setOpen] = useState(false);
  const running = live ? tools.find((t) => t.state === 'running') : undefined;
  const errors = tools.filter((t) => t.state === 'error').length;
  const stopped = !live && tools.some((t) => t.state === 'running');
  const state: AgentState = running ? 'running' : errors ? 'error' : stopped ? 'stopped' : 'done';
  return (
    <div className="cell rounded-[14px] px-3.5">
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        className="flex min-h-11 w-full items-start gap-2.5 py-2.5 text-left lg:min-h-9 lg:py-2"
      >
        <span className="mt-[2px]">
          <StateIcon state={state} />
        </span>
        <span className="text-label text-footnote min-w-0 flex-1 [overflow-wrap:anywhere]">
          {running ? running.summary : groupSummary(tools)}
          {errors > 0 && !running && <span className="text-sys-red"> · {errors} en échec</span>}
        </span>
        <ChevronRight
          className={cx(
            'text-label-3 mt-[2px] h-3.5 w-3.5 shrink-0 transition-transform',
            open && 'rotate-90'
          )}
          aria-hidden
        />
      </button>
      {open && (
        <ul className="border-separator border-t pt-1.5 pb-2">
          {tools.map((t) => (
            <ToolRow key={t.id} tool={t} live={live} />
          ))}
        </ul>
      )}
    </div>
  );
}

function TaskCard({ task, steps, live }: { task: TaskEvent; steps: ToolEvent[]; live: boolean }) {
  const [open, setOpen] = useState(false);
  const state = stateOf(task.state, live);
  const Icon = task.task_type === 'subagent' ? Bot : SquareTerminal;
  const count = task.tool_uses ?? steps.length;
  const detail =
    state === 'running'
      ? (task.detail ?? steps.findLast((s) => s.state === 'running')?.summary)
      : count
        ? `${count} action${count > 1 ? 's' : ''}`
        : undefined;
  return (
    <div className="cell rounded-[14px] px-3.5 py-3">
      <button
        type="button"
        onClick={() => steps.length && setOpen((o) => !o)}
        aria-expanded={steps.length ? open : undefined}
        className={cx('flex w-full items-start gap-3 text-left', !steps.length && 'cursor-default')}
      >
        <span
          className={cx(
            'flex h-8 w-8 shrink-0 items-center justify-center rounded-full',
            task.task_type === 'subagent'
              ? 'bg-sys-purple/15 text-sys-purple'
              : 'bg-sys-indigo/15 text-sys-indigo'
          )}
        >
          <Icon className="h-3.5 w-3.5" aria-hidden />
        </span>
        <span className="min-w-0 flex-1">
          <span className="text-label-2 text-caption block [overflow-wrap:anywhere]">
            {task.task_type === 'subagent'
              ? `Sous-agent${task.agent_type ? ` · ${task.agent_type}` : ''}`
              : 'Tâche de fond'}
          </span>
          <span className="text-label text-footnote mt-0.5 block font-medium [overflow-wrap:anywhere]">
            {task.label}
          </span>
          {detail && (
            <span className="text-label-2 text-caption mt-0.5 block [overflow-wrap:anywhere]">
              {detail}
            </span>
          )}
        </span>
        <span
          className={cx(
            'text-caption flex shrink-0 items-center gap-1 pt-px',
            state === 'error' ? 'text-sys-red' : 'text-label-2'
          )}
        >
          <StateIcon state={state} />
          {STATE_LABEL[state]}
        </span>
      </button>
      {open && (
        <ul className="border-separator mt-3 ml-11 border-t pt-1.5">
          {steps.map((t) => (
            <ToolRow key={t.id} tool={t} live={live} />
          ))}
        </ul>
      )}
    </div>
  );
}

const OTHER = '__autre__';

export function QuestionCard({
  event,
  live,
  onAnswer,
}: {
  event: QuestionEvent;
  live: boolean;
  onAnswer?: AnswerQuestion;
}) {
  const questions = event.questions ?? [];
  const [picked, setPicked] = useState<Record<string, string[]>>({});
  const [other, setOther] = useState<Record<string, string>>({});
  const [sending, setSending] = useState(false);
  const [sent, setSent] = useState<Record<string, string> | null>(null);
  const answers = event.answers ?? sent;
  const waiting = event.state === 'waiting' && live;

  const answerOf = (q: string): string => {
    const chosen = (picked[q] ?? []).map((l) => (l === OTHER ? (other[q] ?? '').trim() : l));
    return chosen.filter(Boolean).join(', ');
  };
  const ready = questions.every((q) => answerOf(q.question));
  const submit = async (values: Record<string, string>) => {
    if (!onAnswer || sending) return;
    setSending(true);
    try {
      if (await onAnswer(event.id, values, waiting)) setSent(values);
    } finally {
      setSending(false);
    }
  };
  const pick = (q: string, label: string, multi: boolean) => {
    const current = picked[q] ?? [];
    const next = multi
      ? current.includes(label)
        ? current.filter((l) => l !== label)
        : [...current, label]
      : [label];
    setPicked((p) => ({ ...p, [q]: next }));
    // Une seule question, un seul choix : il part tout de suite.
    if (!multi && label !== OTHER && questions.length === 1) void submit({ [q]: label });
  };

  return (
    <div
      role="group"
      aria-label="Question de l’IA"
      className="glass-thin rounded-card border-sys-blue/30 border px-4 py-3.5"
    >
      <p className="text-sys-blue text-caption mb-2.5 flex items-center gap-1.5 font-semibold">
        <MessageCircleQuestion className="h-3.5 w-3.5" aria-hidden />
        {answers ? 'Question' : 'Question pour toi'}
      </p>
      <div className="space-y-4">
        {questions.map((q) => {
          const chosen = picked[q.question] ?? [];
          return (
            <div key={q.question}>
              {q.header && (
                <span className="bg-fill-3 text-label-2 text-caption mb-1.5 inline-block max-w-full rounded-full px-2 py-0.5 [overflow-wrap:anywhere]">
                  {q.header}
                </span>
              )}
              <p className="text-label text-subhead lg:text-footnote font-medium [overflow-wrap:anywhere]">
                {q.question}
              </p>
              {answers ? (
                <p className="text-label-2 text-footnote mt-1 flex items-start gap-1.5">
                  <Check className="text-sys-green mt-[3px] h-3.5 w-3.5 shrink-0" aria-hidden />
                  <span className="[overflow-wrap:anywhere]">
                    {answers[q.question] || 'Pas de réponse'}
                  </span>
                </p>
              ) : (
                <>
                  <div className="mt-2.5 flex flex-wrap gap-2">
                    {[...q.options, { label: OTHER, description: undefined }].map((opt) => {
                      const on = chosen.includes(opt.label);
                      return (
                        <button
                          key={opt.label}
                          type="button"
                          disabled={sending}
                          title={opt.description}
                          aria-pressed={on}
                          onClick={() => pick(q.question, opt.label, Boolean(q.multi_select))}
                          className={cx(
                            'min-h-11 max-w-full rounded-[14px] px-3.5 py-2 text-left text-[14px] transition-colors lg:min-h-8 lg:py-1.5 lg:text-[13px]',
                            on
                              ? 'bg-sys-blue-fill text-white'
                              : 'bg-fill-2 text-label hover:bg-fill-3'
                          )}
                        >
                          <span className="block font-medium [overflow-wrap:anywhere]">
                            {opt.label === OTHER ? 'Autre' : opt.label}
                          </span>
                          {opt.description && (
                            <span
                              className={cx(
                                'text-caption block [overflow-wrap:anywhere]',
                                on ? 'text-white/80' : 'text-label-2'
                              )}
                            >
                              {opt.description}
                            </span>
                          )}
                        </button>
                      );
                    })}
                  </div>
                  {chosen.includes(OTHER) && (
                    <input
                      autoFocus
                      aria-label="Ta réponse"
                      placeholder="Ta réponse"
                      value={other[q.question] ?? ''}
                      onChange={(e) => setOther((o) => ({ ...o, [q.question]: e.target.value }))}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter' && ready) {
                          e.preventDefault();
                          void submit(
                            Object.fromEntries(
                              questions.map((x) => [x.question, answerOf(x.question)])
                            )
                          );
                        }
                      }}
                      className="bg-fill-3 text-label placeholder:text-label-3 focus-visible:ring-sys-blue/60 mt-2.5 h-11 w-full rounded-[12px] px-3 text-[16px] outline-none focus-visible:ring-2 lg:h-9 lg:text-[14px]"
                    />
                  )}
                </>
              )}
            </div>
          );
        })}
      </div>
      {!answers && (
        <div className="border-separator mt-3.5 flex flex-wrap items-center justify-between gap-x-3 gap-y-2.5 border-t pt-3">
          <p className="text-label-2 text-caption min-w-0 flex-1 basis-48">
            {waiting
              ? 'L’IA attend ta réponse.'
              : 'L’IA n’attend plus en direct : ta réponse partira comme message suivant.'}
          </p>
          {(questions.length > 1 ||
            questions.some(
              (q) => q.multi_select || (picked[q.question] ?? []).includes(OTHER)
            )) && (
            <button
              type="button"
              disabled={!ready || sending || !onAnswer}
              onClick={() =>
                void submit(
                  Object.fromEntries(questions.map((q) => [q.question, answerOf(q.question)]))
                )
              }
              className="btn-tint ml-auto flex h-11 shrink-0 items-center gap-1.5 rounded-full px-5 text-[15px] font-semibold disabled:opacity-40 lg:h-8 lg:px-3.5 lg:text-[13px]"
            >
              {sending && <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden />}
              Répondre
            </button>
          )}
        </div>
      )}
    </div>
  );
}

function FilesLine({ files }: { files: { path: string; action: string }[] }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="text-footnote text-label-2">
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        className="hover:text-label flex min-h-11 items-center gap-1.5 lg:min-h-8"
      >
        <FilePen className="h-3.5 w-3.5" aria-hidden />
        {files.length} fichier{files.length > 1 ? 's' : ''} modifié{files.length > 1 ? 's' : ''}
        <ChevronRight
          className={cx('h-3.5 w-3.5 transition-transform', open && 'rotate-90')}
          aria-hidden
        />
      </button>
      {open && (
        <ul className="cell divide-separator mt-1 divide-y overflow-hidden rounded-[14px]">
          {files.map((f) => (
            <li
              key={f.path}
              className="flex items-start gap-2 px-3.5 py-2 font-mono text-[12px] leading-[18px]"
            >
              <span
                className={cx(
                  'w-3 shrink-0 text-center',
                  f.action === 'create' ? 'text-sys-green' : 'text-label-3'
                )}
                aria-hidden
              >
                {f.action === 'create' ? '+' : '·'}
              </span>
              <span className="text-label min-w-0 flex-1 [overflow-wrap:anywhere]">
                {f.path}
                {f.action === 'create' && <span className="sr-only"> (créé)</span>}
              </span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

/** Une part du récit, déjà choisie par AnswerHead : le travail (replié) ou ce qui attend l'utilisateur. `limitCard` :
 *  carte d'action de la limite d'utilisation (dernière réponse seulement) ; sinon la limite est rappelée en une ligne. */
export function AgentTimeline({
  items,
  files: events = [],
  live,
  onAnswer,
  limitCard,
}: {
  items: TimelineItem[];
  /** Événements où trouver les fichiers modifiés. */
  files?: AgentEvent[];
  live: boolean;
  onAnswer?: AnswerQuestion;
  limitCard?: React.ReactNode;
}) {
  const files = events.find((e) => e.kind === 'files');
  if (!items.length && !files) return null;
  return (
    <div className="space-y-2.5">
      {items.map((it) => {
        if (it.type === 'note')
          return (
            <div
              key={it.id}
              className="text-label-2 [&_code]:bg-fill-3 text-[14px] leading-relaxed [overflow-wrap:anywhere] lg:text-[13.5px] [&_code]:rounded-md [&_code]:px-1"
            >
              <Streamdown rehypePlugins={chatRehypePlugins}>{it.text}</Streamdown>
            </div>
          );
        if (it.type === 'tools') return <ToolGroup key={it.id} tools={it.tools} live={live} />;
        if (it.type === 'task')
          return <TaskCard key={it.id} task={it.task} steps={it.children} live={live} />;
        if (it.type === 'question')
          return <QuestionCard key={it.id} event={it.question} live={live} onAnswer={onAnswer} />;
        return limitCard ? (
          <div key={it.id}>{limitCard}</div>
        ) : (
          <p key={it.id} className="text-sys-orange text-footnote px-1">
            Limite d’utilisation atteinte
            {it.event.resets_at
              ? `, retour prévu vers ${new Date(it.event.resets_at * 1000).toLocaleTimeString('fr-FR', { hour: '2-digit', minute: '2-digit' })}`
              : ''}
            .
          </p>
        );
      })}
      {files?.kind === 'files' && files.files.length > 0 && <FilesLine files={files.files} />}
    </div>
  );
}

/** Liste des tâches de l'IA, épinglée sous la réponse : entière pendant le tour, repliée ensuite. */
export function AgentTodos({ events, live }: { events: AgentEvent[]; live: boolean }) {
  const todos = events.find((e) => e.kind === 'todos');
  const [open, setOpen] = useState<boolean | null>(null);
  const box = useRef<HTMLDivElement>(null);
  if (todos?.kind !== 'todos' || !todos.items.length) return null;
  const done = todos.items.filter((t) => t.status === 'completed').length;
  const shown = open ?? live;
  return (
    <div ref={box} className="cell scroll-mb-40 rounded-[14px] px-3.5">
      <button
        type="button"
        onClick={() => {
          setOpen(!shown);
          // Ouverte en bas du fil, la liste passerait sous la zone de saisie : on la montre.
          if (!shown)
            requestAnimationFrame(() =>
              box.current?.scrollIntoView({ block: 'nearest', behavior: 'smooth' })
            );
        }}
        aria-expanded={shown}
        className="text-label-2 text-caption flex min-h-11 w-full items-center gap-1.5 text-left font-semibold lg:min-h-9"
      >
        Tâches
        <span className="tabular-nums">
          {done}/{todos.items.length}
        </span>
        <ChevronRight
          className={cx('ml-auto h-3.5 w-3.5 transition-transform', shown && 'rotate-90')}
          aria-hidden
        />
      </button>
      {shown && (
        <ul className="border-separator space-y-2 border-t pt-2.5 pb-3">
          {todos.items.map((t, i) => {
            const active = t.status === 'in_progress';
            return (
              <li key={`${i}-${t.text}`} className="text-footnote flex items-start gap-2.5">
                {t.status === 'completed' ? (
                  <CircleCheck className="text-sys-green mt-[2px] h-4 w-4 shrink-0" aria-hidden />
                ) : active && live ? (
                  <Loader2
                    className="text-sys-blue mt-[2px] h-4 w-4 shrink-0 animate-spin"
                    aria-hidden
                  />
                ) : (
                  <Circle
                    className={cx(
                      'mt-[2px] h-4 w-4 shrink-0',
                      active ? 'text-sys-blue' : 'text-label-3'
                    )}
                    aria-hidden
                  />
                )}
                <span
                  className={cx(
                    'min-w-0 flex-1 [overflow-wrap:anywhere]',
                    t.status === 'completed'
                      ? 'text-label-3 line-through'
                      : active
                        ? 'text-label font-medium'
                        : 'text-label-2'
                  )}
                >
                  {active && live && t.active_text ? t.active_text : t.text}
                </span>
                <span className="sr-only">
                  {t.status === 'completed' ? 'faite' : active ? 'en cours' : 'à faire'}
                </span>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
