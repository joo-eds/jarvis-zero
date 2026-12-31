import "./styles/tokens.css";
import "./styles/hud.css";

import { JarvisBridge, type CaptureRegion, type CommandResult, type WorkerEventPayload } from "./bridge/jarvisBridge";
import { ArcVisualizer } from "./components/arcVisualizer";
import {
  renderAutomationView,
  type AutomationRuleItem,
  type AutomationViewModel,
  type DagRunItem,
  type DagWorkflowItem,
  type MacroItem,
  type WorkspaceSnapshotItem,
} from "./components/automationView";
import { renderClapWizardView } from "./components/clapWizardView";
import { renderDeckView } from "./components/deckView";
import { renderDevToolsView, type DevToolsViewModel } from "./components/devtoolsView";
import { icon } from "./components/icons";
import {
  renderKnowledgeView,
  type DuplicateGroup,
  type KnowledgeGraphEdge,
  type KnowledgeGraphNode,
  type KnowledgeQaResult,
  type KnowledgeSearchHit,
  type KnowledgeViewModel,
} from "./components/knowledgeView";
import { bindRegionSelector, renderRegionSelector } from "./components/regionSelector";
import { renderSettingsView, type OAuthProviderStatus } from "./components/settingsView";
import { renderTelemetryStrip } from "./components/telemetryStrip";
import { renderToastsAndConfirm } from "./components/toastManager";
import { renderWorkersView } from "./components/workersView";
import {
  JarvisStore,
  type AutomationSubTab,
  type DevToolsSubTab,
  type FocusState,
  type JarvisSettings,
  type SkillEntry,
  type ViewId,
} from "./state/store";
import { esc } from "./utils/html";

const store = new JarvisStore();
let arcViz: ArcVisualizer | null = null;
let confirmInterval: number | null = null;
let telemetryInterval: number | null = null;
let clockInterval: number | null = null;
let commandDraft = "";
let trainerNoiseTimer: number | null = null;
let workerLogQuery = "";
let oauthProviders: OAuthProviderStatus[] = [];

type PendingConfirmSource =
  | { type: "command"; region?: CaptureRegion | null }
  | { type: "disambiguate"; choice: number }
  | {
      type: "fill_slot";
      intent: string;
      slotName: string;
      value: string;
      slots?: Record<string, unknown> | null;
    }
  | { type: "dev_script"; scriptPath: string };

let pendingConfirmSource: PendingConfirmSource = { type: "command" };

const knowledgeVm: KnowledgeViewModel = {
  query: "",
  qaQuestion: "",
  loading: false,
  stats: {},
  searchResults: [],
  qaResult: null,
  graph: { nodes: [], edges: [] },
  selectedNodeId: null,
  backlinks: [],
  duplicates: [],
};

const automationVm: AutomationViewModel = {
  workspaces: [],
  rules: [],
  macros: [],
  workflows: [],
  runs: [],
  lastTrace: null,
};

const devtoolsVm: DevToolsViewModel = {
  repoPath: "",
  gitStatus: null,
  gitDiff: "",
  ports: [],
  processes: [],
  logPath: "",
  logTail: "",
  scriptPath: "scripts/verify.sh",
  scriptOutput: "",
  skills: [],
  skillOutput: "",
  speakerStatus: { enrolled: false, speaker_id: null, samples_count: 0, threshold: null },
  speakerVerifyResult: null,
};

const VALID_VIEWS: ReadonlySet<string> = new Set([
  "deck",
  "knowledge",
  "automation",
  "devtools",
  "trainer",
  "workers",
  "settings",
]);

function formatClock(): string {
  return new Date().toLocaleTimeString("id-ID", {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  });
}

const bridge = new JarvisBridge({
  onConnectionChange: (mode) => {
    store.patch({ bridgeMode: mode });
    renderTelemetryOnly();
  },
  onSummoned: (reason) => {
    store.summon(reason);
    renderShell();
    focusCommandInput();
  },
  onRetriggered: (reason) => {
    stopConfirmTimer();
    pendingConfirmSource = { type: "command" };
    store.retriggerClap();
    store.pushToast({ kind: "info", title: "Re-trigger", message: `Sesi baru dimulai (${reason}).` });
    renderShell();
    focusCommandInput();
  },
  onNavigate: (view) => {
    if (VALID_VIEWS.has(view)) {
      store.setView(view as ViewId);
      void loadViewData(view as ViewId);
      renderShell();
    }
  },
  onWorkerEvent: handleWorkerEvent,
});

function handleWorkerEvent(evt: WorkerEventPayload): void {
  const { worker, method, params } = evt;

  if (worker === "stt_parser" || method.startsWith("vad.") || method.startsWith("stt.")) {
    if (method === "vad.speech_start") {
      store.patch({ sttListening: true, hudState: "listening" });
      if (store.state.activeView === "deck") renderWorkspaceAndOverlay();
      return;
    }
    if (method === "vad.countdown") {
      const rem = typeof params.remaining_s === "number" ? params.remaining_s : 0;
      store.setVadCountdown(rem);
      arcViz?.update({
        bands: store.state.fftBands,
        hudState: store.state.hudState,
        silenceCountdown: rem,
        silenceTimeoutS: store.state.settings.silence_timeout_s,
        pulseSeq: store.state.pulseSeq,
      });
      if (store.state.activeView === "deck") {
        const sub = document.querySelector(".arc-sub-label");
        if (sub) sub.textContent = `${rem.toFixed(1)}s`;
      }
      return;
    }
    if (method === "vad.no_speech") {
      store.setVadCountdown(null);
      store.markStayIdle("Tidak ada suara terdeteksi (<0.4s).");
      if (store.state.activeView === "deck") renderWorkspaceAndOverlay();
      return;
    }
    if (method === "stt.interim") {
      store.setSttInterim(String(params.text ?? ""));
      if (store.state.activeView === "deck") renderWorkspaceAndOverlay();
      return;
    }
    if (method === "stt.final") {
      const text = String(params.text ?? "").trim();
      store.setSttFinal(text);
      if (store.state.activeView === "deck") renderWorkspaceAndOverlay();
      return;
    }
  }

  if (method === "reminder.due") {
    const rid = typeof params.id === "number" ? params.id : Number(params.id ?? 0);
    const msg = String(params.message ?? "Pengingat jatuh tempo");
    const linked = params.linked_path ? String(params.linked_path) : undefined;
    store.pushToast({
      kind: "reminder",
      title: "Pengingat Jatuh Tempo",
      message: msg,
      reminderId: Number.isFinite(rid) ? rid : undefined,
      linkedPath: linked,
    });
    playChime(960, 0.1);
    renderOverlayOnly();
    return;
  }

  if (method === "focus.tick") {
    store.updateFocusState({
      state: String(params.state ?? "idle"),
      mode: String(params.mode ?? "focus"),
      paused: Boolean(params.paused),
      remaining_s: Number(params.remaining_s ?? 0),
      planned_s: Number(params.planned_s ?? 1500),
      distractions: Number(params.distractions ?? 0),
      shield_enabled: params.shield_enabled !== false,
    });
    renderTelemetryOnly();
    if (store.state.activeView === "automation" && store.state.activeSubTabs.automation === "focus") {
      renderWorkspaceAndOverlay();
    }
    return;
  }

  if (method === "automation.triggered") {
    const ruleName = String(params.rule_name ?? params.name ?? "Trigger");
    notifyToast("info", `Otomasi: ${ruleName}`, String(params.message ?? "Aturan proaktif dipicu."));
    renderOverlayOnly();
    return;
  }

  if (method === "knowledge.indexed") {
    if (store.state.activeView === "knowledge") {
      void loadViewData("knowledge");
    }
    return;
  }

  if (worker !== "audio_wake") return;

  if (method === "audio.fft_frame") {
    const bands = Array.isArray(params.bands) ? (params.bands as number[]) : store.state.fftBands;
    const liveDb = typeof params.db === "number" ? params.db : store.state.liveDb;
    const floorDb =
      typeof params.noise_floor_db === "number" ? params.noise_floor_db : store.state.noiseFloorDb;
    store.state.fftBands = bands;
    store.state.liveDb = liveDb;
    store.state.noiseFloorDb = floorDb;
    arcViz?.update({
      bands,
      hudState: store.state.hudState,
      silenceCountdown: store.state.silenceCountdown,
      silenceTimeoutS: store.state.settings.silence_timeout_s,
      pulseSeq: store.state.pulseSeq,
    });
    if (store.state.silenceCountdown === null) {
      const sub = document.querySelector(".arc-sub-label");
      if (sub) sub.textContent = `${liveDb.toFixed(1)} dB`;
    }
    const floor = document.querySelector(".arc-floor-label");
    if (floor) floor.textContent = `Floor ${floorDb.toFixed(0)} dB`;
    return;
  }

  if (method === "clap.detected") {
    const conf = typeof params.confidence === "number" ? Math.round(params.confidence * 100) : 0;
    const interval = typeof params.interval_ms === "number" ? Math.round(params.interval_ms) : 0;
    store.summon(`Prok-Prok (${conf}% · ${interval} ms)`);
    playChime(880, 0.08);
    notifyToast("ok", "Tepuk 2x Terdeteksi", `Skor keyakinan ${conf}% · jeda ${interval} ms`);
    renderWorkspaceAndOverlay();
    return;
  }

  if (method === "gesture.detected") {
    const g = String(params.gesture ?? "gesture");
    const cmd = String(params.command ?? "");
    notifyToast("info", `Gestur ${g}`, cmd ? `Menjalankan: ${cmd}` : "Gestur terdeteksi");
    renderOverlayOnly();
    if (cmd && store.state.settings.triple_clap_enabled !== false) {
      void runCommandText(cmd);
    }
    return;
  }

  if (method === "trainer.progress") {
    const phase = String(params.phase ?? "");
    if (phase === "noise_progress") {
      store.updateTrainer({
        state: "calibrating_noise",
        noise_progress: Number(params.progress ?? 0),
        last_message: `Mengukur kebisingan ruangan... ${Math.round(Number(params.progress ?? 0) * 100)}%`,
      });
    } else if (phase === "noise_complete") {
      stopNoiseSimTimer();
      store.updateTrainer({
        state: "noise_done",
        noise_progress: 1,
        ambient_rms: Number(params.ambient_rms ?? 0.005),
        noise_floor_db: Number(params.noise_floor_db ?? -46),
        last_message: `Noise floor dikunci pada ${Number(params.noise_floor_db ?? -46).toFixed(1)} dB. Lanjut rekam 8× tepuk 2x.`,
      });
    } else if (phase === "capture_started") {
      store.updateTrainer({
        state: "capturing",
        captured_pairs: Number(params.captured_pairs ?? 0),
        last_message: "Siap merekam 8× tepuk 2x (prok-prok) dengan jeda 150–650 ms.",
      });
    } else if (phase === "capture") {
      const accepted = Boolean(params.accepted);
      store.updateTrainer({
        state: String(params.state ?? "capturing"),
        captured_pairs: Number(params.captured_pairs ?? store.state.trainer.captured_pairs),
        last_band_ratio:
          typeof params.band_ratio_1k_4k === "number" ? params.band_ratio_1k_4k : store.state.trainer.last_band_ratio,
        last_interval_ms:
          typeof params.interval_ms === "number" ? params.interval_ms : store.state.trainer.last_interval_ms,
        last_message: String(params.message ?? (accepted ? "Sampel diterima" : "Sampel ditolak")),
      });
      if (accepted) playChime(1040, 0.05);
    } else if (phase === "profile_saved") {
      const prof = (params.profile ?? {}) as Record<string, unknown>;
      store.patch({ profileLoaded: true });
      store.updateTrainer({
        state: "saved",
        profile_saved: true,
        similarity_threshold: Number(prof.similarity_threshold ?? 0.78),
        last_message: "Profil tersimpan ke clap_profile.json. Silakan jalankan Live Match Test.",
      });
      playChime(1180, 0.09);
    } else if (phase === "live_test_started") {
      store.updateTrainer({
        state: "live_test",
        last_message: "Live Match Test aktif — uji tepuk tangan valid dan tolak gebrakan meja.",
      });
    } else if (phase === "live_test") {
      const matched = Boolean(params.matched);
      store.updateTrainer({
        state: "live_test",
        last_matched: matched,
        last_score_percent: Number(params.score_percent ?? 0),
        last_band_ratio:
          typeof params.band_ratio_1k_4k === "number" ? params.band_ratio_1k_4k : store.state.trainer.last_band_ratio,
        last_interval_ms:
          typeof params.interval_ms === "number" ? params.interval_ms : store.state.trainer.last_interval_ms,
        last_message: matched
          ? `Match test LOLOS (${Number(params.score_percent ?? 0)}%).`
          : `Match test DITOLAK (${String(params.reason ?? "mismatch")}).`,
      });
    } else if (phase === "cancelled") {
      stopNoiseSimTimer();
      store.updateTrainer({
        state: "idle",
        captured_pairs: 0,
        noise_progress: 0,
        profile_saved: false,
        last_matched: null,
        last_score_percent: null,
        last_band_ratio: null,
        last_interval_ms: null,
        last_message: "Wizard direset. Mulai dari Langkah 1 (Noise Ruangan).",
      });
    }
    if (store.state.activeView === "trainer") {
      renderWorkspaceAndOverlay();
    }
  }
}

