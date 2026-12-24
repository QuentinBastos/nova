'use client';

// Réglages > Spotify : musique à la voix (« mets-moi du Zutomayo »). L'utilisateur crée une appli « Nova » sur
// developer.spotify.com (Client ID, sans secret), puis relie son compte une fois (backend/spotify.py). Nova pilote
// ensuite le Spotify ouvert sur son téléphone : lancer, pause, suivant, volume.
import { useCallback, useEffect, useState } from 'react';
import { toast } from 'sonner';
import { Waiting } from './SettingsRows';
import { errorText, httpMessage } from './http';
import { SectionHeader } from './ui';

type Status = { client_id: string; linked: boolean; account: string; callback: string };

const DASHBOARD = 'https://developer.spotify.com/dashboard';

export function SpotifySection({ open }: { open: boolean }) {
  const [s, setS] = useState<Status | null>(null);
  const [cid, setCid] = useState('');
  const [failed, setFailed] = useState(false);
  const [busy, setBusy] = useState(false);
  const origin = typeof window === 'undefined' ? '' : window.location.origin;
  // Adresse de retour à déclarer dans l'appli Spotify : celle de ce Studio (Spotify n'accepte en clair que
  // 127.0.0.1 ; ailleurs, l'adresse https de Tailscale).
  const usable =
    /^http:\/\/127\.0\.0\.1(:\d+)?$/.test(origin) ||
    /^https:\/\/[^/]+\.ts\.net(:\d+)?$/.test(origin);

  const load = useCallback(async () => {
    try {
      const r = await fetch('/backend/api/spotify/status', { cache: 'no-store' });
      if (!r.ok) throw new Error(String(r.status));
      const data = (await r.json()) as Status;
      setS(data);
      setCid(data.client_id);
    } catch {
      setFailed(true);
    }
  }, []);
  useEffect(() => {
    if (!open) return;
    void load();
    // Retour de la page de Spotify (ouverte dans Chrome sur le téléphone, dans un onglet ailleurs) : l'état
    // « relié » se relit dès que Nova revient à l'écran.
    const again = () => {
      if (document.visibilityState === 'visible') void load();
    };
    document.addEventListener('visibilitychange', again);
    window.addEventListener('focus', again);
    return () => {
      document.removeEventListener('visibilitychange', again);
      window.removeEventListener('focus', again);
    };
  }, [open, load]);

  const post = async (path: string, body: unknown) => {
    setBusy(true);
    try {
      const r = await fetch(`/backend/api/spotify/${path}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
      const data = (await r.json().catch(() => null)) as (Status & { detail?: string }) | null;
      if (!r.ok) throw new Error(data?.detail || httpMessage(r.status, true));
      if (data) {
        setS(data);
        setCid(data.client_id);
      }
      return true;
    } catch (e) {
      toast.error(errorText(e, true));
      return false;
    } finally {
      setBusy(false);
    }
  };

  if (!s) return <Waiting error={failed ? 'Nova est injoignable.' : undefined} />;
  const callback = `${origin}${s.callback}`;
  return (
    <section aria-labelledby="settings-spotify" id="settings-spotify-anchor" className="space-y-2">
      <SectionHeader>
        <span id="settings-spotify" className="text-label-2 text-footnote font-semibold uppercase">
          Spotify
        </span>
      </SectionHeader>
      <div className="cell rounded-card space-y-3 px-4 py-3">
        <p className="text-label-2 text-footnote">
          « Mets-moi du Zutomayo », « pause », « suivant » : Nova pilote le Spotify ouvert sur ton
          téléphone (compte Premium).
          {s.linked
            ? ` Relié${s.account ? ` (${s.account})` : ''}.`
            : ' Une fois : crée une appli « Nova » sur developer.spotify.com, colle son Client ID ici, puis relie ton compte.'}
        </p>
        {!s.linked && (
          <ol className="text-label-2 text-footnote list-decimal space-y-1 pl-5">
            <li>
              <a href={DASHBOARD} target="_blank" rel="noreferrer" className="text-sys-blue">
                developer.spotify.com
              </a>{' '}
              → Create app, API « Web API ».
            </li>
            <li>
              Redirect URI :{' '}
              <span className="text-label font-mono break-all select-all">{callback}</span>
            </li>
            <li>Copie le Client ID (Settings) ci-dessous.</li>
          </ol>
        )}
        <div className="flex items-center gap-2">
          <input
            aria-label="Client ID de l'appli Spotify"
            value={cid}
            onChange={(e) => setCid(e.target.value.trim())}
            placeholder="Client ID (32 caractères)"
            spellCheck={false}
            autoCapitalize="off"
            className="bg-fill-2 text-label min-w-0 flex-1 rounded-[10px] px-2.5 py-1.5 font-mono text-[16px] lg:text-[13px]"
          />
          {cid !== s.client_id && (
            <button
              type="button"
              disabled={busy}
              onClick={() => void post('client', { client_id: cid })}
              className="text-sys-blue text-body lg:text-subhead hit-44 relative font-semibold disabled:opacity-50"
            >
              Enregistrer
            </button>
          )}
        </div>
        <div className="flex items-center gap-4">
          {s.client_id && cid === s.client_id && (
            <button
              type="button"
              disabled={!usable}
              onClick={() => {
                window.location.href = `/backend/api/spotify/login?origin=${encodeURIComponent(origin)}`;
              }}
              className="text-sys-blue text-body lg:text-subhead hit-44 relative font-semibold disabled:opacity-50"
            >
              {s.linked ? 'Relier un autre compte' : 'Relier mon compte'}
            </button>
          )}
          {s.linked && (
            <button
              type="button"
              disabled={busy}
              onClick={() => void post('forget', {})}
              className="text-sys-red text-body lg:text-subhead hit-44 relative font-semibold disabled:opacity-50"
            >
              Délier
            </button>
          )}
        </div>
        {s.client_id && !usable && (
          <p className="text-label-2 text-footnote">
            Pour relier ton compte, ouvre Nova sur la machine maison (127.0.0.1) ou par son adresse
            Tailscale (https://….ts.net).
          </p>
        )}
      </div>
    </section>
  );
}
