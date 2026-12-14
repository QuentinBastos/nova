'use client';

import { useEffect, useRef, useState } from 'react';
import { Check, ChevronRight, Image as ImageIcon, Loader2, Lock, Wrench } from 'lucide-react';
import { toast } from 'sonner';
import type { StatusPayload } from './types';
import { ModalDialog, cx } from './ui';

// Choix des modèles du PC à GPU, dans la ligne du PC des Machines : « Modèle de Nova » (mode PC GPU, avec outils)
// et « Modèle Privé » (sans filtre, sans aucun outil). Liste des modèles vraiment installés sur le PC, en feuille :
// une liste déroulante native coupe les longs noms Hugging Face, ici chaque nom tient sur deux lignes lisibles.

type DesktopNode = StatusPayload['nodes']['desktop'];

/** Un modèle du PC, tel que GET /api/desktop/models le décrit. */
export type DesktopModel = {
  name: string;
  title: string;
  publisher: string;
  variant: string;
  /** null : inconnu (le PC n'a pas répondu depuis le démarrage de Nova). */
  installed: boolean | null;
  configured: boolean;
  size_bytes: number | null;
  parameters: string;
  quantization: string;
  capabilities_known: boolean;
  tools: boolean;
  vision: boolean;
  thinking: boolean;
};

type Catalog = {
  known: boolean;
  seen_at?: number | null;
  models: DesktopModel[];
  model: string;
  config_model: string;
  private_model: string;
  private_override: string;
  config_private_model: string;
};

type Kind = 'nova' | 'private';

/** Nom sur deux lignes, comme model_parts côté backend : « hf.co/auteur/x-GGUF:IQ3_M » -> x, auteur, IQ3_M. */
export function modelParts(model: string): { title: string; publisher: string; variant: string } {
  const name = model.trim();
  const colon = name.indexOf(':');
  const path = colon < 0 ? name : name.slice(0, colon);
  const variant = colon < 0 ? '' : name.slice(colon + 1);
  if (!path.includes('/')) return { title: path, publisher: '', variant };
  const parts = path.split('/');
  const last = parts[parts.length - 1].replace(/[-_.]gguf$/i, '') || name;
  const before = parts.length >= 2 ? parts[parts.length - 2] : '';
  const publisher = before === 'hf.co' || before === 'huggingface.co' ? '' : before;
  return { title: last, publisher, variant };
}

function gigabytes(bytes: number): string {
  const go = bytes / 2 ** 30;
  return go >= 10 ? `${Math.round(go)} Go` : `${go.toFixed(1).replace('.', ',')} Go`;
}

/** Deuxième ligne d'un modèle : éditeur, variante, quantification, paramètres, taille (sans doublon). */
function detailLine(m: DesktopModel): string {
  const bits = [m.publisher, m.variant];
  if (m.quantization && m.quantization.toLowerCase() !== m.variant.toLowerCase())
    bits.push(m.quantization);
  if (m.parameters) bits.push(m.parameters.replace('.', ','));
  if (m.size_bytes) bits.push(gigabytes(m.size_bytes));
  return bits.filter(Boolean).join(' · ');
}

/** Pourquoi un modèle ne peut pas être choisi ici (vide : il peut l'être). */
function blocked(m: DesktopModel, kind: Kind, known: boolean): string {
  if (known && m.installed === false) return 'Pas installé sur le PC';
  if (kind === 'nova' && known && m.capabilities_known && !m.tools)
    return 'Sans outils : seulement pour le mode Privé';
  return '';
}

/** Les deux lignes « Modèle de Nova » et « Modèle Privé » sous la ligne du PC. */
export function DesktopModelRows({ desk }: { desk: DesktopNode }) {
  const [open, setOpen] = useState<Kind | null>(null);
  const nova = modelParts(desk.model);
  const priv = desk.private_model ? modelParts(desk.private_model) : null;
  return (
    <>
      <div className="bg-fill-3 divide-separator mt-3 divide-y overflow-hidden rounded-[14px]">
        <ModelRow
          label="Modèle de Nova"
          value={nova.title}
          detail={[nova.publisher, nova.variant].filter(Boolean).join(' · ')}
          onClick={() => setOpen('nova')}
        />
        <ModelRow
          label="Modèle Privé"
          icon
          value={priv ? priv.title : 'Aucun'}
          detail={
            priv
              ? [priv.publisher, priv.variant, desk.private_source === 'studio' ? '' : 'config']
                  .filter(Boolean)
                  .join(' · ')
              : 'Mode Privé masqué'
          }
          onClick={() => setOpen('private')}
        />
      </div>
      {open && <ModelSheet kind={open} onClose={() => setOpen(null)} />}
    </>
  );
}

