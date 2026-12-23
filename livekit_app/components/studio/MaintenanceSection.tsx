'use client';

// Réglages > Entretien : version et mise à jour en un clic (le backend vérifie aussi seul chaque heure),
// retour à la version précédente, état de santé (services, erreurs récentes, quota GitHub, disque),
// sauvegardes de nuit et leur restauration (todo, conversations, notes). Lancer, attendre la fin du travail et suivre la mise à jour : UpdateFlow.tsx.
import { useCallback, useEffect, useState } from 'react';
import { Loader2 } from 'lucide-react';
import { toast } from 'sonner';
import { ActionRow, Group, InfoRow, OpenRow, Waiting } from './SettingsRows';
import {
  type UpdateStatus,
  cancelPending,
  dismissFollowed,
  followedNow,
  following,
  refreshUpdate,
  requestUpdate,
  setFollowed,
  useUpdateFlow,
  waitingText,
} from './UpdateFlow';
import { errorText, httpMessage } from './http';
import { ModalDialog, cx } from './ui';

type Health = {
  version: string | null;
  services: Record<string, { running: boolean | null; manageable?: boolean; detail?: string }>;
  errors: { service: string; line: string; at: string | null }[];
  logs_found?: boolean;
  github: { remaining: number; limit: number; reset_in_min: number } | null;
  disk: { free_gb: number; total_gb: number };
  databases_mb: Record<string, number>;
  backups: {
    day: string;
    /** « 2026-12-15 », ou « 2026-12-15, avant restauration (19 h 15) » pour une copie de sécurité. */
    label?: string;
    safety?: boolean;
    files: number;
    size_mb: number;
    at: number;
  }[];
  backup_late: boolean;
  /** Dernière sauvegarde ratée (nuit ou bouton), effacée par la suivante réussie. */
  backup_error?: { error: string; at: number } | null;
  /** Copie de chaque sauvegarde hors de la machine : dossier choisi, et résultat de la dernière copie. */
  backup_mirror?: { path: string; at?: number; day?: string; error?: string | null } | null;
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
  /** Secondes depuis 1970 : dernière vérification (bouton ou vérification horaire du backend). */
  checked_at?: number;
  /** Vérification horaire ratée depuis la dernière réussie (dépôt injoignable, identifiants expirés). */
  check_error?: string;
  check_error_at?: number;
  /** Version d'avant la dernière mise à jour, tant qu'on peut y revenir. */
  previous?: { from: string; to: string; at?: number } | null;
};

/** « à 14 h 02 » aujourd'hui, « le 9 déc. à 14 h 02 » avant : une vérification ancienne ne passe pas pour récente. */
function checkedWhen(at?: number): string {
  if (!at) return '';
  const d = new Date(at * 1000);
  const time = `${d.getHours()}\u00a0h\u00a0${String(d.getMinutes()).padStart(2, '0')}`;
  if (d.toDateString() === new Date().toDateString()) return `à ${time}`;
  return `le ${d.toLocaleDateString('fr-FR', { day: 'numeric', month: 'short' })} à ${time}`;
}

const SERVICE_NAMES: Record<string, string> = {
  studio: 'Studio',
  ollama: 'IA locale',
  voice: 'Voix',
};
// « IA locale éteinte », « Studio éteint » : l'état s'accorde avec le service.
const FEMININE = new Set(['ollama', 'voice']);

/** Nombre à la française (virgule décimale) : « 994,6 ». */
const nombre = (n: number) => n.toLocaleString('fr-FR', { maximumFractionDigits: 1 });
/** Taille d'une sauvegarde : « 0,06 Mo », « 12,4 Mo ». */
const mo = (n: number) => `${n.toLocaleString('fr-FR', { maximumFractionDigits: 2 })} Mo`;

/** « cette nuit, 3 h 30 », « hier, 14 h 05 », « 12 déc., 3 h 30 ». */
function when(at: number): string {
  const d = new Date(at * 1000);
  const clock = `${d.getHours()}\u00a0h\u00a0${String(d.getMinutes()).padStart(2, '0')}`;
  const days = Math.round(
    (new Date().setHours(0, 0, 0, 0) - new Date(d).setHours(0, 0, 0, 0)) / 86400000
  );
  const day =
    days === 0
      ? d.getHours() < 6
        ? 'cette nuit'
        : 'aujourd’hui'
      : days === 1
        ? 'hier'
        : d.toLocaleDateString('fr-FR', { day: 'numeric', month: 'short' });
  return `${day}, ${clock}`;
}

