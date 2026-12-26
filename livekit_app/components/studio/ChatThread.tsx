'use client';

// Fil de la conversation : messages, récit des agents, outils, questions, limite d'une IA, accueil et raccourcis.
import { useEffect, useRef, useState } from 'react';
import { ChevronRight, Globe, Loader2, Monitor } from 'lucide-react';
import { Streamdown } from 'streamdown';
import { AgentTodos } from './AgentTrace';
import type { AnswerQuestion } from './AgentTrace';
import { AnswerHead } from './AnswerHead';
import { LocalModelCard } from './LocalModelCard';
import type { DesktopNode } from './desktopNode';
import { chatRehypePlugins } from './safeMarkdown';
import { QUICK_PROMPTS } from './studioOptions';
import { type ChatMessage, type Mode, SUMMARY, type StatusPayload, isSummary } from './types';
import { cx } from './ui';

/** Endroit où la conversation a été résumée : avant, Nova ne relit plus que ce résumé. */
function SummaryMark({ msg }: { msg: ChatMessage }) {
  const [open, setOpen] = useState(false);
  const mine = msg.engine === SUMMARY;
  const line = <span aria-hidden className="bg-separator h-px flex-1" />;
  return (
    <div role="group" aria-label="Conversation résumée" className="space-y-3">
      <div className="text-label-2 text-footnote flex items-center gap-3">
        {line}
        {mine ? (
          <button
            type="button"
            onClick={() => setOpen((o) => !o)}
            aria-expanded={open}
            className="hover:text-label hit-44 relative flex items-center gap-1.5"
          >
            Conversation résumée
            <ChevronRight
              className={cx('h-3.5 w-3.5 transition-transform', open && 'rotate-90')}
              aria-hidden
            />
          </button>
        ) : (
          <span>Session de Claude Code résumée</span>
        )}
        {line}
      </div>
      {open && (
        <div className="cell rounded-card text-label text-subhead px-4 py-3 [overflow-wrap:anywhere] [&_:is(h1,h2,h3,h4)]:mt-3 [&_:is(h1,h2,h3,h4)]:text-[15px] [&_:is(h1,h2,h3,h4)]:font-semibold">
          <Streamdown rehypePlugins={chatRehypePlugins}>{msg.content}</Streamdown>
        </div>
      )}
    </div>
  );
}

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
  scrollRef,
  sendMessage,
  setDesktopPower,
  setInput,
  setMessages,
  status,
  streamingHere,
  talking,
  textareaRef,
  added,
  readLater,
  takeBack,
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
          again?: boolean | undefined;
        }
      | undefined
  ) => Promise<string>;
  setDesktopPower: (turnOn: boolean) => Promise<void>;
  setInput: React.Dispatch<React.SetStateAction<string>>;
  setMessages: React.Dispatch<React.SetStateAction<ChatMessage[]>>;
  status: StatusPayload | null;
  streamingHere: boolean;
  /** Conversation vocale en cours : l'écran vide ne propose plus rien, Nova écoute. */
  talking: boolean;
  textareaRef: React.RefObject<HTMLTextAreaElement | null>;
  /** Messages envoyés pendant que Nova travaille, pas encore lus. */
  added: { id: string; text: string }[];
  /** IA de code qui ne les lira qu'à la fin de sa tâche (sinon : entre deux étapes). */
  readLater?: string;
  takeBack: (id: string) => void;
}) {
  // Fin d'une réponse, dite aux lecteurs d'écran (le fil lui-même ne s'annonce pas : il serait lu mot à mot).
  const [said, setSaid] = useState('');
  const before = useRef({ streaming: false, cid: activeCid });
  // Connexion perdue : Nova continue sans nous, sa réponse s'annoncera en arrivant.
  const waiting = useRef(false);
  const last = messages[messages.length - 1];
  useEffect(() => {
    const was = before.current;
    before.current = { streaming: streamingHere, cid: activeCid };
    if (streamingHere || was.cid !== activeCid) {
      waiting.current = false;
      setSaid('');
    } else if (waiting.current && last?.role === 'assistant' && !last.status) {
      waiting.current = false;
      setSaid('Nova a répondu');
    } else if (was.streaming && last?.role === 'assistant') {
      waiting.current = last.status === 'interrupted';
      setSaid(
        last.status === 'error'
          ? 'La réponse a échoué'
          : last.status === 'stopped'
            ? 'Réponse arrêtée'
            : last.status === 'interrupted'
              ? activeRunning
                ? 'Connexion perdue, Nova continue'
                : 'Réponse interrompue'
              : 'Nova a répondu'
      );
    }
  }, [streamingHere, activeCid, activeRunning, last]);
  // « Demander à Claude » : sous la dernière réponse seulement.
  const canAskClaude = (msg: ChatMessage) =>
    Boolean(msg.offerClaude && msg === last && !streamingHere && !activeRunning);
  return (
    <div
      ref={scrollRef}
      onScroll={onChatScroll}
      className="relative flex flex-1 flex-col overflow-y-auto px-4 pt-4 pb-4 lg:px-8 lg:pt-10"
    >
      {messages.length > 0 && <h1 className="sr-only">Conversation</h1>}
      <p role="status" className="sr-only">
        {said}
      </p>
      <div
        role="log"
        aria-live="off"
        aria-label="Conversation"
        className={cx(
          'mx-auto w-full max-w-3xl space-y-7',
          messages.length === 0 && 'flex flex-1 flex-col'
        )}
      >
        {messages.length === 0 && (
          <>
            <div className="flex flex-1 flex-col items-center justify-center gap-5 py-6 text-center">
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img src="/icons/nova-mark.svg" alt="" className="h-14 w-14" />
              {!talking && (
                <h1 className="text-label text-title1 font-bold tracking-tight">
                  Que veux-tu que je fasse ?
                </h1>
              )}
            </div>
            {localModelMissing && status && (
              <LocalModelCard
                model={status.nodes.mac.model}
                embedModel={status.nodes.mac.embed_model}
                chatMissing={!status.nodes.mac.model_installed}
                embedMissing={status.nodes.mac.embed_installed === false}
              />
            )}
            {/* Des idées sous le pouce : une rangée qui défile au téléphone, plusieurs lignes sur grand écran. */}
            {!talking && (
              <div
                role="group"
                aria-label="Raccourcis"
                className="-mx-4 flex shrink-0 scrollbar-none gap-2 overflow-x-auto px-4 lg:mx-0 lg:flex-wrap lg:justify-center lg:px-0"
              >
                {QUICK_PROMPTS.map(({ icon: Icon, title, prompt }) => (
                  <button
                    key={title}
                    type="button"
                    title={prompt}
                    onClick={() => {
                      // Raccourci à compléter (« …le sujet : ») : il attend dans le champ, pas envoyé vide.
                      if (prompt.trimEnd().endsWith(':')) {
                        setInput(prompt);
                        requestAnimationFrame(() => textareaRef.current?.focus());
                      } else void sendMessage(prompt);
                    }}
                    className="glass glass-press text-label text-subhead lg:text-footnote hit-44 relative flex h-11 shrink-0 items-center gap-2 rounded-full px-4 font-medium whitespace-nowrap lg:h-9 lg:px-3.5"
                  >
                    <Icon className="h-4 w-4" aria-hidden />
                    {title}
                  </button>
                ))}
              </div>
            )}
          </>
        )}

        {messages.map((msg) =>
          isSummary(msg) ? (
            <SummaryMark key={msg.id} msg={msg} />
          ) : (
            <div
              key={msg.id}
              className={cx('flex flex-col', msg.role === 'user' ? 'items-end' : 'items-start')}
            >
              <span className="sr-only select-none">
                {msg.role === 'user' ? 'Toi :' : 'Nova :'}
              </span>
              {msg.role === 'user' ? (
                <div className="bg-sys-blue-fill max-w-[85%] rounded-[20px] rounded-br-[6px] px-4 py-2.5 text-[16px] leading-[22px] text-pretty [overflow-wrap:anywhere] whitespace-pre-wrap text-white lg:text-[15px]">
                  {msg.content}
                </div>
              ) : (
                <div className="w-full space-y-3">
                  <AnswerHead
                    msg={msg}
                    live={isLive(msg)}
                    onAnswer={answerQuestion(activeCid, msg.engine)}
                    limitCard={msg.id === limitMsgId ? limitCard : null}
                  />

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

                  {!msg.content &&
                    !msg.tools?.length &&
                    !msg.agent?.length &&
                    !msg.status &&
                    streamingHere &&
                    msg.id === messages[messages.length - 1]?.id && (
                      <p
                        role="status"
                        className="text-label-2 text-subhead flex items-center gap-2"
                      >
                        <Loader2 className="text-sys-blue h-4 w-4 animate-spin" aria-hidden />
                        Nova réfléchit…
                      </p>
                    )}

                  {msg.content && (
                    <div className="text-label [&_:is(h1,h2,h3,h4)]:text-label [&_a]:text-sys-blue [&_code]:bg-fill-3 max-w-none text-[16px] leading-[25px] [overflow-wrap:anywhere] lg:text-[15px] lg:leading-6 [&_:is(h1,h2,h3,h4)]:mt-5 [&_:is(h1,h2,h3,h4)]:mb-1.5 [&_:is(h1,h2,h3,h4)]:font-semibold [&_:is(h1,h2,h3,h4):first-child]:mt-0 [&_:is(h3,h4)]:text-[17px] [&_code]:rounded-md [&_code]:px-1 [&_h1]:text-[20px] [&_h2]:text-[18px] [&_li_ol]:pl-5 [&_li_ul]:pl-5 [&_strong]:text-white">
                      <Streamdown rehypePlugins={chatRehypePlugins}>{msg.content}</Streamdown>
                    </div>
                  )}

                  {/* Pendant le tour, la liste des tâches reste sous la réponse ; ensuite, elle rejoint le travail replié. */}
                  {msg.agent && isLive(msg) && <AgentTodos events={msg.agent} live />}

                  {/* Modes Privé et PC à GPU, PC muet : rien n'est parti ailleurs. On propose de le réveiller, ou Claude. */}
                  {((msg.offerWake && desk?.configured && !desk.online) || canAskClaude(msg)) && (
                    <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
                      {!(msg.offerWake && desk?.configured && !desk.online) ? null : desk.waking ? (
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
                      {canAskClaude(msg) && (
                        <button
                          type="button"
                          onClick={() =>
                            void sendMessage(msg.offerClaude, { mode: 'claude', again: true })
                          }
                          className="bg-fill-3 text-sys-blue hit-44 relative inline-flex min-h-8 items-center gap-1.5 rounded-full px-3 py-1 text-[13px] font-medium"
                        >
                          <Globe className="h-3.5 w-3.5" aria-hidden />
                          Demander à Claude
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
                      {msg.status === 'error' && msg.retryText && !streamingHere && (
                        <button
                          type="button"
                          onClick={() => {
                            const retry = msg.retryText!;
                            // La paire en échec laisse la place au nouvel envoi.
                            setMessages((prev) => {
                              const i = prev.findIndex((m) => m.id === msg.id);
                              // Sa question est plus haut, elle reste.
                              const from = msg.retryAgain ? i : i - 1;
                              return i > 0 ? [...prev.slice(0, from), ...prev.slice(i + 1)] : prev;
                            });
                            if (input === retry) setInput('');
                            void sendMessage(
                              retry,
                              msg.retryAgain ? { mode: 'claude', again: true } : undefined
                            );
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
          )
        )}

        {added.length > 0 && (
          <ul aria-label="Messages en attente" className="flex flex-col items-end gap-2">
            {added.map((m) => (
              <li key={m.id} className="flex max-w-[85%] flex-col items-end gap-1">
                <p className="border-separator text-label-2 line-clamp-6 rounded-[20px] rounded-br-[6px] border border-dashed px-4 py-2.5 text-[16px] leading-[22px] text-pretty [overflow-wrap:anywhere] whitespace-pre-wrap lg:text-[15px]">
                  {m.text}
                </p>
                <p className="text-label-3 text-caption flex items-center gap-2 pr-1">
                  {readLater
                    ? `Part quand ${readLater} aura fini`
                    : 'Nova le lit à la prochaine étape'}
                  <button
                    type="button"
                    onClick={() => takeBack(m.id)}
                    className="text-sys-blue hit-44 relative font-semibold"
                  >
                    Reprendre
                  </button>
                </p>
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}