function notifyToast(
  kind: "info" | "ok" | "warn" | "error" | "reminder",
  title: string,
  message: string,
  errorDetail?: string,
  retryCommand?: string,
): void {
  const id = store.pushToast({ kind, title, message, errorDetail, retryCommand });
  if (kind === "info" || kind === "ok") {
    window.setTimeout(() => {
      if (store.state.toasts.some((t) => t.id === id)) {
        store.dismissToast(id);
        renderOverlayOnly();
      }
    }, 4200);
  }
}

function playChime(freq: number, durationS: number): void {
  if (!store.state.settings.sfx_enabled || store.state.settings.tts_muted) return;
  try {
    const ctx = new AudioContext();
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.type = "sine";
    osc.frequency.value = freq;
    gain.gain.setValueAtTime(0.05, ctx.currentTime);
    gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + durationS);
    osc.connect(gain);
    gain.connect(ctx.destination);
    osc.start();
    osc.stop(ctx.currentTime + durationS);
    window.setTimeout(() => void ctx.close(), Math.ceil(durationS * 1000) + 80);
  } catch {
    // Ignore audio context autoplay blocks in headless environments.
  }
}

function stopNoiseSimTimer(): void {
  if (trainerNoiseTimer !== null) {
    window.clearInterval(trainerNoiseTimer);
    trainerNoiseTimer = null;
  }
}

function stopConfirmTimer(): void {
  if (confirmInterval !== null) {
    window.clearInterval(confirmInterval);
    confirmInterval = null;
  }
}

function startConfirmCountdown(): void {
  stopConfirmTimer();
  const pending = store.state.pendingConfirm;
  if (!pending || pending.countdownSeconds === null) return;
  confirmInterval = window.setInterval(() => {
    const cur = store.state.pendingConfirm;
    if (!cur || cur.countdownSeconds === null) {
      stopConfirmTimer();
      return;
    }
    const next = cur.countdownSeconds - 1;
    if (next <= 0) {
      stopConfirmTimer();
      const cmd = cur.command;
      store.patch({ pendingConfirm: null, hudState: "stay_idle" });
      void executeConfirmed(cmd);
      return;
    }
    store.patch({ pendingConfirm: { ...cur, countdownSeconds: next } });
    renderOverlayOnly();
  }, 1000);
}

async function executeConfirmed(command: string): Promise<void> {
  const source = pendingConfirmSource;
  pendingConfirmSource = { type: "command" };

  try {
    if (source.type === "dev_script") {
      const res = await bridge.sendWorkerRpc<{
        ok?: boolean;
        returncode?: number;
        stdout?: string;
        stderr?: string;
        error?: string;
      }>("devtools", "dev.run_script", {
        script_path: source.scriptPath,
        confirmed: true,
      });
      const lines = [
        `returncode: ${res.returncode ?? (res.ok ? 0 : 1)}`,
        res.error ? `error: ${res.error}` : "",
        res.stdout ? `--- stdout ---\n${res.stdout}` : "",
        res.stderr ? `--- stderr ---\n${res.stderr}` : "",
      ].filter(Boolean);
      devtoolsVm.scriptOutput = lines.join("\n") || "(selesai tanpa output)";
      notifyToast(
        res.ok === false ? "warn" : "ok",
        "Script Runner",
        res.ok === false ? `Exit code ${res.returncode ?? 1}` : `Script ${source.scriptPath} selesai.`,
      );
      renderWorkspaceAndOverlay();
      return;
    }

    let res: CommandResult;
    if (source.type === "disambiguate") {
      res = await bridge.resolveDisambiguation(source.choice, true);
    } else if (source.type === "fill_slot") {
      res = await bridge.fillSlot(
        source.intent,
        source.slotName,
        source.value,
        source.slots ?? null,
        true,
      );
    } else {
      res = await bridge.confirmCommand(command, true, source.region ?? null);
    }
    applyCommandResult(command, res, source);
  } catch (err) {
    const msg = err instanceof Error ? err.message : String(err);
    notifyToast("error", "Konfirmasi Gagal", msg, msg, command);
  }
  const actions = await bridge.getActionLog(25).catch(() => store.state.actions);
  store.patch({ actions });
  renderWorkspaceAndOverlay();
}

function focusCommandInput(): void {
  window.requestAnimationFrame(() => {
    const el = document.getElementById("command-input") as HTMLInputElement | null;
    if (el) {
      el.focus();
      el.setSelectionRange(el.value.length, el.value.length);
    }
  });
}

async function refreshAllData(): Promise<void> {
  try {
    const [settings, workers, actions, cards, telemetry] = await Promise.all([
      bridge.getSettings(),
      bridge.getWorkers(),
      bridge.getActionLog(25),
      bridge.getVaultCards(12),
      bridge.getTelemetry(),
    ]);
    store.patch({ settings, workers, actions, cards, telemetry });
  } catch (err) {
    store.pushToast({
      kind: "error",
      title: "Gagal Sinkronisasi Daemon",
      message: "Tidak dapat terhubung ke backend JARVIS Zero.",
      errorDetail: err instanceof Error ? err.message : String(err),
    });
  }

  try {
    const status = await bridge.sendAudioRpc<Record<string, unknown>>("audio.get_status");
    const audioIo = (status.audio_io ?? {}) as Record<string, unknown>;
    const trainerSnap = (status.trainer ?? {}) as Record<string, unknown>;
    store.patch({
      profileLoaded: Boolean(status.profile_loaded),
      noiseFloorDb: typeof status.noise_floor_db === "number" ? status.noise_floor_db : -48,
      micAvailable: Boolean(audioIo.mic_available),
    });
    store.updateTrainer({
      state: String(trainerSnap.state ?? "idle"),
      captured_pairs: Number(trainerSnap.captured_pairs ?? 0),
      target_pairs: Number(trainerSnap.target_pairs ?? 8),
      ambient_rms: Number(trainerSnap.ambient_rms ?? 0.005),
      noise_floor_db: Number(trainerSnap.noise_floor_db ?? -46),
      profile_saved: Boolean(trainerSnap.profile_saved),
      similarity_threshold:
        typeof trainerSnap.similarity_threshold === "number" ? trainerSnap.similarity_threshold : null,
    });
    await bridge.sendAudioRpc("audio.set_fft_streaming", { enabled: true });
  } catch {
    // audio_wake may still be starting
  }

  try {
    const fStatus = await bridge.sendWorkerRpc<FocusState>("automation", "focus.status", {});
    if (fStatus && fStatus.state) {
      store.updateFocusState(fStatus);
    }
  } catch {
    // automation worker optional on boot
  }

  renderShell();
  focusCommandInput();
}

