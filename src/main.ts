import "./styles/tokens.css";
import "./styles/hud.css";

import { JarvisBridge, type CaptureRegion, type CommandResult, type WorkerEventPayload } from "./bridge/jarvisBridge";
import {
  renderAutomationView,
  type AutomationRuleItem,
  type AutomationViewModel,
  type LiveTimerItem,
  type MacroItem,
  type RoutineItem,
  type RoutineStepItem,
  type TaskItem,
  type WorkspaceSnapshotItem,
} from "./components/automationView";
import { renderClapWizardView } from "./components/clapWizardView";
import { renderGlassDrawer } from "./components/glassDrawer";
import { icon } from "./components/icons";
import { renderOnboardingView, type ModelStatusSnapshot } from "./components/onboardingView";
import { bindRegionSelector, renderRegionSelector } from "./components/regionSelector";
import type { RichCardItem } from "./components/resultCards";
import { renderSettingsView, type OAuthProviderStatus } from "./components/settingsView";
import { renderStageView, type AudioDeviceOption } from "./components/stageView";
import { VoiceCircle } from "./components/voiceCircle";
import { JarvisStore, type FocusState, type JarvisSettings, type ViewId } from "./state/store";
import { esc, formatBytes } from "./utils/html";

const store = new JarvisStore();
let voiceCircle: VoiceCircle | null = null;
let typewriterTimer: number | null = null;
let autoCloseTimer: number | null = null;
let trainerNoiseTimer: number | null = null;
let confirmInterval: number | null = null;

// UI view state
let drawerOpen = false;
let onboardingOpen = false;
let micMenuOpen = false;
let showFalseClapBtn = false;
let canUndo = false;
let displayResponse = "";
let isTyping = false;
let commandDraft = "";
let activeCards: RichCardItem[] = [];
let audioDevices: AudioDeviceOption[] = [];
let modelStatus: ModelStatusSnapshot | null = null;
let oauthProviders: OAuthProviderStatus[] = [];
let liveMicLevel = 0;
let activeTimers: LiveTimerItem[] = [];
let tasksList: TaskItem[] = [];
let liveTickHandle: number | null = null;

function formatClockMMSS(sec: number): string {
  const s = Math.max(0, Math.floor(sec));
  const m = Math.floor(s / 60);
  const rem = s % 60;
  return `${String(m).padStart(2, "0")}:${String(rem).padStart(2, "0")}`;
}

function playSoftChime(): void {
  try {
    const AudioCtx = window.AudioContext || (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
    if (!AudioCtx) return;
    const ctx = new AudioCtx();
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.type = "sine";
    osc.frequency.setValueAtTime(660, ctx.currentTime);
    osc.frequency.exponentialRampToValueAtTime(880, ctx.currentTime + 0.16);
    gain.gain.setValueAtTime(0.08, ctx.currentTime);
    gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + 0.42);
    osc.connect(gain);
    gain.connect(ctx.destination);
    osc.start();
    osc.stop(ctx.currentTime + 0.45);
  } catch {
    // Ignore autoplay/headless AudioContext restrictions
  }
}

function ensureLiveClockTicker(): void {
  if (liveTickHandle !== null) return;
  liveTickHandle = window.setInterval(() => {
    if (document.hidden) return;
    let changed = false;
    activeTimers = activeTimers
      .map((t) => {
        if (t.status === "running" && t.remaining_s > 0) {
          changed = true;
          return { ...t, remaining_s: Math.max(0, t.remaining_s - 1) };
        }
        return t;
      })
      .filter((t) => t.status === "running");
    if (changed) {
      document.querySelectorAll("[data-live-timer-id]").forEach((el) => {
        const tid = Number((el as HTMLElement).dataset.liveTimerId ?? "0");
        const found = activeTimers.find((x) => x.id === tid);
        if (found) el.textContent = formatClockMMSS(found.remaining_s);
      });
    }
    const foc = store.state.focusState;
    if (foc && foc.state !== "idle" && !foc.paused && foc.remaining_s > 0) {
      const nextRem = Math.max(0, foc.remaining_s - 1);
      store.updateFocusState({ ...foc, remaining_s: nextRem });
      document.querySelectorAll("[data-live-focus-clock]").forEach((el) => {
        el.textContent = formatClockMMSS(nextRem);
      });
    }
  }, 1000);
}

// Quick Look / Folder Peek modal
let quickLookCard: RichCardItem | null = null;
let folderPeekItems: Array<{ name: string; path: string; is_dir: boolean; extension: string; size_bytes: number }> = [];

// Library / Knowledge state
let libraryQuery = "";
let libraryAnswer = "";
let libraryCitations: Array<{ index: number; file_path: string; snippet: string }> = [];
let libraryHits: RichCardItem[] = [];
let libraryBusy = false;

// Pending confirm source
type ConfirmSource = { type: "command"; region?: CaptureRegion | null };
let pendingConfirmSource: ConfirmSource = { type: "command" };

// Automation state
const autoVm: AutomationViewModel = {
  presets: [],
  routines: [],
  workspaces: [],
  rules: [],
  macros: [],
  tasks: [],
  activeTimers: [],
  draftNatural: "",
  draftName: "",
  draftTrigger: "",
  draftSteps: [{ type: "open_app", value: "vscode", label: "Buka VS Code" }],
};

// ---------------------------------------------------------------------------
// Typewriter & Adaptive Post-Action Helpers
// ---------------------------------------------------------------------------
function stopTypewriter(): void {
  if (typewriterTimer !== null) {
    window.clearInterval(typewriterTimer);
    typewriterTimer = null;
  }
  isTyping = false;
}

function startTypewriter(text: string): void {
  stopTypewriter();
  if (!text) {
    displayResponse = "";
    isTyping = false;
    return;
  }
  displayResponse = "";
  isTyping = true;
  let pos = 0;
  const step = Math.max(1, Math.ceil(text.length / 48));
  typewriterTimer = window.setInterval(() => {
    pos = Math.min(text.length, pos + step);
    displayResponse = text.slice(0, pos);
    const el = document.querySelector(".stage-response");
    if (el) {
      el.innerHTML = `${esc(displayResponse)}${pos < text.length ? `<span class="typewriter-caret" aria-hidden="true"></span>` : ""}`;
    }
    if (pos >= text.length) {
      stopTypewriter();
    }
  }, 16);
}

function cancelAutoClose(): void {
  if (autoCloseTimer !== null) {
    window.clearTimeout(autoCloseTimer);
    autoCloseTimer = null;
  }
}

function scheduleAdaptivePostAction(action: string, hasCards: boolean): void {
  cancelAutoClose();
  if (drawerOpen || onboardingOpen || quickLookCard || store.state.pendingConfirm) return;
  const quickActionSet = new Set([
    "app_open",
    "app_close",
    "win_volume",
    "win_brightness",
    "win_media",
    "win_window",
    "timer_set",
    "routine_run",
    "note_create",
    "reminder_create",
    "screenshot_full",
  ]);
  if (quickActionSet.has(action) && !hasCards && bridge.isTauri) {
    autoCloseTimer = window.setTimeout(() => {
      autoCloseTimer = null;
      void bridge.hideHud();
    }, 2400);
  }
}

function stopConfirmTimer(): void {
  if (confirmInterval !== null) {
    window.clearInterval(confirmInterval);
    confirmInterval = null;
  }
}

// ---------------------------------------------------------------------------
// Bridge & Real-Time Worker Events
// ---------------------------------------------------------------------------
const bridge = new JarvisBridge({
  onConnectionChange: (mode) => {
    store.patch({ bridgeMode: mode });
  },
  onSummoned: (reason) => {
    cancelAutoClose();
    store.summon(reason);
    showFalseClapBtn = reason.includes("clap");
    if (!store.state.settings.mic_muted && !onboardingOpen && !drawerOpen && modelStatus?.stt_loaded) {
      void bridge.startSttListening().catch(() => {});
    }
    render();
  },
  onRetriggered: (reason) => {
    cancelAutoClose();
    stopConfirmTimer();
    store.retriggerClap();
    showFalseClapBtn = reason.includes("clap");
    if (!store.state.settings.mic_muted && !onboardingOpen && !drawerOpen && modelStatus?.stt_loaded) {
      void bridge.startSttListening().catch(() => {});
    }
    render();
  },
  onNavigate: (view) => {
    if (view === "stage" || view === "deck") {
      drawerOpen = false;
      onboardingOpen = false;
      render();
      return;
    }
    drawerOpen = true;
    const mapped: ViewId =
      view === "automation" || view === "knowledge" || view === "trainer" || view === "settings"
        ? (view as ViewId)
        : "settings";
    store.setView(mapped);
    void loadDrawerData(mapped);
    render();
  },
  onWorkerEvent: handleWorkerEvent,
});

