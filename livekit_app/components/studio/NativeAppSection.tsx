'use client';

// Réglages > Nova Studio : l'appli native (native_app/) construite par la machine maison, et sa mise à jour.
// L'interface est servie par la machine maison et se met à jour seule ; seule l'appli elle-même (la fenêtre,
// l'écran « Nova injoignable ») a besoin d'une mise à jour. La page ne parle à l'appli qu'en ouvrant une adresse
// réservée de sa propre origine, que l'appli intercepte (native_app/src-tauri/src/update.rs) :
// - Android : ticket à usage unique (backend/native.py), puis l'appli télécharge l'APK, vérifie son sha256 et
//   ouvre l'installateur d'Android ;
// - Mac : la machine maison reconstruit l'appli en place (scripts/build_native.sh), l'appli propose de se relancer.
import { useCallback, useEffect, useState } from 'react';
import { AppWindow, Loader2 } from 'lucide-react';
import { toast } from 'sonner';
import { SectionHeader, cx } from './ui';

type Platform = {
  build: string;
  version: string;
  version_code?: number;
  file?: string;
  size?: number;
  sha256?: string;
  at?: number;
  installed?: string;
};
type Manifest = {
  platforms: Record<string, Platform>;
  source_build: string;
  status: { state: string; message?: string; at?: number };
  supported: boolean;
  reason: string;
};
type Shell = {
  version: string;
  build: string;
  platform: string;
  /** versionCode Android de l'appli en place (0 : construite à la main). */
  version_code?: number;
  /** Dossier de l'appli sur un Mac : seule celle que la machine maison reconstruit peut se relancer à jour. */
  bundle?: string | null;
  /** Clé de cette session de l'appli, exigée par ses adresses réservées (un lien écrit d'avance ne l'a pas). */
  key?: string;
};

/** L'appli qui affiche cette page (posé par Nova Studio, src/update.rs), sinon null (navigateur, PWA). */
export function novaShell(): Shell | null {
  if (typeof window === 'undefined') return null;
  return ((window as unknown as { __novaShell?: Shell }).__novaShell ?? null) as Shell | null;
}

/** Plateforme du manifeste qui correspond à l'appli (Mac : « macos »). */
function shellKey(shell: Shell): string {
  return shell.platform === 'macos' ? 'macos' : shell.platform;
}

/** Mise à jour proposée à cette appli : une construction différente de la sienne existe pour sa plateforme.
 *  Android : seulement plus haute (Android refuse d'installer un versionCode plus bas). Mac : seulement pour
 *  l'appli que la machine maison a reconstruite en place (un autre Mac ne change pas en se relançant). */
export function shellUpdate(m: Manifest | null, shell: Shell | null): Platform | null {
  if (!m || !shell?.key) return null;
  const p = m.platforms[shellKey(shell)];
  if (!p || !p.build || p.build === shell.build) return null;
  if (shell.platform === 'android') {
    return (p.version_code ?? 0) > (shell.version_code ?? 0) ? p : null;
  }
  if (shell.platform === 'macos') {
    // La machine maison elle-même (page servie en local) et son appli installée, pas un autre Mac au même chemin.
    const home = ['127.0.0.1', 'localhost', '[::1]', '::1'].includes(window.location.hostname);
    return home && p.installed && p.installed === shell.bundle ? p : null;
  }
  return null;
}

function when(at?: number): string {
  if (!at) return '';
  const d = new Date(at * 1000);
  return d.toLocaleString('fr-FR', {
    day: 'numeric',
    month: 'short',
    hour: '2-digit',
    minute: '2-digit',
  });
}

const NAMES: Record<string, string> = { android: 'Android', macos: 'Mac', windows: 'Windows' };

