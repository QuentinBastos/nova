'use client';

// Dictée dans le chat : un appui démarre l'enregistrement, un second l'arrête ; Whisper (sur la machine
// maison, /api/voice/stt) écrit le texte, ajouté au champ pour relecture avant envoi.
import { useEffect, useRef, useState } from 'react';
import { Loader2, Mic, Square } from 'lucide-react';
import { toast } from 'sonner';
import { cx } from './ui';

const MAX_S = 120;

// Dictée en cours dans cette page (enregistrement ou transcription), seule voix du Studio : une mise à jour de
// Nova Studio (relance, installation) la couperait et la demande d'abord (NativeAppSection). Le texte dicté va
// dans le champ de saisie, que la relance efface : `unsent` (tenu par NovaStudio) dit qu'il n'est pas encore
// parti, et `replying` qu'une réponse arrive encore.
let dictating = false;
let unsent = false;
let replying = false;
const dictationListeners = new Set<() => void>();
function notify() {
  dictationListeners.forEach((l) => l());
}
function setDictating(on: boolean) {
  if (on === dictating) return;
  dictating = on;
  notify();
}
export function setUnsentMessage(on: boolean) {
  if (on === unsent) return;
  unsent = on;
  notify();
}
export function setReplying(on: boolean) {
  if (on === replying) return;
  replying = on;
  notify();
}
/** Ce qu'une relance couperait ou effacerait dans cette page, null si rien. */
export function unsettled(): 'dictation' | 'draft' | 'reply' | null {
  return dictating ? 'dictation' : unsent ? 'draft' : replying ? 'reply' : null;
}
/** Dictée finie, son texte envoyé (ou effacé) et la réponse arrivée : une relance ne perd plus rien. */
export function dictationSettled(): boolean {
  return unsettled() === null;
}
export function onDictationChange(l: () => void): () => void {
  dictationListeners.add(l);
  return () => {
    dictationListeners.delete(l);
  };
}

