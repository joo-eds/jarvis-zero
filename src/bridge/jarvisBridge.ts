import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import type {
  ActionLogEntry,
  JarvisSettings,
  TelemetrySnapshot,
  VaultCard,
  WorkerInfo,
} from "../state/store";

export interface WorkerEventPayload {
  worker: string;
  method: string;
  params: Record<string, unknown>;
}

export interface CommandResult {
  action: string;
  message: string;
  status: string;
  duration_ms: number;
  prev_hwnd?: number;
}

export interface BridgeHandlers {
  onWorkerEvent: (evt: WorkerEventPayload) => void;
  onSummoned: (reason: string) => void;
  onRetriggered: (reason: string) => void;
  onNavigate: (view: string) => void;
  onConnectionChange: (mode: "tauri" | "dev-bridge" | "offline") => void;
}

declare global {
  interface Window {
    __TAURI_INTERNALS__?: unknown;
  }
}

export class JarvisBridge {
  public readonly isTauri: boolean;
  private ws: WebSocket | null = null;
  private reconnectTimer: number | null = null;
  private handlers: BridgeHandlers;

  constructor(handlers: BridgeHandlers) {
    this.handlers = handlers;
    this.isTauri = typeof window !== "undefined" && Boolean(window.__TAURI_INTERNALS__);
  }

  public async connect(): Promise<void> {
    if (this.isTauri) {
      document.documentElement.classList.add("is-tauri");
      this.handlers.onConnectionChange("tauri");
      await listen<WorkerEventPayload>("jarvis://worker_event", (e) => {
        this.handlers.onWorkerEvent(e.payload);
      });
      await listen<{ reason: string }>("jarvis://summoned", (e) => {
        this.handlers.onSummoned(e.payload.reason);
      });
      await listen<{ reason: string }>("jarvis://retriggered", (e) => {
        this.handlers.onRetriggered(e.payload.reason);
      });
      await listen<{ view: string }>("jarvis://navigate", (e) => {
        this.handlers.onNavigate(e.payload.view);
      });
      return;
    }
    this.connectDevWebSocket();
  }

  private connectDevWebSocket(): void {
    const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
    const wsUrl = `${protocol}//${window.location.host}/ws`;
    try {
      const ws = new WebSocket(wsUrl);
      this.ws = ws;
      ws.onopen = () => {
        this.handlers.onConnectionChange("dev-bridge");
      };
      ws.onmessage = (ev) => {
        try {
          const msg = JSON.parse(String(ev.data)) as {
            type?: string;
            worker?: string;
            method?: string;
            params?: Record<string, unknown>;
            reason?: string;
          };
          if (msg.type === "worker_event" && msg.worker && msg.method) {
            this.handlers.onWorkerEvent({
              worker: msg.worker,
              method: msg.method,
              params: msg.params ?? {},
            });
          } else if (msg.type === "summoned") {
            this.handlers.onSummoned(msg.reason ?? "dev");
          }
        } catch {
          // Ignore malformed WS frame
        }
      };
      ws.onclose = () => {
        this.handlers.onConnectionChange("offline");
        if (this.reconnectTimer === null) {
          this.reconnectTimer = window.setTimeout(() => {
            this.reconnectTimer = null;
            this.connectDevWebSocket();
          }, 2000);
        }
      };
      ws.onerror = () => {
        this.handlers.onConnectionChange("offline");
      };
    } catch {
      this.handlers.onConnectionChange("offline");
    }
  }

  public dispose(): void {
    if (this.reconnectTimer !== null) {
      window.clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
    this.ws?.close();
    this.ws = null;
  }

  private async httpJson<T>(path: string, init?: RequestInit): Promise<T> {
    const res = await fetch(path, {
      ...init,
      headers: { "Content-Type": "application/json", ...(init?.headers ?? {}) },
    });
    if (!res.ok) {
      const text = await res.text();
      throw new Error(`HTTP ${res.status}: ${text}`);
    }
    return (await res.json()) as T;
  }

  public async getSettings(): Promise<JarvisSettings> {
    if (this.isTauri) return invoke<JarvisSettings>("get_settings");
    return this.httpJson<JarvisSettings>("/api/settings");
  }

  public async updateSettings(settings: JarvisSettings): Promise<JarvisSettings> {
    if (this.isTauri) return invoke<JarvisSettings>("update_settings", { settings });
    return this.httpJson<JarvisSettings>("/api/settings", {
      method: "PUT",
      body: JSON.stringify(settings),
    });
  }

  public async getTelemetry(): Promise<TelemetrySnapshot> {
    if (this.isTauri) return invoke<TelemetrySnapshot>("get_telemetry");
    return this.httpJson<TelemetrySnapshot>("/api/telemetry");
  }

  public async getWorkers(): Promise<WorkerInfo[]> {
    if (this.isTauri) return invoke<WorkerInfo[]>("get_workers");
    return this.httpJson<WorkerInfo[]>("/api/workers");
  }

  public async restartWorker(name: string): Promise<number> {
    if (this.isTauri) return invoke<number>("restart_worker", { name });
    const res = await this.httpJson<{ pid: number }>(`/api/workers/${encodeURIComponent(name)}/restart`, {
      method: "POST",
    });
    return res.pid;
  }

  public async sendAudioRpc<T = Record<string, unknown>>(
    method: string,
    params: Record<string, unknown> = {},
  ): Promise<T> {
    if (this.isTauri) return invoke<T>("send_audio_rpc", { method, params });
    return this.httpJson<T>("/api/audio/rpc", {
      method: "POST",
      body: JSON.stringify({ method, params }),
    });
  }

  public async executeCommand(command: string): Promise<CommandResult> {
    if (this.isTauri) return invoke<CommandResult>("execute_phase1_command", { command });
    return this.httpJson<CommandResult>("/api/command", {
      method: "POST",
      body: JSON.stringify({ command }),
    });
  }

  public async getActionLog(limit = 25): Promise<ActionLogEntry[]> {
    if (this.isTauri) return invoke<ActionLogEntry[]>("get_action_log", { limit });
    return this.httpJson<ActionLogEntry[]>(`/api/actions?limit=${limit}`);
  }

  public async getVaultCards(limit = 12): Promise<VaultCard[]> {
    if (this.isTauri) return invoke<VaultCard[]>("get_vault_cards", { limit });
    return this.httpJson<VaultCard[]>(`/api/vault?limit=${limit}`);
  }

  public async hideHud(): Promise<void> {
    if (this.isTauri) return invoke<void>("hide_hud");
  }

  public async toggleMicMute(): Promise<boolean> {
    if (this.isTauri) return invoke<boolean>("toggle_mic_mute");
    const res = await this.httpJson<{ mic_muted: boolean }>("/api/audio/toggle_mute", { method: "POST" });
    return res.mic_muted;
  }
}
