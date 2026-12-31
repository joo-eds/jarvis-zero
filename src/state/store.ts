export type HudState = "standby" | "listening" | "processing" | "confirming" | "stay_idle";
export type ViewId =
  | "deck"
  | "knowledge"
  | "automation"
  | "devtools"
  | "trainer"
  | "workers"
  | "settings";

export type AutomationSubTab = "focus" | "workspaces" | "rules" | "dag";
export type DevToolsSubTab = "git" | "logs" | "skills" | "speaker";
export type RegionCaptureMode = "screenshot" | "ocr" | "qr";

export interface JarvisSettings {
  sensitivity_multiplier: number;
  adaptive_noise_floor: boolean;
  min_interval_ms: number;
  max_interval_ms: number;
  cooldown_ms: number;
  loopback_suppression: boolean;
  fallback_hotkey: string;
  autostart_windows: boolean;
  stt_model: "tiny" | "base" | "small" | "medium";
  silence_timeout_s: number;
  theme_variant: string;
  tts_muted: boolean;
  mic_muted: boolean;
  sfx_enabled: boolean;
  // Phase 5–7 settings
  focus_pomodoro_min?: number;
  focus_break_min?: number;
  speaker_verify_enabled?: boolean;
  triple_clap_enabled?: boolean;
  triple_clap_command?: string;
  proactive_rules_enabled?: boolean;
  clipboard_poll_ms?: number;
  // v2.0 settings
  mic_device_index?: number | null;
  wakeword_enabled?: boolean;
  wakeword_phrase?: string;
  onboarding_completed?: boolean;
  clap_sensitivity_preset?: "relaxed" | "balanced" | "strict";
  developer_mode?: boolean;
}

export interface WorkerInfo {
  name: string;
  phase: string;
  description: string;
  state: "running" | "starting" | "crashed" | "stopped" | "planned";
  pid: number | null;
  uptime_s: number;
  restart_count: number;
  last_error: string | null;
}

export interface TelemetrySnapshot {
  cpu_percent: number;
  ram_used_mb: number;
  ram_total_mb: number;
  jarvis_ram_mb: number;
  gpu_percent: number | null;
  temp_celsius: number | null;
  battery_percent: number | null;
  net_rx_kbps: number;
  net_tx_kbps: number;
  online: boolean;
  workers: WorkerInfo[];
}

export interface ActionLogEntry {
  id: number;
  command_text: string;
  status: string;
  duration_ms: number;
  error_message: string | null;
  undo_state: string | null;
  created_at: string;
}

export interface VaultCard {
  id: number;
  title: string;
  path: string;
  category: string;
  size_bytes: number;
  updated_at: string;
  pinned: boolean;
  snippet?: string;
}

export interface StickyCardData {
  id: string | number;
  title: string;
  content: string;
  category: string;
  path?: string;
}

export interface PendingConfirm {
  risk: "medium" | "high";
  summary: string;
  command: string;
  countdownSeconds: number | null;
}

export interface AppToast {
  id: string;
  kind: "info" | "ok" | "warn" | "error" | "reminder";
  title: string;
  message: string;
  errorDetail?: string;
  reminderId?: number;
  linkedPath?: string;
  retryCommand?: string;
}

export interface DisambiguationCandidate {
  intent: string;
  label: string;
  confidence: number;
  example_command?: string;
}

export interface SlotFillingState {
  intent: string;
  slotName: string;
  missingSlots: string[];
  prompt: string;
  slots: Record<string, unknown>;
}

export interface ChainedProgressState {
  current: number;
  total: number;
  label: string;
}

export interface ContextItem {
  item_type: string;
  title: string;
  path?: string;
  text?: string;
  created_at?: string;
}

export interface FocusState {
  state: string;
  mode: string;
  paused: boolean;
  remaining_s: number;
  planned_s: number;
  distractions: number;
  shield_enabled: boolean;
}

export interface SkillEntry {
  skill_id: string;
  manifest: {
    id: string;
    name: string;
    version: string;
    description: string;
    permissions: string[];
    commands: Array<{ intent: string; phrases?: string[]; description?: string }>;
  };
  permissions: string[];
  enabled: boolean;
  updated_at: string;
}

