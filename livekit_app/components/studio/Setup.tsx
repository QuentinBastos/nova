'use client';

// Assistant de premier lancement : s'affiche tant que la machine maison n'a pas de config.local.yaml.
// Il demande le prénom, la machine, l'IA (locale, cloud ou les deux, PC à GPU facultatif) et le dépôt
// GitHub des tickets (ou pas de tickets), écrit la configuration et attend le redémarrage du backend.
import { useEffect, useState } from 'react';
import { ArrowLeft, ArrowRight, Check, Cloud, Cpu, Loader2, Monitor, Sparkles } from 'lucide-react';
import { httpMessage } from './http';
import { Segmented, Switch, cx } from './ui';

type AiChoice = 'local' | 'cloud' | 'both';

export interface SetupState {
  needed: boolean;
  current: {
    user_name: string;
    machine_label: string;
    local_model: string;
    default_mode?: string;
    desktop: {
      enabled: boolean;
      label: string;
      tailscale_ip: string;
      mac_address: string;
      model: string;
      /** Mode Privé : modèle sans filtre servi sans aucun outil (vide = mode masqué). */
      private_model?: string;
    };
    tickets_repo: string;
    tickets_label: string;
  };
  /** node_from_nova : le Node utilisé est celui qu'install.sh a posé dans ~/.local/share/nova/node. */
  tools: { gh: boolean; claude: boolean; ollama: boolean; node_from_nova?: boolean };
  /** Clés cloud déjà enregistrées sur la machine maison (jamais leur valeur). */
  cloud_keys?: { ANTHROPIC_API_KEY?: boolean; GEMINI_API_KEY?: boolean };
  /** Ajouté par le guide « IA locale » : machine détectée et modèle conseillé. */
  hardware?: HardwareInfo;
  /** Commande qui lance Claude Code dans le profil propre à Nova (claude.config_dir), avant /login. */
  claude_login?: string;
  /** Copie de l'ancien config.local.yaml quand il avait des commentaires écrits à la main. */
  backup_file?: string;
}

/** Nova lance Claude Code dans son propre profil : un simple « claude » connecterait un autre profil. */
export function claudeLoginCommand(setup?: SetupState | null): string {
  return setup?.claude_login || 'CLAUDE_CONFIG_DIR=~/.nova/claude claude';
}

/** Installer Claude Code : sous Linux, dans ~/.local (sans sudo), depuis un shell qui voit le Node de Nova :
 * ~/.profile n'ajoute ~/.local/bin au PATH qu'à la connexion (et s'il existait déjà), un nouveau terminal ne suffit pas.
 * Sur macOS avec le Node installé par Nova, npm installerait sans --prefix dans ~/.local/share/nova/node/bin,
 * qu'aucun terminal ne regarde : claude va donc dans ~/.local/bin, à ajouter au PATH par ~/.zprofile. */
export function claudeInstallCommand(os?: string, nodeFromNova?: boolean): string {
  return os === 'linux'
    ? 'reconnecte-toi (ou lance . ~/.profile dans le terminal), puis : npm install -g --prefix ~/.local @anthropic-ai/claude-code'
    : os === 'macos' && nodeFromNova
      ? 'npm install -g --prefix ~/.local @anthropic-ai/claude-code (Node installé par Nova : ~/.local/bin doit être dans le PATH, à ajouter une fois dans ~/.zprofile, voir docs/ia-locale.md, section Claude Code)'
      : os === 'macos'
        ? 'npm install -g @anthropic-ai/claude-code (si npm est introuvable : docs/ia-locale.md, section Claude Code)'
        : 'npm install -g @anthropic-ai/claude-code';
}

export interface HardwareInfo {
  os: string;
  os_label: string;
  ram_gb: number | null;
  gpus: { name: string; vram_gb: number | null }[];
  ollama: { installed: boolean; running: boolean; models: string[] };
  recommendation: {
    model: string | null;
    size_gb: number | null;
    reason: string;
    budget_gb?: number;
    alternatives: { model: string; size_gb: number; note: string }[];
  };
  install: { title: string; command: string; note: string };
  embed_model?: { model: string; size_gb: number };
}