async function loadViewData(view: ViewId): Promise<void> {
  if (view === "knowledge") {
    try {
      const [stats, graph] = await Promise.all([
        bridge.sendWorkerRpc<Record<string, number>>("knowledge", "knowledge.get_stats", {}),
        bridge.sendWorkerRpc<{ nodes?: KnowledgeGraphNode[]; edges?: KnowledgeGraphEdge[] }>(
          "knowledge",
          "knowledge.graph",
          { include_entities: true },
        ),
      ]);
      knowledgeVm.stats = stats ?? {};
      knowledgeVm.graph = {
        nodes: graph.nodes ?? [],
        edges: graph.edges ?? [],
      };
      if (store.state.activeView === "knowledge") renderWorkspaceOnly();
    } catch {
      // worker may be offline
    }
  } else if (view === "automation") {
    try {
      const [fRes, wsRes, rRes, mRes, dRes, runsRes] = await Promise.allSettled([
        bridge.sendWorkerRpc<FocusState>("automation", "focus.status", {}),
        bridge.sendWorkerRpc<{ workspaces?: WorkspaceSnapshotItem[] }>("automation", "workspace.list", {}),
        bridge.sendWorkerRpc<{ rules?: AutomationRuleItem[] }>("automation", "automation.rule_list", {}),
        bridge.sendWorkerRpc<{ macros?: MacroItem[] }>("productivity", "macro.list", {}),
        bridge.sendWorkerRpc<{ workflows?: DagWorkflowItem[] }>("automation", "dag.list", {}),
        bridge.sendWorkerRpc<{ runs?: DagRunItem[] }>("automation", "dag.runs", { limit: 15 }),
      ]);
      if (fRes.status === "fulfilled" && fRes.value?.state) store.updateFocusState(fRes.value);
      if (wsRes.status === "fulfilled") automationVm.workspaces = wsRes.value.workspaces ?? [];
      if (rRes.status === "fulfilled") automationVm.rules = rRes.value.rules ?? [];
      if (mRes.status === "fulfilled") automationVm.macros = mRes.value.macros ?? [];
      if (dRes.status === "fulfilled") automationVm.workflows = dRes.value.workflows ?? [];
      if (runsRes.status === "fulfilled") {
        automationVm.runs = runsRes.value.runs ?? [];
        if (automationVm.runs.length > 0 && !automationVm.lastTrace) {
          automationVm.lastTrace = automationVm.runs[0] ?? null;
        }
      }
      if (store.state.activeView === "automation") renderWorkspaceOnly();
    } catch {
      // ignore
    }
  } else if (view === "devtools") {
    try {
      const [gitRes, portsRes, procRes, skillsRes, spkRes] = await Promise.allSettled([
        bridge.sendWorkerRpc<DevToolsViewModel["gitStatus"]>("devtools", "dev.git_status", {}),
        bridge.sendWorkerRpc<{ ports?: DevToolsViewModel["ports"] }>("devtools", "dev.ports", { limit: 25 }),
        bridge.sendWorkerRpc<{ processes?: DevToolsViewModel["processes"] }>("devtools", "dev.processes", { limit: 15 }),
        bridge.listSkills(),
        bridge.sendAudioRpc<DevToolsViewModel["speakerStatus"]>("speaker.get_status", {}),
      ]);
      if (gitRes.status === "fulfilled") devtoolsVm.gitStatus = gitRes.value;
      if (portsRes.status === "fulfilled") devtoolsVm.ports = portsRes.value.ports ?? [];
      if (procRes.status === "fulfilled") devtoolsVm.processes = procRes.value.processes ?? [];
      if (skillsRes.status === "fulfilled") devtoolsVm.skills = skillsRes.value ?? [];
      if (spkRes.status === "fulfilled" && spkRes.value) devtoolsVm.speakerStatus = spkRes.value;
      if (store.state.activeView === "devtools") renderWorkspaceOnly();
    } catch {
      // ignore
    }
  } else if (view === "settings") {
    try {
      const res = await bridge.sendWorkerRpc<{ providers?: Record<string, unknown> | OAuthProviderStatus[] }>(
        "web_oauth",
        "oauth.status",
        {},
      );
      if (Array.isArray(res.providers)) {
        oauthProviders = res.providers;
      } else if (res.providers && typeof res.providers === "object") {
        oauthProviders = Object.entries(res.providers).map(([provider, info]) => {
          const obj = (info ?? {}) as Record<string, unknown>;
          return {
            provider,
            connected: obj.connected !== false,
            expires_at: obj.expires_at ? String(obj.expires_at) : null,
          };
        });
      }
      if (store.state.activeView === "settings") renderWorkspaceOnly();
    } catch {
      // optional
    }
  }
}

function applyCommandResult(
  cmd: string,
  res: CommandResult,
  sourceOverride?: PendingConfirmSource,
): void {
  if (Array.isArray(res.cards)) {
    store.setCards(res.cards);
  }

  const keepChained = Boolean(res.chained && Array.isArray(res.steps) && res.steps.length > 0);

  if (res.chained && Array.isArray(res.steps) && res.steps.length > 1) {
    store.setChainedProgress({
      current: res.steps.length,
      total: res.steps.length,
      label: res.action || "Selesai",
    });
  }

  if (res.status === "disambiguate" || (res.disambiguate && Array.isArray(res.top_3))) {
    store.setDisambiguation(cmd, res.top_3 ?? []);
    return;
  }

  if (res.status === "slot_filling" || (Array.isArray(res.missing_slots) && res.missing_slots.length > 0)) {
    const missing = res.missing_slots ?? [];
    store.setSlotFilling({
      intent: res.pending_intent ?? res.action ?? "",
      slotName: missing[0] ?? "nilai",
      missingSlots: missing,
      prompt: res.slot_prompt ?? `Lengkapi ${missing[0] ?? "parameter"}:`,
      slots: res.slots ?? {},
    });
    return;
  }

  if (res.status === "confirm_required" || res.needs_confirm || res.confirm) {
    const risk = res.confirm?.risk ?? res.risk ?? "high";
    const summary = res.confirm?.summary ?? res.summary ?? res.message;
    const confirmCmd = res.confirm?.command ?? cmd;
    pendingConfirmSource = sourceOverride ?? { type: "command" };
    store.requestConfirm(risk, summary, confirmCmd);
    startConfirmCountdown();
    return;
  }

  if (res.action === "hide") {
    store.dismissHud();
    store.pushToast({
      kind: "info",
      title: "HUD Disembunyikan",
      message: "Kembali ke System Tray (Hijau = Standby).",
    });
    return;
  }

  if (res.action.startsWith("navigate:")) {
    const target = res.action.slice("navigate:".length);
    if (VALID_VIEWS.has(target)) {
      store.setView(target as ViewId);
      void loadViewData(target as ViewId);
    }
    store.markStayIdle(res.message, keepChained);
    return;
  }

  store.clearDisambiguation();
  store.setSlotFilling(null);
  store.markStayIdle(res.message, keepChained);
}

async function runCommandText(raw: string): Promise<void> {
  const cmd = raw.trim();
  if (!cmd) return;
  commandDraft = "";
  const lower = cmd.toLowerCase();

  // Client-side card selection & pinning (Q45 & Q49)
  const selectMatch = lower.match(/^(?:pilih|buka)\s+(?:nomor|no\.?)\s*(\d+)$/);
  if (selectMatch) {
    const n = Number(selectMatch[1]);
    const card = store.selectCardByOrder(n);
    if (card) {
      store.markStayIdle(`Kartu [${n}] dipilih: ${card.title}`);
      store.pushToast({ kind: "ok", title: `Kartu [${n}] Dipilih`, message: card.title });
    } else {
      store.pushToast({ kind: "warn", title: "Tidak Ditemukan", message: `Tidak ada kartu nomor ${n}.` });
    }
    renderWorkspaceAndOverlay();
    return;
  }

  const pinMatch = lower.match(/^pin\s+(?:nomor|no\.?)\s*(\d+)$/);
  if (pinMatch) {
    const n = Number(pinMatch[1]);
    const target = store.state.cards[n - 1];
    if (target) {
      const pinned = store.togglePinCard(target.id);
      void bridge.toggleVaultPin(target.id).catch(() => undefined);
      store.markStayIdle(`${target.title} ${pinned ? "dipin sebagai Sticky Holo." : "dilepas dari pin."}`);
    }
    renderWorkspaceAndOverlay();
    return;
  }

  if (lower === "batal") {
    if (store.state.pendingConfirm) {
      stopConfirmTimer();
      store.cancelConfirm();
      renderWorkspaceAndOverlay();
    }
    return;
  }

  if (lower === "undo" || lower === "undo terakhir" || lower === "batalin tadi") {
    await triggerUndo();
    return;
  }

  store.markProcessing(cmd);
  renderWorkspaceAndOverlay();

  try {
    const res = await bridge.executeCommand(cmd);
    const [actions, cards] = await Promise.all([
      bridge.getActionLog(25).catch(() => store.state.actions),
      bridge.getVaultCards(12).catch(() => store.state.cards),
    ]);
    store.patch({ actions, cards });
    applyCommandResult(cmd, res);
  } catch (err) {
    const msg = err instanceof Error ? err.message : String(err);
    store.markStayIdle(`Gagal menjalankan perintah: ${msg}`);
    notifyToast("error", "Eksekusi Gagal", msg, msg, cmd);
  }
  renderShell();
  focusCommandInput();
}

async function triggerUndo(actionId?: number): Promise<void> {
  try {
    const res = await bridge.undoLastAction(actionId);
    const msg = String(res.message ?? (res.undone ? "Aksi terakhir dibatalkan." : "Aksi ini tidak dapat di-undo."));
    notifyToast(res.undone === false ? "warn" : "ok", "Undo", msg);
    const [actions, cards] = await Promise.all([
      bridge.getActionLog(25).catch(() => store.state.actions),
      bridge.getVaultCards(12).catch(() => store.state.cards),
    ]);
    store.patch({ actions, cards });
    store.markStayIdle(msg);
  } catch (err) {
    const msg = err instanceof Error ? err.message : String(err);
    notifyToast("error", "Undo Gagal", msg, msg);
  }
  renderWorkspaceAndOverlay();
}

