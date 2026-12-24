'use client';

// Réglages > Appareils : code d'appairage (et QR code à scanner) pour un nouvel appareil, appareils
// appairés (renommer, retirer),
// clés API pour les clients Ollama et OpenAI.
import { useCallback, useEffect, useState } from 'react';
import {
  AudioLines,
  Check,
  Copy,
  KeyRound,
  Laptop,
  Loader2,
  Pencil,
  Plus,
  Smartphone,
  Trash2,
} from 'lucide-react';
import QRCode from 'qrcode';
import { toast } from 'sonner';
import { httpMessage } from './http';
import { SectionHeader, cx } from './ui';

type Device = {
  id: string;
  label: string;
  kind: 'browser' | 'app' | 'api' | 'voice';
  created: number;
  last_seen: number;
  /** Nova Studio sur cet appareil, dite par l'appli à son ouverture. */
  app?: { platform: string; version: string; version_code: number } | null;
};

function since(ts: number): string {
  const d = Math.max(0, Date.now() / 1000 - ts);
  if (d < 120) return 'à l’instant';
  if (d < 3600) return `il y a ${Math.floor(d / 60)} min`;
  if (d < 86400) return `il y a ${Math.floor(d / 3600)} h`;
  return `il y a ${Math.floor(d / 86400)} j`;
}

async function copy(text: string) {
  try {
    await navigator.clipboard.writeText(text);
    toast.success('Copié');
  } catch {
    toast.error('Copie refusée : sélectionne le texte à la main');
  }
}