function handleWorkerEvent(evt: WorkerEventPayload): void {
  const { worker, method, params } = evt;

  if (method === "models.progress") {
    modelStatus = params as unknown as typeof modelStatus;
    render();
    return;
  }

  if (method === "models.ready") {
    if (modelStatus) {
      modelStatus = {
        ...modelStatus,
        stt_ready: Boolean(params.loaded || modelStatus.stt_ready),
        stt_loaded: Boolean(params.loaded),
        stt_loading: false,
        stt_error: typeof params.error === "string" ? params.error : null,
        stt_oom: Boolean(
          typeof params.error === "string" && /memori|ram|paging|bad allocation/i.test(params.error),
        ),
        loaded_model_size: typeof params.model === "string" ? params.model : modelStatus.loaded_model_size,
      };
    }
    if (params.loaded) {
      store.pushToast({ kind: "ok", title: "Model Suara Siap", message: `Faster-Whisper (${String(params.model)}) aktif 100% offline.` });
    } else if (params.error) {
      store.pushToast({ kind: "warn", title: "Gagal Memuat STT", message: String(params.error) });
    }
    render();
    return;
  }

  if (method === "stt.level") {
    liveMicLevel = typeof params.level === "number" ? params.level : 0;
    voiceCircle?.update({
      bands: store.state.fftBands,
      hudState: store.state.hudState,
      pulseSeq: store.state.pulseSeq,
      liveLevel: liveMicLevel,
    });
    return;
  }

  if (method === "win.timer_tick") {
    const incoming = Array.isArray(params.timers) ? (params.timers as LiveTimerItem[]) : [];
    const hadLen = activeTimers.length;
    activeTimers = incoming.filter((t) => t.status === "running");
    autoVm.activeTimers = activeTimers;
    if (activeTimers.length !== hadLen) {
      render();
    } else {
      document.querySelectorAll("[data-live-timer-id]").forEach((el) => {
        const tid = Number((el as HTMLElement).dataset.liveTimerId ?? "0");
        const found = activeTimers.find((x) => x.id === tid);
        if (found) el.textContent = formatClockMMSS(found.remaining_s);
      });
    }
    return;
  }

  if (method === "win.timer_done") {
    playSoftChime();
    const label = String(params.label ?? "Timer");
    activeTimers = activeTimers.filter((t) => t.id !== Number(params.id ?? -1));
    autoVm.activeTimers = activeTimers;
    store.pushToast({ kind: "ok", title: "Timer Selesai!", message: `${label} sudah habis.` });
    render();
    return;
  }

  if (worker === "stt_parser" || method.startsWith("vad.") || method.startsWith("stt.")) {
    if (method === "vad.speech_start") {
      store.patch({ sttListening: true, hudState: "listening" });
      updateCircleOnly();
      return;
    }
    if (method === "vad.countdown") {
      const rem = typeof params.remaining_s === "number" ? params.remaining_s : 0;
      store.setVadCountdown(rem);
      const st = document.querySelector(".stage-status");
      if (st) st.textContent = `Mendengarkan · ${rem.toFixed(1)}s`;
      return;
    }
    if (method === "vad.no_speech") {
      store.setVadCountdown(null);
      store.patch({ sttListening: false, hudState: "standby" });
      startTypewriter("Maaf, suara belum terdengar jelas. Coba ulangi?");
      render();
      return;
    }
    if (method === "stt.interim") {
      store.patch({ interimTranscript: String(params.text ?? ""), sttListening: true });
      const tr = document.querySelector(".stage-transcript");
      if (tr) tr.textContent = store.state.interimTranscript;
      return;
    }
    if (method === "stt.error") {
      store.patch({ sttListening: false, hudState: "standby" });
      store.pushToast({
        kind: "warn",
        title: "Model Suara Belum Siap",
        message: String(params.message ?? "Unduh model suara lokal terlebih dahulu."),
      });
      render();
      return;
    }
    if (method === "stt.final") {
      const finalTxt = String(params.text ?? "").trim();
      store.patch({ finalTranscript: finalTxt, interimTranscript: "", sttListening: false });
      if (finalTxt) {
        void executeCommand(finalTxt);
      }
      return;
    }
  }

  if (worker === "audio_wake") {
    if (method === "audio.fft_frame") {
      const bands = Array.isArray(params.bands) ? (params.bands as number[]) : store.state.fftBands;
      const db = typeof params.db === "number" ? params.db : store.state.liveDb;
      const floor = typeof params.noise_floor_db === "number" ? params.noise_floor_db : store.state.noiseFloorDb;
      store.patch({ fftBands: bands, liveDb: db, noiseFloorDb: floor });
      voiceCircle?.update({ bands, hudState: store.state.hudState, pulseSeq: store.state.pulseSeq });
      return;
    }
    if (method === "clap.detected") {
      showFalseClapBtn = true;
      store.summon("clap");
      render();
      return;
    }
    if (method === "trainer.progress") {
      store.updateTrainer(params as Partial<typeof store.state.trainer>);
      if (params.phase === "noise_complete") {
        stopTrainerNoisePoll();
      }
      if (drawerOpen && store.state.activeView === "trainer") {
        render();
      }
      return;
    }
  }

  if (worker === "automation" && method === "focus.tick") {
    const prevState = store.state.focusState?.state ?? "idle";
    const nextFocus = params as unknown as FocusState;
    store.updateFocusState(nextFocus);
    // Zero-flicker DOM patch when timer is simply ticking down
    if (prevState === nextFocus.state && document.querySelector("[data-live-focus-clock]")) {
      document.querySelectorAll("[data-live-focus-clock]").forEach((el) => {
        el.textContent = formatClockMMSS(nextFocus.remaining_s);
      });
    } else if (prevState !== nextFocus.state) {
      render();
    }
    return;
  }

  if (method === "reminder.due") {
    playSoftChime();
    store.pushToast({
      kind: "reminder",
      title: "Pengingat",
      message: String(params.message ?? "Pengingat jatuh tempo"),
      reminderId: typeof params.id === "number" ? params.id : undefined,
    });
    render();
  }
}

function updateCircleOnly(): void {
  voiceCircle?.update({
    bands: store.state.fftBands,
    hudState: store.state.hudState,
    pulseSeq: store.state.pulseSeq,
  });
}

