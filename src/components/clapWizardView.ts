import type { JarvisAppState } from "../state/store";
import { esc } from "../utils/html";
import { icon } from "./icons";

export function renderClapWizardView(state: JarvisAppState): string {
  const tr = state.trainer;
  const step1Done = ["noise_done", "capturing", "ready_to_test", "saved", "live_test"].includes(tr.state);
  const step2Done = ["ready_to_test", "saved", "live_test"].includes(tr.state);
  const step1Active = tr.state === "idle" || tr.state === "calibrating_noise";
  const step2Active = tr.state === "noise_done" || tr.state === "capturing";
  const step3Active = step2Done;

  const slotsHtml = Array.from({ length: tr.target_pairs }, (_, i) => {
    const filled = i < tr.captured_pairs;
    return `<div class="sample-slot tabular${filled ? " filled" : ""}">${filled ? icon("check") : i + 1}</div>`;
  }).join("");

  const thresholdPct = tr.similarity_threshold != null ? Math.round(tr.similarity_threshold * 100) : 78;

  return `
    <div class="view-header">
      <div>
        <h1 class="view-title">Wizard Training Tepuk Tangan (Prok-Prok)</h1>
        <p class="view-subtitle">Kalibrasi sidik jari spektral 1–4 kHz dan MFCC lokal ke <code>clap_profile.json</code>. Zero LLM, berjalan 100% di laptop.</p>
      </div>
      <button id="btn-trainer-reset" class="btn btn-sm" type="button">
        ${icon("refresh")}
        <span>Reset Wizard</span>
      </button>
    </div>

    <div class="stepper">
      <div class="step-item${step1Active ? " active" : ""}${step1Done ? " done" : ""}">
        <span class="step-num tabular">1</span>
        <div>
          <div style="font-weight:600;font-size:13px">Noise Ruangan</div>
          <div class="section-meta">Kalibrasi 3 detik</div>
        </div>
      </div>
      <div class="step-item${step2Active ? " active" : ""}${step2Done ? " done" : ""}">
        <span class="step-num tabular">2</span>
        <div>
          <div style="font-weight:600;font-size:13px">8× Tepuk 2x</div>
          <div class="section-meta tabular">${tr.captured_pairs}/${tr.target_pairs} sampel</div>
        </div>
      </div>
      <div class="step-item${step3Active ? " active" : ""}${tr.profile_saved ? " done" : ""}">
        <span class="step-num tabular">3</span>
        <div>
          <div style="font-weight:600;font-size:13px">Live Match Test</div>
          <div class="section-meta">${tr.profile_saved ? "Tersimpan" : "Uji & Simpan"}</div>
        </div>
      </div>
    </div>

    <section class="panel-surface">
      <div class="gauge-row">
        <div class="kpi-readout">
          <div class="kpi-value tabular">${tr.noise_floor_db.toFixed(1)} dB</div>
          <div class="kpi-label">Ambient Noise Floor Ruangan</div>
        </div>
        <div class="kpi-readout">
          <div class="kpi-value tabular">${tr.last_band_ratio != null ? `${Math.round(tr.last_band_ratio * 100)}%` : "—"}</div>
          <div class="kpi-label">Rasio Energi 1–4 kHz</div>
        </div>
        <div class="kpi-readout">
          <div class="kpi-value tabular">${tr.last_interval_ms != null ? `${tr.last_interval_ms.toFixed(0)} ms` : "—"}</div>
          <div class="kpi-label">Jeda Antar Tepukan (150–650)</div>
        </div>
        <div class="kpi-readout">
          <div class="kpi-value tabular">${tr.last_score_percent != null ? `${tr.last_score_percent}%` : `${thresholdPct}%`}</div>
          <div class="kpi-label">${tr.last_score_percent != null ? "Skor Kecocokan Terakhir" : "Ambang Kecocokan"}</div>
        </div>
      </div>

      <div class="inline-banner">
        <span>${esc(tr.last_message)}</span>
        <span class="section-meta tabular">${esc(tr.state)}</span>
      </div>

      ${
        step1Active
          ? `
          <div class="field-row">
            <div class="field-label">
              <span>Progres kalibrasi noise ruangan</span>
              <span class="tabular">${Math.round(tr.noise_progress * 100)}%</span>
            </div>
            <div class="meter-track"><div class="meter-fill" style="width:${Math.round(tr.noise_progress * 100)}%"></div></div>
          </div>
          <div class="toast-actions">
            <button id="btn-tr-noise-start" class="btn btn-primary" type="button">${icon("mic")}<span>Mulai Kalibrasi 3 Detik</span></button>
            <button id="btn-tr-sim-noise" class="btn" type="button" title="Untuk lingkungan tanpa mikrofon fisik">${icon("activity")}<span>Simulasi Noise Ruangan</span></button>
          </div>
        `
          : ""
      }

      ${
        step2Active
          ? `
          <div class="sample-slots" aria-label="Slot sampel tepuk 2x">${slotsHtml}</div>
          <div class="toast-actions">
            ${
              tr.state === "noise_done"
                ? `<button id="btn-tr-capture-start" class="btn btn-primary" type="button">${icon("clap")}<span>Mulai Rekam 8× Tepuk 2x</span></button>`
                : `
                <button id="btn-tr-sim-pair" class="btn btn-primary" type="button">${icon("clap")}<span>Simulasi 1 Pasang Prok-Prok</span></button>
                <button id="btn-tr-sim-thud" class="btn" type="button">${icon("alert")}<span>Uji Tolak Gebrakan Meja</span></button>
              `
            }
          </div>
        `
          : ""
      }

      ${
        step3Active
          ? `
          <div class="sample-slots" aria-label="Slot sampel selesai">${slotsHtml}</div>
          <div class="toast-actions">
            ${
              !tr.profile_saved
                ? `<button id="btn-tr-finalize" class="btn btn-primary" type="button">${icon("check")}<span>Simpan ke clap_profile.json</span></button>`
                : `
                <button id="btn-tr-test-clap" class="btn btn-primary" type="button">${icon("clap")}<span>Uji Tepuk Valid</span></button>
                <button id="btn-tr-test-thud" class="btn" type="button">${icon("alert")}<span>Uji Tolak Gebrakan</span></button>
              `
            }
          </div>
          ${
            tr.last_matched !== null
              ? `<div class="diag-card" style="border-color:${tr.last_matched ? "var(--status-standby)" : "var(--status-warn)"};background:${tr.last_matched ? "var(--status-standby-dim)" : "var(--status-warn-dim)"}">
                  <span>${tr.last_matched ? "COCOK — profil tepukan mengenali pola ini." : "DITOLAK — bukan tepukan yang cocok dengan profil."}</span>
                  <strong class="tabular">${tr.last_score_percent ?? 0}% (threshold ${thresholdPct}%)</strong>
                </div>`
              : ""
          }
        `
          : ""
      }

      <div class="section-meta">
        ${state.micAvailable ? "Mikrofon fisik terdeteksi — kamu bisa langsung tepuk tangan 2x." : "Mode headless/tanpa mikrofon fisik — tombol Simulasi menyuntikkan gelombang sintetis asli ke DSP/MFCC Python."}
      </div>
    </section>
  `;
}