export interface TrainerState {
  state: string;
  captured_pairs: number;
  target_pairs: number;
  ambient_rms: number;
  noise_floor_db: number;
  profile_saved: boolean;
  similarity_threshold: number | null;
  noise_progress: number;
  last_message: string;
  last_band_ratio: number | null;
  last_interval_ms: number | null;
  last_score_percent: number | null;
  last_matched: boolean | null;
}

export interface JarvisAppState {
  hudState: HudState;
  hudVisible: boolean;
  activeView: ViewId;
  activeSubTabs: {
    automation: AutomationSubTab;
    devtools: DevToolsSubTab;
  };
  pulseSeq: number;
  statusHeadline: string;
  statusDetail: string;
  lastTranscript: string;
  interimTranscript: string;
  finalTranscript: string;
  sttListening: boolean;
  chainedProgress: ChainedProgressState | null;
  disambiguation: {
    originalText: string;
    candidates: DisambiguationCandidate[];
  } | null;
  slotFilling: SlotFillingState | null;
  contextStack: ContextItem[];
  askFileResult: Record<string, unknown> | null;
  focusState: FocusState | null;
  stickyCards: StickyCardData[];
  regionSelectorMode: RegionCaptureMode | null;
  settings: JarvisSettings;
  telemetry: TelemetrySnapshot | null;
  workers: WorkerInfo[];
  actions: ActionLogEntry[];
  cards: VaultCard[];
  selectedCardId: number | null;
  pendingConfirm: PendingConfirm | null;
  toasts: AppToast[];
  fftBands: number[];
  liveDb: number;
  noiseFloorDb: number;
  profileLoaded: boolean;
  micAvailable: boolean;
  bridgeMode: "tauri" | "dev-bridge" | "offline";
  trainer: TrainerState;
  silenceCountdown: number | null;
}

export const DEFAULT_SETTINGS: JarvisSettings = {
  sensitivity_multiplier: 3.2,
  adaptive_noise_floor: true,
  min_interval_ms: 120,
  max_interval_ms: 850,
  cooldown_ms: 1200,
  loopback_suppression: true,
  fallback_hotkey: "Ctrl+Alt+Space",
  autostart_windows: true,
  stt_model: "small",
  silence_timeout_s: 2.2,
  theme_variant: "minimal-glass",
  tts_muted: true,
  mic_muted: false,
  sfx_enabled: true,
  focus_pomodoro_min: 25,
  focus_break_min: 5,
  speaker_verify_enabled: false,
  triple_clap_enabled: true,
  triple_clap_command: "screenshot",
  proactive_rules_enabled: true,
  clipboard_poll_ms: 600,
  mic_device_index: null,
  wakeword_enabled: false,
  wakeword_phrase: "hey jarvis",
  onboarding_completed: false,
  clap_sensitivity_preset: "balanced",
  developer_mode: false,
};

type Listener = (state: JarvisAppState) => void;

export class JarvisStore {
  public state: JarvisAppState;
  private listeners = new Set<Listener>();

  constructor() {
    this.state = {
      hudState: "standby",
      hudVisible: false,
      activeView: "deck",
      activeSubTabs: {
        automation: "focus",
        devtools: "git",
      },
      pulseSeq: 0,
      statusHeadline: "Siap menerima tepuk 2x",
      statusDetail: "Tekan Ctrl+Alt+Space atau tepuk tangan 2x (prok-prok)",
      lastTranscript: "",
      interimTranscript: "",
      finalTranscript: "",
      sttListening: false,
      chainedProgress: null,
      disambiguation: null,
      slotFilling: null,
      contextStack: [],
      askFileResult: null,
      focusState: null,
      stickyCards: [],
      regionSelectorMode: null,
      settings: { ...DEFAULT_SETTINGS },
      telemetry: null,
      workers: [],
      actions: [],
      cards: [],
      selectedCardId: null,
      pendingConfirm: null,
      toasts: [],
      fftBands: Array.from({ length: 32 }, () => 0.04),
      liveDb: -60,
      noiseFloorDb: -48,
      profileLoaded: false,
      micAvailable: false,
      bridgeMode: "offline",
      silenceCountdown: null,
      trainer: {
        state: "idle",
        captured_pairs: 0,
        target_pairs: 6,
        ambient_rms: 0.004,
        noise_floor_db: -48.0,
        profile_saved: false,
        similarity_threshold: null,
        noise_progress: 0,
        last_message: "Tenang sebentar 2 detik untuk menyesuaikan ruangan.",
        last_band_ratio: null,
        last_interval_ms: null,
        last_score_percent: null,
        last_matched: null,
      },
    };
  }