// ---------------------------------------------------------------------------
// Command Execution
// ---------------------------------------------------------------------------
async function executeCommand(
  text: string,
  confirmed = false,
  region: CaptureRegion | null = null,
): Promise<void> {
  const clean = text.trim();
  if (!clean) return;
  cancelAutoClose();
  micMenuOpen = false;
  store.markProcessing(clean);
  startTypewriter("");
  render();

  // Voice confirmation shortcut when a dialog is pending
  if (!confirmed && store.state.pendingConfirm) {
    const low = clean.toLowerCase();
    if (/^(?:ya|iya|oke|ok|yes|lanjut|jalankan)$/.test(low)) {
      const pending = store.state.pendingConfirm;
      store.cancelConfirm();
      stopConfirmTimer();
      await executeCommand(pending.command, true, pendingConfirmSource.region ?? null);
      return;
    }
    if (/^(?:tidak|gak|nggak|batal|cancel|jangan|no)$/.test(low)) {
      store.cancelConfirm();
      stopConfirmTimer();
      store.patch({ hudState: "standby" });
      startTypewriter("Oke, dibatalkan.");
      render();
      return;
    }
  }

  try {
    const res: CommandResult = await bridge.executeCommand(clean, confirmed, region);
    const rawRes = res as unknown as Record<string, unknown>;
    canUndo = Boolean(rawRes.undo_available);

    if (res.action === "hide") {
      await bridge.hideHud();
      store.dismissHud();
      startTypewriter("");
      activeCards = [];
      render();
      return;
    }

    if (res.status === "confirm_required" && res.confirm) {
      pendingConfirmSource = { type: "command", region };
      store.requestConfirm(res.confirm.risk, res.confirm.summary, res.confirm.command || clean);
      startTypewriter(res.message || "Perlu konfirmasi sebelum dijalankan.");
      render();
      return;
    }

    if (res.status === "slot_filling" && res.slot_prompt && res.pending_intent) {
      store.setSlotFilling({
        intent: res.pending_intent,
        slotName: res.missing_slots?.[0] ?? "text",
        missingSlots: res.missing_slots ?? [],
        prompt: res.slot_prompt,
        slots: res.slots ?? {},
      });
      store.patch({ hudState: "standby" });
      startTypewriter(res.slot_prompt);
      render();
      return;
    }

    if (res.status === "disambiguate" && res.top_3?.length) {
      store.setDisambiguation(clean, res.top_3);
      activeCards = (res.cards ?? []) as unknown as RichCardItem[];
      store.patch({ hudState: "standby" });
      startTypewriter(res.message || "Aku kurang yakin maksudnya. Pilih salah satu:");
      render();
      return;
    }

    store.clearDisambiguation();
    store.setSlotFilling(null);
    store.patch({ hudState: "standby", statusHeadline: "Siap" });

    const incomingCards = (res.cards ?? []) as unknown as RichCardItem[];
    activeCards = incomingCards.slice(0, 6);
    startTypewriter(res.message || "Selesai.");
    // Refresh live timers / tasks / focus chips immediately when relevant commands execute
    if (res.action.startsWith("timer_")) {
      void bridge.listTimers().then((tm) => {
        activeTimers = tm as unknown as LiveTimerItem[];
        autoVm.activeTimers = activeTimers;
        render();
      }).catch(() => {});
    } else if (res.action.startsWith("task_")) {
      void bridge.listTasks().then((tk) => {
        tasksList = tk as unknown as TaskItem[];
        autoVm.tasks = tasksList;
        render();
      }).catch(() => {});
    } else if (res.action.startsWith("focus_")) {
      void bridge.sendWorkerRpc<FocusState>("automation", "focus.status", {}).then((foc) => {
        store.updateFocusState(foc);
        render();
      }).catch(() => {});
    }
    render();
    scheduleAdaptivePostAction(res.action, activeCards.length > 0);
  } catch (err) {
    store.patch({ hudState: "standby" });
    startTypewriter(`Ada kendala: ${String(err)}`);
    render();
  }
}

// ---------------------------------------------------------------------------
// Data Loading for Drawer / Initial Boot
// ---------------------------------------------------------------------------
async function loadBootData(): Promise<void> {
  try {
    const [settings, devices, models, timers, tasks, foc] = await Promise.all([
      bridge.getSettings(),
      bridge.listAudioDevices(),
      bridge.getModelsStatus().catch(() => null),
      bridge.listTimers().catch(() => []),
      bridge.listTasks().catch(() => []),
      bridge.sendWorkerRpc<FocusState>("automation", "focus.status", {}).catch(() => null),
    ]);
    store.patch({ settings });
    audioDevices = devices;
    if (models) modelStatus = models as unknown as typeof modelStatus;
    activeTimers = timers as unknown as LiveTimerItem[];
    tasksList = tasks as unknown as TaskItem[];
    autoVm.activeTimers = activeTimers;
    autoVm.tasks = tasksList;
    if (foc) store.updateFocusState(foc);
    ensureLiveClockTicker();
    const params = new URLSearchParams(window.location.search);
    if (!settings.onboarding_completed && params.get("skip_onboarding") !== "1") {
      onboardingOpen = true;
    }
  } catch {
    // Graceful offline preview
  }
  render();
}

async function loadDrawerData(view: ViewId): Promise<void> {
  try {
    if (view === "automation") {
      const [rt, ws, rulesRes, macrosRes, foc, tasks, timers] = await Promise.all([
        bridge.listRoutines().catch(() => ({ presets: [], routines: [] })),
        bridge.sendWorkerRpc<{ workspaces?: WorkspaceSnapshotItem[] }>("automation", "workspace.list", {}).catch(() => ({ workspaces: [] })),
        bridge.sendWorkerRpc<{ rules?: AutomationRuleItem[] }>("automation", "automation.rule_list", {}).catch(() => ({ rules: [] })),
        bridge.sendWorkerRpc<{ macros?: MacroItem[] }>("productivity", "macro.list", {}).catch(() => ({ macros: [] })),
        bridge.sendWorkerRpc<FocusState>("automation", "focus.status", {}).catch(() => null),
        bridge.listTasks().catch(() => []),
        bridge.listTimers().catch(() => []),
      ]);
      autoVm.presets = (rt.presets ?? []) as unknown as RoutineItem[];
      autoVm.routines = (rt.routines ?? []) as unknown as RoutineItem[];
      autoVm.workspaces = ws.workspaces ?? [];
      autoVm.rules = rulesRes.rules ?? [];
      autoVm.macros = macrosRes.macros ?? [];
      tasksList = tasks as unknown as TaskItem[];
      activeTimers = timers as unknown as LiveTimerItem[];
      autoVm.tasks = tasksList;
      autoVm.activeTimers = activeTimers;
      if (foc) store.updateFocusState(foc);
    } else if (view === "knowledge") {
      const cards = await bridge.getVaultCards(18).catch(() => []);
      store.patch({ cards });
      if (!libraryHits.length) {
        libraryHits = cards as unknown as RichCardItem[];
      }
    } else if (view === "settings") {
      const [workers, oa] = await Promise.all([
        bridge.getWorkers().catch(() => []),
        bridge.sendWorkerRpc<{ providers?: OAuthProviderStatus[] }>("web_oauth", "oauth.status", {}).catch(() => ({ providers: [] })),
      ]);
      store.patch({ workers });
      oauthProviders = oa.providers ?? [];
    }
  } catch {
    // Keep current UI state on transient error
  }
  render();
}

function stopTrainerNoisePoll(): void {
  if (trainerNoiseTimer !== null) {
    window.clearInterval(trainerNoiseTimer);
    trainerNoiseTimer = null;
  }
}

// ---------------------------------------------------------------------------
// Library / Unified Vault & Knowledge View (Clean Glass Style)
// ---------------------------------------------------------------------------
function renderLibraryView(): string {
  const cards = libraryHits.length ? libraryHits : (store.state.cards as unknown as RichCardItem[]);
  return `
    <div class="section-heading">
      <div>
        <h1 class="view-title">Perpustakaan &amp; File</h1>
        <p class="muted-text">Cari dokumen Vault, gambar, dan tanya isi catatanmu 100% lokal.</p>
      </div>
      <button id="btn-lib-reindex" class="btn btn-sm" type="button"${libraryBusy ? " disabled" : ""}>
        ${icon("refresh")}<span>${libraryBusy ? "Mengindeks..." : "Perbarui Indeks"}</span>
      </button>
    </div>

    <form id="lib-search-form" style="display:flex;gap:8px;flex-wrap:wrap">
      <input
        id="lib-search-input"
        class="input"
        style="flex:1;min-width:220px"
        type="text"
        value="${esc(libraryQuery)}"
        placeholder="Cari file atau tanyakan isi catatanmu..."
      />
      <button class="btn btn-primary btn-sm" type="submit">${icon("search")}<span>Cari &amp; Tanya</span></button>
    </form>

    ${
      libraryAnswer
        ? `<section class="glass-panel">
            <h2 class="section-title" style="font-size:15px">Ringkasan Jawaban Lokal</h2>
            <p style="margin:0;line-height:1.55;font-size:14px">${esc(libraryAnswer)}</p>
            ${
              libraryCitations.length
                ? `<div class="row-wrap">${libraryCitations
                    .map(
                      (c) => `<span class="pill-btn" style="font-size:11.5px">[${c.index}] ${esc(c.file_path.split(/[\\/]/).pop() ?? c.file_path)}</span>`,
                    )
                    .join("")}</div>`
                : ""
            }
          </section>`
        : ""
    }

    <div class="routine-grid">
      ${
        cards.length
          ? cards
              .slice(0, 12)
              .map(
                (c, i) => `
                <article class="routine-card" style="cursor:pointer" data-action="open-lib-card" data-card-idx="${i}">
                  <div class="section-heading">
                    <strong style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(c.title)}</strong>
                    <span class="muted-text" style="font-size:11px">${esc(c.category || "file")}</span>
                  </div>
                  <div class="muted-text" style="font-size:12px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(c.snippet || c.path || "")}</div>
                </article>
              `,
              )
              .join("")
          : `<p class="muted-text">Belum ada file terindeks di Vault lokal.</p>`
      }
    </div>
  `;
}

