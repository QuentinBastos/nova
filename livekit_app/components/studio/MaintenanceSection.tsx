'use client';

// Réglages > Entretien : version et mise à jour en un clic, état de santé (services, erreurs récentes,
// quota GitHub, disque), sauvegardes de nuit.
import { useCallback, useEffect, useRef, useState } from 'react';
import { AlertTriangle, CheckCircle2, Download, Loader2, RefreshCw, Save } from 'lucide-react';
import { toast } from 'sonner';
import { SectionHeader, cx } from './ui';

type Health = {
  version: string | null;
  services: Record<string, { running: boolean; manageable?: boolean }>;
  errors: { service: string; line: string; at: string | null }[];
  github: { remaining: number; limit: number; reset_in_min: number } | null;
  disk: { free_gb: number; total_gb: number };
  databases_mb: Record<string, number>;
  backups: { day: string; files: number; size_mb: number; at: number }[];
  backup_late: boolean;
};
type UpdateInfo = {
  supported: boolean;
  reason?: string;
  current: string | null;
  behind?: number;
  ahead?: number;
  dirty?: boolean;
  commits?: string[];
  error?: string;
  status?: UpdateStatus;
};
type UpdateStatus = { state: string; message?: string; from?: string; to?: string; at?: number };

const SERVICE_NAMES: Record<string, string> = {
  studio: 'Studio',
  ollama: 'IA locale',
  voice: 'Voix',
};