function renderTelemetryOnly(): void {
  const slot = document.getElementById("telemetry-slot");
  if (!slot) return;
  slot.innerHTML = renderTelemetryStrip(store.state, formatClock());
  bindTelemetryEvents();
}

function renderOverlayOnly(): void {
  const slot = document.getElementById("overlay-slot");
  if (!slot) return;
  slot.innerHTML = `${renderToastsAndConfirm(store.state)}${renderRegionSelector(store.state.regionSelectorMode)}`;
  bindOverlayEvents();
}

function renderWorkspaceOnly(): void {
  const ws = document.getElementById("workspace-slot");
  if (!ws) {
    renderShell();
    return;
  }
  arcViz?.destroy();
  arcViz = null;

  const view = store.state.activeView;
  if (view === "deck") {
    ws.innerHTML = renderDeckView(store.state);
    const canvas = document.getElementById("arc-canvas") as HTMLCanvasElement | null;
    if (canvas) {
      arcViz = new ArcVisualizer(canvas, {
        bands: store.state.fftBands,
        hudState: store.state.hudState,
        silenceCountdown: store.state.silenceCountdown,
        silenceTimeoutS: store.state.settings.silence_timeout_s,
        pulseSeq: store.state.pulseSeq,
      });
      arcViz.start();
    }
    const input = document.getElementById("command-input") as HTMLInputElement | null;
    if (input) input.value = commandDraft;
  } else if (view === "knowledge") {
    ws.innerHTML = renderKnowledgeView(knowledgeVm);
  } else if (view === "automation") {
    ws.innerHTML = renderAutomationView(store.state, automationVm);
  } else if (view === "devtools") {
    ws.innerHTML = renderDevToolsView(store.state, devtoolsVm);
  } else if (view === "trainer") {
    ws.innerHTML = renderClapWizardView(store.state);
  } else if (view === "workers") {
    ws.innerHTML = renderWorkersView(store.state, workerLogQuery);
  } else {
    ws.innerHTML = renderSettingsView(store.state, oauthProviders);
  }

  bindWorkspaceEvents();
  updateNavActive();
}

function renderWorkspaceAndOverlay(): void {
  renderWorkspaceOnly();
  renderOverlayOnly();
}

function updateNavActive(): void {
  document.querySelectorAll<HTMLButtonElement>(".nav-item").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.view === store.state.activeView);
  });
}

function renderShell(): void {
  const app = document.getElementById("app");
  if (!app) return;
  arcViz?.destroy();
  arcViz = null;

  const navItems: { id: ViewId; label: string; ic: Parameters<typeof icon>[0] }[] = [
    { id: "deck", label: "Command Deck", ic: "arc" },
    { id: "knowledge", label: "Knowledge", ic: "brain" },
    { id: "automation", label: "Automation", ic: "zap" },
    { id: "devtools", label: "Dev & Skills", ic: "code" },
    { id: "trainer", label: "Clap Trainer", ic: "clap" },
    { id: "workers", label: "Workers & Log", ic: "layers" },
    { id: "settings", label: "Settings", ic: "settings" },
  ];

  app.innerHTML = `
    <div class="hud-frame">
      <div class="hud-corner-accent tl"></div>
      <div class="hud-corner-accent tr"></div>
      <div class="hud-corner-accent bl"></div>
      <div class="hud-corner-accent br"></div>

      <div id="telemetry-slot">${renderTelemetryStrip(store.state, formatClock())}</div>

      <div class="hud-body">
        <nav class="nav-rail" aria-label="Navigasi utama">
          <div class="nav-list">
            ${navItems
              .map(
                (item) => `
                <button class="nav-item${store.state.activeView === item.id ? " active" : ""}" type="button" data-view="${item.id}">
                  ${icon(item.ic)}
                  <span>${item.label}</span>
                </button>
              `,
              )
              .join("")}
          </div>
          <div class="nav-footer">
            <span class="tabular">${esc(store.state.settings.fallback_hotkey)}</span>
            <span>Prok-Prok 2x Wake</span>
            <span>Offline Zero-LLM</span>
          </div>
        </nav>

        <main id="workspace-slot" class="workspace-main"></main>
      </div>
      <div id="overlay-slot"></div>
    </div>
  `;

  document.querySelectorAll<HTMLButtonElement>(".nav-item").forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = btn.dataset.view as ViewId;
      const leavingTrainer = store.state.activeView === "trainer" && target !== "trainer";
      if (leavingTrainer && store.state.trainer.state !== "idle") {
        void bridge.sendAudioRpc("trainer.cancel");
      }
      store.setView(target);
      renderWorkspaceAndOverlay();
      void loadViewData(target);
    });
  });

  bindTelemetryEvents();
  renderWorkspaceAndOverlay();
}

function bindTelemetryEvents(): void {
  document.getElementById("btn-telemetry-focus")?.addEventListener("click", () => {
    store.setView("automation");
    store.setSubTab("automation", "focus");
    renderWorkspaceAndOverlay();
    void loadViewData("automation");
  });

  document.getElementById("btn-toggle-mute")?.addEventListener("click", async () => {
    try {
      const muted = await bridge.toggleMicMute();
      store.patch({ settings: { ...store.state.settings, mic_muted: muted } });
      store.pushToast({
        kind: "info",
        title: muted ? "Mikrofon Dibisukan" : "Mikrofon Aktif",
        message: muted ? "Deteksi tepuk tangan dijeda." : "Siap mendengar tepuk 2x.",
      });
      renderTelemetryOnly();
      renderOverlayOnly();
    } catch (err) {
      store.pushToast({ kind: "error", title: "Mute gagal", message: String(err) });
      renderOverlayOnly();
    }
  });

  document.getElementById("btn-close-hud")?.addEventListener("click", async () => {
    arcViz?.destroy();
    arcViz = null;
    await bridge.hideHud();
    store.dismissHud();
    store.pushToast({
      kind: "info",
      title: "HUD Disembunyikan",
      message: "Kembali ke System Tray. Tekan Ctrl+Alt+Space atau tepuk 2x untuk membuka.",
    });
    renderOverlayOnly();
  });
}

function bindOverlayEvents(): void {
  document.getElementById("btn-confirm-yes")?.addEventListener("click", () => {
    stopConfirmTimer();
    const cmd = store.state.pendingConfirm?.command ?? "";
    store.patch({ pendingConfirm: null, hudState: "stay_idle" });
    void executeConfirmed(cmd);
  });

  document.getElementById("btn-confirm-cancel")?.addEventListener("click", () => {
    stopConfirmTimer();
    const cmd = store.state.pendingConfirm?.command ?? "";
    const source = pendingConfirmSource;
    pendingConfirmSource = { type: "command" };
    if (cmd && source.type !== "dev_script") {
      void bridge.confirmCommand(cmd, false).catch(() => undefined);
    }
    store.cancelConfirm();
    renderWorkspaceAndOverlay();
  });

  document.querySelectorAll<HTMLButtonElement>("[data-action='dismiss-toast']").forEach((btn) => {
    btn.addEventListener("click", () => {
      const id = btn.dataset.toastId;
      if (id) store.dismissToast(id);
      renderOverlayOnly();
    });
  });

  document.querySelectorAll<HTMLButtonElement>("[data-action='reminder-snooze']").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const rid = Number(btn.dataset.reminderId);
      const minutes = Number(btn.dataset.minutes ?? 5);
      const tid = btn.dataset.toastId;
      try {
        await bridge.sendWorkerRpc("productivity", "reminder.snooze", { id: rid, minutes });
        if (tid) store.dismissToast(tid);
        notifyToast("ok", "Pengingat Ditunda", `Snooze ${minutes} menit.`);
      } catch (err) {
        notifyToast("error", "Gagal Snooze", String(err), String(err));
      }
      renderOverlayOnly();
    });
  });

  document.querySelectorAll<HTMLButtonElement>("[data-action='reminder-complete']").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const rid = Number(btn.dataset.reminderId);
      const tid = btn.dataset.toastId;
      try {
        await bridge.sendWorkerRpc("productivity", "reminder.complete", { id: rid });
        if (tid) store.dismissToast(tid);
        notifyToast("ok", "Pengingat Selesai", "Ditandai selesai.");
      } catch (err) {
        notifyToast("error", "Gagal Menyelesaikan", String(err), String(err));
      }
      renderOverlayOnly();
    });
  });

  document.querySelectorAll<HTMLButtonElement>("[data-action='reminder-open']").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const path = btn.dataset.path ?? "";
      if (!path) return;
      try {
        const analysis = await bridge.sendWorkerRpc<Record<string, unknown>>(
          "productivity",
          "ask_file.analyze",
          { path },
        );
        store.patch({ askFileResult: analysis });
        store.setView("deck");
        renderWorkspaceAndOverlay();
      } catch (err) {
        notifyToast("error", "Gagal Membuka File", String(err), String(err));
        renderOverlayOnly();
      }
    });
  });

  document.querySelectorAll<HTMLButtonElement>("[data-action='retry-cmd']").forEach((btn) => {
    btn.addEventListener("click", () => {
      const cmd = btn.dataset.cmd ?? "";
      const tid = btn.dataset.toastId;
      if (tid) store.dismissToast(tid);
      if (cmd) void runCommandText(cmd);
    });
  });

  document.querySelectorAll<HTMLButtonElement>("[data-action='copy-error']").forEach((btn) => {
    btn.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(btn.dataset.err ?? "");
        store.pushToast({ kind: "ok", title: "Disalin", message: "Detail error disalin ke clipboard." });
      } catch {
        store.pushToast({ kind: "warn", title: "Clipboard dibatasi", message: btn.dataset.err ?? "" });
      }
      renderOverlayOnly();
    });
  });

  document.querySelectorAll<HTMLButtonElement>("[data-action='goto-settings']").forEach((btn) => {
    btn.addEventListener("click", () => {
      store.setView("settings");
      renderWorkspaceAndOverlay();
      void loadViewData("settings");
    });
  });

  if (store.state.regionSelectorMode) {
    const mode = store.state.regionSelectorMode;
    bindRegionSelector(
      async (rect) => {
        store.closeRegionSelector();
        renderOverlayOnly();
        try {
          if (mode === "screenshot") {
            const res = await bridge.executeCommand("screenshot area", false, rect);
            applyCommandResult("screenshot area", res, { type: "command", region: rect });
            const [actions, cards] = await Promise.all([
              bridge.getActionLog(25).catch(() => store.state.actions),
              bridge.getVaultCards(12).catch(() => store.state.cards),
            ]);
            store.patch({ actions, cards });
            notifyToast("ok", "Screenshot Area Disimpan", res.message || "Tangkapan layar disimpan ke Vault.");
          } else if (mode === "ocr") {
            const res = await bridge.sendWorkerRpc<{ text?: string }>("vision", "ocr.read_screen", {
              mode: "region",
              region: rect,
            });
            store.markStayIdle(res.text ? `OCR: ${res.text.slice(0, 120)}` : "OCR selesai (kosong).");
          } else {
            const res = await bridge.sendWorkerRpc<{ codes?: Array<{ text: string }> }>("vision", "qr.scan", {
              mode: "region",
              region: rect,
            });
            const first = res.codes?.[0]?.text;
            store.markStayIdle(first ? `QR: ${first}` : "Tidak ada QR terdeteksi pada area.");
          }
        } catch (err) {
          notifyToast("error", "Capture Area Gagal", String(err), String(err));
        }
        renderWorkspaceAndOverlay();
      },
      () => {
        store.closeRegionSelector();
        renderOverlayOnly();
      },
    );
  }
}