/** Pages intérieures d'Entretien et leur titre. */
export const MAINTENANCE_PAGES: Record<string, string> = {
  copie: 'Copie ailleurs',
  restaurer: 'Restaurer',
};

export function MaintenanceSection({
  sub,
  onSub,
}: {
  sub: string | null;
  onSub: (page: string) => void;
}) {
  const open = true;
  const [health, setHealth] = useState<Health | null>(null);
  const [failed, setFailed] = useState(false);
  const [upd, setUpd] = useState<UpdateInfo | null>(null);
  const [checking, setChecking] = useState(false);
  const { followed: running, pending, sending } = useUpdateFlow();
  const waiting = pending?.state === 'waiting' ? pending : null;
  const [backingUp, setBackingUp] = useState(false);
  const [confirmRollback, setConfirmRollback] = useState(false);
  const [showNews, setShowNews] = useState(false);
  const [showErrors, setShowErrors] = useState(false);
  const [previous, setPrevious] = useState<UpdateInfo['previous']>(null);
  const [restoring, setRestoring] = useState<{ day: string; label: string } | null>(null);

  const loadHealth = useCallback(async () => {
    try {
      const r = await fetch('/backend/api/health/details', { cache: 'no-store' });
      if (!r.ok) throw new Error(httpMessage(r.status));
      setHealth((await r.json()) as Health);
      setFailed(false);
    } catch {
      setFailed(true);
    }
  }, []);
  useEffect(() => {
    if (open) void loadHealth();
  }, [open, loadHealth]);
  // Dernière vérification connue (la vérification horaire du backend), sans attendre un git fetch : les
  // nouveautés et le retour possible s'affichent dès l'ouverture.
  useEffect(() => {
    if (!open) return;
    let alive = true;
    void (async () => {
      try {
        const r = await fetch('/backend/api/update?cached=1', { cache: 'no-store' });
        if (!r.ok || !alive) return;
        const info = (await r.json()) as UpdateInfo;
        // Sans vérification réussie depuis le démarrage, seule la version précédente est connue ; une
        // vérification ratée se montre quand même (réseau coupé au démarrage : c'est là qu'elle compte).
        if (info.checked_at || info.check_error) setUpd((u) => u ?? info);
        setPrevious(info.previous ?? null);
      } catch {
        /* hors connexion */
      }
    })();
    return () => {
      alive = false;
    };
  }, [open]);
  // À l'ouverture : état partagé relu (mise à jour en cours reprise en route, attente lancée ailleurs,
  // UpdateFlow.tsx) ; un échec récent est montré au lieu de laisser croire qu'il ne s'est rien passé.
  useEffect(() => {
    if (!open || following()) return;
    let alive = true;
    void (async () => {
      const s = await refreshUpdate();
      if (!s || !alive) return;
      const age = Date.now() / 1000 - (s.at ?? 0);
      // Une attente (ou son échec) a sa propre ligne : pas d'ancien résultat par-dessus.
      if (
        (s.state === 'failed' || s.state === 'rolled_back') &&
        age < 3600 &&
        !s.pending &&
        !followedNow() &&
        !s.dismissed
      ) {
        setFollowed(s);
      }
    })();
    return () => {
      alive = false;
    };
  }, [open]);

  const check = async () => {
    setChecking(true);
    try {
      const r = await fetch('/backend/api/update', { cache: 'no-store' });
      const info = (await r.json()) as UpdateInfo;
      setUpd(info);
      setPrevious(info.previous ?? null);
      // Le résultat d'une mise à jour finie (échec, retour arrière) laisse place à la nouvelle vérification.
      dismissFollowed();
      if (info.supported && !info.error && !info.dirty && !info.ahead && !info.behind)
        toast.success('Nova est à jour');
      void loadHealth();
    } catch {
      toast.error('Vérification impossible');
    } finally {
      setChecking(false);
    }
  };

  const rollback = () => {
    setConfirmRollback(false);
    void requestUpdate('rollback');
  };

  const backupNow = async () => {
    setBackingUp(true);
    try {
      const r = await fetch('/backend/api/backup', { method: 'POST' });
      if (!r.ok) {
        const body = (await r.json().catch(() => null)) as { detail?: unknown } | null;
        throw new Error(typeof body?.detail === 'string' ? body.detail : 'Sauvegarde impossible');
      }
      const b = (await r.json()) as { day: string; label?: string; size_mb: number };
      toast.success(`Sauvegarde du ${b.label ?? b.day} faite (${mo(b.size_mb)})`);
    } catch (e) {
      toast.error(
        e instanceof TypeError
          ? 'Sauvegarde impossible : Nova est injoignable'
          : (e as Error).message
      );
    } finally {
      void loadHealth();
      setBackingUp(false);
    }
  };

  const lastBackup = health?.backups.find((b) => !b.safety);
  const mirror = health?.backup_mirror ?? null;

  if (sub === 'copie')
    return health ? (
      <MirrorRow mirror={mirror} onChanged={() => void loadHealth()} />
    ) : (
      <Waiting error={failed ? 'Nova est injoignable.' : undefined} />
    );
  if (sub === 'restaurer')
    return (
      <>
        {health?.backups.length ? (
          <ul
            aria-label="Sauvegardes gardées"
            className="cell rounded-card divide-inset overflow-hidden"
          >
            {health.backups.map((b) => (
              <li key={b.day} className="flex min-h-11 items-center gap-3 px-4 py-2">
                <p className="text-label text-body lg:text-subhead min-w-0 flex-1">
                  {b.label ?? b.day}
                  <span className="text-label-2 text-footnote block">
                    {mo(b.size_mb)}, {b.files} fichier{b.files > 1 ? 's' : ''}
                  </span>
                </p>
                <button
                  type="button"
                  onClick={() => setRestoring({ day: b.day, label: b.label ?? b.day })}
                  aria-label={`Restaurer ${b.label ?? b.day}`}
                  className="hit-44 text-sys-blue text-body lg:text-subhead relative shrink-0"
                >
                  Restaurer…
                </button>
              </li>
            ))}
          </ul>
        ) : (
          <Waiting
            error={failed ? 'Nova est injoignable.' : undefined}
            note={health ? 'Aucune sauvegarde pour l’instant.' : undefined}
          />
        )}
        {restoring && (
          <RestoreDialog
            day={restoring.day}
            label={restoring.label}
            onClose={() => setRestoring(null)}
            onDone={() => void loadHealth()}
          />
        )}
      </>
    );

  const news = upd && !upd.error && !upd.dirty && !upd.ahead ? (upd.behind ?? 0) : 0;
  const off = Object.entries(health?.services ?? {}).filter(([, v]) => v.running === false);
  // État illisible (Docker, pas de gestionnaire de services) : on ne dit pas que tout fonctionne.
  const unknown = Object.values(health?.services ?? {}).some((v) => v.running === null);
  const names = Object.keys(health?.services ?? {})
    .map((k, i) => {
      const n = SERVICE_NAMES[k] ?? k;
      return i ? n.replace(/^Voix/, 'voix') : n;
    })
    .join(', ');
  const bases = Object.values(health?.databases_mb ?? {}).reduce((a, b) => a + b, 0);
  const updating = running?.state === 'running';
  const notes = [
    upd?.supported === false && { text: upd.reason ?? '', warn: false },
    upd?.error && { text: upd.error, warn: true },
    upd &&
      !upd.error &&
      (upd.dirty || (upd.ahead ?? 0) > 0) && {
        text: 'Modifications locales (non poussées ou non commitées) : mets à jour à la main.',
        warn: true,
      },
    upd?.check_error && {
      text: `Dernière vérification ratée (${checkedWhen(upd.check_error_at)}) : ${upd.check_error}`,
      warn: true,
    },
  ].filter(
    (n): n is { text: string; warn: boolean } => Boolean(n) && Boolean((n as { text: string }).text)
  );
  return (
    <>
      {/* Ce qu'il y a à faire, d'abord : une mise à jour prête, en attente, en cours ou qui vient de finir. */}
      {(running || pending || news > 0) && (
        <div className="cell rounded-card px-4 py-4">
          {running ? (
            <p
              role="status"
              className={cx(
                'text-body lg:text-subhead flex items-center gap-2.5',
                running.state === 'running' || running.state === 'ok'
                  ? 'text-label'
                  : 'text-sys-red'
              )}
            >
              {updating && (
                <Loader2 className="text-sys-blue h-4 w-4 shrink-0 animate-spin" aria-hidden />
              )}
              {running.message}
            </p>
          ) : waiting || news === 0 ? null : (
            <>
              <p className="text-label text-title2 lg:text-title3 font-semibold">
                Une mise à jour est prête
              </p>
              <p className="text-label-2 text-subhead lg:text-footnote mt-1">
                {news} nouveauté{news > 1 ? 's' : ''}. Nova attend d’être au repos, puis redémarre
                en 1 à 3 min. Si une étape échoue, elle revient à la version actuelle.
              </p>
              <div className="mt-4 flex flex-wrap gap-2.5">
                <button
                  type="button"
                  onClick={() => void requestUpdate('update')}
                  disabled={sending}
                  className="bg-sys-blue-fill text-subhead hit-44 relative h-9 rounded-full px-4 font-semibold text-white disabled:opacity-60"
                >
                  Mettre à jour
                </button>
                {!!upd?.commits?.length && (
                  <button
                    type="button"
                    onClick={() => setShowNews((s) => !s)}
                    aria-expanded={showNews}
                    className="bg-fill-2 text-label text-subhead hit-44 relative h-9 rounded-full px-4 font-semibold"
                  >
                    {showNews ? 'Masquer les nouveautés' : 'Voir les nouveautés'}
                  </button>
                )}
              </div>
              {showNews && (
                <ul className="text-label-2 text-subhead lg:text-footnote mt-3.5 space-y-2">
                  {upd?.commits?.map((c) => (
                    <li key={c} className="line-clamp-3">
                      {c.replace(/^\w+ /, '')}
                    </li>
                  ))}
                </ul>
              )}
            </>
          )}
          {/* Mise à jour en attente de la fin du travail (lancée ici ou sur un autre appareil), ou qui n'a pas pu
              partir : visible jusqu'à ce qu'on l'annule ou l'efface (seule une mise à jour qui tourne la cache). Le
              focus y revient quand « Attendre la fin » ferme la fenêtre (ModalDialog), pas sur son « Annuler ». */}
          {pending && !updating && (
            <div
              role="status"
              tabIndex={-1}
              data-focus-return
              className={cx(
                'text-subhead lg:text-footnote flex items-start gap-2.5',
                (running || (news > 0 && !waiting)) && 'mt-3',
                waiting ? 'text-label-2' : 'text-sys-red'
              )}
            >
              {waiting && <Loader2 className="mt-0.5 h-4 w-4 shrink-0 animate-spin" aria-hidden />}
              <span className="min-w-0 flex-1">
                {waiting ? waitingText(waiting.action) : pending.message}
              </span>
              <button
                type="button"
                onClick={() => void cancelPending()}
                className="text-sys-blue hit-44 relative shrink-0"
              >
                {waiting ? 'Annuler' : 'Effacer'}
              </button>
            </div>
          )}
        </div>
      )}

      <div>
        <Group title="État">
          <OpenRow
            label={`Version ${health?.version ?? upd?.current ?? '…'}`}
            value={
              checking
                ? 'Vérification…'
                : upd?.checked_at
                  ? `vérifiée ${checkedWhen(upd.checked_at)}`
                  : 'Vérifier'
            }
            onClick={() => void check()}
            disabled={checking || updating}
          />
          {health && (
            <>
              <InfoRow
                label={names}
                value={
                  off.length
                    ? off
                        .map(
                          ([k]) =>
                            `${SERVICE_NAMES[k] ?? k} ${FEMININE.has(k) ? 'éteinte' : 'éteint'}`
                        )
                        .join(', ')
                    : unknown
                      ? 'Gérés hors de Nova'
                      : 'Tout fonctionne'
                }
              />
              <InfoRow
                label="Disque"
                value={`${nombre(health.disk.free_gb)} Go libres`}
                tone={health.disk.free_gb < 10 ? 'warn' : 'dim'}
              />
              <InfoRow label="Bases" value={mo(bases)} />
              {health.github && (
                <InfoRow
                  label="Quota GitHub"
                  value={`${nombre(health.github.remaining)} sur ${nombre(health.github.limit)}`}
                  tone={health.github.remaining < 500 ? 'warn' : 'dim'}
                />
              )}
              {health.logs_found === false ? (
                <InfoRow label="Journaux" value="Introuvables" />
              ) : health.errors.length === 0 ? (
                <InfoRow label="Journaux" value="Aucune erreur" />
              ) : (
                <OpenRow
                  label="Journaux"
                  value={`${health.errors.length} erreur${health.errors.length > 1 ? 's récentes' : ' récente'}`}
                  tone="warn"
                  onClick={() => setShowErrors((s) => !s)}
                  expanded={showErrors}
                />
              )}
              {showErrors && health.errors.length > 0 && (
                <ul className="text-label-2 space-y-1.5 px-4 py-3 font-mono text-[12px] leading-[17px] [overflow-wrap:anywhere]">
                  {health.errors.map((e, i) => (
                    <li key={i}>
                      <span className="text-label">{e.service}</span> {e.line}
                    </li>
                  ))}
                </ul>
              )}
            </>
          )}
        </Group>
        {!health && failed && (
          <p className="text-sys-red text-footnote mt-2 px-4">Nova est injoignable.</p>
        )}
        {notes.map((n) => (
          <p
            key={n.text}
            className={cx(
              'text-footnote mt-2 px-4 [overflow-wrap:anywhere]',
              n.warn ? 'text-sys-orange' : 'text-label-2'
            )}
          >
            {n.text}
          </p>
        ))}
        {health?.logs_found === false && (
          <p className="text-label-2 text-footnote mt-2 px-4">
            Pas de dossier logs dans les données de Nova : lancée à la main (sortie du terminal) ou
            dans Docker (docker compose logs nova).
          </p>
        )}
        {health?.github && health.github.remaining < 500 && (
          <p className="text-label-2 text-footnote mt-2 px-4">
            Le quota GitHub revient dans {health.github.reset_in_min} min.
          </p>
        )}
      </div>

      {health && (
        <div>
          <Group title="Sauvegardes">
            <InfoRow
              label="Dernière"
              value={
                lastBackup
                  ? `${when(lastBackup.at)}${health.backup_late ? ', en retard' : ''}`
                  : 'Aucune'
              }
              tone={health.backup_late && lastBackup ? 'warn' : 'dim'}
            />
            <OpenRow
              label="Copie ailleurs"
              value={!mirror?.path ? 'Désactivée' : mirror.error ? 'En échec' : 'Activée'}
              tone={mirror?.path && mirror.error ? 'warn' : 'dim'}
              onClick={() => onSub('copie')}
            />
            {health.backups.length > 0 && (
              <OpenRow
                label="Restaurer"
                value={`${health.backups.length} gardée${health.backups.length > 1 ? 's' : ''}`}
                onClick={() => onSub('restaurer')}
              />
            )}
            <ActionRow
              label="Sauvegarder maintenant"
              onClick={() => void backupNow()}
              busy={backingUp}
            />
          </Group>
          {health.backup_error && (
            <p className="text-sys-orange text-footnote mt-2 px-4 break-words">
              Échec, {when(health.backup_error.at)} : {health.backup_error.error}
            </p>
          )}
          {!lastBackup && (
            <p className="text-label-2 text-footnote mt-2 px-4">
              La première part cette nuit à 3 h 30.
            </p>
          )}
        </div>
      )}

      {/* Une mise à jour qui s'installe bien mais casse quelque chose : retour en deux gestes. */}
      {previous && !running && !waiting && (
        <Group label="Version précédente">
          <OpenRow
            label="Revenir à la version précédente"
            onClick={() => setConfirmRollback((s) => !s)}
            expanded={confirmRollback}
          />
          {confirmRollback && (
            <div className="px-4 py-3">
              <p className="text-label-2 text-subhead lg:text-footnote">
                Revenir de {previous.to} à {previous.from} ? Nova redémarre (1 à 3 min).
              </p>
              <button
                type="button"
                onClick={rollback}
                disabled={sending}
                className="bg-sys-blue-fill text-subhead hit-44 relative mt-3 h-9 rounded-full px-4 font-semibold text-white disabled:opacity-60"
              >
                Revenir en arrière
              </button>
            </div>
          )}
        </Group>
      )}
    </>
  );
}

