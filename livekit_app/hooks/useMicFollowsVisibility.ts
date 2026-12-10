'use client';

import { useEffect } from 'react';
import { useLocalParticipant } from '@livekit/components-react';

/**
 * Micro coupé dès que Jarvis n'est plus à l'écran (fenêtre masquée par ⌥Espace, écran du téléphone
 * verrouillé, autre appli au premier plan), rétabli au retour s'il était ouvert. Sans cela, l'orbe
 * masquée continuerait d'écouter la pièce et répondrait à la télé.
 */
export function useMicFollowsVisibility(isConnected: boolean) {
  const { localParticipant } = useLocalParticipant();

  useEffect(() => {
    if (!isConnected) return;
    let wasOn: boolean | null = null;
    const sync = () => {
      if (document.hidden) {
        if (wasOn === null) wasOn = localParticipant.isMicrophoneEnabled;
        void localParticipant.setMicrophoneEnabled(false);
      } else if (wasOn !== null) {
        void localParticipant.setMicrophoneEnabled(wasOn);
        wasOn = null;
      }
    };
    document.addEventListener('visibilitychange', sync);
    sync();
    return () => document.removeEventListener('visibilitychange', sync);
  }, [isConnected, localParticipant]);
}
