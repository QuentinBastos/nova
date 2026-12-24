'use client';

// « Partager vers Nova » : ce qu'une appli du téléphone partage (lien, texte) arrive ici, puis devient une
// tâche, une note dans la mémoire, ou une demande à Nova. Les fichiers (photos, PDF), envoyés à Nova par
// l'appli Android (backend/sharing.py), se gardent dans la mémoire ou se joignent à un ticket.
import { useEffect, useState } from 'react';
import Link from 'next/link';
import { BookmarkPlus, FileText, ListPlus, Loader2, MessageSquare, Paperclip } from 'lucide-react';
import { httpMessage } from './http';

type Shared = { title: string; text: string; url: string; files: string[] };
type SharedFile = { id: string; name: string; size: number };

// Longueur maximale des notes d'une tâche (NOTES_MAX de backend/work.py).
const TODO_NOTES_MAX = 20000;

function readShared(): Shared {
  const p = new URLSearchParams(window.location.search);
  let text = p.get('text') ?? '';
  let url = p.get('url') ?? '';
  // Beaucoup d'applis mettent le lien dans le texte : on le sépare.
  if (!url) {
    const m = text.match(/https?:\/\/\S+/);
    if (m) {
      url = m[0];
      text = text.replace(m[0], '').trim();
    }
  }
  const files = (p.get('files') ?? '').split(',').filter((id) => /^[0-9a-f]{16}$/.test(id));
  return { title: p.get('title') ?? '', text, url, files };
}

// Titres que des applis envoient sans rien dire de la page (« Article », « Partager », un nom de domaine) :
// le texte partagé en dit plus.
const GENERIC_TITLE =
  /^(article|partager|partage|share|lien|link|page|vidéo|video|post|publication|untitled|sans titre)$/i;

function shareTitle(s: Shared): string {
  const first = s.text.split('\n')[0].trim().slice(0, 120);
  const title = s.title.trim();
  let host = '';
  try {
    host = s.url ? new URL(s.url).hostname.replace(/^www\./, '') : '';
  } catch {
    /* lien mal formé */
  }
  const generic = !title || GENERIC_TITLE.test(title) || (host && title.toLowerCase() === host);
  return (generic ? first || title : title) || s.url;
}

function size(n: number): string {
  return n >= 1e6
    ? `${(n / 1e6).toFixed(1).replace('.', ',')} Mo`
    : `${Math.max(1, Math.round(n / 1e3))} Ko`;
}