/** Copie de chaque sauvegarde ailleurs que sur cette machine (disque externe, NAS, dossier synchronisé avec un
 *  cloud) : une panne ou un vol du Mac n'emporte plus les sauvegardes avec les données. */
function MirrorRow({
  mirror,
  onChanged,
}: {
  mirror: NonNullable<Health['backup_mirror']> | null;
  onChanged: () => void;
}) {
  const current = mirror?.path ?? '';
  const [path, setPath] = useState(current);
  const [busy, setBusy] = useState(false);
  useEffect(() => setPath(current), [current]);
  const save = async (value: string) => {
    setBusy(true);
    try {
      const r = await fetch('/backend/api/backups/mirror', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ path: value }),
      });
      const body = (await r.json().catch(() => null)) as {
        detail?: string;
        error?: string | null;
        path?: string;
      } | null;
      if (!r.ok) throw new Error(body?.detail || httpMessage(r.status, true));
      if (!value) toast.success('Copie ailleurs arrêtée');
      else if (body?.error)
        toast.warning(`Dossier enregistré, mais la copie a échoué : ${body.error}`);
      else toast.success('Dossier enregistré : la dernière sauvegarde y est copiée');
      onChanged();
    } catch (e) {
      toast.error(errorText(e, true));
    } finally {
      setBusy(false);
    }
  };
  const when = (at?: number) =>
    at
      ? new Date(at * 1000).toLocaleString('fr-FR', { dateStyle: 'short', timeStyle: 'short' })
      : '';
  return (
    <div className="cell rounded-card space-y-2 px-4 py-3">
      <p className="text-label-2 text-footnote">
        Chaque sauvegarde est aussi copiée dans ce dossier (disque externe, NAS, dossier synchronisé
        avec un cloud), les 7 dernières gardées. Les jetons et clés restent sur cette machine. La
        copie n’est pas chiffrée : choisis un disque chiffré.
      </p>
      <form
        className="flex flex-wrap items-center gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          void save(path.trim());
        }}
      >
        <input
          value={path}
          onChange={(e) => setPath(e.target.value)}
          placeholder="/Volumes/Mon disque"
          aria-label="Dossier de la copie des sauvegardes"
          className="bg-fill-3 text-label placeholder:text-label-3 focus:ring-sys-blue/50 h-9 min-w-0 flex-1 rounded-[10px] px-3 text-[16px] outline-none focus:ring-2 lg:h-8 lg:text-[13px]"
        />
        <button
          type="submit"
          disabled={busy || path.trim() === current}
          className="hit-44 text-sys-blue text-subhead relative font-semibold disabled:opacity-50"
        >
          {busy ? 'Copie…' : 'Enregistrer'}
        </button>
        {current && (
          <button
            type="button"
            disabled={busy}
            onClick={() => void save('')}
            className="hit-44 text-label-2 text-subhead relative disabled:opacity-50"
          >
            Arrêter
          </button>
        )}
      </form>
      {current && mirror?.at && (
        <p className={cx('text-footnote', mirror.error ? 'text-sys-orange' : 'text-label-2')}>
          {mirror.error
            ? `Dernière copie ratée (${when(mirror.at)}) : ${mirror.error}`
            : `Dernière copie : ${when(mirror.at)}`}
        </p>
      )}
    </div>
  );
}

