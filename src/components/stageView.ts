import type { JarvisAppState } from "../state/store";
import { esc } from "../utils/html";
import { icon } from "./icons";
import { renderSpatialCards, type RichCardItem } from "./resultCards";

export interface AudioDeviceOption {
  index: number;
  name: string;
  is_default?: boolean;
  selected?: boolean;
}

export interface ActiveTimerItem {
  id: number;
  label: string;
  duration_s: number;
  remaining_s: number;
  status: string;
}

export interface StageViewModel {
  displayResponse: string;
  isTyping: boolean;
  cards: RichCardItem[];
  showFalseClapBtn: boolean;
  canUndo: boolean;
  sttModelReady: boolean;
  sttModelLabel?: string;
  sttLoading?: boolean;
  sttLoaded?: boolean;
  sttError?: string | null;
  sttOom?: boolean;
  sttDownloading?: boolean;
  sttDownloadPct?: number;
  micMenuOpen: boolean;
  audioDevices: AudioDeviceOption[];
  selectedMicIndex: number | null;
  activeTimers?: ActiveTimerItem[];
  pendingTasksCount?: number;
  commandDraft?: string;
}

function fmtClock(sec: number): string {
  const s = Math.max(0, Math.floor(sec));
  const m = Math.floor(s / 60);
  const rem = s % 60;
  return `${String(m).padStart(2, "0")}:${String(rem).padStart(2, "0")}`;
}

