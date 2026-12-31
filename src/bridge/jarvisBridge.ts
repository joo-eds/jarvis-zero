import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import type {
  ActionLogEntry,
  ContextItem,
  DisambiguationCandidate,
  JarvisSettings,
  SkillEntry,
  StickyCardData,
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
  // Phase 2–7 extended dispatcher fields
  chained?: boolean;
  steps?: Array<Record<string, unknown>>;
  top_3?: DisambiguationCandidate[];
  disambiguate?: boolean;
  missing_slots?: string[];
  slot_prompt?: string;
  pending_intent?: string;
  slots?: Record<string, unknown>;
  risk?: "medium" | "high";
  summary?: string;
  needs_confirm?: boolean;
  confirm?: {
    risk: "medium" | "high";
    summary: string;
    command: string;
    countdown_s?: number | null;
    intent?: string;
    slots?: Record<string, unknown>;
  } | null;
  cards?: VaultCard[];
  result?: Record<string, unknown>;
}

export interface CaptureRegion {
  x: number;
  y: number;
  w: number;
  h: number;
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
            view?: string;
          };
          if (msg.type === "worker_event" && msg.worker && msg.method) {
            this.handlers.onWorkerEvent({
              worker: msg.worker,
              method: msg.method,
              params: msg.params ?? {},
            });
          } else if (msg.type === "summoned") {
            this.handlers.onSummoned(msg.reason ?? "dev");
          } else if (msg.type === "retriggered") {
            this.handlers.onRetriggered(msg.reason ?? "dev");
          } else if (msg.type === "navigate" && msg.view) {
            this.handlers.onNavigate(msg.view);
          } else if (msg.type && msg.type.includes(".")) {
            // Direct event relay fallback (e.g., reminder.due, focus.tick, stt.interim)
            const inferredWorker = msg.worker ?? msg.type.split(".")[0] ?? "dispatcher";
            this.handlers.onWorkerEvent({
              worker: inferredWorker,
              method: msg.type,
              params: msg.params ?? (msg as unknown as Record<string, unknown>),
            });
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
    const res = await this.httpJson<{ pid: number }>(
      `/api/workers/${encodeURIComponent(name)}/restart`,
      { method: "POST" },
    );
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

  public async sendWorkerRpc<T = Record<string, unknown>>(
    worker: string,
    method: string,
    params: Record<string, unknown> = {},
  ): Promise<T> {
    if (this.isTauri) {
      return invoke<T>("send_worker_rpc", { worker, method, params });
    }
    return this.httpJson<T>(`/api/worker/${encodeURIComponent(worker)}/rpc`, {
      method: "POST",
      body: JSON.stringify({ method, params }),
    });
  }

  public async executeCommand(
    command: string,
    confirmed = false,
    region: CaptureRegion | null = null,
  ): Promise<CommandResult> {
    if (this.isTauri) {
      try {
        return await invoke<CommandResult>("execute_command", { command, confirmed, region });
      } catch {
        return invoke<CommandResult>("execute_phase1_command", { command });
      }
    }
    return this.httpJson<CommandResult>("/api/command", {
      method: "POST",
      body: JSON.stringify(region ? { command, confirmed, region } : { command, confirmed }),
    });
  }

  public async confirmCommand(
    command: string,
    approved: boolean,
    region: CaptureRegion | null = null,
  ): Promise<CommandResult> {
    if (this.isTauri) {
      if (!approved) {
        return { action: "cancelled", message: "Aksi dibatalkan.", status: "info", duration_ms: 0 };
      }
      return this.executeCommand(command, true, region);
    }
    return this.httpJson<CommandResult>("/api/confirm", {
      method: "POST",
      body: JSON.stringify(region ? { command, approved, region } : { command, approved }),
    });
  }

  public async undoLastAction(actionId?: number): Promise<Record<string, unknown>> {
    if (this.isTauri) {
      return invoke<Record<string, unknown>>("undo_last_action", {
        actionId: actionId ?? null,
      }).catch(() =>
        this.sendWorkerRpc("dispatcher", "dispatcher.undo", actionId ? { action_id: actionId } : {}),
      );
    }
    return this.httpJson<Record<string, unknown>>("/api/undo", {
      method: "POST",
      body: JSON.stringify(actionId ? { action_id: actionId } : {}),
    });
  }

  public async getContextStack(): Promise<ContextItem[]> {
    if (this.isTauri) {
      const res = await this.sendWorkerRpc<{ items?: ContextItem[] }>("stt_parser", "context.list", {});
      return res.items ?? [];
    }
    const res = await this.httpJson<{ items?: ContextItem[] } | ContextItem[]>("/api/context");
    return Array.isArray(res) ? res : (res.items ?? []);
  }

  public async resolveDisambiguation(choice: number, confirmed = false): Promise<CommandResult> {
    if (this.isTauri) {
      return invoke<CommandResult>("resolve_disambiguation", { choice, confirmed }).catch(() =>
        this.sendWorkerRpc<CommandResult>("dispatcher", "dispatcher.disambiguate", {
          choice,
          confirmed,
        }),
      );
    }
    return this.httpJson<CommandResult>("/api/disambiguate", {
      method: "POST",
      body: JSON.stringify({ choice, confirmed }),
    });
  }

  public async fillSlot(
    intent: string,
    slotName: string,
    value: string,
    slots: Record<string, unknown> | null = null,
    confirmed = false,
  ): Promise<CommandResult> {
    if (this.isTauri) {
      return invoke<CommandResult>("fill_command_slot", {
        intent,
        slotName,
        value,
        slots,
        confirmed,
      }).catch(() =>
        this.sendWorkerRpc<CommandResult>("dispatcher", "dispatcher.fill_slot", {
          intent,
          slot_name: slotName,
          value,
          slots,
          confirmed,
        }),
      );
    }
    return this.httpJson<CommandResult>("/api/fill_slot", {
      method: "POST",
      body: JSON.stringify({
        intent,
        slot_name: slotName,
        value,
        ...(slots ? { slots } : {}),
        confirmed,
      }),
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

  public async toggleVaultPin(id: number): Promise<{ id: number; pinned: boolean }> {
    if (this.isTauri) {
      return this.sendWorkerRpc<{ id: number; pinned: boolean }>("productivity", "vault.toggle_pin", { id });
    }
    return this.httpJson<{ id: number; pinned: boolean }>("/api/vault/pin", {
      method: "POST",
      body: JSON.stringify({ id }),
    });
  }

  public async openStickyCard(card: StickyCardData): Promise<Record<string, unknown>> {
    const cardId = String(card.id);
    if (this.isTauri) {
      const label = await invoke<string>("open_sticky_card", {
        cardId,
        title: card.title,
        content: card.content,
      });
      return { card_id: cardId, label };
    }
    return this.httpJson<Record<string, unknown>>("/api/vault/sticky", {
      method: "POST",
      body: JSON.stringify({
        card_id: cardId,
        id: typeof card.id === "number" ? card.id : undefined,
        title: card.title,
        content: card.content,
        path: card.path,
      }),
    });
  }

  public async getStickyCard(cardId: string): Promise<StickyCardData | null> {
    if (this.isTauri) {
      try {
        return await invoke<StickyCardData>("get_sticky_card", { cardId });
      } catch {
        return null;
      }
    }
    try {
      const res = await this.httpJson<{
        card_id?: string;
        id?: number | string;
        title?: string;
        content?: string;
        path?: string;
      }>(`/api/sticky/${encodeURIComponent(cardId)}`);
      return {
        id: res.card_id ?? res.id ?? cardId,
        title: res.title ?? `Sticky Holo #${cardId}`,
        content: res.content ?? res.path ?? "",
        category: "sticky",
        path: res.path,
      };
    } catch {
      return null;
    }
  }

  public async listSkills(): Promise<SkillEntry[]> {
    if (this.isTauri) {
      const res = await this.sendWorkerRpc<{ skills?: SkillEntry[] }>("dispatcher", "skills.list", {});
      return res.skills ?? [];
    }
    const res = await this.httpJson<{ skills?: SkillEntry[] } | SkillEntry[]>("/api/skills");
    return Array.isArray(res) ? res : (res.skills ?? []);
  }

  public async toggleSkill(skillId: string, enabled: boolean): Promise<Record<string, unknown>> {
    if (this.isTauri) {
      return this.sendWorkerRpc("dispatcher", "skills.toggle", { skill_id: skillId, enabled });
    }
    return this.httpJson<Record<string, unknown>>(
      `/api/skills/${encodeURIComponent(skillId)}/toggle`,
      {
        method: "POST",
        body: JSON.stringify({ enabled }),
      },
    );
  }

  public async runSkill(
    skillId: string,
    command: string,
    params: Record<string, unknown> = {},
  ): Promise<Record<string, unknown>> {
    if (this.isTauri) {
      return this.sendWorkerRpc("dispatcher", "skills.run", {
        skill_id: skillId,
        intent: command,
        params,
      });
    }
    return this.httpJson<Record<string, unknown>>(
      `/api/skills/${encodeURIComponent(skillId)}/run`,
      {
        method: "POST",
        body: JSON.stringify({ intent: command, params }),
      },
    );
  }

  public async injectSttUtterance(text: string): Promise<Record<string, unknown>> {
    if (this.isTauri) {
      return this.sendWorkerRpc("stt_parser", "stt.inject_utterance", { text });
    }
    return this.httpJson<Record<string, unknown>>("/api/stt/inject", {
      method: "POST",
      body: JSON.stringify({ text }),
    });
  }

  public async startSttListening(): Promise<Record<string, unknown>> {
    if (this.isTauri) {
      return this.sendWorkerRpc("stt_parser", "stt.start_listening", {});
    }
    return this.httpJson<Record<string, unknown>>("/api/stt/start", { method: "POST" });
  }

  public async flushStt(): Promise<Record<string, unknown>> {
    if (this.isTauri) {
      return this.sendWorkerRpc("stt_parser", "stt.flush_now", {});
    }
    return this.httpJson<Record<string, unknown>>("/api/stt/flush", { method: "POST" });
  }

  public async cancelStt(): Promise<Record<string, unknown>> {
    if (this.isTauri) {
      return this.sendWorkerRpc("stt_parser", "stt.cancel", {});
    }
    return this.httpJson<Record<string, unknown>>("/api/stt/cancel", { method: "POST" });
  }

  public async hideHud(): Promise<void> {
    if (this.isTauri) return invoke<void>("hide_hud");
  }

  public async toggleMicMute(): Promise<boolean> {
    if (this.isTauri) return invoke<boolean>("toggle_mic_mute");
    const res = await this.httpJson<{ mic_muted: boolean }>("/api/audio/toggle_mute", { method: "POST" });
    return res.mic_muted;
  }

  // v2.0 Model Manager, Mic Switcher, False-Trigger, Routines, Folder Peek & File Open
  public async getModelsStatus(): Promise<Record<string, unknown>> {
    if (this.isTauri) return this.sendWorkerRpc("stt_parser", "models.status", {});
    return this.httpJson<Record<string, unknown>>("/api/models/status");
  }

  public async downloadModels(sttModel: string, includeEmbedding = true): Promise<Record<string, unknown>> {
    if (this.isTauri) {
      return this.sendWorkerRpc("stt_parser", "models.download", {
        stt_model: sttModel,
        include_embedding: includeEmbedding,
      });
    }
    return this.httpJson<Record<string, unknown>>("/api/models/download", {
      method: "POST",
      body: JSON.stringify({ stt_model: sttModel, include_embedding: includeEmbedding }),
    });
  }

  public async listAudioDevices(): Promise<Array<{ index: number; name: string; is_default?: boolean }>> {
    try {
      if (this.isTauri) {
        const res = await this.sendAudioRpc<{ devices?: Array<{ index: number; name: string; is_default?: boolean }> }>(
          "audio.list_devices",
        );
        return res.devices ?? [];
      }
      const res = await this.httpJson<{ devices?: Array<{ index: number; name: string; is_default?: boolean }> }>(
        "/api/audio/devices",
      );
      return res.devices ?? [];
    } catch {
      return [];
    }
  }

  public async selectAudioDevice(deviceIndex: number | null): Promise<void> {
    if (this.isTauri) {
      await this.sendAudioRpc("audio.select_device", { device_index: deviceIndex });
      await this.sendWorkerRpc("stt_parser", "stt.select_device", { device_index: deviceIndex });
      return;
    }
    await this.httpJson("/api/audio/device", {
      method: "POST",
      body: JSON.stringify({ device_index: deviceIndex }),
    });
  }

  public async markFalseTrigger(): Promise<{ added?: number; message?: string }> {
    if (this.isTauri) return this.sendAudioRpc("audio.mark_false_trigger", {});
    return this.httpJson("/api/audio/false-trigger", { method: "POST" });
  }

  public async listRoutines(): Promise<{ presets: Array<Record<string, unknown>>; routines: Array<Record<string, unknown>> }> {
    if (this.isTauri) {
      const [p, r] = await Promise.all([
        this.sendWorkerRpc<{ presets?: Array<Record<string, unknown>> }>("automation", "routines.presets", {}),
        this.sendWorkerRpc<{ routines?: Array<Record<string, unknown>> }>("automation", "routines.list", {}),
      ]);
      return { presets: p.presets ?? [], routines: r.routines ?? [] };
    }
    return this.httpJson("/api/routines");
  }

  public async saveRoutine(data: Record<string, unknown>): Promise<Record<string, unknown>> {
    if (this.isTauri) return this.sendWorkerRpc("automation", "routines.save", data);
    return this.httpJson("/api/routines", { method: "POST", body: JSON.stringify(data) });
  }

  public async parseRoutineText(text: string): Promise<Record<string, unknown>> {
    if (this.isTauri) return this.sendWorkerRpc("automation", "routines.parse_text", { text });
    return this.httpJson("/api/routines/parse", { method: "POST", body: JSON.stringify({ text }) });
  }

  public async toggleRoutine(id: number, enabled: boolean): Promise<Record<string, unknown>> {
    if (this.isTauri) return this.sendWorkerRpc("automation", "routines.toggle", { id, enabled });
    return this.httpJson(`/api/routines/${id}/toggle`, { method: "POST", body: JSON.stringify({ enabled }) });
  }

  public async deleteRoutine(id: number): Promise<Record<string, unknown>> {
    if (this.isTauri) return this.sendWorkerRpc("automation", "routines.delete", { id });
    return this.httpJson(`/api/routines/${id}`, { method: "DELETE" });
  }

  public async runRoutine(id: number): Promise<Record<string, unknown>> {
    if (this.isTauri) return this.sendWorkerRpc("automation", "routines.run", { id });
    return this.httpJson(`/api/routines/${id}/run`, { method: "POST" });
  }

  public async runPresetRoutine(name: string): Promise<Record<string, unknown>> {
    if (this.isTauri) return this.sendWorkerRpc("automation", "routines.run", { name_or_phrase: name });
    return this.httpJson("/api/routines/run-preset", { method: "POST", body: JSON.stringify({ name }) });
  }

  public async peekFolder(path: string): Promise<{ path: string; items: Array<Record<string, unknown>> }> {
    if (this.isTauri) return { path, items: [] };
    return this.httpJson("/api/folder/peek", { method: "POST", body: JSON.stringify({ path }) });
  }

  public async openLocalPath(path: string): Promise<Record<string, unknown>> {
    if (this.isTauri) {
      await invoke("open_local_path", { path });
      return { opened: true, path };
    }
    return this.httpJson("/api/file/open", { method: "POST", body: JSON.stringify({ path }) });
  }

  public async learnCorrection(phrase: string, targetIntent: string): Promise<Record<string, unknown>> {
    if (this.isTauri) {
      return this.sendWorkerRpc("stt_parser", "nlu.learn_correction", {
        phrase,
        target_intent: targetIntent,
      });
    }
    return this.httpJson("/api/nlu/corrections", {
      method: "POST",
      body: JSON.stringify({ phrase, target_intent: targetIntent }),
    });
  }

  // v3.0 Tasks, Live Timers & Everything-CLI status
  public async listTasks(status?: string): Promise<Array<Record<string, unknown>>> {
    if (this.isTauri) {
      const res = await this.sendWorkerRpc<{ tasks?: Array<Record<string, unknown>> }>(
        "productivity",
        "task.list",
        status ? { status } : {},
      );
      return res.tasks ?? [];
    }
    const qs = status ? `?status=${encodeURIComponent(status)}` : "";
    const res = await this.httpJson<{ tasks?: Array<Record<string, unknown>> }>(`/api/tasks${qs}`);
    return res.tasks ?? [];
  }

  public async createTask(title: string, priority = "normal"): Promise<Record<string, unknown>> {
    if (this.isTauri) {
      return this.sendWorkerRpc("productivity", "task.create", { title, priority });
    }
    return this.httpJson("/api/tasks", {
      method: "POST",
      body: JSON.stringify({ title, priority }),
    });
  }

  public async toggleTask(id: number): Promise<Record<string, unknown>> {
    if (this.isTauri) {
      return this.sendWorkerRpc("productivity", "task.toggle", { id });
    }
    return this.httpJson(`/api/tasks/${id}/toggle`, { method: "POST" });
  }

  public async deleteTask(id: number): Promise<Record<string, unknown>> {
    if (this.isTauri) {
      return this.sendWorkerRpc("productivity", "task.delete", { id });
    }
    return this.httpJson(`/api/tasks/${id}`, { method: "DELETE" });
  }

  public async listTimers(): Promise<Array<Record<string, unknown>>> {
    if (this.isTauri) {
      const res = await this.sendWorkerRpc<{ timers?: Array<Record<string, unknown>> }>(
        "productivity",
        "win.timer_status",
        {},
      );
      return (res.timers ?? []).filter((t) => t.status === "running");
    }
    const res = await this.httpJson<{ timers?: Array<Record<string, unknown>> }>("/api/timers");
    return res.timers ?? [];
  }

  public async cancelTimer(id: number): Promise<Record<string, unknown>> {
    if (this.isTauri) {
      return this.sendWorkerRpc("productivity", "win.timer_cancel", { id });
    }
    return this.httpJson(`/api/timers/${id}/cancel`, { method: "POST" });
  }

  public async getEverythingStatus(): Promise<{ installed: boolean; path?: string | null; engine: string }> {
    try {
      if (this.isTauri) {
        return await this.sendWorkerRpc("productivity", "vault.everything_status", {});
      }
      return await this.httpJson("/api/vault/everything-status");
    } catch {
      return { installed: false, engine: "fts5_local" };
    }
  }
}