const PARTS: { id: string; label: string; detail: string }[] = [
  { id: 'todo', label: 'Todo', detail: 'Tâches et journal des tickets' },
  { id: 'conversations', label: 'Conversations', detail: 'Tout l’historique du chat' },
  { id: 'notes', label: 'Notes', detail: 'Prises de notes, avec leur corbeille' },
];

type RestoreResult = {
  labels: string[];
  restored: string[];
  safety_day: string;
  safety_label?: string;
};

/** Restaurer une sauvegarde : on choisit les parties (aucune cochée d'office). Les appareils, clés et réglages ne
 *  sont jamais remis (le backend ne le propose pas). */
function RestoreDialog({
  day,
  label,
  onClose,
  onDone,
}: {
  day: string;
  /** Nom lisible (« 15 décembre 2026, avant restauration (19 h 15) »). */
  label: string;
  onClose: () => void;
  onDone: () => void;
}) {
  const [picked, setPicked] = useState<Set<string>>(() => new Set());
  const [busy, setBusy] = useState(false);
  const restore = async () => {
    setBusy(true);
    try {
      const r = await fetch(`/backend/api/backups/${encodeURIComponent(day)}/restore`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ parts: PARTS.map((p) => p.id).filter((id) => picked.has(id)) }),
      });
      if (!r.ok) {
        const body = (await r.json().catch(() => null)) as { detail?: unknown } | null;
        throw new Error(typeof body?.detail === 'string' ? body.detail : 'Restauration impossible');
      }
      const res = (await r.json()) as RestoreResult;
      toast.success(`Restauré depuis la sauvegarde du ${label} : ${res.labels.join(', ')}`, {
        description: `L’état d’avant est gardé à part : ${res.safety_label ?? res.safety_day}.`,
      });
      // Liste des conversations, tâches et notes relues sans recharger la page.
      window.dispatchEvent(new CustomEvent('nova:restored', { detail: { parts: res.restored } }));
      onClose();
    } catch (e) {
      toast.error(
        e instanceof TypeError
          ? 'Restauration impossible : Nova est injoignable'
          : (e as Error).message
      );
    } finally {
      setBusy(false);
      onDone();
    }
  };
  return (
    <ModalDialog
      labelledBy="restore-title"
      onClose={() => {
        if (!busy) onClose();
      }}
      closeLabel="Annuler"
    >
      <h2 id="restore-title" className="text-title3 font-semibold">
        Restaurer la sauvegarde du {label}
      </h2>
      <p className="text-label-2 text-footnote">
        Ce que tu coches remplace ce que Nova a aujourd’hui. Une copie de l’état actuel est
        sauvegardée d’abord : tu pourras revenir en arrière en la restaurant à son tour.
      </p>
      <ul className="space-y-1">
        {PARTS.map((p) => (
          <li key={p.id}>
            <label className="hover:bg-fill-3 flex cursor-pointer items-start gap-3 rounded-[12px] px-2 py-2">
              <input
                type="checkbox"
                checked={picked.has(p.id)}
                disabled={busy}
                onChange={(e) =>
                  setPicked((s) => {
                    const next = new Set(s);
                    if (e.target.checked) next.add(p.id);
                    else next.delete(p.id);
                    return next;
                  })
                }
                className="accent-sys-blue mt-1 h-4 w-4 shrink-0"
              />
              <span className="min-w-0">
                <span className="text-label text-subhead block">{p.label}</span>
                <span className="text-label-2 text-footnote block">{p.detail}</span>
              </span>
            </label>
          </li>
        ))}
      </ul>
      <p className="text-label-3 text-caption">
        Les appareils appairés, les clés et les réglages ne sont jamais restaurés ici.
      </p>
      <div className="flex justify-end gap-2">
        <button
          type="button"
          disabled={busy}
          className="bg-fill-3 text-label text-footnote h-9 rounded-full px-4 font-medium disabled:opacity-50"
          onClick={onClose}
        >
          Annuler
        </button>
        <button
          type="button"
          disabled={!picked.size || busy}
          className="bg-sys-blue-fill text-footnote flex h-9 items-center gap-1.5 rounded-full px-4 font-semibold text-white disabled:opacity-50"
          onClick={() => void restore()}
        >
          {busy && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
          {busy ? 'Restauration…' : 'Restaurer'}
        </button>
      </div>
    </ModalDialog>
  );
}
