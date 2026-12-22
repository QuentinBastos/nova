'use client';

// Demande de validation d'une action de l'agent, visible sur toutes les vues (au-dessus de la barre d'onglets).
import { Check, ShieldAlert } from 'lucide-react';
import { RISK_LABEL } from './ToolCard';
import type { View } from './studioOptions';
import type { ConfirmRequest } from './types';
import { cx } from './ui';

export function ConfirmPanel({
  confirmValues,
  pendingConfirm,
  pendingConfirms,
  respondConfirm,
  setConfirmValues,
  view,
}: {
  confirmValues: Record<string, string>;
  pendingConfirm: ConfirmRequest;
  pendingConfirms: ConfirmRequest[];
  respondConfirm: (approved: boolean, alwaysSession?: boolean) => Promise<void>;
  setConfirmValues: React.Dispatch<React.SetStateAction<Record<string, string>>>;
  view: View;
}) {
  return (
    <div
      className={cx(
        'px-3 lg:px-8 lg:pb-2',
        view === 'chat' ? 'pb-2' : 'pb-[calc(env(safe-area-inset-bottom)+5.5rem)]'
      )}
    >
      <div
        role="region"
        aria-label="Demande de validation"
        className="glass-thick animate-rise mx-auto max-w-3xl rounded-[22px] p-4"
      >
        <div className="flex items-start gap-3">
          <span className="bg-sys-orange/20 text-sys-orange flex h-9 w-9 shrink-0 items-center justify-center rounded-full">
            <ShieldAlert className="h-4.5 w-4.5" />
          </span>
          <div className="min-w-0 flex-1">
            {/* Annoncée tout de suite, sans voler le focus de ce qu'on était en train d'écrire. */}
            <p role="alert" className="text-label text-[15px] font-semibold lg:text-[14px]">
              {pendingConfirm.reason || `Valider ${pendingConfirm.tool}`}
            </p>
            <span className="mt-1 flex flex-wrap items-center gap-1.5">
              {RISK_LABEL[pendingConfirm.risk] && (
                <span
                  className={cx(
                    'text-caption rounded-full px-2 py-0.5 font-medium',
                    pendingConfirm.risk === 'external_critical' || pendingConfirm.risk === 'secret'
                      ? 'bg-sys-red/15 text-sys-red'
                      : 'bg-sys-orange/15 text-sys-orange'
                  )}
                >
                  {RISK_LABEL[pendingConfirm.risk]}
                </span>
              )}
              <span className="bg-fill-3 text-label-2 inline-block rounded-full px-2 py-0.5 font-mono text-[11px]">
                {pendingConfirm.tool}
              </span>
              {pendingConfirms.length > 1 && (
                <span className="text-label-2 text-caption">
                  {pendingConfirms.length - 1} autre
                  {pendingConfirms.length > 2 ? 's' : ''} en attente
                </span>
              )}
            </span>
            {pendingConfirm.fields ? (
              <form
                className="mt-3 flex flex-col gap-2"
                onSubmit={(e) => {
                  e.preventDefault();
                  void respondConfirm(true, false);
                }}
              >
                {pendingConfirm.fields.map((f, i) => (
                  <input
                    key={f.name}
                    autoFocus={i === 0}
                    type={f.secret ? 'password' : 'text'}
                    autoComplete="off"
                    placeholder={f.label}
                    value={confirmValues[f.name] ?? ''}
                    onChange={(e) => setConfirmValues((v) => ({ ...v, [f.name]: e.target.value }))}
                    className="bg-fill-3 placeholder:text-label-3 focus:ring-sys-orange/60 w-full rounded-[12px] px-3 py-2 text-[16px] outline-none focus:ring-2 lg:text-[14px]"
                  />
                ))}
              </form>
            ) : (
              <pre className="bg-fill-3 text-label-2 mt-2 max-h-24 overflow-auto rounded-[12px] p-2.5 font-mono text-[11px]">
                {JSON.stringify(pendingConfirm.args, null, 2)}
              </pre>
            )}
          </div>
        </div>
        <div className="mt-3 flex flex-wrap justify-end gap-2">
          <button
            onClick={() => void respondConfirm(false, false)}
            className="bg-fill-2 text-label h-11 rounded-full px-4 text-[14px] font-medium lg:h-9"
          >
            Refuser
          </button>
          {pendingConfirm.risk !== 'external_critical' &&
            pendingConfirm.risk !== 'secret' &&
            !pendingConfirm.fields && (
              <button
                onClick={() => void respondConfirm(true, true)}
                className="glass glass-press text-label h-11 rounded-full px-4 text-[14px] font-medium lg:h-9"
              >
                Toujours (session)
              </button>
            )}
          <button
            onClick={() => void respondConfirm(true, false)}
            className="bg-sys-green flex h-11 items-center gap-1.5 rounded-full px-4 text-[14px] font-semibold text-black shadow-[inset_0_1px_0_rgb(255_255_255/0.4)] lg:h-9"
          >
            <Check className="h-4 w-4" />
            {pendingConfirm.fields ? 'Envoyer' : 'Autoriser'}
          </button>
        </div>
      </div>
    </div>
  );
}