export function DevicesSection({ open }: { open: boolean }) {
  const [list, setList] = useState<Device[] | null>(null);
  const [current, setCurrent] = useState<string | null>(null);
  const [code, setCode] = useState<{
    code: string;
    until: number;
    urls: string[];
    id?: string;
  } | null>(null);
  // Code tué par trop d'erreurs (5 par appareil, 30 en tout) : l'écran le dit au lieu de l'afficher encore.
  const [exhausted, setExhausted] = useState(false);
  const [now, setNow] = useState(() => Date.now());
  const [apiKey, setApiKey] = useState<string | null>(null);
  const [armed, setArmed] = useState<string | null>(null);
  const [qr, setQr] = useState<string | null>(null);
  const [editing, setEditing] = useState<{ id: string; label: string } | null>(null);
  // Action en cours (code, clé) : le bouton le dit tout de suite au lieu de rester muet jusqu'à la réponse.
  const [pending, setPending] = useState<'code' | 'key' | null>(null);

  const load = useCallback(async () => {
    try {
      const r = await fetch('/backend/api/devices', { cache: 'no-store' });
      if (!r.ok) return;
      const data = (await r.json()) as { devices: Device[]; current: string | null };
      setList(data.devices);
      setCurrent(data.current);
    } catch {
      /* hors connexion */
    }
  }, []);
  useEffect(() => {
    if (open) void load();
  }, [open, load]);

  // Compte à rebours du code ; il disparaît à l'expiration.
  useEffect(() => {
    if (!code) return;
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, [code]);
  const left = code ? Math.max(0, Math.round((code.until - now) / 1000)) : 0;
  useEffect(() => {
    if (code && left === 0) setCode(null);
  }, [code, left]);

  // État du code affiché, relu toutes les 3 s : épuisé, il faut en créer un autre ; utilisé, la liste change.
  const codeId = code?.id;
  useEffect(() => {
    if (!codeId) return;
    const t = setInterval(async () => {
      try {
        const r = await fetch(`/backend/api/pair/code/${encodeURIComponent(codeId)}`, {
          cache: 'no-store',
        });
        if (!r.ok) return;
        const { state } = (await r.json()) as { state: string };
        if (state === 'exhausted') {
          setCode(null);
          setExhausted(true);
        } else if (state === 'used') {
          setCode(null);
          void load();
        } else if (state !== 'active') {
          setCode(null);
        }
      } catch {
        /* hors connexion : on réessaie au prochain tour */
      }
    }, 3000);
    return () => clearInterval(t);
  }, [codeId, load]);

  const newCode = async () => {
    if (pending) return;
    setPending('code');
    try {
      const r = await fetch('/backend/api/pair/code', { method: 'POST' });
      if (!r.ok) throw new Error(httpMessage(r.status));
      const data = (await r.json()) as {
        code: string;
        expires_in: number;
        urls?: string[];
        id?: string;
      };
      setNow(Date.now());
      setExhausted(false);
      setCode({
        code: data.code,
        until: Date.now() + data.expires_in * 1000,
        urls: data.urls ?? [],
        id: data.id,
      });
    } catch (e) {
      toast.error(
        `Code non créé : ${e instanceof TypeError ? 'Nova est injoignable' : (e as Error).message}`
      );
    } finally {
      setPending(null);
    }
  };

  const revoke = async (d: Device) => {
    if (armed !== d.id) {
      setArmed(d.id);
      setTimeout(() => setArmed((a) => (a === d.id ? null : a)), 4000);
      return;
    }
    setArmed(null);
    // Retiré de la liste tout de suite ; il revient si le retrait échoue (relecture ci-dessous).
    setList((cur) => cur?.filter((x) => x.id !== d.id) ?? cur);
    const r = await fetch(`/backend/api/devices/${encodeURIComponent(d.id)}`, {
      method: 'DELETE',
    }).catch(() => null);
    // Le retrait coupe aussi ses notifications : un téléphone perdu ne reçoit plus rien.
    if (r?.ok) toast.success(`${d.label} retiré, ses notifications sont coupées`);
    else toast.error(r ? 'Retrait impossible' : 'Retrait impossible : Nova est injoignable');
    void load();
  };

  const createKey = async () => {
    if (pending) return;
    setPending('key');
    const r = await fetch('/backend/api/devices/api-key', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ label: 'Clé API' }),
    })
      .catch(() => null)
      .finally(() => setPending(null));
    if (!r?.ok) {
      toast.error(r ? 'Clé non créée' : 'Clé non créée : Nova est injoignable');
      return;
    }
    setApiKey(((await r.json()) as { key: string }).key);
    void load();
  };

  const origin = typeof window !== 'undefined' ? window.location.origin : '';
  // Studio ouvert sur l'adresse de bouclage et adresse du tailnet inconnue (pas de Tailscale, ou
  // Docker) : un autre appareil ne peut rien faire de 127.0.0.1, qui le désigne lui-même. Pas de QR.
  const loopback = /^https?:\/\/(127(\.\d+){3}|localhost|\[::1\])(:\d+)?$/i.test(origin);
  const openUrl = code ? (code.urls[0] ?? (loopback ? null : `${origin}/`)) : null;
  // QR code : l'adresse à ouvrir, code dans le fragment (#pair=…), jamais envoyé au serveur ni journalisé.
  const pairUrl = code && openUrl ? `${openUrl.replace(/\/$/, '')}/#pair=${code.code}` : null;
  useEffect(() => {
    if (!pairUrl) {
      setQr(null);
      return;
    }
    let alive = true;
    QRCode.toDataURL(pairUrl, {
      margin: 1,
      width: 360,
      color: { dark: '#000000', light: '#ffffff' },
    })
      .then((url) => alive && setQr(url))
      .catch(() => alive && setQr(null));
    return () => {
      alive = false;
    };
  }, [pairUrl]);

  const saveName = async () => {
    if (!editing) return;
    const label = editing.label.trim();
    const id = editing.id;
    setEditing(null);
    if (!label) return;
    // Nouveau nom affiché tout de suite ; la relecture remet l'ancien si l'enregistrement échoue.
    setList((cur) => cur?.map((x) => (x.id === id ? { ...x, label } : x)) ?? cur);
    const r = await fetch(`/backend/api/devices/${encodeURIComponent(id)}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ label }),
    }).catch(() => null);
    if (!r?.ok) toast.error('Nom non enregistré');
    void load();
  };

  return (
    <section aria-labelledby="settings-devices" className="space-y-2">
      <SectionHeader>
        <span id="settings-devices" className="text-label-2 text-footnote font-semibold uppercase">
          Appareils
        </span>
      </SectionHeader>

      <div className="cell rounded-card px-4 py-3.5">
        {code ? (
          <div className="space-y-2 text-center" role="status">
            <p className="text-label-2 text-footnote">
              Code d’appairage, valable encore {Math.floor(left / 60)} min{' '}
              {String(left % 60).padStart(2, '0')} s
            </p>
            {qr && (
              // eslint-disable-next-line @next/next/no-img-element
              <img
                src={qr}
                alt={`QR code d’appairage : ${pairUrl}`}
                width={180}
                height={180}
                className="mx-auto rounded-[12px] bg-white p-1.5"
              />
            )}
            <p className="text-label font-mono text-[40px] font-semibold tracking-[0.3em]">
              {code.code}
            </p>
            {openUrl ? (
              <p className="text-label-2 text-footnote">
                Sur le nouvel appareil, ouvre{' '}
                <span className="text-label break-all select-all">{openUrl}</span>
                {code.urls.length === 0 && ' (ou l’adresse Tailscale de la machine maison)'} et
                entre ce code, ou scanne le QR code avec l’appareil photo du téléphone. L’appli Nova
                d’Android le scanne aussi à son premier lancement (« Scanner le QR code »). Usage
                unique. L’adresse ne s’ouvre pas ? Sur la machine maison : « tailscale serve --bg
                --https=8430 http://127.0.0.1:8430 » (ou l’installateur avec --tailscale).
              </p>
            ) : (
              <p className="text-label-2 text-footnote">
                Adresse Tailscale de la machine maison introuvable : les autres appareils passent
                par Tailscale (README, « Utiliser Nova depuis le téléphone »). Sur le nouvel
                appareil, ouvre l’adresse en .ts.net de la machine maison, port 8430, et entre ce
                code. Usage unique.
              </p>
            )}
          </div>
        ) : (
          <>
            {exhausted && (
              <p className="text-sys-red text-footnote mb-2" role="alert">
                Code épuisé, génère-en un autre
              </p>
            )}
            <button
              type="button"
              onClick={() => void newCode()}
              className="text-sys-blue text-body lg:text-subhead flex min-h-11 w-full items-center gap-3 text-left font-semibold"
            >
              {pending === 'code' ? (
                <Loader2 className="h-4 w-4 animate-spin" aria-hidden />
              ) : (
                <Plus className="h-4 w-4" />
              )}{' '}
              {pending === 'code' ? 'Création du code…' : 'Appairer un appareil'}
            </button>
          </>
        )}
      </div>

      {list && list.length > 0 && (
        <ul className="cell rounded-card divide-inset overflow-hidden [--sep-inset:44px]">
          {list.map((d) => {
            const Icon =
              d.kind === 'api'
                ? KeyRound
                : d.kind === 'app'
                  ? Laptop
                  : d.kind === 'voice'
                    ? AudioLines
                    : Smartphone;
            return (
              <li key={d.id} className="flex items-center gap-3 px-4 py-2.5">
                <Icon className="text-label-2 h-4 w-4 shrink-0" />
                <div className="min-w-0 flex-1">
                  {editing?.id === d.id ? (
                    <form
                      onSubmit={(e) => {
                        e.preventDefault();
                        void saveName();
                      }}
                      className="flex items-center gap-1.5"
                    >
                      <input
                        autoFocus
                        value={editing.label}
                        maxLength={60}
                        aria-label="Nouveau nom de l’appareil"
                        onChange={(e) => setEditing({ id: d.id, label: e.target.value })}
                        onKeyDown={(e) =>
                          e.key === 'Escape' && (e.stopPropagation(), setEditing(null))
                        }
                        className="bg-fill-2 text-label text-body lg:text-subhead focus-visible:ring-sys-blue min-w-0 flex-1 rounded-[8px] px-2 py-1 outline-none focus-visible:ring-2"
                      />
                      <button
                        type="submit"
                        aria-label="Enregistrer le nom"
                        className="text-sys-blue hit-44 relative flex h-7 w-7 items-center justify-center"
                      >
                        <Check className="h-4 w-4" />
                      </button>
                    </form>
                  ) : (
                    <p className="text-label text-body lg:text-subhead flex flex-wrap items-center gap-x-1.5">
                      {/* Nom en entier, sur deux lignes au besoin (« Mac · machine maison · cet appareil »). */}
                      <span className="min-w-0 break-words">{d.label}</span>
                      {d.id === current && (
                        <span className="text-sys-green shrink-0">· cet appareil</span>
                      )}
                      <button
                        type="button"
                        onClick={() => setEditing({ id: d.id, label: d.label })}
                        aria-label={`Renommer ${d.label}`}
                        className="text-label-3 hover:text-label hit-44 relative flex h-6 w-6 shrink-0 items-center justify-center"
                      >
                        <Pencil className="h-3 w-3" />
                      </button>
                    </p>
                  )}
                  <p className="text-label-2 text-footnote">
                    {d.kind === 'api'
                      ? 'Clé API'
                      : d.kind === 'app'
                        ? 'App et outils locaux'
                        : d.kind === 'voice'
                          ? 'Agent vocal, API OpenAI seulement'
                          : 'Navigateur'}{' '}
                    {d.app
                      ? `· appli ${d.app.version}${d.app.version_code ? ` (n° ${d.app.version_code})` : ''} `
                      : ''}
                    · vu {since(d.last_seen)}
                  </p>
                </div>
                {/* Jetons de la machine (outils locaux, agent vocal) : les retirer couperait Nova lui-même. */}
                {d.kind !== 'app' && d.kind !== 'voice' && (
                  <button
                    type="button"
                    onClick={() => void revoke(d)}
                    aria-label={
                      armed === d.id ? `Confirmer le retrait de ${d.label}` : `Retirer ${d.label}`
                    }
                    className={cx(
                      'hit-44 relative flex h-8 items-center justify-center gap-1 rounded-full px-2.5 text-[13px] font-semibold',
                      armed === d.id ? 'bg-sys-red text-white' : 'bg-fill-2 text-label-2'
                    )}
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                    {armed === d.id && 'Retirer'}
                  </button>
                )}
              </li>
            );
          })}
        </ul>
      )}

      <div className="cell rounded-card space-y-2 px-4 py-3">
        {apiKey ? (
          <>
            <p className="text-label-2 text-footnote">
              Clé pour un client Ollama ou OpenAI (en-tête « Authorization: Bearer … »). Elle ne
              sera plus affichée : copie-la maintenant.
            </p>
            <div className="flex items-center gap-2">
              <code className="bg-fill-2 text-label min-w-0 flex-1 rounded-[10px] px-2.5 py-2 text-[12px] break-all">
                {apiKey}
              </code>
              <button
                type="button"
                onClick={() => void copy(apiKey)}
                aria-label="Copier la clé"
                className="bg-fill-2 text-label hit-44 relative flex h-8 w-8 items-center justify-center rounded-full"
              >
                <Copy className="h-4 w-4" />
              </button>
            </div>
          </>
        ) : (
          <button
            type="button"
            onClick={() => void createKey()}
            className="text-label text-body lg:text-subhead flex min-h-11 w-full items-center gap-3 text-left"
          >
            {pending === 'key' ? (
              <Loader2 className="text-label-2 h-4 w-4 animate-spin" aria-hidden />
            ) : (
              <KeyRound className="text-label-2 h-4 w-4" />
            )}{' '}
            {pending === 'key' ? 'Création de la clé…' : 'Créer une clé API (Ollama, OpenAI)'}
          </button>
        )}
      </div>
    </section>
  );
}
