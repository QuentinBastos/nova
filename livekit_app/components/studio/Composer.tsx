'use client';

// Zone de saisie du Chat : message, pièces jointes, dictée, choix du cerveau et des permissions.
import { useEffect, useRef, useState } from 'react';
import { ArrowUp, Globe, Square } from 'lucide-react';
import { ActivityBar } from './ActivityBar';
import type { Activity } from './ActivityBar';
import { DictateButton } from './DictateButton';
import { EngineControl } from './EngineControl';
import { join } from './live';
import type { Profile } from './profile';
import type { View } from './studioOptions';
import type { ConfirmRequest, Mode, PermissionMode } from './types';
import { cx } from './ui';

export function Composer({
  abortRef,
  activeCid,
  activity,
  antigravityOn,
  changeMode,
  changePermission,
  codexOn,
  confirmCritical,
  continueWith,
  dictateNow,
  dictationBase: before,
  endTalk,
  geminiOn,
  input,
  limitCard,
  limitMsgId,
  mode,
  pendingConfirm,
  permMode,
  privateOn,
  profile,
  sendMessage,
  setDictateNow,
  setInput,
  stopConversation,
  stoppingRef,
  streamCidRef,
  streaming,
  streamingHere,
  talk,
  talkCancel,
  talkRef,
  talkTurn,
  textareaRef,
  view,
}: {
  abortRef: React.RefObject<AbortController | null>;
  activeCid: string | null;
  activity: Record<string, Activity>;
  antigravityOn: boolean;
  changeMode: (next: Mode) => Promise<void>;
  changePermission: (
    nextPerm?: PermissionMode | undefined,
    nextCritical?: boolean | undefined
  ) => Promise<void>;
  codexOn: boolean;
  confirmCritical: boolean;
  continueWith: { mode: Mode; label: string } | null;
  dictateNow: boolean;
  /** Ce qui était dans le champ avant la dictée en cours, null sinon. */
  dictationBase: React.RefObject<string | null>;
  endTalk: (why?: string | undefined) => void;
  geminiOn: boolean;
  input: string;
  limitCard: React.JSX.Element | null;
  limitMsgId: string | null;
  mode: Mode;
  pendingConfirm: ConfirmRequest;
  permMode: PermissionMode;
  privateOn: boolean;
  profile: Profile;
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
  setDictateNow: React.Dispatch<React.SetStateAction<boolean>>;
  setInput: React.Dispatch<React.SetStateAction<string>>;
  stopConversation: (cid: string) => Promise<void>;
  stoppingRef: React.RefObject<boolean>;
  streamCidRef: React.RefObject<string | null>;
  streaming: boolean;
  streamingHere: boolean;
  talk: 'listening' | 'thinking' | 'speaking' | null;
  talkCancel: number;
  talkRef: React.RefObject<boolean>;
  talkTurn: (said: string) => Promise<void>;
  textareaRef: React.RefObject<HTMLTextAreaElement | null>;
  view: View;
}) {
  // Dictée : le texte s'écrit en direct à la suite de ce qui était déjà dans le champ (`before`), puis le texte final
  // le remplace.
  const [dictating, setDictating] = useState(false);
  const [stopKey, setStopKey] = useState(0);
  // Quelque chose à envoyer : le bouton Envoyer apparaît, celui du cerveau se réduit à son icône (téléphone).
  const writing = Boolean(input.trim()) || dictating;
  // Nova travaille dans cette conversation : ce qu'on écrit lui est ajouté en route.
  const adding = streamingHere || Boolean(activeCid && activity[activeCid]);
  // Conversation vocale : les mots entendus se lisent à la place de la consigne.
  const [heard, setHeard] = useState('');
  // Dictée lancée sur un champ vide : le micro garde sa place tout à droite, et Envoyer se met à sa gauche. Sinon
  // Envoyer apparaissait sous le doigt, et le second appui envoyait le message au lieu d'arrêter la dictée.
  const [micLast, setMicLast] = useState(false);
  // La réponse vient de finir : le micro prend la place d'Arrêter, un appui un peu tardif ne l'ouvre pas.
  const [justEnded, setJustEnded] = useState(false);
  const wasStreaming = useRef(false);
  useEffect(() => {
    const ended = wasStreaming.current && !streamingHere;
    wasStreaming.current = streamingHere;
    if (!ended) return;
    setJustEnded(true);
    const timer = window.setTimeout(() => setJustEnded(false), 600);
    return () => window.clearTimeout(timer);
  }, [streamingHere]);
  /** Rend le focus au champ quand un bouton touché va disparaître ; pas au doigt, où cela ouvrirait le clavier. */
  const focusField = () => {
    if (!window.matchMedia('(pointer: coarse)').matches) textareaRef.current?.focus();
  };
  const wasTalking = useRef(false);
  useEffect(() => {
    if (wasTalking.current && !talk && document.activeElement === document.body && view === 'chat')
      focusField();
    wasTalking.current = talk !== null;
  }, [talk]); // eslint-disable-line react-hooks/exhaustive-deps
  const write = (heard: string, final: boolean) => {
    const start = before.current ?? input;
    before.current = final ? null : start;
    const text = join(start, heard);
    setInput(text);
    return text;
  };
  // « Envoyer » pendant la dictée : elle s'arrête, le texte final arrive, puis le message part.
  const sendAfter = useRef(false);
  const [toSend, setToSend] = useState<string | null>(null);
  useEffect(() => {
    if (toSend === null || input !== toSend) return;
    setToSend(null);
    void sendMessage();
  }, [toSend, input]); // eslint-disable-line react-hooks/exhaustive-deps
  const send = () => {
    if (!dictating || talk) {
      void sendMessage();
      return;
    }
    sendAfter.current = true;
    setStopKey((k) => k + 1);
  };
  // Le champ grandit jusqu'à sa hauteur maximale : ensuite, les derniers mots dictés restent visibles.
  useEffect(() => {
    if (dictating && textareaRef.current)
      textareaRef.current.scrollTop = textareaRef.current.scrollHeight;
  }, [dictating, input, textareaRef]);

  return (
    <div
      className={cx(
        'px-4 pb-[calc(env(safe-area-inset-bottom)+4.75rem)] lg:px-8 lg:pb-5',
        view !== 'chat' && 'hidden'
      )}
    >
      <div className="mx-auto max-w-3xl">
        {!limitMsgId && limitCard}
        {continueWith && !pendingConfirm && !(activeCid && activity[activeCid]) && (
          <button
            type="button"
            onClick={() => void changeMode(continueWith.mode)}
            className="glass glass-press text-label text-footnote hit-44 relative mb-2.5 flex h-[34px] items-center gap-1.5 rounded-full px-3 font-medium"
          >
            <Globe className="h-[15px] w-[15px]" aria-hidden />
            Continuer avec {continueWith.label}
          </button>
        )}
        <div className="glass rounded-[26px] transition-[border-color] focus-within:border-white/25">
          <ActivityBar
            activity={activeCid ? activity[activeCid] : undefined}
            waitingConfirm={Boolean(pendingConfirm)}
          />
          {talk && (
            <div className="flex items-center gap-3 py-2.5 pr-2 pl-5">
              <div className="min-w-0 flex-1">
                <p role="status" className="text-label text-callout">
                  <span className="sr-only">Conversation vocale : </span>
                  {talk === 'listening'
                    ? 'Je t’écoute'
                    : talk === 'thinking'
                      ? 'Nova réfléchit'
                      : 'Nova te répond'}
                </p>
                {/* Hors de la zone annoncée : un lecteur d'écran relirait les mots pendant que le micro écoute. */}
                {talk === 'listening' && (
                  <p className="text-label-2 text-footnote line-clamp-3">
                    {heard || 'Le message part quand tu te tais'}
                  </p>
                )}
              </div>
              {/* Au téléphone, le bouton central de la barre du bas arrête la conversation. */}
              <button
                type="button"
                onClick={() => endTalk()}
                className="bg-fill-2 text-label text-footnote hit-44 relative hidden h-9 shrink-0 items-center rounded-full px-3.5 font-medium lg:flex"
              >
                Terminer
              </button>
            </div>
          )}
          {/* Pendant la conversation vocale, la rangée est cachée mais reste montée : c'est sa dictée qui écoute. */}
          <div className={cx('items-end gap-1 p-1.5', talk ? 'hidden' : 'flex')}>
            <EngineControl
              compact={writing}
              mode={mode}
              permMode={permMode}
              confirmCritical={confirmCritical}
              available={(m) =>
                (m !== 'gemini' || geminiOn) &&
                (m !== 'codex' || codexOn) &&
                (m !== 'antigravity' || antigravityOn) &&
                (m !== 'pc_fixe' || profile.desktop_enabled || !profile.known) &&
                (m !== 'prive' || privateOn)
              }
              changeMode={changeMode}
              changePermission={changePermission}
            />
            <textarea
              ref={textareaRef}
              aria-label="Message à Nova"
              rows={1}
              value={input}
              readOnly={dictating}
              onChange={(e) => {
                setInput(e.target.value);
              }}
              onKeyDown={(e) => {
                // Entrée qui valide un caractère composé (accents de macOS, japonais, chinois) : pas un envoi.
                // Sur un écran tactile, Entrée va à la ligne ; on envoie avec le bouton.
                if (e.nativeEvent.isComposing || e.keyCode === 229) return;
                if (
                  e.key === 'Enter' &&
                  !e.shiftKey &&
                  !window.matchMedia('(pointer: coarse)').matches
                ) {
                  e.preventDefault();
                  send();
                }
              }}
              placeholder={
                dictating ? 'Je t’écoute…' : adding ? 'Ajoute un message…' : 'Demande à Nova…'
              }
              className="placeholder:text-label-3 max-h-44 min-w-0 flex-1 resize-none bg-transparent px-1.5 py-2 text-[16px] leading-[22px] outline-none placeholder:whitespace-nowrap lg:py-[7px] lg:text-[15px]"
            />
            <span className={cx('flex shrink-0', dictating && micLast && 'order-1')}>
              <DictateButton
                disabled={!dictating && ((streaming && (!adding || talk !== null)) || justEnded)}
                autoStart={dictateNow}
                onAutoStart={() => setDictateNow(false)}
                handsFree={talk !== null}
                cancelKey={talkCancel}
                onNothing={() => endTalk('Conversation vocale terminée')}
                onFail={() => endTalk()}
                stopKey={stopKey}
                onBusy={(busy) => {
                  if (busy && !dictating) setMicLast(!input.trim());
                  setDictating(busy);
                  // Rien d'entendu ou dictée ratée : rien ne part.
                  if (!busy) sendAfter.current = false;
                }}
                onLive={(t) => {
                  setHeard(t ?? '');
                  if (t !== null) write(t, false);
                  else if (before.current !== null) {
                    setInput(before.current);
                    before.current = null;
                  }
                }}
                onText={(t, sure) => {
                  setHeard('');
                  if (talkRef.current) {
                    if (before.current !== null) setInput(before.current);
                    before.current = null;
                    void talkTurn(t);
                    return;
                  }
                  const text = write(t, true);
                  if (sendAfter.current && sure) setToSend(text);
                  else requestAnimationFrame(() => textareaRef.current?.focus());
                }}
              />
            </span>
            {writing && (
              <button
                onClick={() => {
                  send();
                  focusField();
                }}
                disabled={streaming && !adding}
                className="btn-tint hit-44 relative flex h-[38px] w-[38px] shrink-0 items-center justify-center rounded-full lg:h-9 lg:w-9"
                title={
                  adding
                    ? 'Envoyer : Nova en tiendra compte en route'
                    : streaming
                      ? 'Une réponse s’écrit dans une autre conversation : envoi possible à sa fin'
                      : 'Envoyer'
                }
                aria-label="Envoyer"
              >
                <ArrowUp className="h-4.5 w-4.5" strokeWidth={2.5} />
              </button>
            )}
            {streamingHere && (
              <button
                onClick={() => {
                  // Le serveur arrête le tour (une session de ticket ne s'arrête plus seule
                  // quand la connexion se coupe), puis on lâche le flux.
                  const target = streamCidRef.current;
                  if (target) void stopConversation(target);
                  stoppingRef.current = true;
                  abortRef.current?.abort();
                  focusField();
                }}
                className="bg-sys-red/20 text-sys-red hit-44 relative order-2 flex h-[38px] w-[38px] shrink-0 items-center justify-center rounded-full lg:h-9 lg:w-9"
                title="Arrêter"
                aria-label="Arrêter"
              >
                <Square className="h-3.5 w-3.5 fill-current" />
              </button>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