const field =
  'bg-fill-2 text-label text-body placeholder:text-label-3 w-full rounded-[12px] px-3.5 py-2.5 outline-none focus-visible:ring-2 focus-visible:ring-sys-blue';

function Field({
  label,
  hint,
  children,
}: {
  label: string;
  hint?: React.ReactNode;
  children: React.ReactNode;
}) {
  return (
    <label className="block space-y-1.5">
      <span className="text-label text-subhead font-semibold">{label}</span>
      {children}
      {hint && <span className="text-label-2 text-footnote block">{hint}</span>}
    </label>
  );
}

const STEPS = ['Bienvenue', 'Intelligence', 'Tickets', 'Récapitulatif'];

export function SetupWizard({
  initial,
  onDone,
  onCancel,
}: {
  initial: SetupState;
  onDone: () => void;
  /** Réglages : on revient au Studio sans rien écrire. Premier lancement : absent. */
  onCancel?: () => void;
}) {
  const cur = initial.current;
  const hw = initial.hardware;
  const [step, setStep] = useState(0);
  const [userName, setUserName] = useState(cur.user_name);
  const [machine, setMachine] = useState(
    cur.machine_label === 'Machine maison' ? '' : cur.machine_label
  );
  const [ai, setAi] = useState<AiChoice>(() => {
    // Configuration existante : le mode du routeur dit ce qui a été choisi.
    if (!initial.needed && cur.default_mode) {
      if (['claude', 'codex', 'antigravity'].includes(cur.default_mode)) return 'cloud';
      if (cur.default_mode === 'mac_only') return 'local';
      // auto, pc_fixe, gemini, prive : « les deux » ; le backend garde le mode exact s'il va avec ce choix.
      return 'both';
    }
    return hw && hw.recommendation.model === null && !hw.ollama.installed ? 'cloud' : 'local';
  });
  const [localModel, setLocalModel] = useState(
    initial.needed && hw?.recommendation.model ? hw.recommendation.model : cur.local_model
  );
  const [desktopOn, setDesktopOn] = useState(cur.desktop.enabled);
  const [deskLabel, setDeskLabel] = useState(cur.desktop.label);
  const [deskIp, setDeskIp] = useState(cur.desktop.tailscale_ip);
  const [deskMac, setDeskMac] = useState(cur.desktop.mac_address);
  const [deskModel, setDeskModel] = useState(cur.desktop.model);
  const [deskPrivate, setDeskPrivate] = useState(cur.desktop.private_model ?? '');
  const [anthropicKey, setAnthropicKey] = useState('');
  const [geminiKey, setGeminiKey] = useState('');
  const [ticketsOn, setTicketsOn] = useState(Boolean(cur.tickets_repo));
  const [repo, setRepo] = useState(cur.tickets_repo);
  const [repoLabel, setRepoLabel] = useState(cur.tickets_label);
  const [saving, setSaving] = useState<'idle' | 'saving' | 'restarting'>('idle');
  const [error, setError] = useState<string | null>(null);

  const repoOk =
    !ticketsOn ||
    /^[\w.-]+\/[\w.-]+$/.test(
      repo
        .trim()
        .replace(/^https:\/\/github\.com\//, '')
        .replace(/\/$/, '')
    );
  // Même règle que le backend (setup._HOST) : une IP ou un nom, sans http:// ni port.
  const deskOk =
    !desktopOn ||
    /^[A-Za-z0-9](?:[A-Za-z0-9-]{0,62})(?:\.[A-Za-z0-9-]{1,63})*$/.test(deskIp.trim());
  const canNext = step === 1 ? deskOk : step === 2 ? repoOk : true;

  const save = async () => {
    setSaving('saving');
    setError(null);
    try {
      const r = await fetch('/backend/api/setup', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          user_name: userName.trim(),
          machine_label: machine.trim(),
          ai,
          local_model: ai === 'cloud' ? '' : localModel.trim(),
          desktop: {
            enabled: desktopOn,
            label: deskLabel.trim(),
            tailscale_ip: deskIp.trim(),
            mac_address: deskMac.trim(),
            model: deskModel.trim(),
            // Inchangé (souvent choisi dans le Studio) : null, le backend garde le modèle en service.
            private_model:
              deskPrivate.trim() === (cur.desktop.private_model ?? '').trim()
                ? null
                : deskPrivate.trim(),
          },
          tickets_repo: ticketsOn ? repo.trim() : '',
          tickets_label: ticketsOn ? repoLabel.trim() : '',
          anthropic_api_key: ai === 'local' ? '' : anthropicKey.trim(),
          gemini_api_key: ai === 'local' ? '' : geminiKey.trim(),
        }),
      });
      if (!r.ok) {
        const body = (await r.json().catch(() => null)) as { detail?: unknown } | null;
        throw new Error(
          typeof body?.detail === 'string' ? body.detail : httpMessage(r.status, true)
        );
      }
      setSaving('restarting');
    } catch (e) {
      setSaving('idle');
      setError(
        e instanceof TypeError
          ? 'Nova est injoignable : vérifie la connexion puis réessaie.'
          : (e as Error).message
      );
    }
  };

  // Le backend redémarre pour relire la configuration : on attend qu'il réponde de nouveau.
  useEffect(() => {
    if (saving !== 'restarting') return;
    let stop = false;
    const started = Date.now();
    const poll = async () => {
      await new Promise((res) => setTimeout(res, 2500));
      while (!stop && Date.now() - started < 45000) {
        try {
          const r = await fetch('/backend/api/health', { cache: 'no-store' });
          if (r.ok) {
            if (!stop) onDone();
            return;
          }
        } catch {
          /* pas encore relancé */
        }
        await new Promise((res) => setTimeout(res, 1000));
      }
      if (!stop) {
        setSaving('idle');
        setError(
          'Configuration enregistrée, mais le backend ne répond pas. Relance le service Nova, ou la commande du backend si tu l’as lancé à la main (voir le README, section Dépannage).'
        );
      }
    };
    void poll();
    return () => {
      stop = true;
    };
  }, [saving, onDone]);

  const aiOptions: { id: AiChoice; label: string; icon: typeof Cpu }[] = [
    { id: 'local', label: 'Locale', icon: Cpu },
    { id: 'both', label: 'Les deux', icon: Sparkles },
    { id: 'cloud', label: 'Cloud', icon: Cloud },
  ];

  return (
    <div className="flex min-h-dvh items-start justify-center overflow-y-auto px-4 pt-[max(env(safe-area-inset-top),24px)] pb-10 lg:items-center">
      <div className="w-full max-w-lg">
        <div className="mb-6 text-center">
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img src="/icons/nova-mark.svg" alt="" className="mx-auto mb-3 h-12 w-12" />
          <h1 className="text-label text-title2 font-bold tracking-tight">
            {initial.needed ? 'Bienvenue dans Nova' : 'Configuration de Nova'}
          </h1>
          <p className="text-label-2 text-subhead mt-1">
            Étape {step + 1} sur {STEPS.length} : {STEPS[step]}
          </p>
          <div className="mx-auto mt-3 flex max-w-[200px] gap-1.5" aria-hidden>
            {STEPS.map((s, i) => (
              <span
                key={s}
                className={cx('h-1 flex-1 rounded-full', i <= step ? 'bg-sys-blue' : 'bg-fill-2')}
              />
            ))}
          </div>
        </div>

        <div className="cell rounded-card space-y-5 px-5 py-5">
          {step === 0 && (
            <>
              <p className="text-label-2 text-subhead">
                Nova tourne sur cette machine, la « machine maison ». Tes autres appareils
                (téléphone, autres ordinateurs) s’y connectent par l’appli web, après un code
                d’appairage.
              </p>
              <Field label="Ton prénom" hint="L'assistante s'en sert pour te parler. Facultatif.">
                <input
                  className={field}
                  value={userName}
                  onChange={(e) => setUserName(e.target.value)}
                  placeholder="Camille"
                  autoComplete="given-name"
                  maxLength={40}
                />
              </Field>
              <Field
                label="Nom de cette machine"
                hint="Affiché dans l'interface, ex. « Mac mini », « PC du salon ». Vide : « Machine maison »."
              >
                <input
                  className={field}
                  value={machine}
                  onChange={(e) => setMachine(e.target.value)}
                  placeholder="Machine maison"
                  maxLength={40}
                />
              </Field>
            </>
          )}

          {step === 1 && (
            <>
              <div className="space-y-2">
                <span className="text-label text-subhead font-semibold">Où tourne l’IA ?</span>
                <Segmented value={ai} options={aiOptions} onChange={setAi} stretch label="IA" />
                <p className="text-label-2 text-footnote">
                  {ai === 'local' &&
                    'Un modèle Ollama sur cette machine : privé, gratuit, hors ligne. Il faut assez de mémoire.'}
                  {ai === 'both' &&
                    "Le modèle local répond d'abord ; le code et les longues tâches partent à Claude Code."}
                  {ai === 'cloud' &&
                    'Claude Code répond à tout : pas de modèle à télécharger, mais Claude Code doit être installé sur cette machine, avec un compte Claude ou une clé API.'}
                </p>
              </div>

              {hw && <HardwareSummary hw={hw} />}

              {ai !== 'cloud' && (
                <Field
                  label="Modèle local"
                  hint={
                    hw?.recommendation.model
                      ? `Conseillé pour cette machine : ${hw.recommendation.model}. ${hw.recommendation.reason}`
                      : "Nom d'un modèle Ollama, ex. gemma4:12b. Voir docs/ia-locale.md."
                  }
                >
                  <input
                    className={field}
                    value={localModel}
                    onChange={(e) => setLocalModel(e.target.value)}
                    placeholder="gemma4:12b"
                    spellCheck={false}
                    autoCapitalize="off"
                  />
                </Field>
              )}
              {ai !== 'cloud' && hw && (
                <ModelChoices hw={hw} value={localModel} onPick={setLocalModel} />
              )}
              {ai !== 'local' && (
                <div className="space-y-3">
                  <Field
                    label="Clé API Claude (Anthropic)"
                    hint={
                      initial.cloud_keys?.ANTHROPIC_API_KEY
                        ? 'Une clé est déjà enregistrée : laisse vide pour la garder.'
                        : `Facultative : sans clé, connecte le profil Claude de Nova à ton compte (${claudeLoginCommand(initial)}, puis /login).`
                    }
                  >
                    <input
                      className={field}
                      type="password"
                      value={anthropicKey}
                      onChange={(e) => setAnthropicKey(e.target.value)}
                      placeholder="sk-ant-…"
                      autoComplete="off"
                      spellCheck={false}
                    />
                  </Field>
                  <Field
                    label="Clé API Gemini (Google)"
                    hint={
                      initial.cloud_keys?.GEMINI_API_KEY
                        ? 'Une clé est déjà enregistrée : laisse vide pour la garder.'
                        : 'Facultative : active Gemini pour la veille et les gros documents.'
                    }
                  >
                    <input
                      className={field}
                      type="password"
                      value={geminiKey}
                      onChange={(e) => setGeminiKey(e.target.value)}
                      placeholder="AIza…"
                      autoComplete="off"
                      spellCheck={false}
                    />
                  </Field>
                  <p className="text-label-3 text-footnote">
                    Les clés restent sur la machine maison (fichier ~/.nova/cloud.env, lisible par
                    toi seul), jamais dans la configuration ni sur les autres appareils.
                  </p>
                </div>
              )}
              {ai !== 'local' && !initial.tools.claude && (
                <p className="bg-sys-orange/15 text-sys-orange text-footnote rounded-[12px] px-3.5 py-2.5">
                  Claude Code n’est pas installé sur cette machine :{' '}
                  {claudeInstallCommand(hw?.os, initial.tools.node_from_nova)}, puis{' '}
                  {claudeLoginCommand(initial)} et /login (voir docs/ia-locale.md).
                </p>
              )}

              <div className="border-separator space-y-3 border-t pt-4">
                <div className="flex items-center gap-3">
                  <Monitor className="text-label-2 h-5 w-5 shrink-0" />
                  <div className="min-w-0 flex-1">
                    <p className="text-label text-subhead font-semibold">PC à GPU</p>
                    <p className="text-label-2 text-footnote">
                      Un PC Windows avec carte graphique, réveillé à la demande (facultatif).
                    </p>
                  </div>
                  <Switch
                    on={desktopOn}
                    onChange={() => setDesktopOn((v) => !v)}
                    label="PC à GPU"
                  />
                </div>
                {desktopOn && (
                  <div className="space-y-3">
                    <Field label="Nom du PC">
                      <input
                        className={field}
                        value={deskLabel}
                        onChange={(e) => setDeskLabel(e.target.value)}
                        maxLength={40}
                      />
                    </Field>
                    <Field
                      label="Adresse du PC"
                      hint={
                        deskOk
                          ? 'IP Tailscale donnée par windows_node/setup_windows.ps1, sans http:// ni port.'
                          : 'Adresse attendue : une IP ou un nom seuls, sans http:// ni port (ex. 100.101.102.103).'
                      }
                    >
                      <input
                        className={cx(
                          field,
                          !deskOk && deskIp.trim() !== '' && 'ring-sys-red ring-2'
                        )}
                        value={deskIp}
                        onChange={(e) => setDeskIp(e.target.value)}
                        maxLength={64}
                        placeholder="100.101.102.103"
                        inputMode="decimal"
                        spellCheck={false}
                      />
                    </Field>
                    <Field
                      label="Adresse MAC (réveil à distance)"
                      hint="Facultative. Sans elle, pas de Wake-on-LAN."
                    >
                      <input
                        className={field}
                        value={deskMac}
                        onChange={(e) => setDeskMac(e.target.value)}
                        placeholder="aa:bb:cc:dd:ee:ff"
                        spellCheck={false}
                        autoCapitalize="off"
                      />
                    </Field>
                    <Field label="Modèle du PC">
                      <input
                        className={field}
                        value={deskModel}
                        onChange={(e) => setDeskModel(e.target.value)}
                        placeholder="gemma4:26b"
                        spellCheck={false}
                        autoCapitalize="off"
                      />
                    </Field>
                    <Field
                      label="Modèle Privé (facultatif)"
                      hint="Modèle sans filtre du PC, pour le mode « Privé » du sélecteur Cerveau. Il n’a jamais aucun outil : il ne fait qu’écrire. Vide = mode masqué."
                    >
                      <input
                        className={field}
                        value={deskPrivate}
                        onChange={(e) => setDeskPrivate(e.target.value)}
                        maxLength={120}
                        placeholder="nom du modèle dans l’Ollama du PC"
                        spellCheck={false}
                        autoCapitalize="off"
                      />
                    </Field>
                  </div>
                )}
              </div>
            </>
          )}

          {step === 2 && (
            <>
              <div className="flex items-center gap-3">
                <div className="min-w-0 flex-1">
                  <p className="text-label text-subhead font-semibold">Tickets GitHub</p>
                  <p className="text-label-2 text-footnote">
                    Les issues d’un dépôt deviennent un kanban de tickets. Sans dépôt, Nova garde la
                    todo et les rappels, la vue Tickets disparaît.
                  </p>
                </div>
                <Switch
                  on={ticketsOn}
                  onChange={() => setTicketsOn((v) => !v)}
                  label="Tickets GitHub"
                />
              </div>
              {ticketsOn && (
                <>
                  <Field label="Dépôt" hint="Forme propriétaire/dépôt, ex. camille/mon-projet.">
                    <input
                      className={cx(field, !repoOk && 'ring-sys-red ring-2')}
                      value={repo}
                      onChange={(e) => setRepo(e.target.value)}
                      placeholder="propriétaire/dépôt"
                      spellCheck={false}
                      autoCapitalize="off"
                    />
                  </Field>
                  <Field label="Nom affiché" hint="Facultatif, ex. le nom du projet.">
                    <input
                      className={field}
                      value={repoLabel}
                      onChange={(e) => setRepoLabel(e.target.value)}
                      maxLength={40}
                    />
                  </Field>
                  {!initial.tools.gh && (
                    <p className="bg-sys-orange/15 text-sys-orange text-footnote rounded-[12px] px-3.5 py-2.5">
                      La commande « gh » (GitHub CLI) est introuvable : installe-la puis lance « gh
                      auth login » sur cette machine, sinon le kanban restera vide.
                    </p>
                  )}
                </>
              )}
            </>
          )}

          {step === 3 && (
            <dl className="text-subhead space-y-2.5">
              <Row k="Prénom" v={userName.trim() || '(aucun)'} />
              <Row k="Machine" v={machine.trim() || 'Machine maison'} />
              <Row
                k="IA"
                v={
                  ai === 'cloud'
                    ? 'Cloud (Claude Code)'
                    : `${ai === 'both' ? 'Locale et cloud' : 'Locale'} : ${localModel.trim() || 'modèle par défaut'}`
                }
              />
              <Row
                k="PC à GPU"
                v={desktopOn ? `${deskLabel.trim() || 'PC à GPU'} (${deskIp.trim()})` : 'Aucun'}
              />
              {desktopOn && deskPrivate.trim() && (
                <Row k="Mode Privé" v={`${deskPrivate.trim()}, sans outils`} />
              )}
              <Row k="Tickets" v={ticketsOn ? repo.trim() : 'Pas de tickets'} />
              <p className="text-label-2 text-footnote pt-2">
                Tout se change ensuite dans config.local.yaml ou en relançant cet assistant depuis
                les Réglages. Nova redémarre une fois pour prendre la configuration.
              </p>
              {!initial.needed && (
                <p className="text-label-2 text-footnote">
                  Les commentaires écrits à la main dans config.local.yaml ne sont pas recopiés :
                  l’ancien fichier est alors gardé dans{' '}
                  {initial.backup_file || 'config.local.yaml.bak'}.
                </p>
              )}
            </dl>
          )}

          {error && (
            <p
              role="alert"
              className="bg-sys-red/15 text-sys-red text-footnote rounded-[12px] px-3.5 py-2.5"
            >
              {error}
            </p>
          )}
        </div>

        <div className="mt-4 flex items-center gap-3">
          {step > 0 ? (
            <button
              type="button"
              onClick={() => setStep((s) => s - 1)}
              disabled={saving !== 'idle'}
              className="bg-fill-2 text-label text-subhead flex h-11 items-center gap-1.5 rounded-full px-4 font-semibold"
            >
              <ArrowLeft className="h-4 w-4" /> Retour
            </button>
          ) : (
            onCancel && (
              <button
                type="button"
                onClick={onCancel}
                className="bg-fill-2 text-label text-subhead flex h-11 items-center rounded-full px-4 font-semibold"
              >
                Annuler
              </button>
            )
          )}
          <span className="flex-1" />
          {step < STEPS.length - 1 ? (
            <button
              type="button"
              onClick={() => setStep((s) => s + 1)}
              disabled={!canNext}
              className="btn-tint text-subhead flex h-11 items-center gap-1.5 rounded-full px-5 font-semibold disabled:opacity-40"
            >
              Continuer <ArrowRight className="h-4 w-4" />
            </button>
          ) : (
            <button
              type="button"
              onClick={() => void save()}
              disabled={saving !== 'idle'}
              className="btn-tint text-subhead flex h-11 items-center gap-1.5 rounded-full px-5 font-semibold disabled:opacity-60"
            >
              {saving === 'idle' ? (
                <>
                  <Check className="h-4 w-4" /> Enregistrer
                </>
              ) : (
                <>
                  <Loader2 className="h-4 w-4 animate-spin" />
                  {saving === 'saving' ? 'Enregistrement…' : 'Redémarrage de Nova…'}
                </>
              )}
            </button>
          )}
        </div>
      </div>
    </div>
  );
}

