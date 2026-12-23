'use client';

// Fil de la conversation : messages, récit des agents, outils, questions, limite d'une IA, accueil et raccourcis.
import { Cpu, Globe, Loader2, Lock, Monitor } from 'lucide-react';
import { Streamdown } from 'streamdown';
import { AgentTimeline, AgentTodos } from './AgentTrace';
import type { AnswerQuestion } from './AgentTrace';
import { LocalModelCard } from './LocalModelCard';
import { ToolCard } from './ToolCard';
import type { DesktopNode } from './desktopNode';
import type { Profile } from './profile';
import { chatRehypePlugins } from './safeMarkdown';
import { AGENT_PROGRESS, QUICK_PROMPTS } from './studioOptions';
import type { View } from './studioOptions';
import type { ChatMessage, Mode, StatusPayload } from './types';
import { cx } from './ui';
import { WorkStrip } from './work/Workspace';
import type { WorkData } from './work/api';

export function ChatThread({
  activeCid,
  activeRunning,
  answerQuestion,
  busyService,
  desk,
  input,
  isLive,
  limitCard,
  limitMsgId,
  localModelMissing,
  messages,
  onChatScroll,
  profile,
  scrollRef,
  sendMessage,
  setDesktopPower,
  setInput,
  setMessages,
  setOpenTicket,
  setView,
  status,
  streaming,
  streamingHere,
  textareaRef,
  work,
}: {
  activeCid: string | null;
  /** Un tour tourne dans la conversation affichée, suivi par ce client ou non. */
  activeRunning: boolean;
  answerQuestion: (cid: string | null, engine?: string | undefined) => AnswerQuestion;
  busyService: string | null;
  desk: DesktopNode | undefined;
  input: string;
  isLive: (msg: ChatMessage) => boolean;
  limitCard: React.JSX.Element | null;
  limitMsgId: string | null;
  localModelMissing: boolean;
  messages: ChatMessage[];
  onChatScroll: () => void;
  profile: Profile;
  scrollRef: React.RefObject<HTMLDivElement | null>;
  sendMessage: (
    overrideText?: string | undefined,
    opts?:
      | {
          fresh?: boolean | undefined;
          mode?: Mode | undefined;
          ticket?: number | undefined;
          conversationId?: string | undefined;
          spoken?: boolean | undefined;
        }
      | undefined
  ) => Promise<string>;
  setDesktopPower: (turnOn: boolean) => Promise<void>;
  setInput: React.Dispatch<React.SetStateAction<string>>;
  setMessages: React.Dispatch<React.SetStateAction<ChatMessage[]>>;
  setOpenTicket: React.Dispatch<React.SetStateAction<number | null>>;
  setView: (v: View, fromHistory?: boolean) => void;
  status: StatusPayload | null;
  streaming: boolean;
  streamingHere: boolean;
  textareaRef: React.RefObject<HTMLTextAreaElement | null>;
  work: WorkData;
}) {
  return (
    <div
      ref={scrollRef}
      onScroll={onChatScroll}
      className="flex-1 overflow-y-auto px-4 pt-4 pb-4 lg:px-8 lg:pt-10"
    >
      <div
        role="log"
        aria-live="off"
        aria-label="Conversation"
        className="mx-auto max-w-3xl space-y-6"
      >
        {messages.length === 0 && (
          <div className="pb-6">
            <div className="mb-8 text-center lg:mb-10">
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img src="/icons/nova-mark.svg" alt="" className="mx-auto mb-4 h-14 w-14" />
              <h1 className="text-label text-title1 font-bold tracking-tight">
                Que veux-tu que je fasse ?
              </h1>
              <p className="text-label-2 text-subhead mx-auto mt-2 max-w-md">
                Fichiers, mails, Bitwarden, navigateur
                {profile.tickets_label ? `, ${profile.tickets_label}` : ''}. Synchronisé entre tous
                tes appareils.
              </p>
            </div>

            {localModelMissing && status && (
              <LocalModelCard
                model={status.nodes.mac.model}
                embedModel={status.nodes.mac.embed_model}
                chatMissing={!status.nodes.mac.model_installed}
                embedMissing={status.nodes.mac.embed_installed === false}
              />
            )}

            <WorkStrip
              data={work}
              onOpen={setOpenTicket}
              onShowTickets={() => setView('tickets')}
              onShowTodo={() => setView('todo')}
            />

            <p className="text-label-2 text-footnote mb-2 px-4 font-semibold">Raccourcis</p>
            <div className="cell rounded-card divide-inset overflow-hidden [--sep-inset:60px]">
              {QUICK_PROMPTS.map((q) => {
                const Icon = q.icon;
                return (
                  <button
                    key={q.title}
                    onClick={() => {
                      // Raccourci à compléter (« …le sujet : ») : il attend dans le champ, pas envoyé vide.
                      if (q.prompt.trimEnd().endsWith(':')) {
                        setInput(q.prompt);
                        requestAnimationFrame(() => textareaRef.current?.focus());
                      } else void sendMessage(q.prompt);
                    }}
                    className="hover:bg-cell-hover flex w-full items-center gap-3 px-4 py-3 text-left transition-colors"
                  >
                    <span className="bg-sys-blue/15 text-sys-blue flex h-8 w-8 shrink-0 items-center justify-center rounded-full">
                      <Icon className="h-4 w-4" />
                    </span>
                    <span className="min-w-0">
                      <span className="text-label text-body lg:text-subhead block">{q.title}</span>
                      <span className="text-label-2 text-footnote block truncate">{q.prompt}</span>
                    </span>
                  </button>
                );
              })}
            </div>
          </div>
        )}

        {messages.map((msg) => (
          <div
            key={msg.id}
            className={cx('flex flex-col', msg.role === 'user' ? 'items-end' : 'items-start')}
          >
            {msg.role === 'user' ? (
              <div className="bg-sys-blue-fill max-w-[85%] rounded-[20px] rounded-br-[6px] px-4 py-2.5 text-[15px] leading-snug [overflow-wrap:anywhere] whitespace-pre-wrap text-white">
                {msg.content}
              </div>
            ) : (
              <div className="w-full space-y-3">
                {msg.engine && (
                  <div className="text-label-2 flex flex-wrap items-center gap-2 text-[12px]">
                    <span className="bg-fill-3 text-label-2 inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 font-medium">
                      {msg.engine === 'Claude Code' ||
                      msg.engine === 'Gemini CLI' ||
                      msg.engine === 'Codex' ||
                      msg.engine === 'Antigravity' ? (
                        <Globe className="text-sys-purple h-3 w-3" />
                      ) : msg.engine.startsWith('Privé') ? (
                        <Lock className="text-sys-orange h-3 w-3" />
                      ) : msg.engine.includes('PC') ? (
                        <Monitor className="text-sys-indigo h-3 w-3" />
                      ) : (
                        <Cpu className="text-sys-green h-3 w-3" />
                      )}
                      {msg.engine}
                    </span>
                    {msg.model && (
                      <span className="min-w-0 font-mono text-[11px] [overflow-wrap:anywhere]">
                        {msg.model}
                      </span>
                    )}
                    {msg.tokens_per_s ? <span>{msg.tokens_per_s} tok/s</span> : null}
                    {/* 0 ms (réponse du routeur) : rien, et surtout pas un « 0 » affiché seul. */}
                    {msg.duration_ms ? <span>{(msg.duration_ms / 1000).toFixed(1)} s</span> : null}
                  </div>
                )}

                {msg.fallback && (
                  <div className="text-footnote text-label-2 bg-fill-3 rounded-[12px] px-3 py-2">
                    <p>
                      {msg.fallback.from === msg.fallback.to
                        ? 'Étape relancée sur '
                        : 'Réponse reprise par '}
                      <span className="text-label">{msg.fallback.to}</span>
                      {msg.fallback.from && msg.fallback.from !== msg.fallback.to
                        ? ` : ${msg.fallback.from} n’a pas pu finir`
                        : ''}
                      {msg.fallback.reason ? ` (${msg.fallback.reason})` : ''}.
                    </p>
                    {msg.fallback.partial.trim() && (
                      <details className="mt-1">
                        <summary className="cursor-pointer">Début abandonné</summary>
                        <p className="mt-1 whitespace-pre-wrap opacity-80">
                          {msg.fallback.partial}
                        </p>
                      </details>
                    )}
                  </div>
                )}

                {msg.tools && msg.tools.length > 0 && (
                  <div className="space-y-1.5">
                    {msg.tools
                      // Avec un récit détaillé, la ligne de progression de l'IA de code fait doublon.
                      .filter((t) => !(msg.agent?.length && AGENT_PROGRESS.has(t.name)))
                      .map((t) => (
                        <ToolCard key={t.id} tool={t} />
                      ))}
                  </div>
                )}

                {msg.agent && (
                  <AgentTimeline
                    events={msg.agent}
                    answer={msg.content}
                    live={isLive(msg)}
                    onAnswer={answerQuestion(activeCid, msg.engine)}
                    limitCard={msg.id === limitMsgId ? limitCard : null}
                  />
                )}

                {!msg.content &&
                  !msg.tools?.length &&
                  !msg.agent?.length &&
                  !msg.status &&
                  streamingHere &&
                  msg.id === messages[messages.length - 1]?.id && (
                    <p role="status" className="text-label-2 text-subhead flex items-center gap-2">
                      <Loader2 className="text-sys-blue h-4 w-4 animate-spin" aria-hidden />
                      Nova réfléchit…
                    </p>
                  )}

                {msg.content && (
                  <div className="text-label [&_:is(h1,h2,h3,h4)]:text-label [&_a]:text-sys-blue [&_code]:bg-fill-3 max-w-none text-[15px] leading-relaxed [overflow-wrap:anywhere] lg:text-[14.5px] [&_:is(h1,h2,h3,h4)]:mt-5 [&_:is(h1,h2,h3,h4)]:mb-1.5 [&_:is(h1,h2,h3,h4)]:font-semibold [&_:is(h1,h2,h3,h4):first-child]:mt-0 [&_:is(h3,h4)]:text-[16px] [&_code]:rounded-md [&_code]:px-1 [&_h1]:text-[20px] [&_h2]:text-[18px] [&_li_ol]:pl-5 [&_li_ul]:pl-5 [&_strong]:text-white">
                    <Streamdown rehypePlugins={chatRehypePlugins}>{msg.content}</Streamdown>
                  </div>
                )}

                {msg.agent && <AgentTodos events={msg.agent} live={isLive(msg)} />}

                {/* Modes Privé et PC GPU, PC en veille : rien n'est parti ailleurs, on propose de le réveiller. */}
                {msg.offerWake && desk?.configured && !desk.online && (
                  <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                    {desk.waking ? (
                      <span
                        role="status"
                        className="text-label-2 text-footnote flex items-center gap-2"
                      >
                        <Loader2 className="text-sys-blue h-4 w-4 animate-spin" aria-hidden />
                        Réveil de {desk.label} en cours
                        {desk.wake_progress ? ` (${desk.wake_progress} %)` : ''}
                      </span>
                    ) : (
                      <button
                        type="button"
                        onClick={() => void setDesktopPower(true)}
                        disabled={busyService === 'desktop'}
                        className="bg-fill-3 text-sys-blue hit-44 relative inline-flex min-h-8 items-center gap-1.5 rounded-full px-3 py-1 text-[13px] font-medium disabled:opacity-50"
                      >
                        <Monitor className="h-3.5 w-3.5" aria-hidden />
                        Réveiller {desk.label}
                      </button>
                    )}
                  </div>
                )}

                {msg.status && (
                  <div
                    className={cx(
                      'text-footnote flex flex-wrap items-center gap-x-3 gap-y-1',
                      msg.status === 'error' ? 'text-sys-red' : 'text-label-2'
                    )}
                  >
                    <span>
                      {msg.status === 'error'
                        ? `Réponse impossible : ${msg.errorText ?? 'erreur'}`
                        : msg.status === 'stopped'
                          ? 'Réponse arrêtée'
                          : activeRunning
                            ? 'Connexion perdue : Nova continue, sa réponse s’affichera ici'
                            : 'Réponse interrompue (connexion perdue)'}
                    </span>
                    {msg.status === 'error' && msg.retryText && !streaming && (
                      <button
                        type="button"
                        onClick={() => {
                          const retry = msg.retryText!;
                          // La paire en échec laisse la place au nouvel envoi.
                          setMessages((prev) => {
                            const i = prev.findIndex((m) => m.id === msg.id);
                            return i > 0 ? [...prev.slice(0, i - 1), ...prev.slice(i + 1)] : prev;
                          });
                          if (input === retry) setInput('');
                          void sendMessage(retry);
                        }}
                        className="text-sys-blue hit-44 relative font-semibold"
                      >
                        Réessayer
                      </button>
                    )}
                  </div>
                )}
              </div>
            )}
          </div>
        ))}
      </div>
    </div>
  );
}