function ModelRow({
  label,
  value,
  detail,
  icon = false,
  onClick,
}: {
  label: string;
  value: string;
  detail: string;
  icon?: boolean;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-haspopup="dialog"
      className="flex min-h-12 w-full items-center gap-2 px-3 py-2 text-left transition-colors hover:bg-white/[0.06] active:bg-white/[0.1]"
    >
      <span className="min-w-0 flex-1">
        <span className="text-label-2 flex items-center gap-1 text-[11px] font-medium">
          {icon && <Lock className="text-sys-orange h-3 w-3" aria-hidden />}
          {label}
        </span>
        <span className="text-label block text-[13px] leading-snug font-medium [overflow-wrap:anywhere]">
          {value}
        </span>
        {detail && (
          <span className="text-label-3 block text-[11px] leading-tight [overflow-wrap:anywhere]">
            {detail}
          </span>
        )}
      </span>
      <ChevronRight className="text-label-3 h-4 w-4 shrink-0" aria-hidden />
    </button>
  );
}

/** Feuille de choix : feuille du bas au téléphone, fenêtre centrée ailleurs. */
function ModelSheet({ kind, onClose }: { kind: Kind; onClose: () => void }) {
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [failed, setFailed] = useState(false);
  const [saving, setSaving] = useState<string | null>(null);
  const closeRef = useRef<HTMLButtonElement | null>(null);
  const titleId = `desktop-model-${kind}`;

  useEffect(() => {
    let live = true;
    fetch('/backend/api/desktop/models')
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error(String(r.status)))))
      .then((data: Catalog) => live && setCatalog(data))
      .catch(() => live && setFailed(true));
    return () => {
      live = false;
    };
  }, []);

  useEffect(() => {
    closeRef.current?.focus();
  }, []);

  const current = catalog ? (kind === 'nova' ? catalog.model : catalog.private_override) : '';

  const choose = async (name: string) => {
    if (saving !== null || name === current) {
      if (name === current) onClose();
      return;
    }
    setSaving(name);
    try {
      const r = await fetch(
        kind === 'nova' ? '/backend/api/desktop/model' : '/backend/api/desktop/private-model',
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ model: name }),
        }
      );
      const data = await r.json().catch(() => ({}));
      if (!r.ok) {
        toast.error(typeof data.detail === 'string' ? data.detail : 'Choix refusé');
        return;
      }
      const shown = name ? modelParts(name).title : 'celui de la config';
      toast.success(kind === 'nova' ? `Modèle de Nova : ${shown}` : `Modèle Privé : ${shown}`);
      onClose();
    } catch {
      toast.error('Impossible de joindre le backend');
    } finally {
      setSaving(null);
    }
  };

  const configPrivate = catalog?.config_private_model
    ? modelParts(catalog.config_private_model)
    : null;

  return (
    <ModalDialog labelledBy={titleId} onClose={onClose} closeLabel="Fermer">
      <div>
        <h2 id={titleId} className="text-headline text-label flex items-center gap-2 font-semibold">
          {kind === 'private' && <Lock className="text-sys-orange h-4 w-4" aria-hidden />}
          {kind === 'nova' ? 'Modèle de Nova' : 'Modèle Privé'}
        </h2>
        <p className="text-subhead text-label-2 mt-1">
          {kind === 'nova'
            ? "Mode PC GPU, et Auto quand il passe par le PC. Nova a besoin d'un modèle qui sait utiliser des outils."
            : "Sans filtre et sans aucun outil : n'importe quel modèle qui sait répondre."}
        </p>
      </div>

      {!catalog && !failed && (
        <p className="text-label-2 flex items-center gap-2 text-[13px]" role="status">
          <Loader2 className="h-4 w-4 animate-spin" /> Lecture des modèles du PC…
        </p>
      )}
      {failed && <p className="text-sys-red text-[13px]">Impossible de lire les modèles du PC.</p>}
      {catalog?.seen_at && (
        <p className="text-label-2 text-[13px]">
          Le PC ne répond pas : liste de ses modèles vue{' '}
          {new Date(catalog.seen_at * 1000).toLocaleString('fr-FR', {
            day: 'numeric',
            month: 'short',
            hour: '2-digit',
            minute: '2-digit',
          })}
          . Le choix servira à son réveil.
        </p>
      )}
      {catalog && !catalog.known && (
        <p className="text-label-2 text-[13px]">
          Le PC n&apos;a pas encore répondu depuis le démarrage de Nova : seuls les modèles de la
          config sont proposés.
        </p>
      )}

      {catalog && (
        <div
          role="radiogroup"
          aria-labelledby={titleId}
          className="glass-thin divide-separator rounded-card divide-y overflow-hidden"
        >
          {kind === 'private' && (
            <Choice
              title="Celui de la config"
              detail={
                configPrivate
                  ? [configPrivate.title, configPrivate.publisher, configPrivate.variant]
                      .filter(Boolean)
                      .join(' · ')
                  : 'Aucun : le mode Privé est masqué'
              }
              checked={current === ''}
              busy={saving === ''}
              onClick={() => void choose('')}
            />
          )}
          {catalog.models.map((m) => {
            const why = blocked(m, kind, catalog.known);
            return (
              <Choice
                key={m.name}
                title={m.title}
                detail={detailLine(m)}
                fullName={m.name}
                vision={m.vision}
                tools={m.tools}
                reason={why}
                checked={current === m.name}
                busy={saving === m.name}
                onClick={() => void choose(m.name)}
              />
            );
          })}
          {!catalog.models.length && (
            <p className="text-label-2 px-4 py-3 text-[13px]">Aucun modèle sur le PC.</p>
          )}
        </div>
      )}

      <button
        ref={closeRef}
        type="button"
        onClick={onClose}
        className="bg-fill-2 text-label text-headline flex h-[50px] w-full items-center justify-center rounded-full font-semibold lg:h-10 lg:text-[15px]"
      >
        Fermer
      </button>
    </ModalDialog>
  );
}

