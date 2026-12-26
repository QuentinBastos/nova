'use client';

// Réglages > Notifications : alertes des agents (fin de session, attente de ta réponse, ticket bloqué), résumé du
// matin et flash info parlé (si la voix de Nova, Kokoro, est installée sur la machine maison).
import { useCallback, useEffect, useState } from 'react';
import { toast } from 'sonner';
import { Waiting } from './SettingsRows';
import { SectionHeader, Switch } from './ui';

type Settings = {
  agents: boolean;
  morning_time: string;
  flash_time: string;
  morning_weekdays: boolean;
  flash_weekdays: boolean;
  flash_voice: boolean;
  /** null : aucun PC configuré. Absent : Nova d'avant ce réglage. */
  desktop?: boolean | null;
};

// « En semaine seulement » sous l'heure : rien le samedi, le dimanche ni les jours fériés.
function WeekdaysRow({
  on,
  onChange,
  label,
}: {
  on: boolean;
  onChange: () => void;
  label: string;
}) {
  return (
    <div className="flex items-center gap-3">
      <p className="text-label-2 text-footnote min-w-0 flex-1">En semaine, hors jours fériés</p>
      <Switch on={on} onChange={onChange} label={label} />
    </div>
  );
}

export function NotifySection({ open }: { open: boolean }) {
  const [s, setS] = useState<Settings | null>(null);
  const [time, setTime] = useState('');
  const [flashTime, setFlashTime] = useState('');
  const [failed, setFailed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [flashBusy, setFlashBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      const r = await fetch('/backend/api/notify/settings', { cache: 'no-store' });
      if (!r.ok) throw new Error(String(r.status));
      const data = (await r.json()) as Settings;
      setS(data);
      setTime(data.morning_time);
      setFlashTime(data.flash_time);
    } catch {
      setFailed(true);
    }
  }, []);
  useEffect(() => {
    if (open) void load();
  }, [open, load]);

  // L'interrupteur bascule tout de suite ; il revient en arrière si l'enregistrement échoue.
  const save = async (patch: Partial<Settings>) => {
    const before = s;
    setS((cur) => (cur ? { ...cur, ...patch } : cur));
    const r = await fetch('/backend/api/notify/settings', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(patch),
    }).catch(() => null);
    if (r?.ok) setS((await r.json()) as Settings);
    else {
      setS(before);
      toast.error(r ? 'Réglage non enregistré' : 'Réglage non enregistré : Nova est injoignable');
    }
  };

  const tryMorning = async () => {
    setBusy(true);
    try {
      const r = await fetch('/backend/api/notify/morning', { method: 'POST' });
      if (!r.ok) throw new Error(String(r.status));
      const m = (await r.json()) as { title: string; body: string };
      toast.success(m.title, { description: m.body });
    } catch {
      toast.error('Résumé non envoyé');
    } finally {
      setBusy(false);
    }
  };

  // Prépare le bulletin (une demi-minute de lecture pour Kokoro) puis envoie sa notification, comme à l'heure dite.
  const tryFlash = async () => {
    setFlashBusy(true);
    try {
      const r = await fetch('/backend/api/notify/flash', { method: 'POST' });
      if (!r.ok) throw new Error(String(r.status));
      const f = (await r.json()) as { started: boolean; voice: string };
      toast.success(f.started ? 'Flash info en préparation' : 'Un flash info se prépare déjà', {
        description: `La notification arrive dans ${f.voice === 'kokoro' ? 'une demi-minute' : '2 à 3 min'}.`,
      });
    } catch {
      toast.error('Flash info non lancé');
    } finally {
      setFlashBusy(false);
    }
  };

  if (!s) return <Waiting error={failed ? 'Nova est injoignable.' : undefined} />;
  return (
    <section aria-labelledby="settings-notify" className="space-y-2">
      <SectionHeader>
        <span id="settings-notify" className="text-label-2 text-footnote font-semibold uppercase">
          Notifications
        </span>
      </SectionHeader>
      <div className="cell rounded-card divide-inset overflow-hidden">
        <div className="flex items-center gap-3 px-4 py-3">
          <div className="min-w-0 flex-1">
            <p className="text-label text-body lg:text-subhead">Alertes des agents</p>
            <p className="text-label-2 text-footnote">
              Session « Confier à Claude » finie, en échec ou qui attend ta réponse, tâche de plus
              de 3 min terminée, ticket passé à « bloqué » par un agent. Une nouvelle version de
              Nova est signalée une fois, quel que soit ce réglage.
            </p>
          </div>
          <Switch
            on={s.agents}
            onChange={() => void save({ agents: !s.agents })}
            label="Alertes des agents"
          />
        </div>
        {s.desktop !== null && s.desktop !== undefined && (
          <div className="flex items-center gap-3 px-4 py-3">
            <div className="min-w-0 flex-1">
              <p className="text-label text-body lg:text-subhead">PC à GPU</p>
              <p className="text-label-2 text-footnote">
                Quand il cesse de répondre sans que Nova l’ait mis en veille, et quand il revient.
              </p>
            </div>
            <Switch
              on={s.desktop}
              onChange={() => void save({ desktop: !s.desktop })}
              label="Alertes du PC à GPU"
            />
          </div>
        )}
        <div className="space-y-2 px-4 py-3">
          <div className="flex items-center gap-3">
            <div className="min-w-0 flex-1">
              <p className="text-label text-body lg:text-subhead">Résumé du matin</p>
              <p className="text-label-2 text-footnote">
                Rappels du jour, tickets en cours et bloqués, ce que les agents ont fait cette nuit.
                {s.flash_time && s.flash_voice
                  ? ' Ne part pas les jours où le flash info est parti : il le dit déjà.'
                  : ''}
              </p>
            </div>
            <Switch
              on={Boolean(s.morning_time)}
              onChange={() => void save({ morning_time: s.morning_time ? '' : time || '08:00' })}
              label="Résumé du matin"
            />
          </div>
          {s.morning_time && (
            <div className="flex items-center gap-2">
              <label className="text-label-2 text-footnote" htmlFor="morning-time">
                Heure
              </label>
              <input
                id="morning-time"
                type="time"
                value={time}
                onChange={(e) => setTime(e.target.value)}
                onBlur={() => time && time !== s.morning_time && void save({ morning_time: time })}
                className="bg-fill-2 text-label rounded-[10px] px-2.5 py-1.5 text-[16px] lg:text-[14px]"
              />
              <span className="flex-1" />
              <button
                type="button"
                onClick={() => void tryMorning()}
                disabled={busy}
                className="hit-44 text-sys-blue text-body lg:text-subhead relative font-semibold disabled:opacity-50"
              >
                Essayer maintenant
              </button>
            </div>
          )}
          {s.morning_time && (
            <WeekdaysRow
              on={s.morning_weekdays}
              onChange={() => void save({ morning_weekdays: !s.morning_weekdays })}
              label="Résumé du matin en semaine seulement"
            />
          )}
        </div>
        {s.flash_voice && (
          <div className="space-y-2 px-4 py-3">
            <div className="flex items-center gap-3">
              <div className="min-w-0 flex-1">
                <p className="text-label text-body lg:text-subhead">Flash info parlé</p>
                <p className="text-label-2 text-footnote">
                  Météo, agenda, rappels et titres du jour lus par Nova, comme à la radio. La
                  notification ouvre le flash, qui se lance tout seul.
                </p>
              </div>
              <Switch
                on={Boolean(s.flash_time)}
                onChange={() => void save({ flash_time: s.flash_time ? '' : flashTime || '07:00' })}
                label="Flash info parlé"
              />
            </div>
            {s.flash_time && (
              <div className="flex items-center gap-2">
                <label className="text-label-2 text-footnote" htmlFor="flash-time">
                  Heure
                </label>
                <input
                  id="flash-time"
                  type="time"
                  value={flashTime}
                  onChange={(e) => setFlashTime(e.target.value)}
                  onBlur={() =>
                    flashTime && flashTime !== s.flash_time && void save({ flash_time: flashTime })
                  }
                  className="bg-fill-2 text-label rounded-[10px] px-2.5 py-1.5 text-[16px] lg:text-[14px]"
                />
                <span className="flex-1" />
                <button
                  type="button"
                  onClick={() => void tryFlash()}
                  disabled={flashBusy}
                  className="hit-44 text-sys-blue text-body lg:text-subhead relative font-semibold disabled:opacity-50"
                >
                  Essayer maintenant
                </button>
              </div>
            )}
            {s.flash_time && (
              <WeekdaysRow
                on={s.flash_weekdays}
                onChange={() => void save({ flash_weekdays: !s.flash_weekdays })}
                label="Flash info en semaine seulement"
              />
            )}
          </div>
        )}
      </div>
    </section>
  );
}
