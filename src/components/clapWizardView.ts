import type { JarvisAppState } from "../state/store";
import { esc } from "../utils/html";
import { icon } from "./icons";

/**
 * Clean v2.0 Multi-Distance Clap Trainer:
 * Step 1: 2s quiet calibration (no dB jargon)
 * Step 2: 6 varied pairs (2 near ~30cm, 2 medium ~1m, 2 far ~2-3m) + optional 2s distracting noise
 * Step 3: Free live test ("Terdeteksi!") & Save
 * Simulation buttons are strictly hidden unless settings.developer_mode is enabled.
 */
export function renderClapWizardView(state: JarvisAppState): string {
  const tr = state.trainer;
  const target = tr.target_pairs || 6;
  const devMode = Boolean(state.settings.developer_mode);

  const step1Active = tr.state === "idle" || tr.state === "calibrating_noise";
  const step2Active = tr.state === "noise_done" || tr.state === "capturing" || tr.state === "capturing_negative";
  const step3Active = ["ready_to_test", "saved", "live_test"].includes(tr.state);

  const orbsHtml = Array.from({ length: target }, (_, i) => {
    const done = i < tr.captured_pairs;
    const isCurrent = i === tr.captured_pairs && tr.state === "capturing";
    const stageLbl = i < 2 ? "D" : i < 4 ? "S" : "J";
    return `<div class="pulse-orb${done ? " done" : isCurrent ? " active" : ""}" title="${stageLbl === "D" ? "Dekat" : stageLbl === "S" ? "Sedang" : "Jauh"}">${done ? icon("check") : stageLbl}</div>`;
  }).join("");

  const stageHint =
    tr.captured_pairs < 2
      ? "Tepuk 2x dari dekat (~30 cm)"
      : tr.captured_pairs < 4
        ? "Tepuk 2x dari jarak normal (~1 m)"
        : tr.captured_pairs < target
          ? "Tepuk 2x agak jauh / lebih pelan (~2–3 m)"
          : "Bagus! Semua variasi jarak selesai direkam.";

  return `
    <div class="section-heading">
      <div>
        <h1 class="view-title">Latih Tepukan</h1>
        <p class="muted-text">Cukup ~25 detik agar JARVIS mengenali tepukanmu dari dekat, sedang, maupun jauh.</p>
      </div>
      <button id="btn-trainer-reset" class="btn btn-sm" type="button">${icon("refresh")}<span>Ulangi</span></button>
    </div>

    <section class="glass-panel" style="text-align:center;align-items:center;padding:30px 24px">
      <div class="row-wrap" style="justify-content:center;gap:20px;margin-bottom:8px">
        <span class="pill-btn${step1Active ? " accent" : ""}">1. Diam 2 Detik</span>
        <span class="pill-btn${step2Active ? " accent" : ""}">2. 6× Tepuk Bervariasi</span>
        <span class="pill-btn${step3Active ? " accent" : ""}">3. Uji Coba Bebas</span>
      </div>

      ${
        step1Active
          ? `
          <h2 class="section-title" style="font-size:20px;margin-top:6px">Tenang sebentar selama 2 detik</h2>
          <p class="muted-text" style="max-width:440px">JARVIS menyesuaikan dengan suasana ruanganmu (AC, kipas, atau hening).</p>
          <div class="progress-track" style="max-width:360px"><div class="progress-fill" style="width:${Math.round(tr.noise_progress * 100)}%"></div></div>
          <div class="row-wrap" style="justify-content:center;margin-top:10px">
            <button id="btn-tr-noise-start" class="btn btn-primary" type="button">${icon("mic")}<span>Mulai Kalibrasi Ruangan</span></button>
            ${devMode ? `<button id="btn-tr-sim-noise" class="btn btn-sm btn-ghost" type="button">Simulasi (Dev)</button>` : ""}
          </div>
        `
          : ""
      }

      ${
        step2Active
          ? `
          <h2 class="section-title" style="font-size:20px;margin-top:6px">${esc(stageHint)}</h2>
          <p class="muted-text" style="max-width:460px">${esc(tr.last_message || "D = Dekat · S = Sedang · J = Jauh")}</p>
          <div class="pulse-orbs" aria-label="Progres 6 sampel tepuk">${orbsHtml}</div>
          <div class="muted-text tabular">${tr.captured_pairs}/${target} variasi terekam</div>
          <div class="row-wrap" style="justify-content:center;margin-top:10px">
            ${
              tr.state === "noise_done"
                ? `<button id="btn-tr-capture-start" class="btn btn-primary" type="button">${icon("clap")}<span>Mulai Rekam Tepukan</span></button>`
                : tr.state === "capturing_negative"
                  ? `<span class="pill-btn warn">Merekam suara pengganggu 2 detik...</span>`
                  : `
                  <button id="btn-tr-neg-start" class="btn btn-sm" type="button">${icon("alert")}<span>Rekam Suara Pengganggu (Opsional)</span></button>
                  ${devMode ? `<button id="btn-tr-sim-pair" class="btn btn-sm btn-ghost" type="button">Simulasi 1 Pasang (Dev)</button>` : ""}
                `
            }
          </div>
        `
          : ""
      }

      ${
        step3Active
          ? `
          <div class="pulse-orbs">${orbsHtml}</div>
          <h2 class="section-title" style="font-size:20px">
            ${tr.last_matched === true ? "Terdeteksi!" : tr.profile_saved ? "Coba tepuk tangan 2x bebas" : "Hampir selesai!"}
          </h2>
          <p class="muted-text" style="max-width:460px">
            ${
              tr.profile_saved
                ? "Coba tepuk dari dekat, sedang, atau jauh untuk memastikan JARVIS merespons nyaman."
                : "Simpan profil tepukan ini agar JARVIS siap merespons gaya tepukmu."
            }
          </p>
          <div class="row-wrap" style="justify-content:center;margin-top:8px">
            ${
              !tr.profile_saved
                ? `
                  <button id="btn-tr-neg-start" class="btn" type="button">Rekam Contoh Noise (Opsional)</button>
                  <button id="btn-tr-finalize" class="btn btn-primary" type="button">${icon("check")}<span>Simpan &amp; Uji Coba</span></button>
                `
                : `
                  <button id="btn-tr-finish-back" class="btn btn-primary" type="button">${icon("check")}<span>Selesai &amp; Pakai JARVIS</span></button>
                  ${devMode ? `<button id="btn-tr-test-clap" class="btn btn-sm btn-ghost" type="button">Uji Tepuk (Dev)</button>` : ""}
                `
            }
          </div>
        `
          : ""
      }
    </section>

    <div class="glass-panel">
      <div class="section-heading">
        <h3 class="section-title" style="font-size:14.5px">Tips Akurasi</h3>
      </div>
      <p class="muted-text">Tidak wajib melatih dulu — detektor universal JARVIS langsung aktif otomatis. Jika suatu saat JARVIS salah terpanggil karena ketikan keyboard atau suara lain, klik tombol <strong>"Bukan tepukan"</strong> di layar utama agar pola itu langsung diblokir.</p>
    </div>
  `;
}
