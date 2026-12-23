'use client';

// Panneau « Session » d'une conversation, à la façon de celui de Claude Code : où travaille l'IA de code, le
// remplissage de son contexte, où sont rangées les choses, ses tâches, ce qu'elle a créé et modifié. Colonne à
// droite du chat sur ordinateur, feuille du bas au téléphone. Seules les sections qui ont quelque chose s'affichent.
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Check,
  ChevronRight,
  Circle,
  CircleCheck,
  Copy,
  Loader2,
  RotateCw,
  Square,
  X,
} from 'lucide-react';
import { toast } from 'sonner';
import type { AgentEvent, AgentTodo, TaskEvent } from './agentEvents';
import { httpMessage } from './http';
import { PERM_OPTIONS } from './studioOptions';
import type { ChatMessage } from './types';
import { SectionHeader, cx, openLayer } from './ui';
import { shortDate } from './work/api';
import { LinkChip, gotoNote, gotoTodo } from './work/links';

// ---------------------------------------------------------------- données du backend
interface MemoryEntry {
  label: string;
  path: string;
  short: string;
  kind: 'folder' | 'file';
}

interface ChangedFile {
  path: string;
  status: 'modified' | 'added' | 'deleted' | 'untracked';
  added: number | null;
  removed: number | null;
  binary: boolean;
}

export interface SessionInfo {
  environment: {
    machine: string;
    host: string | null;
    provider: string | null;
    engine: string | null;
    model: string;
    nova_permission: string;
    agent_permission: string | null;
    project: string | null;
    project_path: string | null;
    branch: string | null;
  };
  memory: MemoryEntry[];
  changes: { files: ChangedFile[]; total: number; added: number; removed: number } | null;
}

interface FileDiff {
  diff: string;
  binary: boolean;
  truncated: boolean;
}

const api = (cid: string, what: string) =>
  `/backend/api/conversations/${encodeURIComponent(cid)}/${what}`;

/** Infos de la session : lues à l'ouverture, à chaque fin de tour, et toutes les 10 s pendant un tour. */
function useSessionInfo(cid: string | null, enabled: boolean, running: boolean) {
  const [info, setInfo] = useState<SessionInfo | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const cidRef = useRef(cid);
  cidRef.current = cid;
  const load = useCallback(
    async (fresh = false) => {
      if (!cid) return;
      setLoading(true);
      try {
        const r = await fetch(api(cid, `session${fresh ? '?fresh=1' : ''}`), { cache: 'no-store' });
        if (!r.ok)
          throw new Error(
            r.status === 404 ? 'Conversation introuvable' : httpMessage(r.status, true)
          );
        const data = (await r.json()) as SessionInfo;
        if (cidRef.current === cid) {
          setInfo(data);
          setError(null);
        }
      } catch (e) {
        if (cidRef.current === cid)
          setError(e instanceof TypeError ? 'Nova injoignable' : (e as Error).message);
      } finally {
        setLoading(false);
      }
    },
    [cid]
  );
  useEffect(() => {
    setInfo(null);
    setError(null);
  }, [cid]);
  useEffect(() => {
    if (enabled) void load(!running);
  }, [enabled, running, load]);
  useEffect(() => {
    if (!enabled || !running) return;
    const t = setInterval(() => void load(), 10_000);
    return () => clearInterval(t);
  }, [enabled, running, load]);
  return { info, error, loading, reload: () => void load(true) };
}

// ---------------------------------------------------------------- ce que dit le récit de l'IA
const EXTERNAL = new Set(['Claude Code', 'Gemini CLI', 'Codex', 'Antigravity']);
interface Facts {
  todos: AgentTodo[];
  tasks: TaskEvent[];
  created: string[];
  context: { used: number; window: number } | null;
  model?: string;
  permission?: string;
  engine?: string;
}

/** Ce que le récit des réponses dit de la session : dernière liste de tâches, tâches du tour en cours, fichiers
 *  créés, dernier remplissage connu du contexte. */