// ---------------------------------------------------------------------------
// Advanced Section inside Settings (Workers diagnostics only when expanded)
// ---------------------------------------------------------------------------
function renderAdvancedDiagnostics(): string {
  const workers = store.state.workers;
  return `
    <div class="glass-panel">
      <h3 class="section-title" style="font-size:14.5px">Status Worker Internal (${workers.length})</h3>
      ${
        workers.length
          ? `<table class="simple-table">
              <thead><tr><th>Worker</th><th>Fase</th><th>Status</th><th>Aksi</th></tr></thead>
              <tbody>
                ${workers
                  .map(
                    (w) => `<tr>
                      <td><code>${esc(w.name)}</code></td>
                      <td>${esc(w.phase)}</td>
                      <td>${esc(w.state)}</td>
                      <td><button class="btn btn-sm btn-ghost" type="button" data-action="restart-worker" data-worker="${esc(w.name)}">Restart</button></td>
                    </tr>`,
                  )
                  .join("")}
              </tbody>
            </table>`
          : `<p class="muted-text">Daftar worker dimuat saat membuka Pengaturan.</p>`
      }
    </div>
  `;
}

// ---------------------------------------------------------------------------
// Quick Look & Folder Peek Modal
// ---------------------------------------------------------------------------
function renderQuickLookModal(): string {
  if (!quickLookCard) return "";
  const isFolder = quickLookCard.card_kind === "folder" || quickLookCard.category === "vault" || quickLookCard.is_dir;
  const path = String(quickLookCard.path ?? "");
  const isImg = quickLookCard.card_kind === "image" || /\.(png|jpe?g|webp|gif)$/i.test(path);

  return `
    <div id="quicklook-backdrop" class="modal-backdrop" role="dialog" aria-modal="true" aria-label="Preview cepat">
      <div class="modal-card">
        <div class="section-heading">
          <h2 class="section-title">${esc(quickLookCard.title)}</h2>
          <button id="btn-close-quicklook" class="icon-btn" type="button" aria-label="Tutup preview">${icon("close")}</button>
        </div>
        ${
          isImg
            ? `<img class="quicklook-image" src="${esc(`/api/file/preview?path=${encodeURIComponent(path)}`)}" alt="${esc(quickLookCard.title)}" />`
            : isFolder
              ? `<div class="step-block-list">
                  ${
                    folderPeekItems.length
                      ? folderPeekItems
                          .map(
                            (it) => `<div class="step-block" style="justify-content:space-between">
                              <div class="row-wrap">${icon(it.is_dir ? "folder" : "layers")}<span>${esc(it.name)}</span></div>
                              <span class="muted-text tabular" style="font-size:12px">${it.is_dir ? "Folder" : formatBytes(it.size_bytes)}</span>
                            </div>`,
                          )
                          .join("")
                      : `<p class="muted-text">Folder kosong atau tidak dapat dibaca.</p>`
                  }
                </div>`
              : `<pre class="code-block">${esc(quickLookCard.snippet || quickLookCard.subtitle || path)}</pre>`
        }
        <div class="row-wrap" style="justify-content:flex-end">
          ${isImg ? `<button id="btn-ql-ocr" class="btn btn-sm" type="button">${icon("eye")}<span>Baca Teks (OCR)</span></button>` : ""}
          ${path ? `<button id="btn-ql-open" class="btn btn-primary btn-sm" type="button">${icon("external")}<span>Buka di Sistem</span></button>` : ""}
        </div>
      </div>
    </div>
  `;
}

// ---------------------------------------------------------------------------
// Detached Sticky Holo Window Mode (?sticky=1)
// ---------------------------------------------------------------------------
function renderStickyMode(app: HTMLElement): void {
  const params = new URLSearchParams(window.location.search);
  const title = params.get("title") ?? "Sticky Card";
  const content = params.get("content") ?? "";
  app.innerHTML = `
    <div class="sticky-window-shell">
      <div class="sticky-window-head">
        <span>${esc(title)}</span>
        <button id="btn-sticky-close" class="icon-btn" type="button" style="height:28px;min-width:28px;padding:0" aria-label="Tutup sticky">${icon("close")}</button>
      </div>
      <div class="sticky-window-body">${esc(content)}</div>
    </div>
  `;
  document.getElementById("btn-sticky-close")?.addEventListener("click", () => {
    window.close();
  });
}

// ---------------------------------------------------------------------------
// Main Render
// ---------------------------------------------------------------------------
function render(): void {
  const app = document.getElementById("app");
  if (!app) return;

  const params = new URLSearchParams(window.location.search);
  if (params.get("sticky")) {
    voiceCircle?.dispose();
    voiceCircle = null;
    renderStickyMode(app);
    return;
  }

  let bodyHtml = "";
  if (onboardingOpen) {
    bodyHtml = renderOnboardingView({
      audioDevices,
      selectedMicIndex: store.state.settings.mic_device_index ?? null,
      selectedModel: (store.state.settings.stt_model as "tiny" | "base" | "small" | "medium") || "small",
      modelStatus,
      liveLevel: 0,
    });
  } else {
    bodyHtml = renderStageView(store.state, {
      displayResponse,
      isTyping,
      cards: activeCards,
      showFalseClapBtn,
      canUndo,
      sttModelReady: Boolean(modelStatus?.stt_ready ?? false),
      sttModelLabel: modelStatus?.loaded_model_size
        ? `Whisper ${modelStatus.loaded_model_size}`
        : modelStatus?.active_stt_model
          ? `Whisper ${modelStatus.active_stt_model}`
          : undefined,
      sttLoading: Boolean(modelStatus?.stt_loading),
      sttLoaded: Boolean(modelStatus?.stt_loaded),
      sttError: modelStatus?.stt_error ?? null,
      sttOom: Boolean(modelStatus?.stt_oom),
      sttDownloading: Boolean(modelStatus?.downloading),
      sttDownloadPct: Number(modelStatus?.progress_pct ?? 0),
      micMenuOpen,
      audioDevices,
      selectedMicIndex: store.state.settings.mic_device_index ?? null,
      activeTimers,
      pendingTasksCount: tasksList.filter((t) => t.status === "todo").length,
      commandDraft,
    });
  }

  let drawerHtml = "";
  if (drawerOpen) {
    const view = store.state.activeView;
    let content = "";
    if (view === "automation") content = renderAutomationView(store.state, autoVm);
    else if (view === "knowledge") content = renderLibraryView();
    else if (view === "trainer") content = renderClapWizardView(store.state);
    else content = renderSettingsView(store.state, oauthProviders, renderAdvancedDiagnostics());
    drawerHtml = renderGlassDrawer(view, content);
  }

  const toastsHtml = store.state.toasts.length
    ? `<div class="toast-stack" aria-live="polite">
        ${store.state.toasts
          .map(
            (t) => `<div class="jarvis-toast ${esc(t.kind)}">
              <div class="toast-head">
                <span>${esc(t.title)}</span>
                <button class="icon-btn" style="height:24px;min-width:24px;padding:0" type="button" data-action="dismiss-toast" data-toast-id="${esc(t.id)}" aria-label="Tutup notifikasi">${icon("close")}</button>
              </div>
              <div class="muted-text">${esc(t.message)}</div>
            </div>`,
          )
          .join("")}
      </div>`
    : "";

  const regionHtml = store.state.regionSelectorMode ? renderRegionSelector(store.state.regionSelectorMode) : "";

  app.innerHTML = `
    <div id="jarvis-overlay" class="jarvis-overlay">
      ${bodyHtml}
      ${drawerHtml}
      ${renderQuickLookModal()}
      ${regionHtml}
      ${toastsHtml}
    </div>
  `;

  // Mount or update precision Cyber-Arc Voice Circle canvas (auto-pause when drawer/onboarding covers it)
  const canvas = document.getElementById("voice-circle-canvas") as HTMLCanvasElement | null;
  if (canvas) {
    voiceCircle?.dispose();
    voiceCircle = new VoiceCircle(canvas);
    voiceCircle.update({
      bands: store.state.fftBands,
      hudState: store.state.hudState,
      pulseSeq: store.state.pulseSeq,
      liveLevel: liveMicLevel,
    });
    if (drawerOpen) voiceCircle.stop();
  } else {
    voiceCircle?.dispose();
    voiceCircle = null;
  }

  bindEvents();
}