  public subscribe(fn: Listener): () => void {
    this.listeners.add(fn);
    return () => this.listeners.delete(fn);
  }

  private emit(): void {
    for (const fn of this.listeners) {
      fn(this.state);
    }
  }

  public patch(partial: Partial<JarvisAppState>): void {
    this.state = { ...this.state, ...partial };
    this.emit();
  }

  public summon(reason: string): void {
    this.state = {
      ...this.state,
      hudVisible: true,
      hudState: "listening",
      pulseSeq: this.state.pulseSeq + 1,
      statusHeadline: "Mendengarkan perintah",
      statusDetail: `Dipicu oleh ${reason} — tetap terbuka sampai bilang "tutup"`,
    };
    this.emit();
  }

  public retriggerClap(): void {
    this.state = {
      ...this.state,
      hudVisible: true,
      hudState: "listening",
      pulseSeq: this.state.pulseSeq + 1,
      interimTranscript: "",
      silenceCountdown: null,
      pendingConfirm: null,
      disambiguation: null,
      slotFilling: null,
      chainedProgress: null,
      regionSelectorMode: null,
      statusHeadline: "Re-trigger tepuk 2x",
      statusDetail: "Sesi baru aktif — instruksi sebelumnya dipotong (Q16)",
    };
    this.emit();
  }

  public markProcessing(text: string): void {
    this.state = {
      ...this.state,
      hudState: "processing",
      lastTranscript: text,
      chainedProgress: null,
      statusHeadline: "Memproses perintah",
      statusDetail: text,
    };
    this.emit();
  }

  public markStayIdle(detail: string, keepChained = false): void {
    this.state = {
      ...this.state,
      hudState: "stay_idle",
      hudVisible: true,
      sttListening: false,
      silenceCountdown: null,
      chainedProgress: keepChained ? this.state.chainedProgress : null,
      statusHeadline: "Tetap siaga di layar",
      statusDetail: detail,
    };
    this.emit();
  }

  public dismissHud(): void {
    this.state = {
      ...this.state,
      hudState: "standby",
      hudVisible: false,
      sttListening: false,
      pendingConfirm: null,
      silenceCountdown: null,
      chainedProgress: null,
      disambiguation: null,
      slotFilling: null,
      regionSelectorMode: null,
      statusHeadline: "Disembunyikan ke System Tray",
      statusDetail: "Tepuk 2x atau tekan Ctrl+Alt+Space untuk memanggil ulang",
    };
    this.emit();
  }

  public setView(view: ViewId): void {
    this.state = { ...this.state, activeView: view };
    this.emit();
  }

  public setSubTab(
    domain: "automation" | "devtools",
    tab: AutomationSubTab | DevToolsSubTab,
  ): void {
    this.state = {
      ...this.state,
      activeSubTabs: {
        ...this.state.activeSubTabs,
        [domain]: tab,
      },
    };
    this.emit();
  }

  public setVadCountdown(remaining: number | null): void {
    this.state = {
      ...this.state,
      silenceCountdown: remaining,
      sttListening: remaining !== null ? true : this.state.sttListening,
    };
    this.emit();
  }

  public setSttInterim(text: string): void {
    this.state = {
      ...this.state,
      sttListening: true,
      hudState: "listening",
      interimTranscript: text,
    };
    this.emit();
  }

  public setSttFinal(text: string): void {
    this.state = {
      ...this.state,
      sttListening: false,
      silenceCountdown: null,
      interimTranscript: "",
      finalTranscript: text,
      lastTranscript: text,
    };
    this.emit();
  }