export function sessionFacts(messages: ChatMessage[], live: boolean): Facts {
  const facts: Facts = { todos: [], tasks: [], created: [], context: null };
  let used: number | undefined;
  let ctxModel: string | undefined;
  let windowSize: number | undefined;
  let todosFound = false;
  const created = new Set<string>();
  for (let i = messages.length - 1; i >= 0; i--) {
    const m = messages[i];
    if (m.role !== 'assistant') continue;
    facts.engine ??= m.engine;
    // Le « modèle » d'une réponse d'IA de code est son dossier : seul celui d'un modèle local compte ici.
    if (m.engine && !EXTERNAL.has(m.engine)) facts.model ??= m.model;
    const events: AgentEvent[] = m.agent ?? [];
    for (const ev of events) {
      if (ev.kind === 'todos' && !todosFound && ev.items.length) {
        facts.todos = ev.items;
        todosFound = true;
      } else if (ev.kind === 'files')
        ev.files.filter((f) => f.action === 'create').forEach((f) => created.add(f.path));
      else if (ev.kind === 'context') {
        if (used === undefined && typeof ev.used === 'number') used = ev.used;
        if (windowSize === undefined && typeof ev.window === 'number') windowSize = ev.window;
        ctxModel ??= ev.model;
        facts.permission ??= ev.permission_mode;
      }
    }
    if (i === messages.length - 1 && live)
      facts.tasks = events.filter(
        (e): e is TaskEvent => e.kind === 'task' && e.state === 'running'
      );
  }
  facts.created = [...created];
  if (ctxModel) facts.model = ctxModel;
  if (used !== undefined && windowSize) facts.context = { used, window: windowSize };
  return facts;
}

// ---------------------------------------------------------------- libellés
const NOVA_MODES: Record<string, string> = Object.fromEntries(
  PERM_OPTIONS.map((o) => [o.id, o.label])
);
const AGENT_MODES: Record<string, string> = {
  default: 'demande avant d’éditer',
  acceptEdits: 'édite sans demander',
  plan: 'plan seulement',
  bypassPermissions: 'sans aucune validation',
  dontAsk: 'sans demander',
  // Gemini CLI
  auto_edit: 'édite sans demander',
  yolo: 'sans aucune validation',
};
const STATUS: Record<ChangedFile['status'], string> = {
  modified: '',
  added: 'ajouté',
  deleted: 'supprimé',
  untracked: 'nouveau',
};

const kTokens = (n: number) =>
  n >= 1_000_000
    ? `${(n / 1_000_000).toLocaleString('fr-FR', { maximumFractionDigits: 1 })} M`
    : n >= 1000
      ? `${Math.round(n / 1000).toLocaleString('fr-FR')} k`
      : n.toLocaleString('fr-FR');

async function copyPath(path: string) {
  try {
    await navigator.clipboard.writeText(path);
    toast('Chemin copié');
  } catch {
    toast.error('Copie impossible');
  }
}

function CopyButton({ path, label }: { path: string; label: string }) {
  return (
    <button
      type="button"
      onClick={() => void copyPath(path)}
      aria-label={`Copier le chemin : ${label}`}
      title="Copier le chemin"
      className="text-label-3 hover:text-label hit-44 relative flex h-7 w-7 shrink-0 items-center justify-center rounded-full"
    >
      <Copy className="h-3.5 w-3.5" aria-hidden />
    </button>
  );
}

function Section({
  id,
  title,
  aside,
  children,
}: {
  id: string;
  title: string;
  aside?: React.ReactNode;
  children: React.ReactNode;
}) {
  return (
    <section aria-labelledby={`session-${id}`}>
      <SectionHeader aside={aside}>
        <span id={`session-${id}`}>{title}</span>
      </SectionHeader>
      {children}
    </section>
  );
}

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <li className="flex min-h-11 items-start gap-3 px-4 py-2.5">
      <span className="text-label-2 text-footnote w-20 shrink-0">{label}</span>
      <span className="text-label text-footnote min-w-0 flex-1 [overflow-wrap:anywhere]">
        {children}
      </span>
    </li>
  );
}

const LIST = 'cell rounded-card divide-separator divide-y overflow-hidden';

// ---------------------------------------------------------------- sections
function DiffLines({ text }: { text: string }) {
  return (
    <pre className="bg-fill-3 max-h-96 overflow-auto rounded-[12px] px-3 py-2.5 font-mono text-[11px] leading-[1.5]">
      {text.split('\n').map((line, i) => (
        <span
          key={i}
          className={cx(
            'block [overflow-wrap:anywhere] whitespace-pre-wrap',
            line.startsWith('+') && !line.startsWith('+++')
              ? 'text-sys-green'
              : line.startsWith('-') && !line.startsWith('---')
                ? 'text-sys-red'
                : line.startsWith('@@')
                  ? 'text-sys-blue'
                  : 'text-label-2'
          )}
        >
          {line || ' '}
        </span>
      ))}
    </pre>
  );
}