function Row({ k, v }: { k: string; v: string }) {
  return (
    <div className="flex gap-3">
      <dt className="text-label-2 w-24 shrink-0">{k}</dt>
      <dd className="text-label min-w-0 flex-1 break-words">{v}</dd>
    </div>
  );
}

/** Modèles proposés selon la machine : un appui choisit, « installé » si Ollama l’a déjà. */
export function ModelChoices({
  hw,
  value,
  onPick,
}: {
  hw: HardwareInfo;
  value?: string;
  onPick?: (model: string) => void;
}) {
  const rec = hw.recommendation;
  const options = [
    ...(rec.model ? [{ model: rec.model, size_gb: rec.size_gb ?? 0, note: 'conseillé' }] : []),
    ...rec.alternatives,
  ];
  const installed = new Set(hw.ollama.models.map((m) => m.replace(/:latest$/, '')));
  return (
    <ul className="space-y-1.5" aria-label="Modèles possibles">
      {options.map((o) => {
        const fits = rec.budget_gb === undefined || o.size_gb <= (rec.budget_gb ?? Infinity);
        const selected = value === o.model;
        const body = (
          <>
            <span className="text-label font-mono text-[13px]">{o.model}</span>
            <span className="text-label-2 text-footnote min-w-0 flex-1 truncate">
              {o.size_gb ? ` ~${o.size_gb} Go` : ''}
              {o.note === 'conseillé' ? ' · conseillé' : fits ? '' : ' · trop gros ici'}
            </span>
            {installed.has(o.model) && (
              <span className="text-sys-green text-footnote">installé</span>
            )}
          </>
        );
        return (
          <li key={o.model}>
            {onPick ? (
              <button
                type="button"
                onClick={() => onPick(o.model)}
                aria-pressed={selected}
                className={cx(
                  'flex min-h-10 w-full items-center gap-2 rounded-[12px] px-3 text-left',
                  selected ? 'glass-selected' : 'bg-fill-2',
                  !fits && 'opacity-60'
                )}
              >
                {body}
              </button>
            ) : (
              <div
                className={cx(
                  'bg-fill-2 flex min-h-10 items-center gap-2 rounded-[12px] px-3',
                  !fits && 'opacity-60'
                )}
              >
                {body}
              </div>
            )}
          </li>
        );
      })}
    </ul>
  );
}