// ---------------------------------------------------------------------------
// Event Wiring
// ---------------------------------------------------------------------------
function bindEvents(): void {
  // Region selector overlay
  if (store.state.regionSelectorMode) {
    const mode = store.state.regionSelectorMode;
    bindRegionSelector(
      (region) => {
        store.closeRegionSelector();
        const cmd = mode === "ocr" ? "baca layar" : mode === "qr" ? "scan qr" : "screenshot area";
        void executeCommand(cmd, true, region);
      },
      () => {
        store.closeRegionSelector();
        render();
      },
    );
  }

  // Click empty backdrop to close overlay (only on dark background areas, never on interactive elements)
  document.querySelectorAll("[data-backdrop-close='1']").forEach((el) => {
    el.addEventListener("click", (e) => {
      if (e.target === el && bridge.isTauri && !drawerOpen && !onboardingOpen && !quickLookCard) {
        void bridge.hideHud();
      } else if (e.target === el && micMenuOpen) {
        micMenuOpen = false;
        render();
      }
    });
  });

  // Top utility cluster
  document.getElementById("btn-mic-picker")?.addEventListener("click", async (e) => {
    e.stopPropagation();
    micMenuOpen = !micMenuOpen;
    if (micMenuOpen) audioDevices = await bridge.listAudioDevices();
    render();
  });

  document.querySelectorAll("[data-action='select-mic']").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const raw = (btn as HTMLElement).dataset.micIndex ?? "";
      const idx = raw === "" ? null : Number(raw);
      await bridge.selectAudioDevice(idx).catch(() => {});
      store.patch({ settings: { ...store.state.settings, mic_device_index: idx } });
      micMenuOpen = false;
      store.pushToast({ kind: "ok", title: "Mikrofon Diganti", message: "Perangkat input diperbarui." });
      render();
    });
  });

  document.getElementById("btn-quick-mute")?.addEventListener("click", async () => {
    const muted = await bridge.toggleMicMute().catch(() => !store.state.settings.mic_muted);
    store.patch({ settings: { ...store.state.settings, mic_muted: muted } });
    render();
  });

  document.getElementById("btn-open-drawer")?.addEventListener("click", () => {
    cancelAutoClose();
    micMenuOpen = false;
    drawerOpen = true;
    const view =
      store.state.activeView === "automation" ||
      store.state.activeView === "knowledge" ||
      store.state.activeView === "trainer" ||
      store.state.activeView === "settings"
        ? store.state.activeView
        : "automation";
    store.setView(view);
    void loadDrawerData(view);
    render();
  });

  document.getElementById("btn-close-overlay")?.addEventListener("click", () => {
    cancelAutoClose();
    void bridge.hideHud();
  });

  // 1-click OOM recovery chip -> download Whisper base (145 MB)
  document.getElementById("btn-stt-fallback-base")?.addEventListener("click", async () => {
    store.pushToast({ kind: "ok", title: "Menyiapkan Whisper Base", message: "Mengunduh Faster-Whisper Base (~145 MB) agar suara langsung aktif..." });
    const res = await bridge.downloadModels("base", false).catch((err) => {
      store.pushToast({ kind: "error", title: "Gagal Mengunduh", message: String(err) });
      return null;
    });
    if (res) modelStatus = res as unknown as ModelStatusSnapshot;
    render();
  });

  // Voice Circle click toggles real listening / flush
  document.getElementById("btn-voice-circle")?.addEventListener("click", async () => {
    cancelAutoClose();
    if (modelStatus?.downloading || modelStatus?.stt_loading) {
      store.pushToast({ kind: "ok", title: "Menyiapkan Model Suara", message: "Model suara sedang dimuat/diunduh, tunggu sebentar..." });
      return;
    }
    if (!modelStatus?.stt_ready) {
      onboardingOpen = true;
      render();
      return;
    }
    if (modelStatus.stt_loaded === false) {
      store.pushToast({
        kind: "warn",
        title: "Model Suara Belum Aktif",
        message: modelStatus.stt_error || "Model terlalu besar untuk memori saat ini. Pilih Whisper Base (145 MB).",
      });
      onboardingOpen = true;
      render();
      return;
    }
    if (store.state.sttListening) {
      store.patch({ hudState: "processing", sttListening: false });
      render();
      await bridge.flushStt().catch(() => {});
    } else {
      store.patch({ sttListening: true, hudState: "listening", interimTranscript: "" });
      render();
      const res = await bridge.startSttListening().catch((err) => {
        store.pushToast({ kind: "error", title: "Mikrofon Gagal", message: String(err) });
        return null;
      });
      if (res && res.mic_active === false && bridge.isTauri) {
        store.pushToast({ kind: "warn", title: "Mikrofon Tidak Tersedia", message: "Pilih perangkat mikrofon di ikon mic kanan atas." });
      }
    }
  });

  // Live HUD strip & quick command chips
  document.querySelectorAll("[data-action='quick-cmd']").forEach((btn) => {
    btn.addEventListener("click", () => {
      const cmd = (btn as HTMLElement).dataset.cmd ?? "";
      if (cmd) void executeCommand(cmd);
    });
  });
  document.querySelectorAll("[data-action='open-automation-drawer']").forEach((btn) => {
    btn.addEventListener("click", () => {
      cancelAutoClose();
      drawerOpen = true;
      store.setView("automation");
      void loadDrawerData("automation");
      render();
    });
  });
  document.querySelectorAll("[data-action='cancel-live-timer']").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = Number((btn as HTMLElement).dataset.timerId ?? "0");
      if (!id) return;
      await bridge.cancelTimer(id).catch(() => {});
      activeTimers = activeTimers.filter((t) => t.id !== id);
      autoVm.activeTimers = activeTimers;
      render();
    });
  });

  // Tasks & Quick Timer events inside Automation view
  document.getElementById("task-quick-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const inp = document.getElementById("inp-task-title") as HTMLInputElement | null;
    const title = inp?.value.trim() ?? "";
    if (!title) return;
    await bridge.createTask(title).catch(() => {});
    inp!.value = "";
    void loadDrawerData("automation");
  });
  document.querySelectorAll("[data-action='toggle-task']").forEach((inp) => {
    inp.addEventListener("change", async (e) => {
      const id = Number((e.target as HTMLElement).dataset.taskId ?? "0");
      if (!id) return;
      await bridge.toggleTask(id).catch(() => {});
      void loadDrawerData("automation");
    });
  });
  document.querySelectorAll("[data-action='delete-task']").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = Number((btn as HTMLElement).dataset.taskId ?? "0");
      if (!id) return;
      await bridge.deleteTask(id).catch(() => {});
      void loadDrawerData("automation");
    });
  });
  document.getElementById("timer-quick-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const inp = document.getElementById("inp-timer-mins") as HTMLInputElement | null;
    const mins = Math.max(1, Number(inp?.value ?? "5"));
    await executeCommand(`set timer ${mins} menit`);
    void loadDrawerData("automation");
  });

  // Contextual pills
  document.getElementById("btn-open-onboarding-models")?.addEventListener("click", () => {
    onboardingOpen = true;
    render();
  });
  document.getElementById("btn-undo-last")?.addEventListener("click", async () => {
    const res = await bridge.undoLastAction().catch(() => null);
    if (res) {
      canUndo = false;
      startTypewriter(String(res.message || "Aksi terakhir dibatalkan."));
      render();
    }
  });
  document.getElementById("btn-mark-false-clap")?.addEventListener("click", async () => {
    const res = await bridge.markFalseTrigger().catch(() => ({ message: "Gagal menandai." }));
    showFalseClapBtn = false;
    store.pushToast({ kind: "ok", title: "Blacklist Diperbarui", message: res.message || "Pola diblokir." });
    render();
  });

  // Command input (persists across background live-chip refreshes!)
  document.getElementById("command-input")?.addEventListener("input", (e) => {
    commandDraft = (e.target as HTMLInputElement).value;
  });
  document.getElementById("command-form")?.addEventListener("submit", (e) => {
    e.preventDefault();
    const inp = document.getElementById("command-input") as HTMLInputElement | null;
    const val = (inp?.value || commandDraft).trim();
    if (!val) return;
    commandDraft = "";
    if (inp) inp.value = "";
    void executeCommand(val);
  });

  document.getElementById("btn-region-shot")?.addEventListener("click", () => {
    cancelAutoClose();
    store.openRegionSelector("screenshot");
    render();
  });

  // Inline confirm dialog
  document.getElementById("btn-confirm-cancel")?.addEventListener("click", () => {
    const pending = store.state.pendingConfirm;
    store.cancelConfirm();
    stopConfirmTimer();
    if (pending) {
      void bridge.confirmCommand(pending.command, false, pendingConfirmSource.region ?? null).catch(() => {});
    }
    store.patch({ hudState: "standby" });
    startTypewriter("Dibatalkan.");
    render();
  });
  document.getElementById("btn-confirm-approve")?.addEventListener("click", () => {
    const pending = store.state.pendingConfirm;
    if (!pending) return;
    store.cancelConfirm();
    stopConfirmTimer();
    void executeCommand(pending.command, true, pendingConfirmSource.region ?? null);
  });

  // Disambiguation chips
  document.querySelectorAll("[data-action='pick-disambig']").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const choice = Number((btn as HTMLElement).dataset.choice ?? "1");
      const res = await bridge.resolveDisambiguation(choice).catch(() => null);
      store.clearDisambiguation();
      if (res) {
        startTypewriter(res.message || "Selesai.");
        activeCards = (res.cards ?? []) as unknown as RichCardItem[];
      }
      render();
    });
  });

  // Slot filling form
  document.getElementById("slot-fill-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const sf = store.state.slotFilling;
    const inp = document.getElementById("slot-fill-input") as HTMLInputElement | null;
    if (!sf || !inp?.value.trim()) return;
    const res = await bridge.fillSlot(sf.intent, sf.slotName, inp.value.trim(), sf.slots).catch(() => null);
    store.setSlotFilling(null);
    if (res) {
      startTypewriter(res.message || "Selesai.");
      activeCards = (res.cards ?? []) as unknown as RichCardItem[];
    }
    render();
  });

  // Large interactive result cards
  document.querySelectorAll("[data-action='copy-result-card']").forEach((btn) => {
    btn.addEventListener("click", async (e) => {
      e.stopPropagation();
      const idx = Number((btn as HTMLElement).dataset.cardIdx ?? "0");
      const card = activeCards[idx];
      if (!card) return;
      const payload = String(card.path || card.url || card.snippet || card.title);
      await navigator.clipboard?.writeText(payload).catch(() => {});
      store.pushToast({ kind: "ok", title: "Disalin", message: card.title });
      render();
    });
  });

  document.querySelectorAll("[data-action='pin-result-card']").forEach((btn) => {
    btn.addEventListener("click", async (e) => {
      e.stopPropagation();
      const idx = Number((btn as HTMLElement).dataset.cardIdx ?? "0");
      const card = activeCards[idx];
      if (!card) return;
      await bridge.openStickyCard({
        id: String(card.id),
        title: card.title,
        content: String(card.snippet || card.subtitle || card.path || card.title),
        category: String(card.category || "sticky"),
        path: card.path,
      });
      store.pushToast({ kind: "ok", title: "Disematkan", message: `${card.title} dipin ke layar.` });
      render();
    });
  });

  document.querySelectorAll("[data-action='open-result-card']").forEach((el) => {
    el.addEventListener("click", async () => {
      const idx = Number((el as HTMLElement).dataset.cardIdx ?? "0");
      const card = activeCards[idx];
      if (!card) return;
      if (card.command) {
        await executeCommand(card.command);
        return;
      }
      if (card.card_kind === "folder" && card.path) {
        quickLookCard = card;
        const peek = await bridge.peekFolder(card.path).catch(() => ({ path: card.path!, items: [] }));
        folderPeekItems = peek.items as typeof folderPeekItems;
        render();
        return;
      }
      if (card.card_kind === "image" && card.path) {
        quickLookCard = card;
        render();
        return;
      }
      if (card.url || (card.path && card.path.startsWith("http"))) {
        window.open(String(card.url || card.path), "_blank", "noopener");
        return;
      }
      if (card.path) {
        await bridge.openLocalPath(card.path).catch(() => {
          quickLookCard = card;
          render();
        });
      }
    });
  });

  // Quick Look modal controls
  document.getElementById("btn-close-quicklook")?.addEventListener("click", () => {
    quickLookCard = null;
    render();
  });
  document.getElementById("quicklook-backdrop")?.addEventListener("click", (e) => {
    if (e.target === e.currentTarget) {
      quickLookCard = null;
      render();
    }
  });
  document.getElementById("btn-ql-open")?.addEventListener("click", async () => {
    if (quickLookCard?.path) {
      await bridge.openLocalPath(quickLookCard.path).catch(() => {});
    }
  });
  document.getElementById("btn-ql-ocr")?.addEventListener("click", async () => {
    const p = quickLookCard?.path;
    quickLookCard = null;
    if (p) await executeCommand(`baca teks dari ${p}`);
  });

  // Drawer navigation
  document.getElementById("btn-close-drawer")?.addEventListener("click", () => {
    drawerOpen = false;
    render();
  });
  document.getElementById("drawer-backdrop")?.addEventListener("click", (e) => {
    if (e.target === e.currentTarget) {
      drawerOpen = false;
      render();
    }
  });
  document.querySelectorAll(".drawer-nav-item[data-view]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const view = (btn as HTMLElement).dataset.view as ViewId;
      store.setView(view);
      void loadDrawerData(view);
      render();
    });
  });

  // Onboarding events
  document.getElementById("onb-mic-select")?.addEventListener("change", async (e) => {
    const raw = (e.target as HTMLSelectElement).value;
    const idx = raw === "" ? null : Number(raw);
    await bridge.selectAudioDevice(idx).catch(() => {});
    store.patch({ settings: { ...store.state.settings, mic_device_index: idx } });
  });
  document.getElementById("onb-model-select")?.addEventListener("change", (e) => {
    const val = (e.target as HTMLSelectElement).value as JarvisSettings["stt_model"];
    store.patch({ settings: { ...store.state.settings, stt_model: val } });
  });
  document.getElementById("btn-onb-download")?.addEventListener("click", async () => {
    const availCommit = modelStatus?.memory_budget?.avail_commit_gb;
    const includeEmb = typeof availCommit === "number" ? availCommit >= 2.4 : true;
    const res = await bridge.downloadModels(store.state.settings.stt_model || "small", includeEmb).catch((err) => {
      store.pushToast({ kind: "error", title: "Gagal Mengunduh", message: String(err) });
      return null;
    });
    if (res) modelStatus = res as unknown as ModelStatusSnapshot;
    render();
  });
  document.getElementById("btn-onb-trainer")?.addEventListener("click", () => {
    onboardingOpen = false;
    drawerOpen = true;
    store.setView("trainer");
    render();
  });
  document.getElementById("btn-onb-finish")?.addEventListener("click", async () => {
    const next = { ...store.state.settings, onboarding_completed: true };
    store.patch({ settings: next });
    await bridge.updateSettings(next).catch(() => {});
    onboardingOpen = false;
    render();
  });

  // Automation events (simple v2)
  document.querySelectorAll("[data-action='run-preset-routine']").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const name = (btn as HTMLElement).dataset.name ?? "";
      const res = await bridge.runPresetRoutine(name).catch(() => null);
      if (res) store.pushToast({ kind: "ok", title: name, message: String(res.summary ?? "Dijalankan.") });
      void loadDrawerData("automation");
    });
  });
  document.querySelectorAll("[data-action='run-saved-routine']").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = Number((btn as HTMLElement).dataset.routineId ?? "0");
      const res = await bridge.runRoutine(id).catch(() => null);
      if (res) store.pushToast({ kind: "ok", title: "Routine Berjalan", message: String(res.summary ?? "Selesai.") });
      void loadDrawerData("automation");
    });
  });
  document.querySelectorAll("[data-action='toggle-routine']").forEach((inp) => {
    inp.addEventListener("change", async (e) => {
      const id = Number((e.target as HTMLElement).dataset.routineId ?? "0");
      await bridge.toggleRoutine(id, (e.target as HTMLInputElement).checked).catch(() => {});
      void loadDrawerData("automation");
    });
  });
  document.querySelectorAll("[data-action='delete-routine']").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = Number((btn as HTMLElement).dataset.routineId ?? "0");
      await bridge.deleteRoutine(id).catch(() => {});
      void loadDrawerData("automation");
    });
  });
  document.getElementById("btn-focus-start")?.addEventListener("click", async () => {
    const mins = store.state.settings.focus_pomodoro_min ?? 25;
    const foc = await bridge.sendWorkerRpc<FocusState>("automation", "focus.start", { focus_min: mins }).catch(() => null);
    if (foc) store.updateFocusState(foc);
    render();
  });
  document.getElementById("btn-focus-pause")?.addEventListener("click", async () => {
    const foc = await bridge.sendWorkerRpc<FocusState>("automation", "focus.pause", {}).catch(() => null);
    if (foc) store.updateFocusState(foc);
    render();
  });
  document.getElementById("btn-focus-resume")?.addEventListener("click", async () => {
    const foc = await bridge.sendWorkerRpc<FocusState>("automation", "focus.resume", {}).catch(() => null);
    if (foc) store.updateFocusState(foc);
    render();
  });
  document.getElementById("btn-focus-stop")?.addEventListener("click", async () => {
    const foc = await bridge.sendWorkerRpc<FocusState>("automation", "focus.stop", {}).catch(() => null);
    if (foc) store.updateFocusState(foc);
    render();
  });
  document.getElementById("ws-capture-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const name = (document.getElementById("inp-ws-name") as HTMLInputElement | null)?.value.trim() ?? "";
    if (!name) return;
    await bridge.sendWorkerRpc("automation", "workspace.capture", { name }).catch(() => {});
    store.pushToast({ kind: "ok", title: "Workspace Disimpan", message: name });
    void loadDrawerData("automation");
  });
  document.querySelectorAll("[data-action='restore-ws']").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const name = (btn as HTMLElement).dataset.name ?? "";
      await bridge.sendWorkerRpc("automation", "workspace.restore", { name }).catch(() => {});
      store.pushToast({ kind: "ok", title: "Workspace Dipulihkan", message: name });
      render();
    });
  });
  document.getElementById("inp-routine-natural")?.addEventListener("input", (e) => {
    autoVm.draftNatural = (e.target as HTMLInputElement).value;
  });
  document.getElementById("routine-natural-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const inp = document.getElementById("inp-routine-natural") as HTMLInputElement | null;
    const text = (inp?.value || autoVm.draftNatural || "").trim();
    if (!text) return;
    const parsed = await bridge.parseRoutineText(text).catch(() => null);
    if (!parsed) return;
    autoVm.draftName = String(parsed.name ?? "Routine Baru");
    autoVm.draftTrigger = String(parsed.trigger_phrase ?? "");
    autoVm.draftSteps = (parsed.steps ?? []) as RoutineStepItem[];
    render();
  });
  document.getElementById("inp-routine-name")?.addEventListener("input", (e) => {
    autoVm.draftName = (e.target as HTMLInputElement).value;
  });
  document.getElementById("inp-routine-trigger")?.addEventListener("input", (e) => {
    autoVm.draftTrigger = (e.target as HTMLInputElement).value;
  });
  document.getElementById("btn-add-routine-step")?.addEventListener("click", () => {
    autoVm.draftSteps = [...autoVm.draftSteps, { type: "open_app", value: "", label: "" }];
    render();
  });
  document.querySelectorAll("[data-action='remove-draft-step']").forEach((btn) => {
    btn.addEventListener("click", () => {
      const idx = Number((btn as HTMLElement).dataset.stepIndex ?? "0");
      autoVm.draftSteps = autoVm.draftSteps.filter((_, i) => i !== idx);
      render();
    });
  });
  document.querySelectorAll("[data-step-field]").forEach((el) => {
    el.addEventListener("change", () => {
      const idx = Number((el as HTMLElement).dataset.stepIndex ?? "0");
      const field = (el as HTMLElement).dataset.stepField as "type" | "value";
      const val = (el as HTMLInputElement | HTMLSelectElement).value;
      if (autoVm.draftSteps[idx]) {
        autoVm.draftSteps[idx] = { ...autoVm.draftSteps[idx], [field]: val };
      }
    });
  });
  document.getElementById("routine-builder-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const name = (autoVm.draftName || (document.getElementById("inp-routine-name") as HTMLInputElement | null)?.value || "").trim();
    const trigger_phrase = (autoVm.draftTrigger || (document.getElementById("inp-routine-trigger") as HTMLInputElement | null)?.value || name).trim();
    if (!name) return;
    await bridge.saveRoutine({ name, trigger_phrase, steps: autoVm.draftSteps }).catch((err) => {
      store.pushToast({ kind: "error", title: "Gagal Menyimpan", message: String(err) });
    });
    autoVm.draftName = "";
    autoVm.draftTrigger = "";
    autoVm.draftSteps = [{ type: "open_app", value: "vscode", label: "Buka VS Code" }];
    store.pushToast({ kind: "ok", title: "Routine Disimpan", message: name });
    void loadDrawerData("automation");
  });
  document.getElementById("rule-simple-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const name = (document.getElementById("inp-rule-name") as HTMLInputElement).value.trim();
    const trigger_type = (document.getElementById("inp-rule-type") as HTMLSelectElement).value;
    const threshold = (document.getElementById("inp-rule-threshold") as HTMLInputElement).value.trim();
    const msg = (document.getElementById("inp-rule-msg") as HTMLInputElement).value.trim();
    if (!name || !msg) return;
    const trigger_config: Record<string, unknown> =
      trigger_type === "battery_lt"
        ? { threshold: Number(threshold) || 20 }
        : trigger_type === "schedule_cron"
          ? { time: threshold || "09:00" }
          : { pattern: threshold };
    await bridge.sendWorkerRpc("automation", "automation.rule_create", {
      name,
      trigger_type,
      trigger_config,
      action: { type: "notify", message: msg },
    }).catch(() => {});
    store.pushToast({ kind: "ok", title: "Aturan Disimpan", message: name });
    void loadDrawerData("automation");
  });
  document.querySelectorAll("[data-action='toggle-rule']").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = Number((btn as HTMLElement).dataset.ruleId ?? "0");
      const enabled = (btn as HTMLElement).dataset.enabled === "1";
      await bridge.sendWorkerRpc("automation", "automation.rule_toggle", { rule_id: id, enabled }).catch(() => {});
      void loadDrawerData("automation");
    });
  });
  document.querySelectorAll("[data-action='delete-rule']").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = Number((btn as HTMLElement).dataset.ruleId ?? "0");
      await bridge.sendWorkerRpc("automation", "automation.rule_delete", { rule_id: id }).catch(() => {});
      void loadDrawerData("automation");
    });
  });

  // Library / Knowledge events
  document.getElementById("btn-lib-reindex")?.addEventListener("click", async () => {
    libraryBusy = true;
    render();
    await bridge.sendWorkerRpc("knowledge", "knowledge.index_vault", {}).catch(() => {});
    libraryBusy = false;
    store.pushToast({ kind: "ok", title: "Indeks Diperbarui", message: "Perpustakaan siap dicari." });
    void loadDrawerData("knowledge");
  });
  document.getElementById("lib-search-input")?.addEventListener("input", (e) => {
    libraryQuery = (e.target as HTMLInputElement).value;
  });
  document.getElementById("lib-search-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const q = ((document.getElementById("lib-search-input") as HTMLInputElement | null)?.value || libraryQuery).trim();
    libraryQuery = q;
    if (!q) return;
    const [sr, qa] = await Promise.all([
      bridge.sendWorkerRpc<{ results?: RichCardItem[] }>("knowledge", "knowledge.search", { query: q }).catch(() => ({ results: [] })),
      bridge.sendWorkerRpc<{ answer?: string; citations?: Array<{ index: number; file_path: string; snippet: string }> }>("knowledge", "knowledge.ask", { question: q }).catch(() => ({ answer: "", citations: [] })),
    ]);
    libraryHits = sr.results ?? [];
    libraryAnswer = String(qa.answer ?? "");
    libraryCitations = qa.citations ?? [];
    render();
  });
  document.querySelectorAll("[data-action='open-lib-card']").forEach((el) => {
    el.addEventListener("click", async () => {
      const idx = Number((el as HTMLElement).dataset.cardIdx ?? "0");
      const cards = libraryHits.length ? libraryHits : (store.state.cards as unknown as RichCardItem[]);
      const c = cards[idx];
      if (!c) return;
      quickLookCard = c;
      if ((c.category === "vault" || c.is_dir) && c.path) {
        const peek = await bridge.peekFolder(c.path).catch(() => ({ path: c.path!, items: [] }));
        folderPeekItems = peek.items as typeof folderPeekItems;
      }
      render();
    });
  });

  // Clap Trainer v2 events
  document.getElementById("btn-trainer-reset")?.addEventListener("click", async () => {
    stopTrainerNoisePoll();
    await bridge.sendAudioRpc("trainer.cancel").catch(() => {});
    store.updateTrainer({
      state: "idle",
      captured_pairs: 0,
      noise_progress: 0,
      profile_saved: false,
      last_matched: null,
      last_message: "Tenang sebentar 2 detik untuk menyesuaikan ruangan.",
    });
    render();
  });
  document.getElementById("btn-tr-noise-start")?.addEventListener("click", async () => {
    const snap = await bridge.sendAudioRpc("trainer.start", { noise_duration_s: 2.0, target_pairs: 6 }).catch(() => null);
    if (snap) store.updateTrainer(snap as Partial<typeof store.state.trainer>);
    render();
  });
  document.getElementById("btn-tr-capture-start")?.addEventListener("click", async () => {
    const snap = await bridge.sendAudioRpc("trainer.start_capture").catch(() => null);
    if (snap) store.updateTrainer(snap as Partial<typeof store.state.trainer>);
    render();
  });
  document.getElementById("btn-tr-neg-start")?.addEventListener("click", async () => {
    const snap = await bridge.sendAudioRpc("trainer.start_negative", { duration_s: 2.0 }).catch(() => null);
    if (snap) store.updateTrainer(snap as Partial<typeof store.state.trainer>);
    render();
  });
  document.getElementById("btn-tr-finalize")?.addEventListener("click", async () => {
    const res = await bridge.sendAudioRpc<{ trainer?: Record<string, unknown> }>("trainer.finalize").catch(() => null);
    if (res?.trainer) store.updateTrainer({ ...res.trainer, state: "saved", profile_saved: true } as Partial<typeof store.state.trainer>);
    await bridge.sendAudioRpc("trainer.start_live_test").catch(() => {});
    store.pushToast({ kind: "ok", title: "Profil Disimpan", message: "Coba tepuk tangan 2x bebas!" });
    render();
  });
  document.getElementById("btn-tr-finish-back")?.addEventListener("click", () => {
    drawerOpen = false;
    render();
  });
  // Dev-only simulation buttons (rendered only when settings.developer_mode === true)
  document.getElementById("btn-tr-sim-noise")?.addEventListener("click", async () => {
    for (let i = 0; i < 4; i++) {
      await bridge.sendAudioRpc("audio.inject_test_noise", { duration_s: 0.6, rms: 0.004 }).catch(() => {});
    }
  });
  document.getElementById("btn-tr-sim-pair")?.addEventListener("click", async () => {
    await bridge.sendAudioRpc("audio.inject_test_double_clap", { interval_ms: 280 }).catch(() => {});
  });
  document.getElementById("btn-tr-test-clap")?.addEventListener("click", async () => {
    await bridge.sendAudioRpc("audio.inject_test_double_clap", { interval_ms: 280 }).catch(() => {});
  });

  // Settings form
  document.getElementById("settings-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.currentTarget as HTMLFormElement);
    const preset = (fd.get("clap_sensitivity_preset") as "relaxed" | "balanced" | "strict") || "balanced";
    const multMap = { relaxed: 2.4, balanced: 3.2, strict: 4.8 };
    const next: JarvisSettings = {
      ...store.state.settings,
      stt_model: (fd.get("stt_model") as JarvisSettings["stt_model"]) || "small",
      clap_sensitivity_preset: preset,
      sensitivity_multiplier: multMap[preset] ?? 3.2,
      fallback_hotkey: String(fd.get("fallback_hotkey") || "Ctrl+Alt+Space"),
      silence_timeout_s: Number(fd.get("silence_timeout_s") || 2.2),
      loopback_suppression: fd.has("loopback_suppression"),
      wakeword_enabled: fd.has("wakeword_enabled"),
      autostart_windows: fd.has("autostart_windows"),
      tts_muted: fd.has("tts_muted"),
      focus_pomodoro_min: Number(fd.get("focus_pomodoro_min") || 25),
      triple_clap_command: String(fd.get("triple_clap_command") || "screenshot"),
      triple_clap_enabled: fd.has("triple_clap_enabled"),
      proactive_rules_enabled: fd.has("proactive_rules_enabled"),
    };
    const saved = await bridge.updateSettings(next).catch(() => next);
    store.patch({ settings: saved });
    await bridge.sendAudioRpc("wakeword.configure", { enabled: saved.wakeword_enabled }).catch(() => {});
    store.pushToast({ kind: "ok", title: "Pengaturan Disimpan", message: "Perubahan telah diterapkan." });
    render();
  });

  document.getElementById("btn-reopen-onboarding")?.addEventListener("click", () => {
    drawerOpen = false;
    onboardingOpen = true;
    render();
  });

  document.getElementById("toggle-dev-mode")?.addEventListener("change", async (e) => {
    const dev = (e.target as HTMLInputElement).checked;
    const saved = await bridge.updateSettings({ ...store.state.settings, developer_mode: dev }).catch(() => ({
      ...store.state.settings,
      developer_mode: dev,
    }));
    store.patch({ settings: saved });
    render();
  });

  document.querySelectorAll("[data-action='restart-worker']").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const name = (btn as HTMLElement).dataset.worker ?? "";
      if (!name) return;
      await bridge.restartWorker(name).catch(() => {});
      void loadDrawerData("settings");
    });
  });

  document.querySelectorAll("[data-action='dismiss-toast']").forEach((btn) => {
    btn.addEventListener("click", () => {
      const id = (btn as HTMLElement).dataset.toastId ?? "";
      store.dismissToast(id);
      render();
    });
  });
}