function ChangeRow({ cid, file }: { cid: string; file: ChangedFile }) {
  const [open, setOpen] = useState(false);
  const [diff, setDiff] = useState<FileDiff | null>(null);
  const [error, setError] = useState<string | null>(null);
  const toggle = async () => {
    const next = !open;
    setOpen(next);
    if (!next || diff) return;
    setError(null);
    try {
      const r = await fetch(`${api(cid, 'diff')}?file=${encodeURIComponent(file.path)}`, {
        cache: 'no-store',
      });
      if (!r.ok) {
        const body = (await r.json().catch(() => null)) as { detail?: string } | null;
        throw new Error(body?.detail || httpMessage(r.status, true));
      }
      setDiff((await r.json()) as FileDiff);
    } catch (e) {
      setError(e instanceof TypeError ? 'Nova injoignable' : (e as Error).message);
    }
  };
  const status = STATUS[file.status];
  return (
    <li>
      <button
        type="button"
        onClick={() => void toggle()}
        aria-expanded={open}
        className="hover:bg-cell-hover flex min-h-11 w-full items-start gap-2.5 px-4 py-2.5 text-left transition-colors"
      >
        <ChevronRight
          className={cx(
            'text-label-3 mt-[2px] h-3.5 w-3.5 shrink-0 transition-transform',
            open && 'rotate-90'
          )}
          aria-hidden
        />
        <span className="text-label min-w-0 flex-1 font-mono text-[12px] leading-[18px] [overflow-wrap:anywhere]">
          {file.path}
          {status && <span className="text-label-3 text-caption ml-1.5 font-sans">{status}</span>}
        </span>
        {file.binary ? (
          <span className="text-label-3 text-caption shrink-0 leading-[18px]">binaire</span>
        ) : (
          <span className="text-caption shrink-0 font-mono leading-[18px] tabular-nums">
            {file.added !== null && <span className="text-sys-green">+{file.added}</span>}
            {file.removed ? <span className="text-sys-red ml-1">−{file.removed}</span> : null}
          </span>
        )}
      </button>
      {open && (
        <div className="px-4 pb-3">
          {error ? (
            <p className="text-sys-red text-footnote">{error}</p>
          ) : !diff ? (
            <p className="text-label-2 text-footnote flex items-center gap-2">
              <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden />
              Lecture…
            </p>
          ) : diff.binary ? (
            <p className="text-label-2 text-footnote">Fichier binaire : pas de diff.</p>
          ) : (
            <>
              {diff.diff ? (
                <DiffLines text={diff.diff} />
              ) : (
                <p className="text-label-2 text-footnote">Diff vide.</p>
              )}
              {diff.truncated && (
                <p className="text-label-3 text-caption mt-1.5">
                  Diff tronqué : fichier trop long.
                </p>
              )}
            </>
          )}
        </div>
      )}
    </li>
  );
}

type LinkedTodo = {
  id: number;
  title: string;
  done: boolean;
  remind_at: string;
  note?: string | null;
  note_title?: string | null;
  note_icon?: string;
};

/** Tâches créées dans cette conversation (par toi ou par l'IA) : retrouvées depuis le chat, ouvertes dans la Todo. */
function ConversationTasks({ cid }: { cid: string }) {
  const [items, setItems] = useState<LinkedTodo[]>([]);
  useEffect(() => {
    let alive = true;
    // Autre conversation : rien de la précédente ne reste affiché, même si la lecture échoue.
    setItems([]);
    const load = () =>
      fetch(`/backend/api/todos?include_done=true&conversation=${encodeURIComponent(cid)}`)
        .then((r) => (r.ok ? r.json() : []))
        .then((rows: LinkedTodo[]) => alive && setItems(rows))
        .catch(() => undefined);
    void load();
    window.addEventListener('nova:todos-changed', load);
    return () => {
      alive = false;
      window.removeEventListener('nova:todos-changed', load);
    };
  }, [cid]);
  if (!items.length) return null;
  return (
    <Section id="todos" title="Tâches de la conversation">
      <ul className={LIST}>
        {items.map((t) => (
          <li key={t.id} className="flex min-h-11 items-center gap-2 py-2 pr-2 pl-4">
            <button
              type="button"
              onClick={() => gotoTodo(t.id)}
              className="min-w-0 flex-1 text-left"
            >
              <span
                className={cx(
                  'text-footnote block [overflow-wrap:anywhere]',
                  t.done ? 'text-label-3 line-through' : 'text-label'
                )}
              >
                {t.title}
              </span>
              {t.remind_at && !t.done && (
                <span className="text-sys-orange text-caption">{shortDate(t.remind_at)}</span>
              )}
            </button>
            {t.note && t.note_title && (
              <LinkChip
                kind="note"
                label={t.note_title}
                icon={t.note_icon}
                onOpen={() => gotoNote(t.note!)}
              />
            )}
          </li>
        ))}
      </ul>
    </Section>
  );
}

