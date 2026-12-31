export type HudState = "standby" | "listening" | "processing" | "confirming" | "stay_idle";
export type ViewId = "deck" | "trainer" | "workers" | "settings";

export interface JarvisSettings {
  sensitivity_multiplier: number;
  adaptive_noise_floor: boolean;
  min_interval_ms: number;
  max_interval_ms: number;
  cooldown_ms: number;
  loopback_suppression: boolean;
  fallback_hotkey: string;
  autostart_windows: boolean;
  stt_model: "base" | "small";
  silence_timeout_s: number;
  theme_variant: string;
  tts_muted: boolean;
  mic_muted: boolean;
  sfx_enabled: boolean;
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
  pulseSeq: number;
  statusHeadline: string;
  statusDetail: string;
  lastTranscript: string;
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
  sensitivity_multiplier: 4.0,
  adaptive_noise_floor: true,
  min_interval_ms: 150,
  max_interval_ms: 650,
  cooldown_ms: 1500,
  loopback_suppression: true,
  fallback_hotkey: "Ctrl+Alt+Space",
  autostart_windows: true,
  stt_model: "base",
  silence_timeout_s: 2.0,
  theme_variant: "ironman-holo",
  tts_muted: false,
  mic_muted: false,
  sfx_enabled: true,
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
      pulseSeq: 0,
      statusHeadline: "Siap menerima tepuk 2x",
      statusDetail: "Tekan Ctrl+Alt+Space atau tepuk tangan 2x (prok-prok)",
      lastTranscript: "",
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
        target_pairs: 8,
        ambient_rms: 0.005,
        noise_floor_db: -46.0,
        profile_saved: false,
        similarity_threshold: null,
        noise_progress: 0,
        last_message: "Mulai Langkah 1 untuk kalibrasi kebisingan ruangan (3 detik).",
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
      statusHeadline: "Memproses perintah",
      statusDetail: text,
    };
    this.emit();
  }

  public markStayIdle(detail: string): void {
    this.state = {
      ...this.state,
      hudState: "stay_idle",
      hudVisible: true,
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
      pendingConfirm: null,
      silenceCountdown: null,
      statusHeadline: "Disembunyikan ke System Tray",
      statusDetail: "Tepuk 2x atau tekan Ctrl+Alt+Space untuk memanggil ulang",
    };
    this.emit();
  }

  public setView(view: ViewId): void {
    this.state = { ...this.state, activeView: view };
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
