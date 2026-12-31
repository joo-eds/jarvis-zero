import type { JarvisAppState } from "../state/store";
import { esc } from "../utils/html";
import { icon } from "./icons";

export function renderSettingsView(state: JarvisAppState): string {
  const s = state.settings;
  return `
    <div class="view-header">
      <div>
        <h1 class="view-title">Pengaturan HUD &amp; Engine Lokal</h1>
        <p class="view-subtitle">Disimpan langsung ke <code>config/settings.sqlite</code> (WAL) tanpa perlu edit file teks manual (Q6).</p>
      </div>
      <span class="section-meta">Perubahan aktif seketika</span>
    </div>

    <form id="settings-form" class="panel-surface">
      <div class="settings-grid">
        <div class="field-row">
          <label class="field-label" for="set-sens">
            <span>Sensitivitas Tepukan (multiplier)</span>
            <span class="tabular" id="lbl-sens">${s.sensitivity_multiplier.toFixed(1)}×</span>
          </label>
          <input id="set-sens" name="sensitivity_multiplier" type="range" min="2.0" max="10.0" step="0.2" value="${s.sensitivity_multiplier}" />
        </div>

        <div class="field-row">
          <label class="field-label" for="set-cooldown">
            <span>Cooldown Double-Clap (ms)</span>
            <span class="tabular">${Math.round(s.cooldown_ms)} ms</span>
          </label>
          <input id="set-cooldown" class="field-input tabular" name="cooldown_ms" type="number" min="300" max="5000" step="100" value="${Math.round(s.cooldown_ms)}" />
        </div>

        <div class="field-row">
          <label class="field-label" for="set-min-int"><span>Jeda Minimal 2 Tepukan (ms)</span></label>
          <input id="set-min-int" class="field-input tabular" name="min_interval_ms" type="number" min="80" max="400" step="10" value="${Math.round(s.min_interval_ms)}" />
        </div>

        <div class="field-row">
          <label class="field-label" for="set-max-int"><span>Jeda Maksimal 2 Tepukan (ms)</span></label>
          <input id="set-max-int" class="field-input tabular" name="max_interval_ms" type="number" min="350" max="1200" step="10" value="${Math.round(s.max_interval_ms)}" />
        </div>

        <div class="field-row">
          <label class="field-label" for="set-hotkey"><span>Global Hotkey Cadangan</span></label>
          <input id="set-hotkey" class="field-input tabular" name="fallback_hotkey" type="text" value="${esc(s.fallback_hotkey)}" />
        </div>

        <div class="field-row">
          <label class="field-label" for="set-silence">
            <span>Jeda Hening Eksekusi (Fase 2 STT)</span>
            <span class="tabular">${s.silence_timeout_s.toFixed(1)}s</span>
          </label>
          <input id="set-silence" class="field-input tabular" name="silence_timeout_s" type="number" min="1.0" max="4.0" step="0.1" value="${s.silence_timeout_s.toFixed(1)}" />
        </div>

        <div class="field-row">
          <label class="field-label" for="set-stt-model"><span>Model Faster-Whisper (Fase 2)</span></label>
          <select id="set-stt-model" class="field-select" name="stt_model">
            <option value="base" ${s.stt_model === "base" ? "selected" : ""}>base INT8 (direkomendasikan 200–400 MB)</option>
            <option value="small" ${s.stt_model === "small" ? "selected" : ""}>small INT8 (akurasi tinggi, RAM ~450 MB)</option>
          </select>
        </div>

        <div class="field-row">
          <label class="field-label" for="set-theme"><span>Tema Visual HUD</span></label>
          <select id="set-theme" class="field-select" name="theme_variant">
            <option value="ironman-holo" selected>Iron Man Holo (Obsidian Cyan)</option>
          </select>
        </div>
      </div>

      <div class="settings-grid">
        <label class="toggle-row" for="set-adaptive">
          <span>Adaptive Noise Floor Otomatis (Q20)</span>
          <input id="set-adaptive" name="adaptive_noise_floor" type="checkbox" ${s.adaptive_noise_floor ? "checked" : ""} />
        </label>
        <label class="toggle-row" for="set-loopback">
          <span>WASAPI Loopback Suppression (Q13)</span>
          <input id="set-loopback" name="loopback_suppression" type="checkbox" ${s.loopback_suppression ? "checked" : ""} />
        </label>
        <label class="toggle-row" for="set-autostart">
          <span>Auto-start di Windows System Tray (Q4)</span>
          <input id="set-autostart" name="autostart_windows" type="checkbox" ${s.autostart_windows ? "checked" : ""} />
        </label>
        <label class="toggle-row" for="set-tts-muted">
          <span>Bisukan Balasan Suara TTS Offline (Q27)</span>
          <input id="set-tts-muted" name="tts_muted" type="checkbox" ${s.tts_muted ? "checked" : ""} />
        </label>
        <label class="toggle-row" for="set-sfx">
          <span>Efek Suara Sci-Fi Subtle (Chime)</span>
          <input id="set-sfx" name="sfx_enabled" type="checkbox" ${s.sfx_enabled ? "checked" : ""} />
        </label>
        <label class="toggle-row" for="set-mic-muted">
          <span>Mute Deteksi Tepukan / Mikrofon</span>
          <input id="set-mic-muted" name="mic_muted" type="checkbox" ${s.mic_muted ? "checked" : ""} />
        </label>
      </div>

      <div class="toast-actions" style="justify-content:flex-end">
        <button id="btn-save-settings" class="btn btn-primary" type="submit">
          ${icon("check")}
          <span>Simpan Pengaturan</span>
        </button>
      </div>
    </form>
  `;
}