export function MaintenanceSection({ open }: { open: boolean }) {
  const [health, setHealth] = useState<Health | null>(null);
  const [upd, setUpd] = useState<UpdateInfo | null>(null);
  const [checking, setChecking] = useState(false);
  const [running, setRunning] = useState<UpdateStatus | null>(null);
  const [backingUp, setBackingUp] = useState(false);
  const poll = useRef<number | null>(null);

  const loadHealth = useCallback(async () => {
    try {
      const r = await fetch('/backend/api/health/details', { cache: 'no-store' });
      if (r.ok) setHealth((await r.json()) as Health);
    } catch {
      /* hors connexion */
    }
  }, []);
  useEffect(() => {
    if (open) void loadHealth();
  }, [open, loadHealth]);
  useEffect(
    () => () => {
      if (poll.current) window.clearInterval(poll.current);
    },
    []
  );

  const check = async () => {
    setChecking(true);
    try {
      const r = await fetch('/backend/api/update', { cache: 'no-store' });
      setUpd((await r.json()) as UpdateInfo);
    } catch {
      toast.error('Vérification impossible');
    } finally {
      setChecking(false);
    }
  };

  // Pendant la mise à jour, le backend redémarre : les erreurs de lecture sont normales un moment.
  const follow = () => {
    if (poll.current) window.clearInterval(poll.current);
    const started = Date.now();
    poll.current = window.setInterval(async () => {
      try {
        const r = await fetch('/backend/api/update/status', { cache: 'no-store' });
        if (!r.ok) return;
        const s = (await r.json()) as UpdateStatus;
        setRunning(s);
        if (s.state !== 'running') {
          if (poll.current) window.clearInterval(poll.current);
          poll.current = null;
          if (s.state === 'ok') {
            toast.success(s.message ?? 'Nova est à jour', { description: 'Rechargement…' });
            window.setTimeout(() => window.location.reload(), 2500);
          } else toast.error(s.message ?? 'Mise à jour en échec');
        }
      } catch {
        /* backend en cours de redémarrage */
      }
      if (Date.now() - started > 15 * 60 * 1000 && poll.current) window.clearInterval(poll.current);
    }, 3000);
  };

  const startUpdate = async () => {
    const r = await fetch('/backend/api/update', { method: 'POST' });
    if (!r.ok) {
      const body = (await r.json().catch(() => null)) as { detail?: string } | null;
      toast.error(body?.detail ?? 'Mise à jour impossible');
      return;
    }
    setRunning({ state: 'running', message: 'Mise à jour lancée' });
    follow();
  };

  const backupNow = async () => {
    setBackingUp(true);
    try {
      const r = await fetch('/backend/api/backup', { method: 'POST' });
      if (!r.ok) throw new Error(String(r.status));
      const b = (await r.json()) as { day: string; size_mb: number };
      toast.success(`Sauvegarde du ${b.day} faite (${b.size_mb} Mo)`);
      void loadHealth();
    } catch {
      toast.error('Sauvegarde impossible');
    } finally {
      setBackingUp(false);
    }
  };

  const lastBackup = health?.backups[0];
  return (
    <section aria-labelledby="settings-maint" className="space-y-2">
      <SectionHeader
        aside={
          <button
            type="button"
            onClick={() => void loadHealth()}
            aria-label="Relire l’état de santé"
            className="text-label-2 hit-44 relative flex h-7 w-7 items-center justify-center rounded-full"
          >
            <RefreshCw className="h-3.5 w-3.5" />
          </button>
        }
      >
        <span id="settings-maint" className="text-label-2 text-footnote font-semibold uppercase">
          Entretien
        </span>
      </SectionHeader>

      {/* Mise à jour */}
      <div className="cell rounded-card space-y-2 px-4 py-3">
        <div className="flex items-center gap-3">
          <Download className="text-sys-blue h-4 w-4 shrink-0" />
          <p className="text-label text-subhead min-w-0 flex-1">
            Version {health?.version ?? upd?.current ?? '…'}
          </p>
          {!running || running.state !== 'running' ? (
            <button
              type="button"
              onClick={() => void check()}
              disabled={checking}
              className="text-sys-blue text-subhead font-semibold disabled:opacity-50"
            >
              {checking ? 'Vérification…' : 'Rechercher une mise à jour'}
            </button>
          ) : null}
        </div>
        {running && (
          <p
            role="status"
            className={cx(
              'text-footnote flex items-center gap-2',
              running.state === 'running'
                ? 'text-label-2'
                : running.state === 'ok'
                  ? 'text-sys-green'
                  : 'text-sys-red'
            )}
          >
            {running.state === 'running' && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
            {running.message}
          </p>
        )}
        {upd && !running && (
          <div className="text-footnote space-y-1.5">
            {!upd.supported ? (
              <p className="text-label-2">{upd.reason}</p>
            ) : upd.error ? (
              <p className="text-sys-red">{upd.error}</p>
            ) : upd.dirty || (upd.ahead ?? 0) > 0 ? (
              <p className="text-sys-orange">
                Modifications locales (non poussées ou non commitées) : mets à jour à la main.
              </p>
            ) : (upd.behind ?? 0) === 0 ? (
              <p className="text-sys-green">Nova est à jour.</p>
            ) : (
              <>
                <p className="text-label">
                  {upd.behind} nouveauté{(upd.behind ?? 0) > 1 ? 's' : ''} :
                </p>
                <ul className="text-label-2 list-disc space-y-0.5 pl-5">
                  {upd.commits?.map((c) => (
                    <li key={c}>{c.replace(/^\w+ /, '')}</li>
                  ))}
                </ul>
                <button
                  type="button"
                  onClick={() => void startUpdate()}
                  className="btn-tint text-subhead mt-1 h-9 rounded-full px-4 font-semibold"
                >
                  Mettre à jour
                </button>
                <p className="text-label-3">
                  Nova redémarre (1 à 3 min). Si une étape échoue, elle revient à la version
                  actuelle.
                </p>
              </>
            )}
          </div>
        )}
      </div>

      {health && (
        <>
          {/* Santé */}
          <ul className="cell rounded-card divide-separator divide-y overflow-hidden">
            <li className="text-subhead flex flex-wrap items-center gap-x-4 gap-y-1 px-4 py-3">
              {Object.entries(health.services).map(([k, v]) => (
                <span key={k} className="flex items-center gap-1.5">
                  <span
                    aria-hidden
                    className={cx(
                      'h-2 w-2 rounded-full',
                      v.running ? 'bg-sys-green' : 'bg-label-4'
                    )}
                  />
                  <span className="text-label">{SERVICE_NAMES[k] ?? k}</span>
                  <span className="text-label-2 text-footnote">
                    {v.running ? 'allumé' : 'éteint'}
                  </span>
                </span>
              ))}
            </li>
            <li className="px-4 py-3">
              {health.errors.length === 0 ? (
                <p className="text-sys-green text-footnote flex items-center gap-1.5">
                  <CheckCircle2 className="h-3.5 w-3.5" /> Aucune erreur dans les journaux depuis 24
                  h
                </p>
              ) : (
                <>
                  <p className="text-sys-orange text-footnote mb-1 flex items-center gap-1.5">
                    <AlertTriangle className="h-3.5 w-3.5" /> Erreurs récentes dans les journaux
                  </p>
                  <ul className="text-label-2 space-y-1 font-mono text-[11px] break-all">
                    {health.errors.map((e, i) => (
                      <li key={i}>
                        <span className="text-label">{e.service}</span> {e.line}
                      </li>
                    ))}
                  </ul>
                </>
              )}
            </li>
            <li className="text-footnote text-label-2 space-y-0.5 px-4 py-3">
              <p>
                Disque : {health.disk.free_gb} Go libres sur {health.disk.total_gb} Go
                {health.disk.free_gb < 10 && (
                  <span className="text-sys-orange"> (peu de place)</span>
                )}
              </p>
              <p>
                Bases :{' '}
                {Object.entries(health.databases_mb)
                  .map(([k, v]) => `${k} ${v} Mo`)
                  .join(', ')}
              </p>
              {health.github && (
                <p className={health.github.remaining < 500 ? 'text-sys-orange' : undefined}>
                  Quota GitHub : {health.github.remaining} / {health.github.limit} points (remise à
                  zéro dans {health.github.reset_in_min} min)
                </p>
              )}
            </li>
          </ul>

          {/* Sauvegardes */}
          <div className="cell rounded-card flex items-center gap-3 px-4 py-3">
            <Save
              className={cx(
                'h-4 w-4 shrink-0',
                health.backup_late ? 'text-sys-orange' : 'text-sys-green'
              )}
            />
            <div className="min-w-0 flex-1">
              <p className="text-label text-subhead">Sauvegarde de nuit</p>
              <p className="text-label-2 text-footnote">
                {lastBackup
                  ? `Dernière : ${lastBackup.day} (${lastBackup.size_mb} Mo, ${health.backups.length} gardée${
                      health.backups.length > 1 ? 's' : ''
                    })`
                  : 'Aucune encore : la première part cette nuit à 3 h 30'}
                {health.backup_late && lastBackup ? ' · en retard' : ''}
              </p>
            </div>
            <button
              type="button"
              onClick={() => void backupNow()}
              disabled={backingUp}
              className="text-sys-blue text-subhead font-semibold disabled:opacity-50"
            >
              {backingUp ? 'En cours…' : 'Sauvegarder'}
            </button>
          </div>
        </>
      )}
    </section>
  );
}
