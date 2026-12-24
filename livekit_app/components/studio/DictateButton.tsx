'use client';

// Dictée dans le chat : un appui démarre l'enregistrement, un second l'arrête ; Whisper (sur la machine
// maison, /api/voice/stt) écrit le texte, ajouté au champ pour relecture avant envoi. Pendant qu'on parle, le texte
// s'écrit déjà (live.ts) ; à la fin, l'enregistrement entier est relu une fois, plus juste, et le remplace.
// Appli Android : si le téléphone sait, c'est lui qui ouvre le micro et écrit en direct (phoneDictation.ts).
// Appli Mac : macOS écrit le texte en direct, et la machine maison ne relit que l'enregistrement entier (macListening.ts).
import { useEffect, useRef, useState } from 'react';
import { Loader2, Mic, Square } from 'lucide-react';
import { toast } from 'sonner';
import { shellAudioReset, shellDuck } from './NativeAppSection';
import { errorText, httpMessage } from './http';
import { type LiveReply, LiveText, nextTry } from './live';
import { type MacListening, startMacListening } from './macListening';
import { openMic } from './mic';
import { type PhoneDictation, type PhoneEnd, startPhoneDictation } from './phoneDictation';
import { STEP_MS, SilenceWatch, rmsOf } from './silence';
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

function audioForm(blob: Blob): FormData {
  const type = blob.type || 'audio/webm';
  const ext = type.includes('mp4') ? 'm4a' : type.includes('ogg') ? 'ogg' : 'webm';
  const form = new FormData();
  form.append('audio', blob, `dictee.${ext}`);
  return form;
}

/** Texte entendu en direct, pour quand la relecture ne vient pas. */
type Heard = { text: Promise<string>; whole: boolean };

