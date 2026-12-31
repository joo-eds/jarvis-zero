import "./styles/tokens.css";
import "./styles/hud.css";

import { JarvisBridge, type WorkerEventPayload } from "./bridge/jarvisBridge";
import { ArcVisualizer } from "./components/arcVisualizer";
import { renderClapWizardView } from "./components/clapWizardView";
import { renderDeckView } from "./components/deckView";
import { icon } from "./components/icons";
import { renderSettingsView } from "./components/settingsView";
import { renderTelemetryStrip } from "./components/telemetryStrip";
import { renderToastsAndConfirm } from "./components/toastManager";
import { renderWorkersView } from "./components/workersView";
import { JarvisStore, type JarvisSettings, type ViewId } from "./state/store";

const store = new JarvisStore();
let arcViz: ArcVisualizer | null = null;
let confirmInterval: number | null = null;
let telemetryInterval: number | null = null;
let clockInterval: number | null = null;
let commandDraft = "";
let trainerNoiseTimer: number | null = null;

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
    store.retriggerClap();
    store.pushToast({ kind: "info", title: "Re-trigger", message: `Sesi baru dimulai (${reason}).` });
    renderShell();
    focusCommandInput();
  },
  onNavigate: (view) => {
    if (view === "deck" || view === "trainer" || view === "workers" || view === "settings") {
      store.setView(view);
      renderShell();
    }
  },
  onWorkerEvent: handleWorkerEvent,
});

function handleWorkerEvent(evt: WorkerEventPayload): void {
  const { worker, method, params } = evt;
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
    const sub = document.querySelector(".arc-sub-label");
    if (sub) sub.textContent = `${liveDb.toFixed(1)} dB`;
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
): void {
  const id = store.pushToast({ kind, title, message, errorDetail });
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
      store.pushToast({ kind: "ok", title: "Dijalankan", message: `Aksi dikonfirmasi otomatis: ${cmd}` });
      renderWorkspaceAndOverlay();
      return;
    }
    store.patch({ pendingConfirm: { ...cur, countdownSeconds: next } });
    renderOverlayOnly();
  }, 1000);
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
  renderShell();
  focusCommandInput();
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

  store.markProcessing(cmd);
  renderWorkspaceAndOverlay();

  try {
    const res = await bridge.executeCommand(cmd);
    const actions = await bridge.getActionLog(25);
    store.patch({ actions });

    if (res.action === "hide") {
      store.dismissHud();
      store.pushToast({
        kind: "info",
        title: "HUD Disembunyikan",
        message: "Di desktop Windows HUD kembali ke System Tray (Hijau = Standby).",
      });
    } else if (res.action === "navigate:trainer") {
      store.setView("trainer");
      store.markStayIdle(res.message);
    } else if (res.action === "navigate:settings") {
      store.setView("settings");
      store.markStayIdle(res.message);
    } else if (res.action === "navigate:workers") {
      store.setView("workers");
      store.markStayIdle(res.message);
    } else {
      store.markStayIdle(res.message);
    }
  } catch (err) {
    const msg = err instanceof Error ? err.message : String(err);
    store.markStayIdle(`Gagal menjalankan perintah: ${msg}`);
    store.pushToast({
      kind: "error",
      title: "Eksekusi Gagal",
      message: msg,
      errorDetail: msg,
    });
  }
  renderShell();
  focusCommandInput();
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
  slot.innerHTML = renderToastsAndConfirm(store.state);
  bindOverlayEvents();
}

function renderWorkspaceAndOverlay(): void {
  const ws = document.getElementById("workspace-slot");
  if (!ws) {
    renderShell();
    return;
  }
  arcViz?.stop();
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
  } else if (view === "trainer") {
    ws.innerHTML = renderClapWizardView(store.state);
  } else if (view === "workers") {
    ws.innerHTML = renderWorkersView(store.state);
  } else {
    ws.innerHTML = renderSettingsView(store.state);
  }

  bindWorkspaceEvents();
  renderOverlayOnly();
  updateNavActive();
}

function updateNavActive(): void {
  document.querySelectorAll<HTMLButtonElement>(".nav-item").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.view === store.state.activeView);
  });
}