export function NativeAppSection({ open }: { open: boolean }) {
  const [m, setM] = useState<Manifest | null>(null);
  const [busy, setBusy] = useState<'' | 'build' | 'install'>('');
  const shell = novaShell();

  const load = useCallback(async () => {
    try {
      const r = await fetch('/backend/api/native', { cache: 'no-store' });
      if (r.ok) setM((await r.json()) as Manifest);
    } catch {
      /* hors connexion */
    }
  }, []);

  useEffect(() => {
    if (open) void load();
  }, [open, load]);

  // Construction en cours : l'état est relu toutes les 5 s, Réglages ouverts.
  const running = m?.status.state === 'running';
  useEffect(() => {
    if (!open || !running) return;
    const timer = window.setInterval(() => void load(), 5000);
    return () => window.clearInterval(timer);
  }, [open, running, load]);

  // Réponse de l'appli à « Installer » (évènement posé par src/update.rs).
  useEffect(() => {
    const onReply = (e: Event) => {
      const d = (e as CustomEvent<{ action: string; ok: boolean; message: string }>).detail;
      if (!d || d.action !== 'install') return;
      setBusy('');
      if (d.ok) toast.success(d.message);
      else toast.error(d.message);
    };
    window.addEventListener('nova-shell', onReply);
    return () => window.removeEventListener('nova-shell', onReply);
  }, []);

  const build = async () => {
    setBusy('build');
    try {
      const r = await fetch('/backend/api/native/build', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ force: false }),
      });
      if (!r.ok) {
        const body = (await r.json().catch(() => null)) as { detail?: string } | null;
        toast.error(body?.detail ?? 'Construction impossible');
        return;
      }
      toast('Construction de Nova Studio lancée', { description: 'Plusieurs minutes.' });
      await load();
    } catch {
      toast.error('Construction impossible : Nova est injoignable');
    } finally {
      setBusy('');
    }
  };

  const update = shellUpdate(m, shell);
  const install = async () => {
    if (!update?.file || !update.sha256) return;
    setBusy('install');
    try {
      const r = await fetch('/backend/api/native/ticket', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ file: update.file }),
      });
      if (!r.ok) throw new Error(String(r.status));
      const { ticket } = (await r.json()) as { ticket: string };
      const q = new URLSearchParams({
        file: update.file,
        sha256: update.sha256,
        ticket,
        k: shell?.key ?? '',
      });
      // Adresse réservée : l'appli l'intercepte (téléchargement, vérification, installateur d'Android).
      window.location.href = `/__nova_shell__/install?${q}`;
      // Sans réponse de l'appli en 2 min (version trop ancienne pour cette adresse), le bouton revient.
      window.setTimeout(() => setBusy((b) => (b === 'install' ? '' : b)), 120000);
    } catch {
      setBusy('');
      toast.error('Téléchargement impossible : Nova est injoignable');
    }
  };

  if (!m || (!m.supported && Object.keys(m.platforms).length === 0)) return null;
  const outdated = Object.values(m.platforms).some((p) => p.build && p.build !== m.source_build);
  const failed = m.status.state === 'failed';
  return (
    <section aria-labelledby="settings-native" className="space-y-2">
      <SectionHeader>
        <span id="settings-native" className="text-label-2 text-footnote font-semibold uppercase">
          Nova Studio
        </span>
      </SectionHeader>
      <div className="cell rounded-card space-y-2 px-4 py-3">
        <div className="flex items-start gap-3">
          <AppWindow className="text-sys-blue mt-0.5 h-4 w-4 shrink-0" />
          <div className="text-subhead min-w-0 flex-1">
            <p className="text-label">
              {shell
                ? `Cette appli : ${NAMES[shell.platform] ?? shell.platform}, version ${shell.version}`
                : 'Appli native (Mac, Android)'}
            </p>
            {shell?.build === 'dev' && (
              <p className="text-label-3 text-footnote">
                Construite à la main : la mise à jour automatique s’applique à la prochaine
                installation par la machine maison.
              </p>
            )}
          </div>
        </div>

        {update && shell?.platform === 'android' && (
          <button
            type="button"
            onClick={() => void install()}
            disabled={busy === 'install'}
            className="btn-tint text-subhead flex h-9 items-center gap-2 rounded-full px-4 font-semibold disabled:opacity-60"
          >
            {busy === 'install' && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
            {busy === 'install'
              ? 'Téléchargement…'
              : `Installer la mise à jour (${update.version})`}
          </button>
        )}
        {update && shell?.platform === 'macos' && (
          <div className="space-y-1.5">
            <p className="text-footnote text-label">
              Nova Studio a été reconstruite le {when(update.at)}.
            </p>
            <button
              type="button"
              onClick={() => {
                window.location.href = `/__nova_shell__/restart?k=${encodeURIComponent(shell?.key ?? '')}`;
              }}
              className="btn-tint text-subhead h-9 rounded-full px-4 font-semibold"
            >
              Relancer Nova Studio
            </button>
          </div>
        )}

        <ul className="text-footnote text-label-2 space-y-0.5">
          {Object.entries(m.platforms).map(([key, p]) => (
            <li key={key}>
              {NAMES[key] ?? key} : version {p.version}
              {p.version_code ? ` (${p.version_code})` : ''}, construite le {when(p.at)}
              {p.size ? `, ${Math.round(p.size / 1e6)} Mo` : ''}
            </li>
          ))}
          {Object.keys(m.platforms).length === 0 && <li>Pas encore construite.</li>}
        </ul>

        {m.status.message && m.status.state !== 'none' && (
          <p
            role="status"
            className={cx(
              'text-footnote flex items-center gap-2',
              running ? 'text-label-2' : failed ? 'text-sys-red' : 'text-label-3'
            )}
          >
            {running && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
            {m.status.message}
          </p>
        )}

        {m.supported && !running && (
          <div className="space-y-1">
            {outdated && (
              <p className="text-footnote text-sys-orange">
                Les sources de l’appli ont changé depuis la dernière construction.
              </p>
            )}
            <button
              type="button"
              onClick={() => void build()}
              disabled={busy === 'build'}
              className="text-sys-blue text-subhead font-semibold disabled:opacity-50"
            >
              {busy === 'build' ? 'Lancement…' : 'Reconstruire Nova Studio'}
            </button>
            <p className="text-label-3 text-footnote">
              Sur la machine maison : APK Android, et l’appli Mac si elle est installée. Une mise à
              jour de Nova qui touche l’appli la reconstruit aussi.
            </p>
          </div>
        )}
        {!m.supported && <p className="text-footnote text-label-2">{m.reason}</p>}
      </div>
    </section>
  );
}
