'use client';

// Zone de saisie du Chat : message, pièces jointes, dictée, choix du cerveau et des permissions.
import { useEffect, useId, useMemo, useRef, useState } from 'react';
import { ArrowUp, FolderGit2, Globe, Square } from 'lucide-react';
import { toast } from 'sonner';
import { ActivityBar } from './ActivityBar';
import type { Activity } from './ActivityBar';
import { CommandMenu, commandOptionId } from './CommandMenu';
import { DictateButton } from './DictateButton';
import { EngineControl } from './EngineControl';
import {
  type CommandId,
  type MenuRow,
  type Project,
  menuRows,
  needsChoice,
  parseCommand,
} from './commands';
import { join } from './live';
import type { Profile } from './profile';
import type { View } from './studioOptions';
import type { ConfirmRequest, Mode, PermissionMode } from './types';
import { cx } from './ui';
import type { Skills } from './useSkills';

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
  copy,
  onCopy,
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
  runCommand,
  sendMessage,
  setDictateNow,
  setInput,
  skills,
  loadSkills,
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
  /** Copie de travail ouverte de cette conversation (« /worktree »). */
  copy: { project: string; branch: string } | null;
  onCopy: () => void;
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
  /** Commande choisie ou écrite dans le champ (« /compact … »). */
  runCommand: (id: CommandId, arg: string) => void;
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
  skills: Skills | null;
  loadSkills: () => Promise<void>;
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
  // Un résumé (/compact) s'arrête comme une réponse.
  const compacting = Boolean(activeCid && activity[activeCid]?.stage === 'compact');
  const stoppable = streamingHere || compacting;
  const wasStoppable = useRef(false);
  useEffect(() => {
    const ended = wasStoppable.current && !stoppable;
    wasStoppable.current = stoppable;
    if (!ended) return;
    setJustEnded(true);
    const timer = window.setTimeout(() => setJustEnded(false), 600);
    return () => window.clearTimeout(timer);
  }, [stoppable]);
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
    // Commande finie à la voix (« /compact » puis ce qu'il faut garder) : elle se lance aussi.
    const cmd = parseCommand(input, commandState);
    if (cmd && !needsChoice(cmd)) run(cmd.id, cmd.arg);
    else void sendMessage();
  }, [toSend, input]); // eslint-disable-line react-hooks/exhaustive-deps
  // Liste des skills pas encore là : jamais lue, ou Claude la donne pour la première fois (quelques secondes).
  const listPending =
    mode !== 'claude' && mode !== 'prive' && (!skills || (skills.loading && !skills.claude.length));
  const [awaitingList, setAwaitingList] = useState<{ text: string; cid: string | null } | null>(
    null
  );
  useEffect(() => {
    if (awaitingList === null) return;
    // Texte retouché ou autre conversation ouverte entre-temps : c'est à l'utilisateur de l'envoyer.
    if (input !== awaitingList.text || activeCid !== awaitingList.cid) return setAwaitingList(null);
    const go = () => {
      setAwaitingList(null);
      setToSend(awaitingList.text);
    };
    if (!listPending) return go();
    const late = setTimeout(go, 10_000); // Nova ou Claude ne répond pas : il part comme un message ordinaire
    return () => clearTimeout(late);
  }, [awaitingList, input, activeCid, listPending]);
  /** « /pdf rapport » envoyé avant que la liste arrive : sans elle, la skill partirait comme un message ordinaire. */
  const waitForList = (text: string): boolean => {
    const name = /^\s*\/([\w.:-]+)(?:\s|$)/.exec(text)?.[1]?.toLowerCase();
    if (!name || !listPending || parseCommand(text, commandState)) return false;
    if (skills?.recipes.some((r) => r.name === name)) return false;
    if (skills)
      toast('Claude donne sa liste de skills', { description: 'Ton message part juste après.' });
    else void loadSkills();
    setAwaitingList({ text, cid: activeCid });
    return true;
  };
  // Ce cerveau existe-t-il sur cette installation ?
  const available = (m: Mode) =>
    (m !== 'gemini' || geminiOn) &&
    (m !== 'codex' || codexOn) &&
    (m !== 'antigravity' || antigravityOn) &&
    (m !== 'pc_fixe' || profile.desktop_enabled || !profile.known) &&
    (m !== 'prive' || privateOn);
  const stop = () => {
    if (!streamingHere) {
      if (activeCid) void stopConversation(activeCid);
      return;
    }
    // Le serveur arrête le tour (une session de ticket ne s'arrête plus seule quand la connexion se coupe), puis on
    // lâche le flux.
    const target = streamCidRef.current;
    if (target) void stopConversation(target);
    stoppingRef.current = true;
    abortRef.current?.abort();
  };

  // Commandes « / » : menu au-dessus du champ, tant que ce qui est écrit peut en devenir une.
  const menuId = useId();
  const [projects, setProjects] = useState<Project[] | null>(null);
  // Projets de « /worktree » : relus chaque fois qu'on commence à l'écrire.
  const wantsProject = /^\/(worktree|branch|fork)\b/i.test(input);
  useEffect(() => {
    if (!wantsProject) return;
    fetch('/backend/api/projects', { cache: 'no-store' })
      .then((r) => (r.ok ? r.json() : []))
      .then((list: Project[]) => setProjects(list))
      .catch(() => setProjects([]));
  }, [wantsProject]);
  // Recettes et skills : relues chaque fois qu'on ouvre le menu.
  const slash = input.startsWith('/');
  useEffect(() => {
    if (slash) void loadSkills();
  }, [slash, loadSkills]);
  const commandState = { mode, permission: permMode, available, busy: adding, projects, skills };
  const [picked, setPicked] = useState({ input: '', index: 0 });
  const [closedOn, setClosedOn] = useState<string | null>(null);
  // Fermé par Échap : il le reste jusqu'à ce que le champ soit vidé.
  useEffect(() => {
    if (!input) setClosedOn(null);
    // La ligne choisie ne vaut que pour cette fois : rouvert, le menu repart de la première, ou de celle cochée.
    setPicked({ input: '', index: 0 });
  }, [input]);
  const rows = useMemo(
    () => (dictating || talk || closedOn !== null ? [] : menuRows(input, commandState)),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [
      input,
      dictating,
      talk,
      closedOn,
      mode,
      permMode,
      projects,
      skills,
      adding,
      geminiOn,
      codexOn,
      antigravityOn,
      privateOn,
      profile,
    ]
  );
  const current = Math.max(
    0,
    rows.findIndex((r) => r.checked)
  );
  const index = picked.input === input ? Math.min(picked.index, rows.length - 1) : current;
  const run = (id: CommandId, arg: string) => {
    setInput('');
    if (id === 'stop') stop();
    else runCommand(id, arg);
  };
  const pick = (row: MenuRow) => {
    if (row.run) run(row.run.id, row.run.arg);
    // Déjà écrite en entier : elle part, sans demander une seconde fois Entrée.
    else if (input.trim() === row.fill.trim()) send();
    else {
      setInput(row.fill);
      textareaRef.current?.focus();
    }
  };

  const send = () => {
    const cmd = dictating || talk ? null : parseCommand(input, commandState);
    if (cmd) {
      // « /model » seul : ses choix s'affichent.
      if (needsChoice(cmd)) {
        setClosedOn(null);
        setInput(`/${cmd.id} `);
      } else run(cmd.id, cmd.arg);
      return;
    }
    if (!dictating || talk) {
      if (!talk && waitForList(input)) return;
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
      <div className="relative mx-auto max-w-3xl">
        {rows.length > 0 && (
          <CommandMenu
            id={menuId}
            rows={rows}
            index={index}
            onHover={(i) => setPicked({ input, index: i })}
            onPick={pick}
          />
        )}
        <p role="status" className="sr-only">
          {rows.length > 0 && `${rows.length} ${rows.length > 1 ? 'commandes' : 'commande'}`}
        </p>
        {!limitMsgId && limitCard}
        <div className="flex flex-wrap gap-x-2">
          {copy && (
            <button
              type="button"
              onClick={onCopy}
              title={`Branche ${copy.branch}`}
              aria-label={`Copie de travail de ${copy.project} : la voir`}
              className="glass glass-press text-label text-footnote hit-44 relative mb-2.5 flex h-[34px] max-w-full items-center gap-1.5 rounded-full px-3 font-medium"
            >
              <FolderGit2 className="h-[15px] w-[15px] shrink-0" aria-hidden />
              <span className="truncate">Copie de {copy.project}</span>
            </button>
          )}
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
        </div>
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
              available={available}
              changeMode={changeMode}
              changePermission={changePermission}
            />
            <textarea
              ref={textareaRef}
              aria-label="Message à Nova"
              aria-autocomplete="list"
              aria-controls={rows.length ? menuId : undefined}
              aria-activedescendant={rows.length ? commandOptionId(menuId, index) : undefined}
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
                if (rows.length && !e.metaKey && !e.ctrlKey && !e.altKey) {
                  if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
                    e.preventDefault();
                    const d = e.key === 'ArrowDown' ? 1 : -1;
                    setPicked({ input, index: (index + d + rows.length) % rows.length });
                    return;
                  }
                  if (e.key === 'Tab' && !e.shiftKey) {
                    e.preventDefault();
                    setInput(rows[index].fill);
                    return;
                  }
                  if (e.key === 'Enter' && !e.shiftKey) {
                    e.preventDefault();
                    pick(rows[index]);
                    return;
                  }
                  if (e.key === 'Escape') {
                    // Ferme le menu, et rien d'autre (Échap refuse aussi une demande de validation).
                    e.preventDefault();
                    e.stopPropagation();
                    setClosedOn(input);
                    return;
                  }
                }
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
                disabled={!dictating && ((streaming && talk !== null) || justEnded)}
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
                  if (sendAfter.current && sure) {
                    if (!waitForList(text)) setToSend(text);
                  } else requestAnimationFrame(() => textareaRef.current?.focus());
                }}
              />
            </span>
            {writing && (
              <button
                onClick={() => {
                  send();
                  focusField();
                }}
                className="btn-tint hit-44 relative flex h-[38px] w-[38px] shrink-0 items-center justify-center rounded-full lg:h-9 lg:w-9"
                title={adding ? 'Envoyer : Nova en tiendra compte en route' : 'Envoyer'}
                aria-label="Envoyer"
              >
                <ArrowUp className="h-4.5 w-4.5" strokeWidth={2.5} />
              </button>
            )}
            {stoppable && (
              <button
                onClick={() => {
                  stop();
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
