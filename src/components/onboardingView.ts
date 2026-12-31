import type { AudioDeviceOption } from "./stageView";
import { esc } from "../utils/html";
import { icon } from "./icons";

export interface ModelMemoryBudget {
  avail_commit_gb?: number | null;
  total_commit_gb?: number | null;
  avail_phys_gb?: number | null;
  total_phys_gb?: number | null;
  recommended_model?: "tiny" | "base" | "small" | "medium";
}

export interface ModelStatusSnapshot {
  stt_ready: boolean;
  stt_loaded?: boolean;
  stt_loading?: boolean;
  stt_oom?: boolean;
  stt_error?: string | null;
  loaded_model_size?: string | null;
  active_stt_model: string;
  installed_whisper: string[];
  embedding_ready: boolean;
  downloading: boolean;
  progress_pct: number;
  stage: string;
  message: string;
  error: string | null;
  memory_budget?: ModelMemoryBudget;
}

export interface OnboardingViewModel {
  audioDevices: AudioDeviceOption[];
  selectedMicIndex: number | null;
  selectedModel: "tiny" | "base" | "small" | "medium";
  modelStatus: ModelStatusSnapshot | null;
  liveLevel: number;
}

export function renderOnboardingView(vm: OnboardingViewModel): string {
  const ms = vm.modelStatus;
  const downloading = Boolean(ms?.downloading);
  const sttLoaded = Boolean(ms?.stt_loaded);
  const sttReady = Boolean(ms?.stt_ready);
  const pct = Math.round(ms?.progress_pct ?? 0);
  const budget = ms?.memory_budget;
  const availCommit = typeof budget?.avail_commit_gb === "number" ? budget.avail_commit_gb : null;
  const recModel = budget?.recommended_model ?? "small";
  const statusLabel = downloading
    ? `${pct}%`
    : sttLoaded
      ? "Siap offline"
      : sttReady
        ? "Perlu model lebih ringan"
        : "Belum diunduh";
  const statusColor = sttLoaded ? "var(--status-ok)" : "var(--status-warn)";

  return `
    <div class="onboarding-shell">
      <div class="onboarding-card">
        <div>
          <div class="brand-whisper" style="margin-bottom:8px">
            <span class="brand-dot" aria-hidden="true"></span>
            <span>Selamat Datang</span>
          </div>
          <h1 class="view-title" style="font-size:28px">Siapkan JARVIS Zero</h1>
          <p class="muted-text" style="margin-top:6px">100% lokal di komputermu — tanpa LLM berbayar dan tanpa API key.</p>
        </div>

        <!-- Step 1: Mic Check -->
        <div class="onboarding-step">
          <div class="section-heading">
            <strong>1. Pilih Mikrofon</strong>
            <span class="muted-text">${vm.audioDevices.length > 0 ? "Terdeteksi" : "Otomatis"}</span>
          </div>
          <select id="onb-mic-select" class="select" aria-label="Pilih mikrofon">
            <option value="">Otomatis (Default Sistem)</option>
            ${vm.audioDevices
              .map(
                (d) => `<option value="${d.index}"${vm.selectedMicIndex === d.index ? " selected" : ""}>${esc(d.name)}</option>`,
              )
              .join("")}
          </select>
        </div>

        <!-- Step 2: Local Offline STT + Semantic Model -->
        <div class="onboarding-step">
          <div class="section-heading">
            <strong>2. Model Suara Lokal (Faster-Whisper)</strong>
            <span class="muted-text" style="color:${statusColor}">
              ${statusLabel}
            </span>
          </div>
          ${
            availCommit !== null
              ? `<div class="muted-text" style="font-size:12px">Memori bebas: <strong class="tabular">${availCommit.toFixed(1)} GB</strong> · Rekomendasi: <strong>${esc(recModel.toUpperCase())}</strong></div>`
              : ""
          }
          <select id="onb-model-select" class="select" aria-label="Pilih ukuran model STT"${downloading ? " disabled" : ""}>
            <option value="tiny"${vm.selectedModel === "tiny" ? " selected" : ""}>Tiny — Paling cepat &amp; ringan (~75 MB${recModel === "tiny" ? " · Direkomendasikan" : ""})</option>
            <option value="base"${vm.selectedModel === "base" ? " selected" : ""}>Base — Seimbang &amp; hemat RAM (~145 MB${recModel === "base" ? " · Direkomendasikan" : ""})</option>
            <option value="small"${vm.selectedModel === "small" ? " selected" : ""}>Small — Akurat ID/EN (~465 MB${recModel === "small" ? " · Direkomendasikan" : ""})</option>
            <option value="medium"${vm.selectedModel === "medium" ? " selected" : ""}>Medium — Akurasi maksimal (~1.5 GB, butuh &gt;= 2.6 GB RAM bebas)</option>
          </select>
          ${
            downloading || (ms && ms.progress_pct > 0)
              ? `<div class="progress-track"><div class="progress-fill" style="width:${pct}%"></div></div>
                 <div class="muted-text">${esc(ms?.message || "Mengunduh model...")}</div>`
              : `<p class="muted-text">${sttLoaded ? `Aktif & terpasang: ${esc((ms?.installed_whisper ?? []).join(", "))}` : sttReady ? `Terpasang: ${esc((ms?.installed_whisper ?? []).join(", "))} (belum aktif di memori)` : "Tanpa model ini, ketik teks tetap jalan tapi suara-ke-teks belum aktif."}</p>`
          }
          ${ms?.stt_error ? `<div class="muted-text" style="color:var(--status-warn)">${esc(ms.stt_error)}</div>` : ""}
          ${ms?.error ? `<div class="muted-text" style="color:var(--status-err)">${esc(ms.error)}</div>` : ""}
          <div class="row-wrap">
            <button id="btn-onb-download" class="btn btn-primary btn-sm" type="button"${downloading ? " disabled" : ""}>
              ${icon("download")}
              <span>${sttReady ? "Unduh Model Lain" : downloading ? "Mengunduh..." : "Unduh Model Lokal"}</span>
            </button>
          </div>
        </div>

        <!-- Step 3: Optional Clap Trainer -->
        <div class="onboarding-step">
          <div class="section-heading">
            <strong>3. Latih Tepuk Tangan (Opsional)</strong>
            <button id="btn-onb-trainer" class="btn btn-sm" type="button">${icon("clap")}<span>Latih 6 Pasang</span></button>
          </div>
          <p class="muted-text">Detektor universal sudah aktif otomatis. Latih 6 variasi jarak kapan saja untuk akurasi lebih personal.</p>
        </div>

        <div class="row-wrap" style="justify-content:flex-end;margin-top:4px">
          <button id="btn-onb-finish" class="btn btn-primary" type="button">
            ${icon("check")}
            <span>Mulai Pakai JARVIS</span>
          </button>
        </div>
      </div>
    </div>
  `;
}