function bindWorkspaceEvents(): void {
  // Sub-tabs (Automation & DevTools)
  document.querySelectorAll<HTMLButtonElement>("[data-subtab-domain]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const domain = btn.dataset.subtabDomain as "automation" | "devtools";
      const tab = btn.dataset.subtab as AutomationSubTab | DevToolsSubTab;
      store.setSubTab(domain, tab);
      renderWorkspaceAndOverlay();
    });
  });

  // Deck events
  const cmdInput = document.getElementById("command-input") as HTMLInputElement | null;
  cmdInput?.addEventListener("input", () => {
    commandDraft = cmdInput.value;
  });

  document.getElementById("command-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const val = (document.getElementById("command-input") as HTMLInputElement | null)?.value ?? "";
    await runCommandText(val);
  });

  document.getElementById("btn-stt-listen")?.addEventListener("click", async () => {
    try {
      if (store.state.sttListening) {
        const res = await bridge.flushStt();
        const finalObj = (res.final ?? null) as { text?: string } | null;
        store.patch({ sttListening: false, silenceCountdown: null });
        if (finalObj?.text) {
          await runCommandText(finalObj.text);
          return;
        }
      } else {
        await bridge.startSttListening();
        store.patch({ sttListening: true, hudState: "listening", statusHeadline: "Mendengarkan suara (VAD 2.0s)" });
      }
    } catch (err) {
      notifyToast("error", "STT Gagal", String(err), String(err));
    }
    renderWorkspaceAndOverlay();
  });

  document.getElementById("btn-sim-clap")?.addEventListener("click", async () => {
    try {
      if (store.state.trainer.state !== "idle") {
        await bridge.sendAudioRpc("trainer.cancel");
      }
      await bridge.sendAudioRpc("audio.inject_test_double_clap", { interval_ms: 280 });
    } catch (err) {
      notifyToast("error", "Simulasi Gagal", String(err), String(err));
      renderOverlayOnly();
    }
  });

  document.getElementById("btn-region-shot")?.addEventListener("click", () => {
    store.openRegionSelector("screenshot");
    renderOverlayOnly();
  });

  document.getElementById("btn-undo-last")?.addEventListener("click", () => {
    void triggerUndo();
  });

  document.querySelectorAll<HTMLButtonElement>("[data-action='pick-disambig']").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const choice = Number(btn.dataset.choice ?? 1);
      try {
        const res = await bridge.resolveDisambiguation(choice);
        store.clearDisambiguation();
        applyCommandResult(`pilihan-${choice}`, res, { type: "disambiguate", choice });
      } catch (err) {
        notifyToast("error", "Klarifikasi Gagal", String(err), String(err));
      }
      renderWorkspaceAndOverlay();
    });
  });

  document.getElementById("btn-clear-disambig")?.addEventListener("click", () => {
    store.clearDisambiguation();
    renderWorkspaceAndOverlay();
  });

  document.getElementById("btn-clear-slot")?.addEventListener("click", () => {
    store.setSlotFilling(null);
    renderWorkspaceAndOverlay();
  });

  document.getElementById("slot-fill-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const sf = store.state.slotFilling;
    const val = (document.getElementById("slot-fill-input") as HTMLInputElement | null)?.value.trim() ?? "";
    if (!sf || !val) return;
    try {
      const res = await bridge.fillSlot(sf.intent, sf.slotName, val, sf.slots);
      applyCommandResult(`${sf.intent}:${val}`, res, {
        type: "fill_slot",
        intent: sf.intent,
        slotName: sf.slotName,
        value: val,
        slots: sf.slots,
      });
    } catch (err) {
      notifyToast("error", "Pengisian Slot Gagal", String(err), String(err));
    }
    renderWorkspaceAndOverlay();
  });

  document.getElementById("btn-close-askfile")?.addEventListener("click", () => {
    store.patch({ askFileResult: null });
    renderWorkspaceAndOverlay();
  });

  document.getElementById("btn-banner-train")?.addEventListener("click", () => {
    store.setView("trainer");
    renderWorkspaceAndOverlay();
  });

  document.querySelectorAll<HTMLButtonElement>("[data-action='copy-card']").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const p = btn.dataset.cardPath ?? "";
      try {
        await navigator.clipboard.writeText(p);
      } catch {
        // Fallback ignored
      }
      store.pushToast({ kind: "ok", title: "Path Disalin", message: p });
      renderOverlayOnly();
    });
  });

  document.querySelectorAll<HTMLButtonElement>("[data-action='pin-card']").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = Number(btn.dataset.cardId);
      store.togglePinCard(id);
      try {
        await bridge.toggleVaultPin(id);
      } catch {
        // Keep optimistic UI
      }
      renderWorkspaceAndOverlay();
    });
  });

  document.querySelectorAll<HTMLButtonElement>("[data-action='sticky-card']").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = String(btn.dataset.cardId ?? Date.now());
      const title = btn.dataset.cardTitle ?? "Sticky Holo";
      const path = btn.dataset.cardPath ?? "";
      const category = btn.dataset.cardCategory ?? "vault";
      const card = { id, title, content: path || title, category, path };
      store.addStickyCard(card);
      try {
        await bridge.openStickyCard(card);
      } catch {
        // Browser dock displays sticky card
      }
      renderWorkspaceAndOverlay();
    });
  });

  document.querySelectorAll<HTMLButtonElement>("[data-action='close-sticky']").forEach((btn) => {
    btn.addEventListener("click", () => {
      const id = btn.dataset.stickyId;
      if (id) store.removeStickyCard(id);
      renderWorkspaceAndOverlay();
    });
  });

  document.querySelectorAll<HTMLButtonElement>("[data-action='ask-card']").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const path = btn.dataset.cardPath ?? "";
      if (!path) return;
      try {
        const res = await bridge.sendWorkerRpc<Record<string, unknown>>(
          "productivity",
          "ask_file.analyze",
          { path },
        );
        store.patch({ askFileResult: res });
      } catch (err) {
        notifyToast("error", "Analisa File Gagal", String(err), String(err));
      }
      renderWorkspaceAndOverlay();
    });
  });

  document.querySelectorAll<HTMLElement>(".holo-card").forEach((el) => {
    el.addEventListener("dragstart", (e) => {
      const path = el.dataset.cardPath ?? "";
      e.dataTransfer?.setData("text/plain", path);
      e.dataTransfer?.setData("text/uri-list", path);
    });
  });

  // Knowledge view events
  document.getElementById("btn-kg-reindex")?.addEventListener("click", async () => {
    knowledgeVm.loading = true;
    renderWorkspaceAndOverlay();
    try {
      const res = await bridge.sendWorkerRpc<{ stats?: Record<string, number> }>(
        "knowledge",
        "knowledge.index_vault",
        {},
      );
      knowledgeVm.stats = res.stats ?? knowledgeVm.stats;
      await loadViewData("knowledge");
      notifyToast("ok", "Vault Diindeks", "Chunks & vektor semantik diperbarui.");
    } catch (err) {
      notifyToast("error", "Index Vault Gagal", String(err), String(err));
    } finally {
      knowledgeVm.loading = false;
      renderWorkspaceAndOverlay();
    }
  });

  document.getElementById("kg-qa-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const q = (document.getElementById("kg-qa-input") as HTMLInputElement | null)?.value.trim() ?? "";
    knowledgeVm.qaQuestion = q;
    if (!q) return;
    try {
      knowledgeVm.qaResult = await bridge.sendWorkerRpc<KnowledgeQaResult>("knowledge", "knowledge.ask", {
        question: q,
        top_k: 6,
      });
    } catch (err) {
      notifyToast("error", "Tanya Vault Gagal", String(err), String(err));
    }
    renderWorkspaceAndOverlay();
  });

  document.getElementById("kg-search-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const q = (document.getElementById("kg-search-input") as HTMLInputElement | null)?.value.trim() ?? "";
    knowledgeVm.query = q;
    if (!q) return;
    try {
      const res = await bridge.sendWorkerRpc<{ results?: KnowledgeSearchHit[] }>(
        "knowledge",
        "knowledge.search",
        { query: q, top_k: 6 },
      );
      knowledgeVm.searchResults = res.results ?? [];
    } catch (err) {
      notifyToast("error", "Pencarian Gagal", String(err), String(err));
    }
    renderWorkspaceAndOverlay();
  });

  document.querySelectorAll<HTMLButtonElement>("[data-action='kg-open-citation']").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const path = btn.dataset.path ?? "";
      if (!path) return;
      try {
        const res = await bridge.sendWorkerRpc<Record<string, unknown>>(
          "productivity",
          "ask_file.analyze",
          { path },
        );
        store.patch({ askFileResult: res });
        store.setView("deck");
        renderWorkspaceAndOverlay();
      } catch (err) {
        notifyToast("error", "Buka Sitasi Gagal", String(err), String(err));
        renderOverlayOnly();
      }
    });
  });

  document.querySelectorAll<SVGGElement>(".kg-node").forEach((node) => {
    const activateNode = async () => {
      const id = node.dataset.nodeId ?? "";
      knowledgeVm.selectedNodeId = id;
      try {
        const res = await bridge.sendWorkerRpc<{ backlinks?: Array<Record<string, unknown>> }>(
          "knowledge",
          "knowledge.backlinks",
          { path: id },
        );
        knowledgeVm.backlinks = res.backlinks ?? [];
      } catch {
        knowledgeVm.backlinks = [];
      }
      renderWorkspaceOnly();
    };
    node.addEventListener("click", () => {
      void activateNode();
    });
    node.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        void activateNode();
      }
    });
  });

  document.getElementById("btn-kg-dupes")?.addEventListener("click", async () => {
    try {
      const res = await bridge.sendWorkerRpc<{
        exact_duplicates?: Array<{ sha256?: string; files?: string[] }>;
        near_duplicates?: Array<{ file_a?: string; file_b?: string; similarity?: number }>;
        groups?: DuplicateGroup[];
      }>("knowledge", "knowledge.find_duplicates", {});
      const exact: DuplicateGroup[] = (res.exact_duplicates ?? []).map((g) => ({
        type: "exact",
        files: g.files ?? [],
      }));
      const near: DuplicateGroup[] = (res.near_duplicates ?? []).map((g) => ({
        type: "near-duplicate",
        similarity: g.similarity,
        files: [g.file_a ?? "", g.file_b ?? ""].filter(Boolean),
      }));
      knowledgeVm.duplicates = [...exact, ...near, ...(res.groups ?? [])];
    } catch (err) {
      notifyToast("error", "Scan Duplikat Gagal", String(err), String(err));
    }
    renderWorkspaceAndOverlay();
  });

  // Automation view events
  document.getElementById("btn-focus-start")?.addEventListener("click", async () => {
    try {
      const res = await bridge.sendWorkerRpc<FocusState>("automation", "focus.start", {
        focus_min: store.state.settings.focus_pomodoro_min ?? 25,
        break_min: store.state.settings.focus_break_min ?? 5,
      });
      store.updateFocusState(res);
      renderTelemetryOnly();
    } catch (err) {
      notifyToast("error", "Gagal Memulai Fokus", String(err), String(err));
    }
    renderWorkspaceAndOverlay();
  });

  document.getElementById("btn-focus-pause")?.addEventListener("click", async () => {
    try {
      const res = await bridge.sendWorkerRpc<FocusState>("automation", "focus.pause", {});
      store.updateFocusState(res);
      renderTelemetryOnly();
    } catch (err) {
      notifyToast("error", "Gagal Jeda", String(err), String(err));
    }
    renderWorkspaceAndOverlay();
  });

  document.getElementById("btn-focus-resume")?.addEventListener("click", async () => {
    try {
      const res = await bridge.sendWorkerRpc<FocusState>("automation", "focus.resume", {});
      store.updateFocusState(res);
      renderTelemetryOnly();
    } catch (err) {
      notifyToast("error", "Gagal Lanjut", String(err), String(err));
    }
    renderWorkspaceAndOverlay();
  });

  document.getElementById("btn-focus-stop")?.addEventListener("click", async () => {
    try {
      const res = await bridge.sendWorkerRpc<FocusState>("automation", "focus.stop", { completed: true });
      store.updateFocusState(res);
      renderTelemetryOnly();
    } catch (err) {
      notifyToast("error", "Gagal Hentikan Fokus", String(err), String(err));
    }
    renderWorkspaceAndOverlay();
  });

  document.getElementById("btn-focus-refresh")?.addEventListener("click", () => {
    void loadViewData("automation");
  });

  document.getElementById("focus-config-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.currentTarget as HTMLFormElement);
    try {
      const res = await bridge.sendWorkerRpc<FocusState>("automation", "focus.start", {
        focus_min: Number(fd.get("focus_min") ?? 25),
        break_min: Number(fd.get("break_min") ?? 5),
        shield_enabled: fd.has("shield_enabled"),
      });
      store.updateFocusState(res);
      renderTelemetryOnly();
      notifyToast("ok", "Sesi Fokus Dimulai", "Focus Shield aktif.");
    } catch (err) {
      notifyToast("error", "Focus Config Gagal", String(err), String(err));
    }
    renderWorkspaceAndOverlay();
  });

  document.getElementById("ws-capture-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.currentTarget as HTMLFormElement);
    const name = String(fd.get("name") ?? "").trim();
    const urlsRaw = String(fd.get("urls") ?? "").trim();
    const urls = urlsRaw ? urlsRaw.split(",").map((u) => u.trim()).filter(Boolean) : [];
    try {
      await bridge.sendWorkerRpc("automation", "workspace.capture", { name, urls });
      await loadViewData("automation");
      notifyToast("ok", "Snapshot Disimpan", `Workspace "${name}" berhasil direkam.`);
    } catch (err) {
      notifyToast("error", "Capture Gagal", String(err), String(err));
    }
    renderWorkspaceAndOverlay();
  });

  document.querySelectorAll<HTMLButtonElement>("[data-action='ws-restore']").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const name = btn.dataset.wsName ?? "";
      try {
        await bridge.sendWorkerRpc("automation", "workspace.restore", { name });
        notifyToast("ok", "Workspace Dipulihkan", name);
      } catch (err) {
        notifyToast("error", "Restore Gagal", String(err), String(err));
      }
      renderOverlayOnly();
    });
  });

  document.querySelectorAll<HTMLButtonElement>("[data-action='ws-delete']").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const name = btn.dataset.wsName ?? "";
      try {
        await bridge.sendWorkerRpc("automation", "workspace.delete", { name });
        await loadViewData("automation");
      } catch (err) {
        notifyToast("error", "Hapus Workspace Gagal", String(err), String(err));
        renderOverlayOnly();
      }
    });
  });

  document.getElementById("rule-create-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.currentTarget as HTMLFormElement);
    const name = String(fd.get("name") ?? "").trim();
    const triggerType = String(fd.get("trigger_type") ?? "cpu_gt");
    const threshold = String(fd.get("threshold") ?? "85").trim();
    const actionMsg = String(fd.get("action_msg") ?? "").trim();
    const cfg =
      triggerType === "active_window"
        ? { pattern: threshold }
        : { threshold: Number(threshold) || 85 };
    try {
      await bridge.sendWorkerRpc("automation", "automation.rule_create", {
        name,
        trigger_type: triggerType,
        trigger_config: cfg,
        action: { type: "notify", message: actionMsg },
      });
      await loadViewData("automation");
      notifyToast("ok", "Rule Ditambahkan", name);
    } catch (err) {
      notifyToast("error", "Tambah Rule Gagal", String(err), String(err));
    }
    renderWorkspaceAndOverlay();
  });

  document.querySelectorAll<HTMLButtonElement>("[data-action='rule-toggle']").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const ruleId = Number(btn.dataset.ruleId);
      const enabled = btn.dataset.enabled !== "1";
      try {
        await bridge.sendWorkerRpc("automation", "automation.rule_toggle", { rule_id: ruleId, enabled });
        await loadViewData("automation");
      } catch (err) {
        notifyToast("error", "Toggle Rule Gagal", String(err), String(err));
        renderOverlayOnly();
      }
    });
  });

  document.querySelectorAll<HTMLButtonElement>("[data-action='rule-delete']").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const ruleId = Number(btn.dataset.ruleId);
      try {
        await bridge.sendWorkerRpc("automation", "automation.rule_delete", { rule_id: ruleId });
        await loadViewData("automation");
      } catch (err) {
        notifyToast("error", "Hapus Rule Gagal", String(err), String(err));
        renderOverlayOnly();
      }
    });
  });

  document.getElementById("macro-create-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.currentTarget as HTMLFormElement);
    const phrase = String(fd.get("trigger_phrase") ?? "").trim();
    const steps = String(fd.get("steps") ?? "")
      .split(/\r?\n/)
      .map((s) => s.trim())
      .filter(Boolean);
    try {
      await bridge.sendWorkerRpc("productivity", "macro.create", { trigger_phrase: phrase, steps });
      await loadViewData("automation");
      notifyToast("ok", "Macro Disimpan", `${phrase} (${steps.length} langkah)`);
    } catch (err) {
      notifyToast("error", "Simpan Macro Gagal", String(err), String(err));
    }
    renderWorkspaceAndOverlay();
  });

  document.querySelectorAll<HTMLButtonElement>("[data-action='macro-run']").forEach((btn) => {
    btn.addEventListener("click", () => {
      const phrase = btn.dataset.phrase ?? "";
      if (phrase) void runCommandText(phrase);
    });
  });

  document.querySelectorAll<HTMLButtonElement>("[data-action='macro-delete']").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = Number(btn.dataset.macroId);
      try {
        await bridge.sendWorkerRpc("productivity", "macro.delete", { id });
        await loadViewData("automation");
      } catch (err) {
        notifyToast("error", "Hapus Macro Gagal", String(err), String(err));
        renderOverlayOnly();
      }
    });
  });

  document.getElementById("dag-save-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.currentTarget as HTMLFormElement);
    try {
      const name = String(fd.get("name") ?? "").trim();
      const nodes = JSON.parse(String(fd.get("nodes_json") ?? "[]")) as unknown[];
      const edges = JSON.parse(String(fd.get("edges_json") ?? "[]")) as unknown[];
      await bridge.sendWorkerRpc("automation", "dag.save", { name, nodes, edges });
      await loadViewData("automation");
      notifyToast("ok", "DAG Disimpan", name);
    } catch (err) {
      notifyToast("error", "Validasi DAG Gagal", String(err), String(err));
    }
    renderWorkspaceAndOverlay();
  });

  document.querySelectorAll<HTMLButtonElement>("[data-action='dag-run']").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const wfId = Number(btn.dataset.wfId);
      try {
        const res = await bridge.sendWorkerRpc<DagRunItem>("automation", "dag.run", { workflow_id: wfId });
        automationVm.lastTrace = res;
        await loadViewData("automation");
        notifyToast("ok", "DAG Selesai", `Status: ${res.status}`);
      } catch (err) {
        notifyToast("error", "Eksekusi DAG Gagal", String(err), String(err));
      }
      renderWorkspaceAndOverlay();
    });
  });

  // DevTools view events
  document.getElementById("btn-dev-git-refresh")?.addEventListener("click", async () => {
    try {
      devtoolsVm.gitStatus = await bridge.sendWorkerRpc("devtools", "dev.git_status", {});
    } catch (err) {
      notifyToast("error", "Git Status Gagal", String(err), String(err));
    }
    renderWorkspaceAndOverlay();
  });

  document.getElementById("btn-dev-git-diff")?.addEventListener("click", async () => {
    try {
      const res = await bridge.sendWorkerRpc<{ stdout?: string }>("devtools", "dev.git_diff", {});
      devtoolsVm.gitDiff = res.stdout || "(tidak ada diff)";
    } catch (err) {
      notifyToast("error", "Git Diff Gagal", String(err), String(err));
    }
    renderWorkspaceAndOverlay();
  });

  document.getElementById("btn-dev-sys-refresh")?.addEventListener("click", async () => {
    try {
      const [pRes, prRes] = await Promise.all([
        bridge.sendWorkerRpc<{ ports?: DevToolsViewModel["ports"] }>("devtools", "dev.ports", { limit: 25 }),
        bridge.sendWorkerRpc<{ processes?: DevToolsViewModel["processes"] }>("devtools", "dev.processes", { limit: 15 }),
      ]);
      devtoolsVm.ports = pRes.ports ?? [];
      devtoolsVm.processes = prRes.processes ?? [];
    } catch (err) {
      notifyToast("error", "Scan OS Gagal", String(err), String(err));
    }
    renderWorkspaceAndOverlay();
  });

  document.getElementById("dev-tail-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const path = (document.getElementById("inp-log-path") as HTMLInputElement | null)?.value.trim() ?? "";
    devtoolsVm.logPath = path;
    try {
      const res = await bridge.sendWorkerRpc<{ content?: string }>("devtools", "dev.tail_log", {
        path,
        lines: 80,
      });
      devtoolsVm.logTail = res.content ?? "";
    } catch (err) {
      notifyToast("error", "Tail Log Gagal", String(err), String(err));
    }
    renderWorkspaceAndOverlay();
  });

  document.getElementById("dev-script-form")?.addEventListener("submit", (e) => {
    e.preventDefault();
    const sp = (document.getElementById("inp-script-path") as HTMLInputElement | null)?.value.trim() ?? "";
    devtoolsVm.scriptPath = sp;
    if (!sp) return;
    pendingConfirmSource = { type: "dev_script", scriptPath: sp };
    store.requestConfirm("high", `Jalankan script "${sp}" melalui DevTools sandbox?`, `dev.run_script:${sp}`);
    renderOverlayOnly();
  });

  document.getElementById("btn-skills-refresh")?.addEventListener("click", async () => {
    try {
      devtoolsVm.skills = (await bridge.listSkills()) as SkillEntry[];
    } catch (err) {
      notifyToast("error", "Scan Skills Gagal", String(err), String(err));
    }
    renderWorkspaceAndOverlay();
  });

  document.querySelectorAll<HTMLButtonElement>("[data-action='skill-toggle']").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = btn.dataset.skillId ?? "";
      const enabled = btn.dataset.enabled !== "1";
      try {
        await bridge.toggleSkill(id, enabled);
        devtoolsVm.skills = await bridge.listSkills();
      } catch (err) {
        notifyToast("error", "Toggle Skill Gagal", String(err), String(err));
      }
      renderWorkspaceAndOverlay();
    });
  });

  document.querySelectorAll<HTMLButtonElement>("[data-action='skill-test']").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = btn.dataset.skillId ?? "";
      const intent = btn.dataset.intent ?? "run";
      try {
        const res = await bridge.runSkill(id, intent, { expression: "2 + 2 * 10", length: 16 });
        devtoolsVm.skillOutput = JSON.stringify(res, null, 2);
      } catch (err) {
        notifyToast("error", "Uji Skill Gagal", String(err), String(err));
      }
      renderWorkspaceAndOverlay();
    });
  });

  document.getElementById("btn-spk-enroll")?.addEventListener("click", async () => {
    try {
      await bridge.sendAudioRpc("speaker.enroll_sample", { speaker_id: "primary", synthetic: true });
      devtoolsVm.speakerStatus = await bridge.sendAudioRpc("speaker.get_status", { speaker_id: "primary" });
      notifyToast("ok", "Sampel Suara Ditambahkan", `Total: ${devtoolsVm.speakerStatus.samples_count}`);
    } catch (err) {
      notifyToast("error", "Enroll Gagal", String(err), String(err));
    }
    renderWorkspaceAndOverlay();
  });

  document.getElementById("btn-spk-finalize")?.addEventListener("click", async () => {
    try {
      await bridge.sendAudioRpc("speaker.finalize", { speaker_id: "primary" });
      devtoolsVm.speakerStatus = await bridge.sendAudioRpc("speaker.get_status", { speaker_id: "primary" });
      notifyToast("ok", "Voiceprint Disimpan", "Profil speaker aktif.");
    } catch (err) {
      notifyToast("error", "Finalize Voiceprint Gagal", String(err), String(err));
    }
    renderWorkspaceAndOverlay();
  });

  document.getElementById("btn-spk-verify")?.addEventListener("click", async () => {
    try {
      devtoolsVm.speakerVerifyResult = await bridge.sendAudioRpc("speaker.verify", { speaker_id: "primary" });
    } catch (err) {
      notifyToast("error", "Verifikasi Gagal", String(err), String(err));
    }
    renderWorkspaceAndOverlay();
  });

  // Clap Trainer Wizard events
  document.getElementById("btn-trainer-reset")?.addEventListener("click", async () => {
    stopNoiseSimTimer();
    await bridge.sendAudioRpc("trainer.cancel");
  });

  document.getElementById("btn-tr-noise-start")?.addEventListener("click", async () => {
    await bridge.sendAudioRpc("trainer.start", { noise_duration_s: 3.0, target_pairs: 8 });
  });

  document.getElementById("btn-tr-sim-noise")?.addEventListener("click", async () => {
    await bridge.sendAudioRpc("trainer.start", { noise_duration_s: 0.9, target_pairs: 8 });
    stopNoiseSimTimer();
    let ticks = 0;
    trainerNoiseTimer = window.setInterval(async () => {
      ticks += 1;
      await bridge.sendAudioRpc("audio.inject_test_noise", { duration_s: 0.35, rms: 0.006 });
      if (ticks >= 4 || store.state.trainer.state !== "calibrating_noise") {
        stopNoiseSimTimer();
      }
    }, 280);
  });

  document.getElementById("btn-tr-capture-start")?.addEventListener("click", async () => {
    try {
      const snap = await bridge.sendAudioRpc<Record<string, unknown>>("trainer.start_capture");
      store.updateTrainer({
        state: String(snap.state ?? "capturing"),
        captured_pairs: Number(snap.captured_pairs ?? 0),
        last_message: "Siap merekam 8× tepuk 2x (prok-prok) dengan jeda 150–650 ms.",
      });
      renderWorkspaceAndOverlay();
    } catch (err) {
      notifyToast("error", "Gagal Mulai Rekam", String(err), String(err));
      renderOverlayOnly();
    }
  });

  document.getElementById("btn-tr-sim-pair")?.addEventListener("click", async () => {
    const seed = 100 + store.state.trainer.captured_pairs * 7;
    await bridge.sendAudioRpc("audio.inject_test_double_clap", {
      interval_ms: 265 + (store.state.trainer.captured_pairs % 4) * 18,
      seed,
      bypass_cooldown: true,
    });
  });

  document.getElementById("btn-tr-sim-thud")?.addEventListener("click", async () => {
    await bridge.sendAudioRpc("audio.inject_test_thud", { seed: 42 });
  });

  document.getElementById("btn-tr-finalize")?.addEventListener("click", async () => {
    try {
      const res = await bridge.sendAudioRpc<Record<string, unknown>>("trainer.finalize");
      const prof = (res.profile ?? {}) as Record<string, unknown>;
      await bridge.sendAudioRpc("trainer.start_live_test");
      store.patch({ profileLoaded: true });
      store.updateTrainer({
        state: "live_test",
        profile_saved: true,
        similarity_threshold: Number(prof.similarity_threshold ?? 0.78),
        last_message: "Profil tersimpan ke clap_profile.json. Live Match Test siap dijalankan.",
      });
      renderWorkspaceAndOverlay();
    } catch (err) {
      notifyToast("error", "Gagal Menyimpan Profil", String(err), String(err));
      renderOverlayOnly();
    }
  });

  document.getElementById("btn-tr-test-clap")?.addEventListener("click", async () => {
    await bridge.sendAudioRpc("audio.inject_test_double_clap", { interval_ms: 280, seed: 901 });
  });

  document.getElementById("btn-tr-test-thud")?.addEventListener("click", async () => {
    await bridge.sendAudioRpc("audio.inject_test_thud", { seed: 808 });
  });

  // Workers events
  const logSearch = document.getElementById("worker-log-search") as HTMLInputElement | null;
  logSearch?.addEventListener("input", () => {
    workerLogQuery = logSearch.value;
    renderWorkspaceAndOverlay();
    const nextSearch = document.getElementById("worker-log-search") as HTMLInputElement | null;
    if (nextSearch) {
      nextSearch.focus();
      nextSearch.setSelectionRange(nextSearch.value.length, nextSearch.value.length);
    }
  });

  document.getElementById("btn-refresh-workers")?.addEventListener("click", async () => {
    const [workers, actions] = await Promise.all([bridge.getWorkers(), bridge.getActionLog(25)]);
    store.patch({ workers, actions });
    renderWorkspaceAndOverlay();
  });

  document.getElementById("btn-workers-diag")?.addEventListener("click", async () => {
    try {
      const workers = await bridge.getWorkers();
      const crashed = workers.filter((w) => w.state === "crashed");
      notifyToast(
        crashed.length > 0 ? "warn" : "ok",
        "Self-Diagnostics",
        crashed.length > 0
          ? `${crashed.length} worker crash: ${crashed.map((w) => w.name).join(", ")}`
          : `${workers.filter((w) => w.state === "running").length}/${workers.length} worker sehat.`,
      );
    } catch (err) {
      notifyToast("error", "Diagnostik Gagal", String(err), String(err));
    }
    renderOverlayOnly();
  });

  document.querySelectorAll<HTMLButtonElement>("[data-action='undo-entry']").forEach((btn) => {
    btn.addEventListener("click", () => {
      const aid = Number(btn.dataset.actionId);
      void triggerUndo(Number.isFinite(aid) ? aid : undefined);
    });
  });

  document.querySelectorAll<HTMLButtonElement>("[data-action='restart-worker']").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const name = btn.dataset.worker ?? "";
      btn.dataset.state = "loading";
      try {
        const pid = await bridge.restartWorker(name);
        const workers = await bridge.getWorkers();
        store.patch({ workers });
        store.pushToast({ kind: "ok", title: "Worker Direstart", message: `${name} aktif kembali (PID ${pid}).` });
      } catch (err) {
        store.pushToast({ kind: "error", title: "Restart Gagal", message: String(err), errorDetail: String(err) });
      }
      renderWorkspaceAndOverlay();
    });
  });

  // Settings events
  const sensSlider = document.getElementById("set-sens") as HTMLInputElement | null;
  const sensLabel = document.getElementById("lbl-sens");
  sensSlider?.addEventListener("input", () => {
    if (sensLabel) sensLabel.textContent = `${Number(sensSlider.value).toFixed(1)}×`;
  });

  document.getElementById("btn-refresh-oauth")?.addEventListener("click", () => {
    void loadViewData("settings");
  });

  document.getElementById("settings-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const form = e.currentTarget as HTMLFormElement;
    const fd = new FormData(form);
    const nextSettings: JarvisSettings = {
      sensitivity_multiplier: Number(fd.get("sensitivity_multiplier") ?? 4.0),
      adaptive_noise_floor: fd.has("adaptive_noise_floor"),
      min_interval_ms: Number(fd.get("min_interval_ms") ?? 150),
      max_interval_ms: Number(fd.get("max_interval_ms") ?? 650),
      cooldown_ms: Number(fd.get("cooldown_ms") ?? 1500),
      loopback_suppression: fd.has("loopback_suppression"),
      fallback_hotkey: String(fd.get("fallback_hotkey") ?? "Ctrl+Alt+Space"),
      autostart_windows: fd.has("autostart_windows"),
      stt_model: fd.get("stt_model") === "small" ? "small" : "base",
      silence_timeout_s: Number(fd.get("silence_timeout_s") ?? 2.0),
      theme_variant: String(fd.get("theme_variant") ?? "ironman-holo"),
      tts_muted: fd.has("tts_muted"),
      mic_muted: fd.has("mic_muted"),
      sfx_enabled: fd.has("sfx_enabled"),
      focus_pomodoro_min: Number(fd.get("focus_pomodoro_min") ?? 25),
      focus_break_min: Number(fd.get("focus_break_min") ?? 5),
      speaker_verify_enabled: fd.has("speaker_verify_enabled"),
      triple_clap_enabled: fd.has("triple_clap_enabled"),
      triple_clap_command: String(fd.get("triple_clap_command") ?? "screenshot"),
      proactive_rules_enabled: fd.has("proactive_rules_enabled"),
      clipboard_poll_ms: Number(fd.get("clipboard_poll_ms") ?? 600),
    };

    try {
      const saved = await bridge.updateSettings(nextSettings);
      store.patch({ settings: saved });
      store.pushToast({ kind: "ok", title: "Pengaturan Disimpan", message: "Tersimpan ke config/settings.sqlite." });
      renderTelemetryOnly();
      renderOverlayOnly();
    } catch (err) {
      store.pushToast({
        kind: "error",
        title: "Gagal Menyimpan",
        message: String(err),
        errorDetail: String(err),
      });
      renderOverlayOnly();
    }
  });
}

