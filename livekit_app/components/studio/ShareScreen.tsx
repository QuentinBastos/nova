'use client';

// « Partager vers Nova » : ce qu'une appli du téléphone partage (lien, texte) arrive ici, puis devient une
// tâche, une note dans la mémoire, ou une demande à Nova.
import { useEffect, useState } from 'react';
import Link from 'next/link';
import { BookmarkPlus, ListPlus, Loader2, MessageSquare } from 'lucide-react';

type Shared = { title: string; text: string; url: string };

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
  return { title: p.get('title') ?? '', text, url };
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
    setTitle(s.title || s.text.split('\n')[0].slice(0, 120) || s.url);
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
      if (!r.ok) throw new Error(`erreur ${r.status}`);
      setDone(then);
    } catch (e) {
      setError(
        (e as Error).message === 'Failed to fetch'
          ? 'machine maison injoignable'
          : (e as Error).message
      );
    } finally {
      setBusy(null);
    }
  };

  if (!shared) return <div className="min-h-dvh" aria-busy="true" />;
  const notes = [shared.url, shared.text].filter(Boolean).join('\n\n');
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