function SessionBody({
  cid,
  messages,
  live,
  running,
  onStop,
  limitCard,
  info,
  error,
}: {
  cid: string;
  messages: ChatMessage[];
  live: boolean;
  running: boolean;
  onStop: () => Promise<void> | void;
  limitCard: React.ReactNode;
  info: SessionInfo | null;
  error: string | null;
}) {
  const facts = useMemo(() => sessionFacts(messages, live), [messages, live]);
  const [stopping, setStopping] = useState(false);
  useEffect(() => {
    if (!running) setStopping(false);
  }, [running]);
  const env = info?.environment;
  const engine = env?.engine ?? facts.engine;
  const model = facts.model || env?.model;
  const agentMode = facts.permission ?? env?.agent_permission ?? undefined;
  const projectPath = env?.project_path ?? null;
  const sep = projectPath?.includes('\\') ? '\\' : '/';
  const changes = info?.changes;
  const percent = facts.context
    ? Math.min(100, Math.round((facts.context.used / facts.context.window) * 100))
    : 0;
  const todosDone = facts.todos.filter((t) => t.status === 'completed').length;

  return (
    <div className="space-y-6">
      {error && !info && (
        <p className="cell rounded-card text-label-2 text-footnote px-4 py-3">{error}</p>
      )}

      {(env || engine) && (
        <Section id="env" title="Environnement">
          <ul className={LIST}>
            {env && (
              <Row label="Machine">
                {env.machine}
                {env.host && env.host !== env.machine && (
                  <span className="text-label-2"> · {env.host}</span>
                )}
              </Row>
            )}
            {env?.project && projectPath && (
              <li className="flex min-h-11 items-start gap-3 py-2.5 pr-2 pl-4">
                <span className="text-label-2 text-footnote w-20 shrink-0">Dossier</span>
                <span className="text-label min-w-0 flex-1 font-mono text-[12px] leading-[18px] [overflow-wrap:anywhere]">
                  {env.project}
                </span>
                <CopyButton path={projectPath} label="dossier du projet" />
              </li>
            )}
            {env?.branch && (
              <Row label="Branche">
                <span className="font-mono text-[12px]">{env.branch}</span>
              </Row>
            )}
            {engine && (
              <Row label="Moteur">
                {engine}
                {model && <span className="text-label-2"> · {model}</span>}
              </Row>
            )}
            {env && (
              <Row label="Validation">
                {NOVA_MODES[env.nova_permission] ?? env.nova_permission}
                {agentMode && (
                  <span className="text-label-2">
                    {' '}
                    ({engine ?? 'IA'} : {AGENT_MODES[agentMode] ?? agentMode})
                  </span>
                )}
              </Row>
            )}
          </ul>
        </Section>
      )}

      {facts.context && (
        <Section id="context" title="Contexte">
          <div className="cell rounded-card space-y-2.5 px-4 py-3">
            <p className="text-label text-footnote flex flex-wrap items-baseline gap-x-2">
              <span className="font-semibold tabular-nums">{percent} %</span>
              <span className="text-label-2 tabular-nums">
                {kTokens(facts.context.used)} sur {kTokens(facts.context.window)} jetons
              </span>
            </p>
            <div
              role="meter"
              aria-label="Contexte utilisé"
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={percent}
              className="bg-fill-2 h-1.5 overflow-hidden rounded-full"
            >
              <div
                className={cx(
                  'h-full rounded-full',
                  percent >= 85 ? 'bg-sys-red' : percent >= 60 ? 'bg-sys-orange' : 'bg-sys-blue'
                )}
                style={{ width: `${percent}%` }}
              />
            </div>
            <p className="text-label-3 text-caption">Au dernier échange de l’IA.</p>
          </div>
        </Section>
      )}

      <ConversationTasks cid={cid} />

      {info && info.memory.length > 0 && (
        <Section id="memory" title="Mémoire">
          <ul className={LIST}>
            {info.memory.map((m) => (
              <li key={m.path} className="flex min-h-11 items-center gap-2 py-2.5 pr-2 pl-4">
                <span className="min-w-0 flex-1">
                  <span className="text-label text-footnote block [overflow-wrap:anywhere]">
                    {m.label}
                  </span>
                  <span className="text-label-2 mt-0.5 block font-mono text-[11.5px] leading-4 [overflow-wrap:anywhere]">
                    {m.short}
                  </span>
                </span>
                <CopyButton path={m.path} label={m.label} />
              </li>
            ))}
          </ul>
        </Section>
      )}

      {facts.todos.length > 0 && (
        <Section
          id="todos"
          title="Tâches"
          aside={
            <span className="text-label-2 text-caption tabular-nums">
              {todosDone}/{facts.todos.length}
            </span>
          }
        >
          <ul className="cell rounded-card space-y-2 px-4 py-3">
            {facts.todos.map((t, i) => {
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
        </Section>
      )}

      {facts.tasks.length > 0 && (
        <Section
          id="tasks"
          title="Tâches en arrière-plan"
          aside={
            running && (
              <button
                type="button"
                disabled={stopping}
                onClick={async () => {
                  setStopping(true);
                  await onStop();
                }}
                title="Arrête le tour en cours et ses tâches"
                className="bg-fill-2 text-label hover:bg-fill-3 text-caption hit-44 relative flex h-7 items-center gap-1 rounded-full px-3 font-semibold transition-colors disabled:opacity-50"
              >
                <Square className="h-3 w-3 fill-current" aria-hidden />
                {stopping ? 'Arrêt…' : 'Arrêter'}
              </button>
            )
          }
        >
          <ul className={LIST}>
            {facts.tasks.map((t) => (
              <li key={t.id} className="flex min-h-11 items-start gap-2.5 px-4 py-2.5">
                <Loader2
                  className="text-sys-blue mt-[2px] h-3.5 w-3.5 shrink-0 animate-spin"
                  aria-hidden
                />
                <span className="min-w-0 flex-1">
                  <span className="text-label text-footnote block [overflow-wrap:anywhere]">
                    {t.label}
                  </span>
                  <span className="text-label-2 text-caption mt-0.5 block [overflow-wrap:anywhere]">
                    {t.task_type === 'subagent' ? 'Sous-agent' : 'Tâche de fond'}
                    {t.detail ? ` · ${t.detail}` : ''}
                    {typeof t.tool_uses === 'number'
                      ? ` · ${t.tool_uses} outil${t.tool_uses > 1 ? 's' : ''}`
                      : ''}
                  </span>
                </span>
              </li>
            ))}
          </ul>
        </Section>
      )}

      {facts.created.length > 0 && (
        <Section id="results" title="Résultats">
          <ul className={LIST}>
            {facts.created.map((p) => (
              <li key={p} className="flex min-h-11 items-center gap-2.5 py-2 pr-2 pl-4">
                <Check className="text-sys-green h-3.5 w-3.5 shrink-0" aria-hidden />
                <span className="text-label min-w-0 flex-1 font-mono text-[12px] leading-[18px] [overflow-wrap:anywhere]">
                  {p}
                </span>
                {projectPath && (
                  <CopyButton
                    path={/^([/\\]|[A-Za-z]:)/.test(p) ? p : `${projectPath}${sep}${p}`}
                    label={p}
                  />
                )}
              </li>
            ))}
          </ul>
        </Section>
      )}

      {changes && changes.total > 0 && (
        <Section
          id="changes"
          title="Modifications"
          aside={
            <span className="text-caption font-mono tabular-nums">
              <span className="text-label-2">
                {changes.total} fichier{changes.total > 1 ? 's' : ''}{' '}
              </span>
              <span className="text-sys-green">+{changes.added}</span>{' '}
              <span className="text-sys-red">−{changes.removed}</span>
            </span>
          }
        >
          <ul className={LIST}>
            {changes.files.map((f) => (
              <ChangeRow key={f.path} cid={cid} file={f} />
            ))}
          </ul>
          {changes.total > changes.files.length && (
            <p className="text-label-3 text-caption mt-2 px-4">
              Et {changes.total - changes.files.length} autres fichiers.
            </p>
          )}
        </Section>
      )}

      {limitCard && (
        <Section id="limit" title="Limite d’utilisation">
          {limitCard}
        </Section>
      )}
    </div>
  );
}

// ---------------------------------------------------------------- colonne et feuille
export function SessionPanel({
  cid,
  open,
  desktop,
  onClose,
  messages,
  live,
  running,
  onStop,
  limitCard,
}: {
  cid: string | null;
  open: boolean;
  /** Colonne à droite (ordinateur) ou feuille du bas (téléphone). */
  desktop: boolean;
  onClose: () => void;
  messages: ChatMessage[];
  /** La dernière réponse s'écrit dans ce client (récit en direct). */
  live: boolean;
  /** Un tour tourne dans cette conversation (ici ou détaché). */
  running: boolean;
  onStop: () => Promise<void> | void;
  limitCard: React.ReactNode;
}) {
  const shown = open && Boolean(cid);
  const { info, error, loading, reload } = useSessionInfo(cid, shown, running);
  const closeRef = useRef<HTMLButtonElement | null>(null);
  const panelRef = useRef<HTMLDivElement | null>(null);
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;

  // Feuille du téléphone : focus sur Fermer, Échap la ferme, Tab tourne dedans, le focus revient au bouton.
  useEffect(() => {
    if (!shown || desktop) return;
    const prev = document.activeElement as HTMLElement | null;
    closeRef.current?.focus();
    const layer = openLayer();
    const onKey = (e: KeyboardEvent) => {
      if (!layer.top()) return;
      if (e.key === 'Escape') {
        e.preventDefault();
        e.stopPropagation();
        onCloseRef.current();
        return;
      }
      if (e.key !== 'Tab') return;
      const items = Array.from(
        panelRef.current?.querySelectorAll<HTMLElement>(
          'button:not([disabled]), [href], [tabindex]:not([tabindex="-1"])'
        ) ?? []
      );
      if (!items.length) return;
      const i = items.indexOf(document.activeElement as HTMLElement);
      const next = e.shiftKey ? (i <= 0 ? items.length - 1 : i - 1) : (i + 1) % items.length;
      e.preventDefault();
      items[next]?.focus();
    };
    document.addEventListener('keydown', onKey, true);
    return () => {
      document.removeEventListener('keydown', onKey, true);
      layer.close();
      prev?.focus?.();
    };
  }, [shown, desktop]);

  if (!shown || !cid) return null;

  const header = (
    <div className="flex items-center gap-2 px-5 pt-5 pb-3">
      <h2 id="session-title" className="text-label text-headline flex-1 font-semibold">
        Session
      </h2>
      <button
        type="button"
        onClick={reload}
        aria-label="Actualiser"
        title="Actualiser"
        className="text-label-2 hover:text-label hit-44 relative flex h-8 w-8 items-center justify-center rounded-full"
      >
        <RotateCw className={cx('h-4 w-4', loading && 'animate-spin')} aria-hidden />
      </button>
      <button
        ref={closeRef}
        type="button"
        onClick={onClose}
        aria-label={desktop ? 'Masquer le panneau Session' : 'Fermer'}
        title={desktop ? 'Masquer le panneau' : 'Fermer'}
        className="bg-fill-2 text-label-2 hit-44 relative flex h-8 w-8 items-center justify-center rounded-full"
      >
        <X className="h-4 w-4" aria-hidden />
      </button>
    </div>
  );
  const body = (
    <SessionBody
      cid={cid}
      messages={messages}
      live={live}
      running={running}
      onStop={onStop}
      limitCard={limitCard}
      info={info}
      error={error}
    />
  );

  if (desktop)
    return (
      <aside
        aria-labelledby="session-title"
        className="glass-thick m-2.5 ml-0 flex w-[20rem] shrink-0 flex-col overflow-hidden rounded-[26px]"
      >
        {header}
        <div className="flex-1 overflow-y-auto px-3 pb-5">{body}</div>
      </aside>
    );

  return (
    <div className="fixed inset-0 z-50 flex items-end justify-center">
      <button
        type="button"
        tabIndex={-1}
        aria-label="Fermer le panneau Session"
        className="absolute inset-0 bg-black/50 backdrop-blur-[2px]"
        onClick={onClose}
      />
      <div
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="session-title"
        className="glass-thick animate-sheet-up relative flex max-h-[88dvh] w-full flex-col overflow-hidden rounded-t-[28px]"
      >
        {header}
        <div className="overflow-y-auto overscroll-contain px-4 pb-[max(env(safe-area-inset-bottom),24px)]">
          {body}
        </div>
      </div>
    </div>
  );
}