function renderShell(): void {
  const app = document.getElementById("app");
  if (!app) return;
  arcViz?.stop();
  arcViz = null;

  const navItems: { id: ViewId; label: string; ic: Parameters<typeof icon>[0] }[] = [
    { id: "deck", label: "Command Deck", ic: "arc" },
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
            <span class="tabular">${store.state.settings.fallback_hotkey}</span>
            <span>Prok-Prok 2x Wake</span>
            <span>Fase 1 Core</span>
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
    });
  });

  bindTelemetryEvents();
  renderWorkspaceAndOverlay();
}

function bindTelemetryEvents(): void {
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
    store.pushToast({ kind: "ok", title: "Konfirmasi Disetujui", message: `Menjalankan: ${cmd}` });
    renderWorkspaceAndOverlay();
  });

  document.getElementById("btn-confirm-cancel")?.addEventListener("click", () => {
    stopConfirmTimer();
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
    });
  });
}

function bindWorkspaceEvents(): void {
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

  document.getElementById("btn-open-trainer")?.addEventListener("click", () => {
    store.setView("trainer");
    renderWorkspaceAndOverlay();
  });

  document.getElementById("btn-banner-train")?.addEventListener("click", () => {
    store.setView("trainer");
    renderWorkspaceAndOverlay();
  });

  document.getElementById("btn-demo-confirm")?.addEventListener("click", () => {
    store.requestConfirm("medium", "Uji kartu konfirmasi risiko sedang (countdown 3 detik).", "auto-type-demo");
    startConfirmCountdown();
    renderOverlayOnly();
  });

  document.querySelectorAll<HTMLButtonElement>("[data-action='copy-card']").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const p = btn.dataset.cardPath ?? "";
      try {
        await navigator.clipboard.writeText(p);
      } catch {
        // Fallback ignored in restricted clipboard contexts
      }
      store.pushToast({ kind: "ok", title: "Path Disalin", message: p });
      renderOverlayOnly();
    });
  });

  document.querySelectorAll<HTMLButtonElement>("[data-action='pin-card']").forEach((btn) => {
    btn.addEventListener("click", () => {
      const id = Number(btn.dataset.cardId);
      store.togglePinCard(id);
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
  document.getElementById("btn-refresh-workers")?.addEventListener("click", async () => {
    const [workers, actions] = await Promise.all([bridge.getWorkers(), bridge.getActionLog(25)]);
    store.patch({ workers, actions });
    renderWorkspaceAndOverlay();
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
      stt_model: (fd.get("stt_model") === "small" ? "small" : "base"),
      silence_timeout_s: Number(fd.get("silence_timeout_s") ?? 2.0),
      theme_variant: String(fd.get("theme_variant") ?? "ironman-holo"),
      tts_muted: fd.has("tts_muted"),
      mic_muted: fd.has("mic_muted"),
      sfx_enabled: fd.has("sfx_enabled"),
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

// Global keyboard shortcuts (Esc cancels confirm / clears input)
window.addEventListener("keydown", (e) => {
  if (e.key === "Escape") {
    if (store.state.pendingConfirm) {
      stopConfirmTimer();
      store.cancelConfirm();
      renderWorkspaceAndOverlay();
      return;
    }
    const input = document.getElementById("command-input") as HTMLInputElement | null;
    if (input && input.value) {
      input.value = "";
      commandDraft = "";
    }
  }
});

// Pause canvas loop automatically when page becomes hidden
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible") {
    arcViz?.start();
  } else {
    arcViz?.stop();
  }
});

async function bootstrap(): Promise<void> {
  renderShell();
  await bridge.connect();
  await refreshAllData();

  telemetryInterval = window.setInterval(async () => {
    if (document.visibilityState !== "visible") return;
    try {
      const telemetry = await bridge.getTelemetry();
      store.patch({ telemetry, workers: telemetry.workers });
      renderTelemetryOnly();
    } catch {
      // Quietly ignore transient polling glitches
    }
  }, 2000);

  clockInterval = window.setInterval(() => {
    const el = document.querySelector(".clock-readout");
    if (el) el.textContent = formatClock();
  }, 1000);
}

window.addEventListener("beforeunload", () => {
  arcViz?.stop();
  stopConfirmTimer();
  stopNoiseSimTimer();
  if (telemetryInterval !== null) window.clearInterval(telemetryInterval);
  if (clockInterval !== null) window.clearInterval(clockInterval);
  bridge.dispose();
});

void bootstrap();