function Choice({
  title,
  detail,
  fullName,
  vision = false,
  tools = false,
  reason = '',
  checked,
  busy,
  onClick,
}: {
  title: string;
  detail: string;
  fullName?: string;
  vision?: boolean;
  tools?: boolean;
  reason?: string;
  checked: boolean;
  busy: boolean;
  onClick: () => void;
}) {
  const disabled = Boolean(reason) && !checked;
  return (
    <button
      type="button"
      role="radio"
      aria-checked={checked}
      aria-disabled={disabled || undefined}
      disabled={disabled}
      onClick={onClick}
      title={fullName}
      className={cx(
        'flex min-h-14 w-full items-center gap-3 px-4 py-2.5 text-left transition-colors',
        disabled ? 'opacity-45' : 'hover:bg-white/[0.06] active:bg-white/[0.1]'
      )}
    >
      <span className="min-w-0 flex-1">
        <span className="text-label block text-[15px] leading-snug font-medium [overflow-wrap:anywhere] lg:text-[14px]">
          {title}
        </span>
        {detail && (
          <span className="text-label-2 block text-[12px] leading-snug [overflow-wrap:anywhere]">
            {detail}
          </span>
        )}
        {(vision || tools || reason) && (
          <span className="mt-1 flex flex-wrap items-center gap-1.5">
            {tools && (
              <span className="bg-sys-blue/15 text-sys-blue inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-medium">
                <Wrench className="h-3 w-3" aria-hidden /> Outils
              </span>
            )}
            {vision && (
              <span className="bg-sys-green/15 text-sys-green inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-medium">
                <ImageIcon className="h-3 w-3" aria-hidden /> Images
              </span>
            )}
            {reason && <span className="text-label-3 text-[11px]">{reason}</span>}
          </span>
        )}
      </span>
      <span className="flex h-5 w-5 shrink-0 items-center justify-center">
        {busy ? (
          <Loader2 className="text-label-2 h-4 w-4 animate-spin" />
        ) : (
          checked && <Check className="text-sys-blue h-5 w-5" aria-hidden />
        )}
      </span>
    </button>
  );
}
