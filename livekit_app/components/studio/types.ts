import type { AgentEvent } from './agentEvents';

export type Mode =
  | 'auto'
  | 'mac_only'
  | 'pc_fixe'
  | 'claude'
  | 'gemini'
  | 'codex'
  | 'antigravity'
  | 'prive';
export type PermissionMode = 'ask' | 'auto' | 'unrestricted';

export interface ServiceState {
  running: boolean;
  all_running: boolean;
  installed: boolean;
  /** Faux sans gestionnaire de services ou service non installé : pas d'interrupteur. */
  manageable?: boolean;
  detail?: string;
}

export interface StatusPayload {
  type: 'status';
  mode: Mode;
  auto_sleep: boolean;
  permission_mode?: PermissionMode;
  confirm_critical_external?: boolean;
  services?: {
    studio?: ServiceState;
    ollama?: ServiceState;
    voice?: ServiceState;
    /** Docker Desktop : sa VM réserve sa RAM entière, incompatible avec le modèle local sur 16 Go. */
    docker?: { running: boolean; memory_gb: number | null };
  };
  nodes: {
    mac: {
      label: string;
      online: boolean;
      latency_ms: number | null;
      model: string;
      model_installed: boolean;
      /** Modèle de la mémoire (recherche dans les notes et fichiers), téléchargé avec celui du chat. */
      embed_model?: string;
      embed_installed?: boolean;
    };
    desktop: {
      label: string;
      configured: boolean;
      online: boolean;
      latency_ms: number | null;
      model: string;
      models: string[];
      /** Mode Privé : modèle sans filtre du PC, servi sans aucun outil. Vide = mode masqué. */
      private_model?: string;
      /** Nom court du modèle Privé, pour le sélecteur. */
      private_label?: string;
      /** D'où vient le modèle Privé : choisi dans les Machines (studio) ou desktop.private_model (config). */
      private_source?: 'studio' | 'config';
      busy: boolean;
      auto_sleep_pending: boolean;
      waking?: boolean;
      wake_progress?: number;
      wake_stage?: string;
      wol_configured?: boolean;
      /** Dernier réveil : le PC répond sur le réseau de la maison mais pas sur Tailscale. */
      awake_offline?: boolean;
      /** asleep : rien ne répond ; no_ollama : Windows répond, pas Ollama ; ready : Ollama prêt, modèle du mode
       *  en cours pas en mémoire vidéo ; loaded : en mémoire vidéo (modèle de Nova, ou modèle Privé en mode
       *  Privé). */
      state?: 'unconfigured' | 'asleep' | 'no_ollama' | 'ready' | 'loaded';
      /** Dernière réponse du PC (secondes), et ce que Nova sait de son silence : elle l'a endormi elle-même, ou un
       *  réveil est resté sans réponse. Ni l'un ni l'autre : elle ne sait pas s'il dort ou s'il est éteint. */
      seen_at?: number | null;
      sleep_asked?: boolean;
      /** Ce qui empêche la machine maison elle-même de le voir (« Tailscale est arrêté sur cette machine »). */
      here?: string;
      unreachable?: boolean;
      /** Le PC est allumé (Ollama ou l'agent d'alimentation répond), qu'Ollama tourne ou non. */
      power_on?: boolean;
      /** Modèles en mémoire vidéo et leur place (octets). */
      loaded_models?: { name: string; vram_bytes: number }[];
      model_loaded?: boolean;
      /** Le modèle Privé est en mémoire vidéo. */
      private_loaded?: boolean;
      /** Nova a lui-même sorti le PC de veille : sinon quelqu'un s'en sert peut-être (jeu). */
      woken_by_nova?: boolean;
    };
    claude?: {
      label: string;
      online: boolean;
      model: string;
    };
    gemini?: {
      label: string;
      online: boolean;
      model: string;
    };
    codex?: {
      label: string;
      online: boolean;
      model: string;
    };
    antigravity?: {
      label: string;
      online: boolean;
      model: string;
    };
  };
}

export interface ConversationSummary {
  id: string;
  title: string;
  updated_at: number;
  /** Recherche : passage d'un message qui contient les mots cherchés. */
  excerpt?: string;
}

/** Page de /api/conversations?paged=1 : `next` est le curseur de la page suivante (null : plus rien). */
export interface ConversationPage {
  conversations: ConversationSummary[];
  next: string | null;
}

export interface ToolInvocation {
  id: string;
  name: string;
  state: 'pending' | 'running' | 'progress' | 'done' | 'denied' | 'interrupted';
  args?: Record<string, unknown>;
  risk?: string;
  ms?: number;
  text?: string;
  preview?: string;
  screenshotUrl?: string;
}

export interface ChatMessage {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  engine?: string;
  model?: string;
  tokens_per_s?: number | null;
  duration_ms?: number;
  tools?: ToolInvocation[];
  /** Réponse qui n'est pas allée au bout : échec d'envoi, flux coupé, arrêtée à la main. */
  status?: 'error' | 'interrupted' | 'stopped';
  errorText?: string;
  /** Texte à renvoyer avec « Réessayer » (échec d'envoi). */
  retryText?: string;
  /** Bascule de moteur en cours de réponse : qui a lâché, pourquoi, et le début abandonné. */
  fallback?: { from: string; to: string; reason: string; partial: string };
  /** Récit d'une IA de code (tâches, outils, sous-agents, questions), voir agentEvents.ts. */
  agent?: AgentEvent[];
  /** Mode Privé avec le PC en veille ou injoignable : la réponse propose de le réveiller. */
  offerWake?: boolean;
  /** Le PC ne répond pas : question entière que la réponse propose de confier à Claude. */
  offerClaude?: string;
  /** L'envoi en échec était celui-là : « Réessayer » le refait vers Claude, sans répéter la question. */
  retryAgain?: boolean;
}

/** Repères laissés dans le fil par « /compact » (backend/compaction.py) : ni réponse, ni moteur. */
export const SUMMARY = 'Résumé';
export const CLAUDE_SUMMARY = 'Résumé de Claude Code';
export const isSummary = (m: ChatMessage) => m.engine === SUMMARY || m.engine === CLAUDE_SUMMARY;

export interface ConfirmRequest {
  id: string;
  tool: string;
  args: Record<string, unknown>;
  reason: string;
  risk: string;
  timeout_s: number;
  /** Perte de données possible. */
  destructive?: boolean;
  /** Saisie demandée par un serveur MCP (mot de passe maître Bitwarden…). */
  fields?: { name: string; label: string; secret: boolean }[];
}