async function renderStickyWindowMode(stickyId: string): Promise<void> {
  const params = new URLSearchParams(window.location.search);
  let title = params.get("title") || `Sticky Holo #${stickyId}`;
  let content = params.get("content") || "Memuat isi kartu...";
  if (bridge.isTauri) {
    document.documentElement.classList.add("is-tauri");
  }
  const app = document.getElementById("app");
  if (!app) return;

  const paintSticky = () => {
    app.innerHTML = `
      <div class="sticky-window-shell" role="region" aria-label="Sticky Holo Card">
        <div class="sticky-window-head" data-tauri-drag-region>
          <span class="metric-cell" style="color:var(--accent-cyan)">
            ${icon("pin")}
            <strong>${esc(title)}</strong>
          </span>
          <div class="toast-actions">
            <button id="btn-sticky-copy" class="btn btn-icon btn-ghost btn-sm" type="button" aria-label="Salin isi sticky">
              ${icon("copy")}
            </button>
            <button id="btn-sticky-close" class="btn btn-icon btn-ghost btn-sm" type="button" aria-label="Tutup sticky card">
              ${icon("close")}
            </button>
          </div>
        </div>
        <div class="sticky-window-body tabular">${esc(content)}</div>
      </div>
    `;

    document.getElementById("btn-sticky-copy")?.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(content);
      } catch {
        // ignore
      }
    });

    document.getElementById("btn-sticky-close")?.addEventListener("click", async () => {
      if (bridge.isTauri) {
        try {
          const { getCurrentWindow } = await import("@tauri-apps/api/window");
          await getCurrentWindow().close();
          return;
        } catch {
          // fallback
        }
      }
      window.close();
    });
  };

  paintSticky();

  if (bridge.isTauri) {
    try {
      const { listen } = await import("@tauri-apps/api/event");
      await listen<{ card_id?: string; title?: string; content?: string }>(
        "jarvis://sticky_update",
        (ev) => {
          const payload = ev.payload;
          if (!payload.card_id || payload.card_id === stickyId) {
            if (payload.title) title = payload.title;
            if (payload.content) content = payload.content;
            paintSticky();
          }
        },
      );
    } catch {
      // ignore event hook error
    }
  }

  if (!params.get("title") || !params.get("content")) {
    const fetched = await bridge.getStickyCard(stickyId);
    if (fetched) {
      title = fetched.title || title;
      content = fetched.content || fetched.path || content;
      paintSticky();
    } else if (!params.get("content")) {
      content = "Kartu catatan/artefak terpin di desktop.";
      paintSticky();
    }
  }
}