export function renderStageView(state: JarvisAppState, vm: StageViewModel): string {
  const hasCards = vm.cards.length > 0;
  const transcript = state.interimTranscript || state.finalTranscript || "";
  const isInterim = Boolean(state.interimTranscript);

  const statusText =
    state.hudState === "listening"
      ? state.silenceCountdown !== null
        ? `Mendengarkan · ${state.silenceCountdown.toFixed(1)}s`
        : "Mendengarkan..."
      : state.hudState === "processing"
        ? "Memproses..."
        : state.hudState === "confirming"
          ? "Konfirmasi"
          : "Siap";

  const showPills = vm.canUndo || vm.showFalseClapBtn || !vm.sttModelReady;
  const timers = (vm.activeTimers ?? []).filter((t) => t.status === "running");
  const focus = state.focusState;
  const focusActive = Boolean(focus && focus.state !== "idle");
  const tasksCount = vm.pendingTasksCount ?? 0;

  return `
    <div class="hud-reticle tl" aria-hidden="true"></div>
    <div class="hud-reticle tr" aria-hidden="true"></div>
    <div class="hud-reticle bl" aria-hidden="true"></div>
    <div class="hud-reticle br" aria-hidden="true"></div>

    <header class="stage-topbar" data-backdrop-close="1">
      <div class="brand-whisper" data-backdrop-close="1">
        <span class="brand-dot" aria-hidden="true"></span>
        <span>JARVIS</span>
      </div>

      <div class="utility-cluster">
        <button
          id="btn-mic-picker"
          class="icon-btn${vm.micMenuOpen ? " active" : ""}"
          type="button"
          title="Pilih mikrofon"
          aria-label="Pilih mikrofon"
        >
          ${icon("mic")}
        </button>

        <button
          id="btn-quick-mute"
          class="icon-btn${state.settings.mic_muted ? " muted" : ""}"
          type="button"
          title="${state.settings.mic_muted ? "Nyalakan mikrofon" : "Mute mikrofon"}"
          aria-label="Mute mikrofon"
        >
          ${state.settings.mic_muted ? icon("micOff") : icon("volume")}
        </button>

        <button
          id="btn-open-drawer"
          class="icon-btn"
          type="button"
          title="Menu"
          aria-label="Buka menu"
        >
          ${icon("layers")}
        </button>

        <button
          id="btn-close-overlay"
          class="icon-btn"
          type="button"
          title="Tutup (Esc)"
          aria-label="Tutup overlay"
        >
          ${icon("close")}
        </button>

        ${
          vm.micMenuOpen
            ? `
            <div class="mic-dropdown" role="menu" aria-label="Pilih mikrofon">
              <button
                class="mic-option${vm.selectedMicIndex === null ? " selected" : ""}"
                type="button"
                data-action="select-mic"
                data-mic-index=""
              >
                <span>Otomatis (Default Sistem)</span>
                ${vm.selectedMicIndex === null ? icon("check") : ""}
              </button>
              ${vm.audioDevices
                .map(
                  (d) => `
                  <button
                    class="mic-option${vm.selectedMicIndex === d.index ? " selected" : ""}"
                    type="button"
                    data-action="select-mic"
                    data-mic-index="${d.index}"
                  >
                    <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(d.name)}</span>
                    ${vm.selectedMicIndex === d.index ? icon("check") : ""}
                  </button>
                `,
                )
                .join("")}
            </div>
          `
            : ""
        }
      </div>
    </header>

    <div class="live-hud-strip" aria-label="Status aktif">
      ${
        focusActive && focus
          ? `<button class="hud-chip active" type="button" data-action="open-automation-drawer" title="Buka Mode Fokus">
              ${icon("play")}
              <span>${focus.paused ? "Fokus Dijeda" : "Fokus"}</span>
              <span class="hud-chip-clock" data-live-focus-clock>${fmtClock(focus.remaining_s)}</span>
            </button>`
          : ""
      }
      ${timers
        .slice(0, 3)
        .map(
          (t) => `<button class="hud-chip active" type="button" data-action="cancel-live-timer" data-timer-id="${t.id}" title="Klik untuk membatalkan ${esc(t.label)}">
            ${icon("clock")}
            <span>${esc(t.label)}</span>
            <span class="hud-chip-clock" data-live-timer-id="${t.id}">${fmtClock(t.remaining_s)}</span>
          </button>`,
        )
        .join("")}
      ${
        tasksCount > 0
          ? `<button class="hud-chip" type="button" data-action="open-automation-drawer" title="Lihat daftar tugas">
              ${icon("check")}
              <span class="tabular">${tasksCount} tugas</span>
            </button>`
          : ""
      }
      ${
        vm.sttDownloading
          ? `<span class="hud-chip active" title="Mengunduh model suara lokal">${icon("download")}<span>Mengunduh STT ${Math.round(vm.sttDownloadPct ?? 0)}%...</span></span>`
          : vm.sttLoading
            ? `<span class="hud-chip active" title="Memuat model suara ke memori">${icon("mic")}<span>Memuat model suara...</span></span>`
            : vm.sttLoaded
              ? `<span class="hud-chip ok" title="Model suara lokal siap offline">${icon("mic")}<span>${esc(vm.sttModelLabel || "STT Lokal")} · Siap</span></span>`
              : vm.sttModelReady
                ? `<button id="btn-stt-fallback-base" class="hud-chip warn" type="button" title="${esc(vm.sttError || "Model gagal dimuat. Klik untuk memakai Whisper base (145 MB).")}">${icon("alert")}<span>${vm.sttOom ? "RAM kurang · Klik pakai Base (145 MB)" : "STT gagal dimuat · Klik pakai Base"}</span></button>`
                : ""
      }
    </div>

    <main class="stage-center${hasCards ? " has-cards" : ""}" data-backdrop-close="1">
      <button
        id="btn-voice-circle"
        class="voice-circle-wrap ${hasCards ? "compact" : "large"}"
        type="button"
        aria-label="${state.sttListening ? "Selesai bicara" : "Mulai mendengarkan"}"
        title="${state.sttListening ? "Klik untuk memproses sekarang" : "Klik untuk mulai bicara"}"
      >
        <canvas id="voice-circle-canvas" class="voice-circle-canvas"></canvas>
      </button>

      <div class="stage-copy" data-backdrop-close="1">
        <div class="stage-status">${esc(statusText)}</div>
        ${
          transcript
            ? `<div class="stage-transcript${isInterim ? " interim" : ""}">${esc(transcript)}</div>`
            : ""
        }
        ${
          vm.displayResponse || vm.isTyping
            ? `<p class="stage-response">${esc(vm.displayResponse)}${vm.isTyping ? `<span class="typewriter-caret" aria-hidden="true"></span>` : ""}</p>`
            : !hasCards
              ? `<p class="stage-response" style="color:var(--text-muted);font-weight:400;font-size:18px">Ada yang bisa kubantu?</p>`
              : ""
        }
      </div>

      ${
        state.pendingConfirm
          ? `
          <div class="inline-confirm" role="alertdialog" aria-modal="true" aria-label="Konfirmasi aksi">
            <div class="inline-confirm-text">${esc(state.pendingConfirm.summary)}</div>
            <div class="row-wrap" style="justify-content:center">
              <button id="btn-confirm-cancel" class="btn" type="button">Batal</button>
              <button id="btn-confirm-approve" class="btn btn-primary" type="button">${icon("check")}<span>Ya, jalankan</span></button>
            </div>
          </div>
        `
          : ""
      }

      ${
        state.disambiguation
          ? `
          <div class="disambig-row" role="region" aria-label="Pilihan klarifikasi">
            ${state.disambiguation.candidates
              .map(
                (c, idx) => `
                <button class="pill-btn accent" type="button" data-action="pick-disambig" data-choice="${idx + 1}">
                  <span class="tabular">${idx + 1}</span>
                  <span>${esc(c.label || c.intent)}</span>
                </button>
              `,
              )
              .join("")}
          </div>
        `
          : ""
      }

      ${
        state.slotFilling
          ? `
          <form id="slot-fill-form" class="command-pill" style="max-width:460px;width:100%">
            <input id="slot-fill-input" class="command-pill-input" type="text" placeholder="${esc(state.slotFilling.prompt)}" required />
            <button class="btn btn-primary btn-sm" type="submit">Lanjut</button>
          </form>
        `
          : ""
      }

      ${
        showPills
          ? `
          <div class="context-pills">
            ${
              !vm.sttModelReady
                ? `<button id="btn-open-onboarding-models" class="pill-btn warn" type="button">${icon("alert")}<span>Unduh model suara lokal agar STT aktif</span></button>`
                : ""
            }
            ${
              vm.canUndo
                ? `<button id="btn-undo-last" class="pill-btn" type="button">${icon("undo")}<span>Batalkan aksi terakhir</span></button>`
                : ""
            }
            ${
              vm.showFalseClapBtn
                ? `<button id="btn-mark-false-clap" class="pill-btn" type="button">${icon("close")}<span>Bukan tepukan</span></button>`
                : ""
            }
          </div>
        `
          : ""
      }

      ${renderSpatialCards(vm.cards)}

      ${
        !hasCards && !state.pendingConfirm && !state.disambiguation && !state.slotFilling
          ? `<div class="quick-chips-row" aria-label="Saran cepat">
              <button class="hud-chip" type="button" data-action="quick-cmd" data-cmd="jam berapa sekarang">${icon("clock")}<span>Jam</span></button>
              <button class="hud-chip" type="button" data-action="quick-cmd" data-cmd="cek baterai">${icon("cpu")}<span>Sistem</span></button>
              <button class="hud-chip" type="button" data-action="quick-cmd" data-cmd="lihat daftar tugas">${icon("check")}<span>Tugas</span></button>
              <button class="hud-chip" type="button" data-action="quick-cmd" data-cmd="mulai pomodoro 25 menit">${icon("play")}<span>Fokus 25m</span></button>
              <button class="hud-chip" type="button" data-action="quick-cmd" data-cmd="buka google">${icon("globe")}<span>Google</span></button>
            </div>`
          : ""
      }
    </main>

    <div class="stage-input-dock">
      <form id="command-form" class="command-pill" autocomplete="off">
        <label for="command-input" class="sr-only">Ketik perintah atau bicara langsung</label>
        <input
          id="command-input"
          class="command-pill-input"
          type="text"
          value="${esc(vm.commandDraft ?? "")}"
          placeholder="Ketik perintah atau bicara langsung..."
        />
        <button id="btn-region-shot" class="icon-btn" type="button" title="Screenshot area" aria-label="Screenshot area" style="height:34px;min-width:34px;padding:0">
          ${icon("crop")}
        </button>
        <button id="btn-send-cmd" class="btn btn-primary btn-sm" type="submit" aria-label="Kirim">
          ${icon("send")}
          <span>Kirim</span>
        </button>
      </form>
    </div>
  `;
}
