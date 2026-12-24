'use client';

// Réglages > IA locale : machine détectée, modèle conseillé, commandes d'installation d'Ollama et
// du modèle, état de Claude Code et des clés cloud. Le choix se change par l'assistant de configuration.
import { useCallback, useEffect, useState } from 'react';
import { Copy, RefreshCw } from 'lucide-react';
import { toast } from 'sonner';
import {
  type HardwareInfo,
  HardwareSummary,
  ModelChoices,
  type SetupState,
  claudeInstallCommand,
  claudeLoginCommand,
} from './Setup';
import { SectionHeader } from './ui';

function Command({ text }: { text: string }) {
  return (
    <div className="flex items-center gap-2">
      <code className="bg-fill-2 text-label min-w-0 flex-1 rounded-[10px] px-2.5 py-2 text-[12px] break-all">
        {text}
      </code>
      <button
        type="button"
        aria-label={`Copier : ${text}`}
        onClick={() =>
          void navigator.clipboard
            .writeText(text)
            .then(() => toast.success('Copié'))
            .catch(() => toast.error('Copie refusée'))
        }
        className="bg-fill-2 text-label hit-44 relative flex h-8 w-8 shrink-0 items-center justify-center rounded-full"
      >
        <Copy className="h-4 w-4" />
      </button>
    </div>
  );
}

export function AiGuideSection({ open }: { open: boolean }) {
  const [hw, setHw] = useState<HardwareInfo | null>(null);
  const [setup, setSetup] = useState<SetupState | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async (refresh = false) => {
    setBusy(true);
    try {
      const [h, s] = await Promise.all([
        fetch(`/backend/api/hardware${refresh ? '?refresh=true' : ''}`, { cache: 'no-store' }),
        fetch('/backend/api/setup', { cache: 'no-store' }),
      ]);
      if (h.ok) setHw((await h.json()) as HardwareInfo);
      if (s.ok) setSetup((await s.json()) as SetupState);
    } catch {
      /* hors connexion */
    } finally {
      setBusy(false);
    }
  }, []);
  useEffect(() => {
    if (open) void load();
  }, [open, load]);

  const model = setup?.current.local_model ?? '';
  const installed = hw
    ? new Set(hw.ollama.models.map((m) => m.replace(/:latest$/, '')))
    : new Set();
  const keys = setup?.cloud_keys ?? {};

  return (
    <section aria-labelledby="settings-ai" className="space-y-2">
      <SectionHeader
        aside={
          <button
            type="button"
            onClick={() => void load(true)}
            aria-label="Relire la machine"
            className="text-label-2 hit-44 relative flex h-7 w-7 items-center justify-center rounded-full"
          >
            <RefreshCw className={busy ? 'h-3.5 w-3.5 animate-spin' : 'h-3.5 w-3.5'} />
          </button>
        }
      >
        <span id="settings-ai" className="text-label-2 text-footnote font-semibold uppercase">
          IA locale
        </span>
      </SectionHeader>
      {!hw ? (
        <p className="cell rounded-card text-label-2 text-subhead px-4 py-3.5">
          {busy ? 'Lecture de la machine…' : 'Machine maison injoignable'}
        </p>
      ) : (
        <div className="cell rounded-card space-y-3 px-4 py-3.5">
          <HardwareSummary hw={hw} />
          <p className="text-label-2 text-footnote">{hw.recommendation.reason}</p>
          <ModelChoices hw={hw} value={model} />
          {!hw.ollama.installed && (
            <div className="space-y-1.5">
              <p className="text-label text-body lg:text-subhead">
                1. {hw.install.title} ({hw.install.note})
              </p>
              <Command text={hw.install.command} />
            </div>
          )}
          {hw.ollama.installed && !hw.ollama.running && (
            <p className="text-label-2 text-footnote">
              Ollama est arrêté : les modèles installés se lisent quand l’IA locale est allumée.
            </p>
          )}
          {model &&
            (!hw.ollama.installed || (hw.ollama.running && !installed.has(model))) &&
            setup?.current.default_mode !== 'claude' && (
              <div className="space-y-1.5">
                <p className="text-label text-body lg:text-subhead">
                  {hw.ollama.installed ? '' : '2. '}Télécharger le modèle choisi ({model}) et celui
                  de la recherche dans la mémoire
                </p>
                <Command
                  text={`ollama pull ${model} && ollama pull ${hw.embed_model?.model ?? 'bge-m3'}`}
                />
              </div>
            )}
          <div className="border-separator space-y-1 border-t pt-3">
            <p className="text-label text-body lg:text-subhead">Cloud</p>
            <p className="text-label-2 text-footnote [overflow-wrap:anywhere]">
              Claude Code :{' '}
              {setup?.tools.claude
                ? 'installé'
                : `absent (${claudeInstallCommand(hw.os, setup?.tools.node_from_nova)})`}
              {keys.ANTHROPIC_API_KEY
                ? ' · clé API enregistrée'
                : ` · connexion par compte (${claudeLoginCommand(setup)}, puis /login)`}
            </p>
            <p className="text-label-2 text-footnote">
              Gemini : {keys.GEMINI_API_KEY ? 'clé API enregistrée' : 'pas de clé (facultatif)'}
            </p>
          </div>
          <button
            type="button"
            onClick={() => window.dispatchEvent(new Event('nova:reconfigure'))}
            className="hit-44 text-sys-blue text-body lg:text-subhead relative font-semibold"
          >
            Changer de modèle ou d’IA…
          </button>
        </div>
      )}
    </section>
  );
}