async function bootstrap(): Promise<void> {
  const stickyId = new URLSearchParams(window.location.search).get("sticky");
  if (stickyId) {
    await renderStickyWindowMode(stickyId);
    return;
  }

  renderShell();
  await bridge.connect();
  await refreshAllData();

  telemetryInterval = window.setInterval(async () => {
    try {
      const telemetry = await bridge.getTelemetry();
      store.patch({ telemetry, workers: telemetry.workers });
      renderTelemetryOnly();
      const activeEl = document.activeElement;
      const editingInput =
        activeEl?.tagName === "INPUT" ||
        activeEl?.tagName === "TEXTAREA" ||
        activeEl?.tagName === "SELECT";
      if (store.state.activeView === "workers" && !editingInput) {
        renderWorkspaceOnly();
      }
    } catch {
      // Keep running even if backend restarts temporarily
    }
  }, 2500);

  clockInterval = window.setInterval(() => {
    const el = document.querySelector(".clock-readout");
    if (el) el.textContent = formatClock();
  }, 1000);

  window.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      if (store.state.regionSelectorMode) {
        store.closeRegionSelector();
        renderOverlayOnly();
      } else if (store.state.pendingConfirm) {
        const cmd = store.state.pendingConfirm.command;
        const source = pendingConfirmSource;
        pendingConfirmSource = { type: "command" };
        stopConfirmTimer();
        if (cmd && source.type !== "dev_script") {
          void bridge.confirmCommand(cmd, false).catch(() => undefined);
        }
        store.cancelConfirm();
        renderWorkspaceAndOverlay();
      } else if (store.state.sttListening) {
        void bridge.cancelStt();
        store.patch({ sttListening: false, silenceCountdown: null });
        renderWorkspaceAndOverlay();
      } else {
        commandDraft = "";
        const input = document.getElementById("command-input") as HTMLInputElement | null;
        if (input) input.value = "";
      }
    }
  });

  window.addEventListener("beforeunload", () => {
    arcViz?.destroy();
    if (telemetryInterval !== null) window.clearInterval(telemetryInterval);
    if (clockInterval !== null) window.clearInterval(clockInterval);
    stopConfirmTimer();
    stopNoiseSimTimer();
    bridge.dispose();
  });
}

void bootstrap();
