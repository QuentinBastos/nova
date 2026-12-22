'use client';

// Conversation vocale (« Parler à Nova », bouton des écouteurs) : tu parles, le message part quand tu te tais, Nova
// répond à voix haute, puis écoute de nouveau ; un silence ou « Terminer » y met fin (endTalk et talkTurn, dans
// NovaStudio, passent par l'envoi des messages).
import { useCallback, useEffect, useRef, useState } from 'react';
import { toast } from 'sonner';
import { shellDuck, shellTalk } from './NativeAppSection';

export function useVoiceTalk(setDictateNow: (on: boolean) => void) {
  const [talk, setTalk] = useState<null | 'listening' | 'thinking' | 'speaking'>(null);
  const talkRef = useRef(false);
  const [talkCancel, setTalkCancel] = useState(0);
  // Pendant toute la conversation (écoute, réflexion, réponse lue) : musique baissée par l'appli Android, comme
  // sous un GPS qui parle ; remise à son niveau à la fin.
  const ducked = useRef(false);
  useEffect(() => {
    // Une demande à chaque tour d'écoute, pas à chaque état (réflexion, réponse) : chaque demande est une
    // navigation vers l'appli, espacée de 400 ms des autres (shellGo), qui retardait le « rends la musique » de la
    // fin. Une par tour suffit à repousser le garde-fou de l'appli (NovaDuck.kt : musique rendue d'office après
    // 3 minutes sans demande), qu'une seule demande par conversation aurait laissé expirer en pleine conversation.
    if (talk === 'listening') {
      ducked.current = true;
      shellDuck(true);
    } else if (!talk && ducked.current) {
      ducked.current = false;
      shellDuck(false);
    }
  }, [talk]);
  const startTalk = useCallback(() => {
    // Pendant qu'on parle, Nova charge ses modèles (chat, mémoire, voix) : le premier tour n'attend plus ~30 s.
    void fetch('/backend/api/voice/preload', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: '{}',
    }).catch(() => undefined);
    talkRef.current = true;
    setTalk('listening');
    setDictateNow(true);
  }, [setDictateNow]);
  // Appli Android : la conversation est menée par l'appli (écran verrouillé, téléphone dans la poche) ; ailleurs,
  // ou si le micro n'y est pas encore autorisé, par la page.
  const talkHere = useCallback(async () => {
    if (await shellTalk()) {
      toast('Nova t’écoute, même écran verrouillé : parle après le bip');
      return;
    }
    startTalk();
  }, [startTalk]);

  return { talk, setTalk, talkRef, talkCancel, setTalkCancel, startTalk, talkHere };
}
