'use client';

// Zone de saisie du Chat : message, pièces jointes, dictée, choix du cerveau et des permissions.
import { useEffect, useRef, useState } from 'react';
import { ArrowUp, ChevronDown, type LucideIcon, Square } from 'lucide-react';
import { ActivityBar } from './ActivityBar';
import type { Activity } from './ActivityBar';
import { DictateButton } from './DictateButton';
import { join } from './live';
import type { Profile } from './profile';
import { MODE_OPTIONS, PERM_OPTIONS } from './studioOptions';
import type { View } from './studioOptions';
import type { ConfirmRequest, Mode, PermissionMode } from './types';
import { GlassMenu, MenuItem, MenuLabel, cx } from './ui';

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
  endTalk,
  geminiOn,
  input,
  limitCard,
  limitMsgId,
  mode,
  modeOpt,
  pendingConfirm,
  permMode,
  permOpt,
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
  endTalk: (why?: string | undefined) => void;
  geminiOn: boolean;
  input: string;
  limitCard: React.JSX.Element | null;
  limitMsgId: string | null;
  mode: Mode;
  modeOpt: {
    id: Mode;
    label: string;
    hint: string;
    icon: LucideIcon;
  };
  pendingConfirm: ConfirmRequest;
  permMode: PermissionMode;
  permOpt: {
    id: PermissionMode;
    label: string;
    desc: string;
    icon: LucideIcon;
    tone: string;
  };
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
  const before = useRef<string | null>(null);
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
        'px-3 pb-[calc(env(safe-area-inset-bottom)+5.5rem)] lg:px-8 lg:pb-5',
        view !== 'chat' && 'hidden'
      )}
    >
      <div className="mx-auto max-w-3xl">
        {!limitMsgId && limitCard}
        {continueWith && (
          <div className="glass-thin text-footnote text-label-2 mb-2 flex w-fit max-w-full flex-wrap items-center gap-x-2 gap-y-1 rounded-[14px] px-3 py-1.5">
            <span>Cette conversation est avec {continueWith.label}.</span>
            <button
              type="button"
              onClick={() => void changeMode(continueWith.mode)}
              className="text-sys-blue hit-44 relative font-medium"
            >
              Continuer avec {continueWith.label}
            </button>
          </div>
        )}
        <ActivityBar
          activity={activeCid ? activity[activeCid] : undefined}
          waitingConfirm={Boolean(pendingConfirm)}
        />
        {talk && (
          <div
            role="status"
            className="glass-thin text-footnote text-label-2 mb-2 flex items-center gap-3 rounded-[14px] px-3 py-2"
          >
            <span
              aria-hidden
              className={cx(
                'h-2 w-2 shrink-0 rounded-full motion-safe:animate-pulse',
                talk === 'listening'
                  ? 'bg-sys-red'
                  : talk === 'speaking'
                    ? 'bg-sys-green'
                    : 'bg-sys-blue'
              )}
            />
            <span className="min-w-0 flex-1">
              <span className="text-label font-medium">Conversation vocale</span> ·{' '}
              {talk === 'listening'
                ? 'je t’écoute, le message part quand tu te tais'
                : talk === 'thinking'
                  ? 'Nova réfléchit'
                  : 'Nova te répond'}
            </span>
            <button
              type="button"
              onClick={() => endTalk()}
              className="text-sys-blue hit-44 relative shrink-0 font-semibold"
            >
              Terminer
            </button>
          </div>
        )}
        <div className="glass rounded-[26px] p-2 transition-shadow focus-within:shadow-[0_0_0_2px_rgb(10_132_255/0.5),0_12px_40px_-12px_rgb(0_0_0/0.55)]">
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
            placeholder={dictating ? 'Je t’écoute…' : "Demande n'importe quoi à Nova…"}
            className="placeholder:text-label-3 max-h-44 w-full resize-none bg-transparent px-3 pt-2 pb-1 text-[16px] outline-none lg:text-[15px]"
          />
          <div className="flex items-center gap-1.5 px-1 pt-1">
            <GlassMenu
              side="top"
              trigger={(open, toggle) => (
                <button
                  type="button"
                  onClick={toggle}
                  aria-expanded={open}
                  aria-haspopup="menu"
                  aria-label={`Cerveau : ${modeOpt.label}`}
                  className="bg-fill-3 text-label-2 hover:text-label hit-44 relative flex h-8 items-center gap-1.5 rounded-full px-3 text-[13px] font-medium transition-colors"
                >
                  <modeOpt.icon
                    className={cx(
                      'h-3.5 w-3.5',
                      modeOpt.id === 'prive' ? 'text-sys-orange' : 'text-sys-blue'
                    )}
                  />
                  {modeOpt.label}
                  <ChevronDown className="h-3.5 w-3.5 opacity-60" />
                </button>
              )}
            >
              {(close) => (
                <>
                  <MenuLabel>Cerveau</MenuLabel>
                  {MODE_OPTIONS.filter(
                    (o) =>
                      (o.id !== 'gemini' || geminiOn) &&
                      (o.id !== 'codex' || codexOn) &&
                      (o.id !== 'antigravity' || antigravityOn) &&
                      (o.id !== 'pc_fixe' || profile.desktop_enabled || !profile.known) &&
                      (o.id !== 'prive' || privateOn)
                  ).map((o) => (
                    <MenuItem
                      key={o.id}
                      icon={o.icon}
                      tone={o.id === 'prive' ? 'text-sys-orange' : undefined}
                      label={o.label}
                      hint={o.hint}
                      checked={mode === o.id}
                      onClick={() => {
                        void changeMode(o.id);
                        close();
                      }}
                    />
                  ))}
                </>
              )}
            </GlassMenu>

            <GlassMenu
              side="top"
              trigger={(open, toggle) => (
                <button
                  type="button"
                  onClick={toggle}
                  aria-expanded={open}
                  aria-haspopup="menu"
                  aria-label={`Permissions : ${permOpt.label}`}
                  className="bg-fill-3 text-label-2 hover:text-label hit-44 relative flex h-8 items-center gap-1.5 rounded-full px-3 text-[13px] font-medium transition-colors"
                >
                  <permOpt.icon className={cx('h-3.5 w-3.5', permOpt.tone)} />
                  <span className="hidden sm:inline">{permOpt.label}</span>
                  <ChevronDown className="h-3.5 w-3.5 opacity-60" />
                </button>
              )}
            >
              {(close) => (
                <>
                  <MenuLabel>Permissions</MenuLabel>
                  {PERM_OPTIONS.map((o) => (
                    <MenuItem
                      key={o.id}
                      icon={o.icon}
                      tone={o.tone}
                      label={o.label}
                      hint={o.desc}
                      checked={permMode === o.id}
                      onClick={() => {
                        void changePermission(o.id);
                        if (o.id !== 'unrestricted') close();
                      }}
                    />
                  ))}
                  {permMode === 'unrestricted' && (
                    <button
                      type="button"
                      role="menuitemcheckbox"
                      aria-checked={confirmCritical}
                      onClick={() => void changePermission(undefined, !confirmCritical)}
                      className="border-separator mt-1 flex w-full items-center gap-3 rounded-b-[12px] border-t px-2.5 pt-2.5 pb-2 text-left hover:bg-white/[0.08]"
                    >
                      <span className="min-w-0 flex-1">
                        <span className="text-label text-footnote block font-medium">
                          Garde-fou
                        </span>
                        <span className="text-label-2 text-caption block">
                          Confirmer quand même mails, publications et suppressions
                        </span>
                      </span>
                      <span
                        aria-hidden
                        className={cx(
                          'relative h-[24px] w-[42px] shrink-0 rounded-full transition-colors',
                          confirmCritical ? 'bg-sys-green' : 'bg-fill'
                        )}
                      >
                        <span
                          className={cx(
                            'absolute top-[2px] left-[2px] h-5 w-5 rounded-full bg-white transition-transform',
                            confirmCritical && 'translate-x-[18px]'
                          )}
                        />
                      </span>
                    </button>
                  )}
                </>
              )}
            </GlassMenu>

            <span className="flex-1" />
            <DictateButton
              disabled={streaming}
              autoStart={dictateNow}
              onAutoStart={() => setDictateNow(false)}
              handsFree={talk !== null}
              cancelKey={talkCancel}
              onNothing={() => endTalk('Conversation vocale terminée')}
              stopKey={stopKey}
              onBusy={(busy) => {
                setDictating(busy);
                // Rien d'entendu ou dictée ratée : rien ne part.
                if (!busy) sendAfter.current = false;
              }}
              onLive={(t) => {
                if (t !== null) write(t, false);
                else if (before.current !== null) {
                  setInput(before.current);
                  before.current = null;
                }
              }}
              onText={(t, sure) => {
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
            {streamingHere ? (
              <button
                onClick={() => {
                  // Le serveur arrête le tour (une session de ticket ne s'arrête plus seule
                  // quand la connexion se coupe), puis on lâche le flux.
                  const target = streamCidRef.current;
                  if (target) void stopConversation(target);
                  stoppingRef.current = true;
                  abortRef.current?.abort();
                }}
                className="bg-sys-red/20 text-sys-red hit-44 relative flex h-9 w-9 shrink-0 items-center justify-center rounded-full"
                title="Arrêter"
                aria-label="Arrêter"
              >
                <Square className="h-3.5 w-3.5 fill-current" />
              </button>
            ) : (
              <button
                onClick={send}
                disabled={(!input.trim() && !dictating) || streaming}
                className="btn-tint hit-44 relative flex h-9 w-9 shrink-0 items-center justify-center rounded-full"
                title={
                  streaming
                    ? 'Une réponse s’écrit dans une autre conversation : envoi possible à sa fin'
                    : 'Envoyer'
                }
                aria-label="Envoyer"
              >
                <ArrowUp className="h-4.5 w-4.5" strokeWidth={2.5} />
              </button>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