export function DictateButton({
  onText,
  onLive,
  onBusy,
  stopKey,
  disabled,
  autoStart,
  onAutoStart,
  handsFree,
  onNothing,
  onFail,
  cancelKey,
}: {
  /** Texte final de la dictée : il remplace celui écrit en direct. `sure` faux : relecture ratée, c'est le texte
   *  écrit en direct, à vérifier avant d'envoyer. */
  onText: (text: string, sure: boolean) => void;
  /** Texte entendu jusqu'ici, à chaque mise à jour ; null : dictée abandonnée, rien à garder. */
  onLive?: (text: string | null) => void;
  /** Dictée en cours (enregistrement ou relecture finale) : le champ ne se modifie pas en même temps. */
  onBusy?: (busy: boolean) => void;
  /** Change : la dictée s'arrête et son texte arrive (« Envoyer » pendant qu'on dicte). */
  stopKey?: number;
  disabled?: boolean;
  /** « Parler à Nova » (/?new=chat&voice=1) : démarre l'enregistrement sans appui, une fois (onAutoStart). */
  autoStart?: boolean;
  onAutoStart?: () => void;
  /** Conversation vocale : l'enregistrement s'arrête seul quand tu te tais, et rien n'est envoyé sans parole. */
  handsFree?: boolean;
  /** Mains libres : rien entendu (silence au départ, ou transcription vide). */
  onNothing?: () => void;
  /** Mains libres : l'écoute n'a pas pu se faire (micro refusé, transcription en panne) ; l'erreur est déjà dite. */
  onFail?: () => void;
  /** Change : l'enregistrement en cours est jeté (« Terminer » la conversation vocale). */
  cancelKey?: number;
}) {
  const [state, setState] = useState<'idle' | 'recording' | 'transcribing'>('idle');
  const [seconds, setSeconds] = useState(0);
  const rec = useRef<MediaRecorder | null>(null);
  // Dictée menée par le téléphone, à la place de l'enregistrement de la page.
  const phone = useRef<PhoneDictation | null>(null);
  const chunks = useRef<Blob[]>([]);
  const timer = useRef<number | null>(null);
  // Demande du micro en cours : un second appui (ou le démarrage sans appui) n'en lance pas une autre.
  const starting = useRef(false);
  // Bouton retiré de la page : l'enregistrement en cours est jeté, sans transcription ni texte « non envoyé ».
  const unmounted = useRef(false);
  // Mains libres : écoute du volume (fin de phrase), et enregistrement à jeter (silence, « Terminer »).
  const listen = useRef<{ ctx: AudioContext; timer: number } | null>(null);
  const discard = useRef(false);
  const handsFreeRef = useRef(handsFree);
  const onNothingRef = useRef(onNothing);
  const onFailRef = useRef(onFail);
  const onTextRef = useRef(onText);
  const onLiveRef = useRef(onLive);
  const onBusyRef = useRef(onBusy);
  useEffect(() => {
    handsFreeRef.current = handsFree;
    onNothingRef.current = onNothing;
    onFailRef.current = onFail;
    onTextRef.current = onText;
    onLiveRef.current = onLive;
    onBusyRef.current = onBusy;
  });
  // Texte en direct : essai en cours ou prévu, et dernier texte montré (gardé si la relecture finale échoue).
  const live = useRef<{
    abort: AbortController;
    timer: number;
    text: string;
    mac: MacListening | null;
  } | null>(null);
  // Musique baissée par cette dictée (appli Android), à remettre à la fin.
  const ducked = useRef(false);
  const unduck = () => {
    if (!ducked.current) return;
    ducked.current = false;
    shellDuck(false);
  };

  useEffect(() => {
    unmounted.current = false;
    return () => {
      unmounted.current = true;
      if (timer.current) window.clearInterval(timer.current);
      const l = listen.current;
      if (l) {
        window.clearInterval(l.timer);
        void l.ctx.close().catch(() => undefined);
      }
      const r = rec.current;
      if (r) {
        r.ondataavailable = null;
        r.onstop = null;
        if (r.state !== 'inactive') r.stop();
        r.stream.getTracks().forEach((t) => t.stop());
      }
      phone.current?.cancel();
      phone.current = null;
      endLive(false);
      unduck();
      setDictating(false);
    };
  }, []);
  useEffect(() => {
    setDictating(state !== 'idle');
    onBusyRef.current?.(state !== 'idle');
  }, [state]);

  const supported =
    typeof window !== 'undefined' &&
    typeof MediaRecorder !== 'undefined' &&
    Boolean(navigator.mediaDevices?.getUserMedia);

  const stopListening = () => {
    const l = listen.current;
    listen.current = null;
    if (!l) return;
    window.clearInterval(l.timer);
    void l.ctx.close().catch(() => undefined);
  };

  /** Fin du texte en direct ; rend ce qui a été entendu. `whole` : par macOS, jusqu'au dernier mot. */
  const endLive = (keep: boolean): Heard => {
    const l = live.current;
    live.current = null;
    if (!l) return { text: Promise.resolve(''), whole: false };
    window.clearTimeout(l.timer);
    l.abort.abort();
    if (!l.mac) return { text: Promise.resolve(l.text), whole: false };
    if (keep) return { text: l.mac.stop(), whole: true };
    l.mac.cancel();
    return { text: Promise.resolve(l.text), whole: false };
  };

  // Pendant qu'on parle : ce qui est déjà enregistré part à la transcription, et le texte s'écrit au fur et à mesure.
  const goLive = (r: MediaRecorder) => {
    if (!onLiveRef.current) return;
    const mine = {
      abort: new AbortController(),
      timer: 0,
      text: '',
      mac: null as MacListening | null,
    };
    const words = new LiveText();
    const began = performance.now();
    let tries = 0;
    let failures = 0;
    const attempt = async () => {
      const sent = performance.now();
      tries += 1;
      try {
        const res = await fetch(`/backend/api/voice/stt?live=true&start=${words.from}`, {
          method: 'POST',
          body: audioForm(new Blob(chunks.current, { type: r.mimeType })),
          signal: mine.abort.signal,
        });
        if (!res.ok) throw new Error(httpMessage(res.status));
        const reply = (await res.json()) as LiveReply;
        if (live.current !== mine) return;
        failures = 0;
        const text = words.take(reply);
        if (text && text !== mine.text) {
          mine.text = text;
          onLiveRef.current?.(text);
        }
      } catch {
        // Un essai raté ne dérange pas : la transcription finale dira ce qui ne va pas.
        failures += 1;
      }
      if (live.current !== mine || failures > 2) return;
      const now = performance.now();
      const wait = nextTry(now - sent, now - began, tries);
      if (wait !== null) mine.timer = window.setTimeout(() => void attempt(), wait);
    };
    live.current = mine;
    const show = (text: string) => {
      if (live.current !== mine) return;
      mine.text = text;
      onLiveRef.current?.(text);
    };
    const lost = () => {
      mine.mac = null;
      if (live.current === mine) mine.timer = window.setTimeout(() => void attempt(), 0);
    };
    void startMacListening({ text: show, lost }).then((mac) => {
      if (live.current !== mine) mac?.cancel();
      else if (mac) {
        mine.mac = mac;
        // Rien n'est demandé à la machine maison avant la fin : elle charge Whisper pendant qu'on parle.
        void fetch('/backend/api/voice/preload?stt=true', { method: 'POST' }).catch(
          () => undefined
        );
      } else {
        const wait = Math.max(0, 700 - (performance.now() - began));
        mine.timer = window.setTimeout(() => void attempt(), wait);
      }
    });
  };

  const stop = () => {
    if (timer.current) window.clearInterval(timer.current);
    timer.current = null;
    stopListening();
    if (phone.current) {
      setState('transcribing');
      phone.current.stop();
    }
    if (rec.current && rec.current.state !== 'inactive') rec.current.stop();
  };

  // Mains libres : fin de phrase et abandon décidés par SilenceWatch (silence.ts).
  const watchSilence = (stream: MediaStream) => {
    const Ctx =
      window.AudioContext ??
      (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
    if (!Ctx) return;
    const ctx = new Ctx();
    const analyser = ctx.createAnalyser();
    analyser.fftSize = 2048;
    ctx.createMediaStreamSource(stream).connect(analyser);
    const buf = new Float32Array(analyser.fftSize);
    const watch = new SilenceWatch();
    const timer = window.setInterval(() => {
      analyser.getFloatTimeDomainData(buf);
      const verdict = watch.feed(rmsOf(buf));
      if (verdict === 'done') stop();
      else if (verdict === 'nothing') {
        discard.current = true;
        stop();
      }
    }, STEP_MS);
    listen.current = { ctx, timer };
    void ctx.resume().catch(() => undefined);
  };

  /** Texte relu : il remplace celui écrit en direct. Vide : rien n'a été dit. */
  const settle = (text: string) => {
    if (text) {
      onTextRef.current(text, true);
      // Pas encore envoyé, dès maintenant : la dictée se dit finie (effet ci-dessus) avant que NovaStudio
      // voie le champ rempli, et une relance qui attendait partirait entre les deux.
      setUnsentMessage(true);
      return;
    }
    onLiveRef.current?.(null);
    if (handsFreeRef.current) onNothingRef.current?.();
    else toast('Rien entendu');
  };

  /** Relecture ratée : le texte écrit en direct reste, la dictée n'est pas à refaire. */
  const settleUnread = (heard: string, why: string) => {
    if (heard && !handsFreeRef.current) {
      onTextRef.current(heard, false);
      setUnsentMessage(true);
      toast.error(`Dictée pas relue (${why}) : vérifie le texte écrit en direct`);
    } else {
      onLiveRef.current?.(null);
      toast.error(`Dictée impossible : ${why}`);
      if (handsFreeRef.current) onFailRef.current?.();
    }
  };

  const phoneEnded = (e: PhoneEnd) => {
    phone.current = null;
    if (timer.current) window.clearInterval(timer.current);
    timer.current = null;
    if (unmounted.current) return;
    if (e.cancelled) onLiveRef.current?.(null);
    else if (e.sure) settle(e.text);
    else settleUnread(e.text, e.error);
    setState('idle');
  };

  const countSeconds = () => {
    setSeconds(0);
    setState('recording');
    timer.current = window.setInterval(() => {
      setSeconds((s) => {
        if (s + 1 >= (handsFreeRef.current ? 45 : MAX_S)) stop();
        return s + 1;
      });
    }, 1000);
  };

  const transcribe = async (blob: Blob, heard: Heard) => {
    setState('transcribing');
    try {
      const r = await fetch('/backend/api/voice/stt', { method: 'POST', body: audioForm(blob) });
      // Sans transcription sur la machine maison, le texte de macOS est la dictée.
      if (r.status === 503 && heard.whole) {
        const own = await heard.text;
        if (!unmounted.current) settle(own);
        return;
      }
      if (r.status === 503)
        throw new Error(
          'la transcription n’est pas installée sur la machine maison (installateur avec --voice)'
        );
      if (!r.ok) throw new Error(httpMessage(r.status));
      const text = String(((await r.json()) as { text?: string }).text ?? '').trim();
      if (unmounted.current) return; // plus de champ où écrire : rien n'attend d'être envoyé
      // Deux oreilles : la relecture écarte parfois une phrase courte ou dite bas que macOS a écrite.
      const own = !text && heard.whole && !handsFreeRef.current ? await heard.text : '';
      if (unmounted.current) return;
      if (own) settleUnread(own, 'rien entendu à la relecture');
      else settle(text);
    } catch (e) {
      if (unmounted.current) return;
      const text = await heard.text;
      if (unmounted.current) return;
      settleUnread(text, errorText(e));
    } finally {
      setState('idle');
    }
  };

  const start = async () => {
    if (starting.current || phone.current || (rec.current && rec.current.state !== 'inactive'))
      return;
    starting.current = true;
    try {
      if (!handsFreeRef.current) {
        const p = await startPhoneDictation({
          text: (t) => onLiveRef.current?.(t),
          end: phoneEnded,
        });
        if (p && unmounted.current) {
          p.cancel();
          return;
        }
        if (p) {
          phone.current = p;
          countSeconds();
          return;
        }
        // Autre appli ouverte entre-temps : pas de micro derrière.
        if (unmounted.current || document.visibilityState === 'hidden') return;
      }
      const stream = await openMic();
      if (unmounted.current || document.visibilityState === 'hidden') {
        stream.getTracks().forEach((t) => t.stop());
        return;
      }
      const mime = ['audio/webm;codecs=opus', 'audio/mp4', 'audio/ogg'].find((m) =>
        MediaRecorder.isTypeSupported?.(m)
      );
      // 32 kbit/s : largement assez pour une voix, et léger à renvoyer pour le texte en direct.
      const r = new MediaRecorder(stream, {
        ...(mime ? { mimeType: mime } : {}),
        audioBitsPerSecond: 32000,
      });
      chunks.current = [];
      r.ondataavailable = (e) => e.data.size > 0 && chunks.current.push(e.data);
      r.onstop = () => {
        stream.getTracks().forEach((t) => t.stop());
        stopListening();
        const heard = endLive(!discard.current);
        unduck();
        // Appli Android : son remis hors du mode « appel » (écouteurs Bluetooth rendus à la musique).
        window.setTimeout(shellAudioReset, 300);
        const blob = new Blob(chunks.current, { type: r.mimeType });
        if (discard.current) {
          // Rien dit (mains libres) ou « Terminer » : pas de transcription.
          const silent = handsFreeRef.current;
          discard.current = false;
          setState('idle');
          onLiveRef.current?.(null);
          if (silent) onNothingRef.current?.();
        } else if (blob.size > 0) void transcribe(blob, heard);
        else
          // Enregistrement vide : rien à relire, mais macOS a pu entendre.
          void heard.text.then((text) => {
            if (unmounted.current) return;
            if (heard.whole && text) settleUnread(text, 'enregistrement vide');
            else if (handsFreeRef.current) onFailRef.current?.();
            setState('idle');
          });
      };
      rec.current = r;
      discard.current = false;
      r.start(250);
      if (handsFreeRef.current) watchSilence(stream);
      else {
        // Musique baissée pendant la dictée, comme sous un GPS (la conversation vocale le fait elle-même).
        ducked.current = true;
        shellDuck(true);
      }
      goLive(r);
      countSeconds();
    } catch {
      if (unmounted.current) return;
      toast.error('Micro refusé ou indisponible (autorise-le dans le navigateur)');
      setState('idle');
      if (handsFreeRef.current) onFailRef.current?.();
    } finally {
      starting.current = false;
    }
  };

  // Page cachée (autre appli, écran éteint) pendant une dictée : l'enregistrement s'arrête et part à la transcription,
  // le micro est rendu. Ouvert derrière une autre appli, il gardait les écouteurs Bluetooth en mode « appel »
  // (musique muette dans les oreilles).
  const stopRef = useRef(stop);
  useEffect(() => {
    stopRef.current = stop;
  });
  useEffect(() => {
    const hidden = () => {
      if (
        document.visibilityState === 'hidden' &&
        (phone.current || rec.current?.state === 'recording')
      ) {
        // Conversation vocale : elle s'arrête là, rien ne part. Dit avant l'arrêt : le « Terminer » qui suit arrivait
        // parfois après lui, et la phrase coupée était transcrite et envoyée.
        if (handsFreeRef.current) {
          handsFreeRef.current = false;
          discard.current = true;
        }
        stopRef.current();
      }
    };
    document.addEventListener('visibilitychange', hidden);
    return () => document.removeEventListener('visibilitychange', hidden);
  }, []);

  // Dernière version de start pour le démarrage sans appui (l'effet ne dépend que de la demande).
  const startRef = useRef(start);
  useEffect(() => {
    startRef.current = start;
  });
  useEffect(() => {
    if (!autoStart) return;
    onAutoStart?.();
    if (!supported) {
      if (!handsFreeRef.current) return;
      toast.error('Ce navigateur ne donne pas accès au micro');
      onFailRef.current?.();
    } else if (!phone.current && rec.current?.state !== 'recording') void startRef.current();
  }, [autoStart, onAutoStart, supported]);

  // « Terminer » la conversation vocale : l'enregistrement en cours part à la poubelle, sans rien envoyer.
  const firstCancel = useRef(cancelKey);
  useEffect(() => {
    if (cancelKey === firstCancel.current) return;
    if (phone.current) {
      phone.current.cancel();
      phoneEnded({ text: '', sure: false, error: '', cancelled: true });
    }
    if (rec.current && rec.current.state !== 'inactive') {
      handsFreeRef.current = false; // pas de « rien entendu » : c'est toi qui arrêtes
      discard.current = true;
      stop();
    }
  }, [cancelKey]); // eslint-disable-line react-hooks/exhaustive-deps

  // « Envoyer » pendant la dictée : elle s'arrête, et son texte final arrive par onText.
  const firstStop = useRef(stopKey);
  useEffect(() => {
    if (stopKey === firstStop.current) return;
    stopRef.current();
  }, [stopKey]);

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
        'hit-44 relative flex h-[38px] min-w-[38px] shrink-0 items-center justify-center gap-1 rounded-full px-2.5 transition-colors lg:h-9',
        state === 'recording' ? 'bg-[#d70015] text-white' : 'text-label hover:bg-white/[0.08]'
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