/** Fichiers partagés : garder dans la mémoire (dossier Partages) ou joindre à un ticket. */
function SharedFiles({ ids, onDone }: { ids: string[]; onDone: (text: string) => void }) {
  const [files, setFiles] = useState<SharedFile[] | null>(null);
  const [ticket, setTicket] = useState('');
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [unpaired, setUnpaired] = useState(false);

  useEffect(() => {
    fetch(`/backend/api/share/files?ids=${ids.join(',')}`, { cache: 'no-store' })
      .then((r) => {
        // Appareil pas appairé : les fichiers sont peut-être bien là, ce n'est pas « introuvables ».
        if (r.status === 401) setUnpaired(true);
        return r.ok ? (r.json() as Promise<SharedFile[]>) : [];
      })
      .then(setFiles)
      .catch(() => setFiles([]));
  }, [ids]);

  const each = async (
    kind: string,
    path: (f: SharedFile) => string,
    body: unknown,
    then: string
  ) => {
    if (!files?.length) return;
    setBusy(kind);
    setError(null);
    try {
      // Fichier par fichier : un fichier traité quitte la liste, un nouvel essai après une erreur reprend
      // seulement les suivants.
      for (const f of [...files]) {
        const r = await fetch(`/backend/api/share/files/${f.id}${path(f)}`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body),
        });
        if (!r.ok) {
          const detail = ((await r.json().catch(() => null)) as { detail?: string } | null)?.detail;
          throw new Error(detail ?? httpMessage(r.status));
        }
        setFiles((prev) => (prev ?? []).filter((x) => x.id !== f.id));
      }
      onDone(then);
    } catch (e) {
      setError(e instanceof TypeError ? 'machine maison injoignable' : (e as Error).message);
    } finally {
      setBusy(null);
    }
  };

  const action =
    'cell cell-press rounded-card text-label text-body flex min-h-12 w-full items-center gap-3 px-4 py-3 text-left disabled:opacity-50';
  if (files === null) return <Loader2 className="text-label-2 mx-auto h-5 w-5 animate-spin" />;
  if (unpaired)
    return (
      <p className="cell rounded-card text-label-2 text-subhead px-4 py-3.5">
        Cet appareil n’est pas appairé :{' '}
        <Link href="/" className="text-sys-blue">
          ouvre Nova
        </Link>{' '}
        une fois pour l’appairer, puis partage de nouveau.
      </p>
    );
  if (!files.length)
    return (
      <p className="cell rounded-card text-label-2 text-subhead px-4 py-3.5">
        Fichiers introuvables : un fichier partagé reste 24 heures chez Nova. Partage-le de nouveau.
      </p>
    );
  const number = Number(ticket);
  return (
    <div className="space-y-2">
      <ul className="bg-fill-2 text-label text-footnote mb-2 space-y-1 rounded-[12px] px-3.5 py-2.5">
        {files.map((f) => (
          <li key={f.id} className="flex items-center gap-2">
            <FileText className="text-label-2 h-4 w-4 shrink-0" />
            <span className="min-w-0 flex-1 truncate">{f.name}</span>
            <span className="text-label-3 shrink-0">{size(f.size)}</span>
          </li>
        ))}
      </ul>
      <button
        type="button"
        className={action}
        disabled={busy !== null}
        onClick={() =>
          void each('keep', () => '/keep', {}, 'Gardé dans la mémoire de Nova (dossier Partages).')
        }
      >
        {busy === 'keep' ? (
          <Loader2 className="h-5 w-5 animate-spin" />
        ) : (
          <BookmarkPlus className="text-sys-green h-5 w-5" />
        )}
        Garder en mémoire
      </button>
      <div className="cell rounded-card flex min-h-12 items-center gap-3 px-4 py-2">
        <Paperclip className="text-sys-blue h-5 w-5 shrink-0" />
        <label className="text-label text-body flex flex-1 items-center gap-2">
          Ticket n°
          <input
            value={ticket}
            onChange={(e) => setTicket(e.target.value.replace(/\D/g, '').slice(0, 7))}
            inputMode="numeric"
            aria-label="Numéro du ticket"
            className="bg-fill-2 text-label w-24 rounded-[10px] px-2.5 py-1.5 outline-none"
          />
        </label>
        <button
          type="button"
          disabled={busy !== null || !(number > 0)}
          onClick={() =>
            void each('ticket', () => '/ticket', { number }, `Joint au ticket #${number}.`)
          }
          className="text-sys-blue text-subhead hit-44 relative font-semibold disabled:opacity-40"
        >
          {busy === 'ticket' ? <Loader2 className="h-4 w-4 animate-spin" /> : 'Joindre'}
        </button>
      </div>
      {error && (
        <p
          role="alert"
          className="bg-sys-red/15 text-sys-red text-footnote rounded-[12px] px-3.5 py-2.5"
        >
          {error}
        </p>
      )}
    </div>
  );
}