// Global keyboard shortcuts (Esc layered close, typing auto-focuses command input)
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") {
    cancelAutoClose();
    if (quickLookCard) {
      quickLookCard = null;
      render();
      return;
    }
    if (store.state.regionSelectorMode) {
      store.closeRegionSelector();
      render();
      return;
    }
    if (micMenuOpen) {
      micMenuOpen = false;
      render();
      return;
    }
    if (drawerOpen) {
      drawerOpen = false;
      render();
      return;
    }
    if (store.state.pendingConfirm) {
      store.cancelConfirm();
      stopConfirmTimer();
      render();
      return;
    }
    if (bridge.isTauri) {
      void bridge.hideHud();
    }
    return;
  }

  // Typing directly on the main Voice Circle stage focuses the bottom command pill automatically
  if (
    !drawerOpen &&
    !onboardingOpen &&
    !quickLookCard &&
    !e.ctrlKey &&
    !e.metaKey &&
    !e.altKey &&
    e.key.length === 1
  ) {
    const active = document.activeElement;
    if (!active || (active.tagName !== "INPUT" && active.tagName !== "TEXTAREA" && active.tagName !== "SELECT")) {
      const inp = document.getElementById("command-input") as HTMLInputElement | null;
      inp?.focus();
    }
  }
});

// Auto-stop canvas rAF when document is hidden
document.addEventListener("visibilitychange", () => {
  if (document.hidden) voiceCircle?.stop();
  else voiceCircle?.start();
});

// Bootstrap
const urlParams = new URLSearchParams(window.location.search);
if (urlParams.get("sticky")) {
  render();
} else {
  render();
  void bridge.connect().then(() => loadBootData());
}