  public setChainedProgress(progress: ChainedProgressState | null): void {
    this.state = { ...this.state, chainedProgress: progress };
    this.emit();
  }

  public setDisambiguation(originalText: string, candidates: DisambiguationCandidate[]): void {
    this.state = {
      ...this.state,
      hudState: "stay_idle",
      disambiguation: { originalText, candidates: candidates.slice(0, 3) },
      slotFilling: null,
      statusHeadline: "Pilih maksud perintah",
      statusDetail: `Ambiguitas pada "${originalText}" — klik [1]-[3] atau ucapkan nomor.`,
    };
    this.emit();
  }

  public clearDisambiguation(): void {
    this.state = { ...this.state, disambiguation: null };
    this.emit();
  }

  public setSlotFilling(slotState: SlotFillingState | null): void {
    this.state = {
      ...this.state,
      slotFilling: slotState,
      disambiguation: null,
      hudState: slotState ? "stay_idle" : this.state.hudState,
      statusHeadline: slotState ? "Lengkapi detail perintah" : this.state.statusHeadline,
      statusDetail: slotState ? slotState.prompt : this.state.statusDetail,
    };
    this.emit();
  }

  public updateFocusState(focusState: FocusState | null): void {
    this.state = { ...this.state, focusState };
    this.emit();
  }

  public openRegionSelector(mode: RegionCaptureMode): void {
    this.state = { ...this.state, regionSelectorMode: mode };
    this.emit();
  }

  public closeRegionSelector(): void {
    this.state = { ...this.state, regionSelectorMode: null };
    this.emit();
  }

  public addStickyCard(card: StickyCardData): void {
    const key = String(card.id);
    const filtered = this.state.stickyCards.filter((c) => String(c.id) !== key);
    this.state = {
      ...this.state,
      stickyCards: [card, ...filtered].slice(0, 4),
    };
    this.emit();
  }

  public removeStickyCard(id: string | number): void {
    const key = String(id);
    this.state = {
      ...this.state,
      stickyCards: this.state.stickyCards.filter((c) => String(c.id) !== key),
    };
    this.emit();
  }

  public setCards(cards: VaultCard[]): void {
    this.state = { ...this.state, cards };
    this.emit();
  }

  public selectCardByOrder(order1Based: number): VaultCard | null {
    const idx = order1Based - 1;
    const card = this.state.cards[idx] ?? null;
    if (!card) return null;
    this.state = { ...this.state, selectedCardId: card.id };
    this.emit();
    return card;
  }

  public togglePinCard(cardId: number): boolean {
    let nextPinned = false;
    const nextCards = this.state.cards.map((c) => {
      if (c.id === cardId) {
        nextPinned = !c.pinned;
        return { ...c, pinned: nextPinned };
      }
      return c;
    });
    this.state = { ...this.state, cards: nextCards };
    this.emit();
    return nextPinned;
  }

  public requestConfirm(risk: "medium" | "high", summary: string, command: string): void {
    this.state = {
      ...this.state,
      hudState: "confirming",
      pendingConfirm: {
        risk,
        summary,
        command,
        countdownSeconds: risk === "medium" ? 3 : null,
      },
    };
    this.emit();
  }

  public cancelConfirm(): void {
    this.state = {
      ...this.state,
      hudState: "stay_idle",
      pendingConfirm: null,
      statusHeadline: "Aksi dibatalkan",
      statusDetail: "Konfirmasi keamanan dihentikan oleh pengguna",
    };
    this.emit();
  }

  public pushToast(toast: Omit<AppToast, "id">): string {
    const id = `t_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`;
    const next = [{ ...toast, id }, ...this.state.toasts].slice(0, 4);
    this.state = { ...this.state, toasts: next };
    this.emit();
    return id;
  }

  public dismissToast(id: string): void {
    this.state = {
      ...this.state,
      toasts: this.state.toasts.filter((t) => t.id !== id),
    };
    this.emit();
  }

  public updateTrainer(partial: Partial<TrainerState>): void {
    this.state = {
      ...this.state,
      trainer: { ...this.state.trainer, ...partial },
    };
    this.emit();
  }
}