/** Ce que le backend a détecté de la machine (guide « IA locale »). */
export function HardwareSummary({ hw }: { hw: HardwareInfo }) {
  const gpu = hw.gpus.find((g) => g.vram_gb) ?? hw.gpus[0];
  return (
    <div className="bg-fill-2 text-footnote space-y-1 rounded-[12px] px-3.5 py-2.5">
      <p className="text-label">
        {hw.os_label}
        {hw.ram_gb ? ` · ${hw.ram_gb} Go de RAM` : ''}
        {gpu ? ` · ${gpu.name}${gpu.vram_gb ? ` (${gpu.vram_gb} Go)` : ''}` : ''}
      </p>
      <p className="text-label-2">
        Ollama :{' '}
        {hw.ollama.running
          ? `en marche${hw.ollama.models.length ? `, ${hw.ollama.models.length} modèle(s)` : ''}`
          : hw.ollama.installed
            ? 'installé, arrêté'
            : 'absent'}
      </p>
      {hw.ollama.installed && !hw.ollama.running && (
        <p className="text-label-2">
          Pour l’IA locale, lance Ollama (l’app Ollama, ou « ollama serve ») puis télécharge le
          modèle choisi (« ollama pull » suivi de son nom) : sinon le chat ne pourra pas répondre.
        </p>
      )}
      {!hw.ollama.installed && (
        <p className="text-label-2">
          {hw.install.title} : <code className="text-label break-all">{hw.install.command}</code>
        </p>
      )}
    </div>
  );
}