export function DictateButton({
  onText,
  disabled,
  autoStart,
  onAutoStart,
}: {
  onText: (text: string) => void;
  disabled?: boolean;
  /** « Parler à Nova » (/?new=chat&voice=1) : démarre l'enregistrement sans appui, une fois (onAutoStart). */
  autoStart?: boolean;
  onAutoStart?: () => void;
}) {
  const [state, setState] = useState<'idle' | 'recording' | 'transcribing'>('idle');
  const [seconds, setSeconds] = useState(0);
  const rec = useRef<MediaRecorder | null>(null);
  const chunks = useRef<Blob[]>([]);
  const timer = useRef<number | null>(null);
  // Demande du micro en cours : un second appui (ou le démarrage sans appui) n'en lance pas une autre.
  const starting = useRef(false);
  // Bouton retiré de la page : l'enregistrement en cours est jeté, sans transcription ni texte « non envoyé ».
  const unmounted = useRef(false);

  useEffect(() => {
    unmounted.current = false;
    return () => {
      unmounted.current = true;
      if (timer.current) window.clearInterval(timer.current);
      const r = rec.current;
      if (r) {
        r.ondataavailable = null;
        r.onstop = null;
        if (r.state !== 'inactive') r.stop();
        r.stream.getTracks().forEach((t) => t.stop());
      }
      setDictating(false);
    };
  }, []);
  useEffect(() => setDictating(state !== 'idle'), [state]);

  const supported =
    typeof window !== 'undefined' &&
    typeof MediaRecorder !== 'undefined' &&
    Boolean(navigator.mediaDevices?.getUserMedia);

  const stop = () => {
    if (timer.current) window.clearInterval(timer.current);
    timer.current = null;
    if (rec.current && rec.current.state !== 'inactive') rec.current.stop();
  };

  const transcribe = async (blob: Blob) => {
    setState('transcribing');
    try {
      const type = blob.type || 'audio/webm';
      const ext = type.includes('mp4') ? 'm4a' : type.includes('ogg') ? 'ogg' : 'webm';
      const form = new FormData();
      form.append('audio', blob, `dictee.${ext}`);
      const r = await fetch('/backend/api/voice/stt', { method: 'POST', body: form });
      if (r.status === 503)
        throw new Error('la transcription n’est pas installée sur la machine maison');
      if (!r.ok) throw new Error(`erreur ${r.status}`);
      const text = String(((await r.json()) as { text?: string }).text ?? '').trim();
      if (unmounted.current) return; // plus de champ où écrire : rien n'attend d'être envoyé
      if (text) {
        onText(text);
        // Pas encore envoyé, dès maintenant : la dictée se dit finie (effet ci-dessus) avant que NovaStudio
        // voie le champ rempli, et une relance qui attendait partirait entre les deux.
        setUnsentMessage(true);
      } else toast('Rien entendu');
    } catch (e) {
      toast.error(`Dictée impossible : ${(e as Error).message}`);
    } finally {
      setState('idle');
    }
  };

  const start = async () => {
    if (starting.current || (rec.current && rec.current.state !== 'inactive')) return;
    starting.current = true;
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      if (unmounted.current) {
        stream.getTracks().forEach((t) => t.stop());
        return;
      }
      const mime = ['audio/webm;codecs=opus', 'audio/mp4', 'audio/ogg'].find((m) =>
        MediaRecorder.isTypeSupported?.(m)
      );
      const r = new MediaRecorder(stream, mime ? { mimeType: mime } : undefined);
      chunks.current = [];
      r.ondataavailable = (e) => e.data.size > 0 && chunks.current.push(e.data);
      r.onstop = () => {
        stream.getTracks().forEach((t) => t.stop());
        const blob = new Blob(chunks.current, { type: r.mimeType });
        if (blob.size > 0) void transcribe(blob);
        else setState('idle');
      };
      rec.current = r;
      r.start(250);
      setSeconds(0);
      setState('recording');
      timer.current = window.setInterval(() => {
        setSeconds((s) => {
          if (s + 1 >= MAX_S) stop();
          return s + 1;
        });
      }, 1000);
    } catch {
      if (unmounted.current) return;
      toast.error('Micro refusé ou indisponible (autorise-le dans le navigateur)');
      setState('idle');
    } finally {
      starting.current = false;
    }
  };

  // Dernière version de start pour le démarrage sans appui (l'effet ne dépend que de la demande).
  const startRef = useRef(start);
  useEffect(() => {
    startRef.current = start;
  });
  useEffect(() => {
    if (!autoStart) return;
    onAutoStart?.();
    if (supported && rec.current?.state !== 'recording') void startRef.current();
  }, [autoStart, onAutoStart, supported]);

  if (!supported) return null;
  const label =
    state === 'recording'
      ? `Arrêter la dictée (${seconds} s)`
      : state === 'transcribing'
        ? 'Transcription en cours'
        : 'Dicter un message';
  return (
    <button
      type="button"
      onClick={() => (state === 'recording' ? stop() : state === 'idle' ? void start() : undefined)}
      disabled={disabled || state === 'transcribing'}
      title={label}
      aria-label={label}
      aria-pressed={state === 'recording'}
      className={cx(
        'hit-44 relative flex h-9 shrink-0 items-center justify-center gap-1 rounded-full px-2.5 transition-colors',
        state === 'recording' ? 'bg-sys-red text-white' : 'bg-fill-2 text-label-2 hover:text-label'
      )}
    >
      {state === 'recording' ? (
        <>
          <Square className="h-3 w-3 fill-current" />
          <span className="text-[12px] font-semibold tabular-nums">{seconds}s</span>
        </>
      ) : state === 'transcribing' ? (
        <Loader2 className="h-4 w-4 animate-spin" />
      ) : (
        <Mic className="h-4 w-4" />
      )}
    </button>
  );
}
