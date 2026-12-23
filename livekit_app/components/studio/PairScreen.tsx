'use client';

// Écran d'appairage : un appareil qui n'a pas encore de jeton entre le code à 6 chiffres affiché sur
// un appareil déjà appairé (Réglages > Appareils) ou par `python -m backend.devices code`.
import { useEffect, useRef, useState } from 'react';
import { KeyRound, Loader2 } from 'lucide-react';
import { httpMessage } from './http';

/** Modèle lu dans l'agent utilisateur, ou « Android » quand il n'en dit rien (« K », « Mobile »). */
export function androidModel(raw: string): string {
  const model = raw.trim();
  return model.length > 1 && !/^(mobile|tablet)$/i.test(model) ? model : 'Android';
}

/** Nom proposé pour l'appareil, d'après le navigateur (modifiable). */
export function guessDeviceName(): string {
  if (typeof navigator === 'undefined') return 'Appareil';
  const ua = navigator.userAgent;
  const standalone =
    typeof window !== 'undefined' && window.matchMedia?.('(display-mode: standalone)').matches;
  const app = standalone ? ' (appli)' : '';
  if (/iPhone/.test(ua)) return `iPhone${app}`;
  if (/iPad/.test(ua) || (/Macintosh/.test(ua) && navigator.maxTouchPoints > 1))
    return `iPad${app}`;
  const android = ua.match(/Android[^;]*;\s*([^;)]+?)(?:\s+Build|\))/);
  // Chrome récent n'envoie plus le modèle mais un « K » figé : on dit alors « Android ».
  if (android) return `${androidModel(android[1])}${app}`;
  if (/Android/.test(ua)) return `Android${app}`;
  if (/Windows/.test(ua)) return `PC Windows${app}`;
  if (/Macintosh/.test(ua)) return `Mac${app}`;
  if (/Linux/.test(ua)) return `Linux${app}`;
  return `Appareil${app}`;
}

export function PairScreen({ onPaired }: { onPaired: () => void }) {
  const [code, setCode] = useState('');
  const [name, setName] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);

  // QR code scanné : l'adresse porte le code dans son fragment (#pair=123456), retiré de l'adresse aussitôt.
  const [fromQr, setFromQr] = useState<string | null>(null);
  useEffect(() => {
    setName(guessDeviceName());
    const m = window.location.hash.match(/pair=(\d{6})/);
    if (m) {
      window.history.replaceState(
        window.history.state,
        '',
        window.location.pathname + window.location.search
      );
      setCode(m[1]);
      setFromQr(m[1]);
    } else {
      inputRef.current?.focus();
    }
  }, []);

  const digits = code.replace(/\D/g, '').slice(0, 6);

  const submit = async (e?: React.FormEvent) => {
    e?.preventDefault();
    if (digits.length !== 6 || busy) return;
    setBusy(true);
    setError(null);
    try {
      const r = await fetch('/backend/api/pair/claim', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ code: digits, label: name.trim() || guessDeviceName() }),
      });
      if (!r.ok) {
        const body = (await r.json().catch(() => null)) as { detail?: unknown } | null;
        // 502 à 504 : le Studio répond mais Nova redémarre (mise à jour, relance) : rien de faux dans le code.
        throw new Error(
          typeof body?.detail === 'string'
            ? body.detail
            : r.status >= 502 && r.status <= 504
              ? 'Nova redémarre : réessaie dans quelques secondes (le code reste valable)'
              : httpMessage(r.status, true)
        );
      }
      onPaired();
    } catch (err) {
      // Réseau coupé : TypeError, au texte propre à chaque navigateur (Safari : « Load failed »).
      setError(
        err instanceof TypeError
          ? 'Machine maison injoignable : vérifie la connexion (Tailscale) puis réessaie.'
          : (err as Error).message
      );
      setCode('');
      inputRef.current?.focus();
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="flex min-h-dvh items-center justify-center px-4 pt-[env(safe-area-inset-top)] pb-[env(safe-area-inset-bottom)]">
      <form onSubmit={submit} className="w-full max-w-sm">
        <div className="mb-6 text-center">
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img src="/icons/nova-mark.svg" alt="" className="mx-auto mb-3 h-12 w-12" />
          <h1 className="text-label text-title2 font-bold tracking-tight">Appairer cet appareil</h1>
          <p className="text-label-2 text-subhead mx-auto mt-2 max-w-xs">
            Sur un appareil déjà connecté à Nova (ou sur la machine maison), ouvre Réglages puis «
            Appairer un appareil », et entre ici le code affiché.
          </p>
        </div>
        <div className="cell rounded-card space-y-4 px-5 py-5">
          <label className="block space-y-1.5">
            <span className="text-label text-subhead font-semibold">Code à 6 chiffres</span>
            <input
              ref={inputRef}
              value={digits}
              onChange={(e) => setCode(e.target.value)}
              inputMode="numeric"
              autoComplete="one-time-code"
              pattern="[0-9]*"
              maxLength={6}
              placeholder="000000"
              aria-invalid={Boolean(error)}
              className="bg-fill-2 text-label placeholder:text-label-4 focus-visible:ring-sys-blue w-full rounded-[12px] px-3.5 py-3 text-center font-mono text-[28px] tracking-[0.35em] outline-none focus-visible:ring-2"
            />
          </label>
          <label className="block space-y-1.5">
            <span className="text-label text-subhead font-semibold">Nom de cet appareil</span>
            <input
              value={name}
              onChange={(e) => setName(e.target.value)}
              maxLength={60}
              className="bg-fill-2 text-label text-body focus-visible:ring-sys-blue w-full rounded-[12px] px-3.5 py-2.5 outline-none focus-visible:ring-2"
            />
          </label>
          {fromQr && !error && (
            <p className="text-sys-green text-footnote" role="status">
              Code rempli depuis le QR code : vérifie le nom de l’appareil puis touche « Appairer ».
            </p>
          )}
          {error && (
            <p
              role="alert"
              className="bg-sys-red/15 text-sys-red text-footnote rounded-[12px] px-3.5 py-2.5"
            >
              {error}
            </p>
          )}
          <button
            type="submit"
            disabled={digits.length !== 6 || busy}
            className="btn-tint text-headline flex h-12 w-full items-center justify-center gap-2 rounded-full font-semibold disabled:opacity-40"
          >
            {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <KeyRound className="h-4 w-4" />}
            Appairer
          </button>
        </div>
        <p className="text-label-3 text-footnote mt-4 text-center">
          Sans accès à un appareil connecté : sur la machine maison, lance
          <br />
          <code className="text-label-2">python -m backend.devices code</code> dans le dossier de
          Nova.
        </p>
      </form>
    </div>
  );
}