export function ShareScreen() {
  const [shared, setShared] = useState<Shared | null>(null);
  const [title, setTitle] = useState('');
  const [busy, setBusy] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const s = readShared();
    setShared(s);
    setTitle(shareTitle(s));
  }, []);

  const post = async (kind: string, path: string, body: unknown, then: string) => {
    setBusy(kind);
    setError(null);
    try {
      const r = await fetch(`/backend/api${path}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
      if (r.status === 401)
        throw new Error('cet appareil n’est pas appairé : ouvre Nova une fois pour l’appairer');
      if (!r.ok) throw new Error(httpMessage(r.status));
      setDone(then);
    } catch (e) {
      setError(e instanceof TypeError ? 'machine maison injoignable' : (e as Error).message);
    } finally {
      setBusy(null);
    }
  };

  if (!shared) return <div className="min-h-dvh" aria-busy="true" />;
  // Coupées à la limite du backend (NOTES_MAX de backend/work.py) : un long texte partagé s'ajoute quand même.
  // Le texte devenu titre n'est pas répété dans les notes (seulement le lien, s'il y en a un).
  const notes = [shared.url, shared.text.trim() !== title.trim() ? shared.text : '']
    .filter(Boolean)
    .join('\n\n')
    .slice(0, TODO_NOTES_MAX);
  const prompt = [title, shared.url, shared.text && shared.text !== title ? shared.text : '']
    .filter(Boolean)
    .join('\n');
  const action =
    'cell cell-press rounded-card text-label text-body flex min-h-12 w-full items-center gap-3 px-4 py-3 text-left disabled:opacity-50';

  return (
    <div className="mx-auto flex min-h-dvh max-w-md flex-col px-4 pt-[max(env(safe-area-inset-top),24px)] pb-8">
      <h1 className="text-label text-title2 mb-4 font-bold">Partager vers Nova</h1>
      {done ? (
        <div className="cell rounded-card space-y-3 px-4 py-4" role="status">
          <p className="text-label text-body">{done}</p>
          <Link
            href="/"
            className="btn-tint text-headline flex h-11 items-center justify-center rounded-full font-semibold"
          >
            Ouvrir Nova
          </Link>
        </div>
      ) : shared.files.length > 0 ? (
        <SharedFiles ids={shared.files} onDone={setDone} />
      ) : (
        <>
          <label className="mb-3 block space-y-1.5">
            <span className="text-label-2 text-footnote">Titre</span>
            <input
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              maxLength={200}
              className="bg-fill-2 text-label text-body w-full rounded-[12px] px-3.5 py-2.5 outline-none"
            />
          </label>
          {(shared.url || shared.text) && (
            <div className="bg-fill-2 text-label-2 text-footnote mb-4 max-h-40 overflow-y-auto rounded-[12px] px-3.5 py-2.5 break-words">
              {shared.url && <p className="text-sys-blue break-all">{shared.url}</p>}
              {shared.text && <p className="mt-1 whitespace-pre-wrap">{shared.text}</p>}
            </div>
          )}
          <div className="space-y-2">
            <button
              type="button"
              className={action}
              disabled={busy !== null || !title.trim()}
              onClick={() =>
                void post(
                  'todo',
                  '/todos',
                  { title: title.trim(), notes, project: 'perso' },
                  'Ajouté à ta todo.'
                )
              }
            >
              {busy === 'todo' ? (
                <Loader2 className="h-5 w-5 animate-spin" />
              ) : (
                <ListPlus className="text-sys-blue h-5 w-5" />
              )}
              Ajouter à la todo
            </button>
            <button
              type="button"
              className={action}
              disabled={busy !== null}
              onClick={() =>
                void post(
                  'note',
                  '/memory/note',
                  { title: title.trim(), text: shared.text, url: shared.url },
                  'Gardé dans la mémoire de Nova (dossier Partages).'
                )
              }
            >
              {busy === 'note' ? (
                <Loader2 className="h-5 w-5 animate-spin" />
              ) : (
                <BookmarkPlus className="text-sys-green h-5 w-5" />
              )}
              Garder en mémoire
            </button>
            <Link className={action} href={`/?new=chat&prompt=${encodeURIComponent(prompt)}`}>
              <MessageSquare className="text-sys-purple h-5 w-5" />
              Demander à Nova
            </Link>
          </div>
          <Link
            href="/"
            className="text-label-2 hover:text-label text-body hit-44 relative mx-auto mt-5 block w-fit"
          >
            Annuler
          </Link>
          {error && (
            <p
              role="alert"
              className="bg-sys-red/15 text-sys-red text-footnote mt-3 rounded-[12px] px-3.5 py-2.5"
            >
              {error}
            </p>
          )}
        </>
      )}
    </div>
  );
}
