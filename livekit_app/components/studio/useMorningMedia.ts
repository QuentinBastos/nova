'use client';

// Flash info parlé (lecteur ouvert par sa notification ou par Aujourd'hui, si la voix de Nova est installée) et
// Spotify relié (mini-lecteur sur les autres vues quand une musique joue).
import { useCallback, useEffect, useState } from 'react';
import type { FlashRequest } from './FlashPlayer';

export function useMorningMedia() {
  const [flashReq, setFlashReq] = useState<FlashRequest | null>(null);
  const [flashVoice, setFlashVoice] = useState(false);
  const closeFlash = useCallback(() => setFlashReq(null), []);
  // Spotify relié (Réglages > Spotify) : mini-lecteur sur les autres vues quand une musique joue.
  const [spotifyLinked, setSpotifyLinked] = useState(false);
  const [miniShown, setMiniShown] = useState(false);
  useEffect(() => {
    fetch('/backend/api/spotify/status', { cache: 'no-store' })
      .then((r) => (r.ok ? r.json() : null))
      .then((d: { linked?: boolean } | null) => setSpotifyLinked(Boolean(d?.linked)))
      .catch(() => undefined);
  }, []);
  const openFlash = useCallback(() => setFlashReq({ n: Date.now() }), []);
  const refreshFlash = useCallback(() => setFlashReq({ fresh: true, n: Date.now() }), []);
  useEffect(() => {
    fetch('/backend/api/flash', { cache: 'no-store' })
      .then((r) => (r.ok ? r.json() : null))
      .then((d: { voice?: boolean } | null) => setFlashVoice(Boolean(d?.voice)))
      .catch(() => undefined);
  }, []);

  return {
    flashReq,
    setFlashReq,
    openFlash,
    refreshFlash,
    closeFlash,
    flashVoice,
    spotifyLinked,
    miniShown,
    setMiniShown,
  };
}
