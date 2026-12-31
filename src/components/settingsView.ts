import type { JarvisAppState } from "../state/store";
import { esc } from "../utils/html";
import { icon } from "./icons";

export interface OAuthProviderStatus {
  provider: string;
  connected: boolean;
  email?: string | null;
}

export function renderSettingsView(
  state: JarvisAppState,
  oauthProviders: OAuthProviderStatus[] = [],
  advancedHtml = "",
): string {
  const s = state.settings;
  const preset = s.clap_sensitivity_preset ?? "balanced";

  return `
    <div>
      <h1 class="view-title">Pengaturan</h1>
      <p class="muted-text">Semua perubahan tersimpan otomatis secara lokal.</p>
    </div>

    <form id="settings-form" style="display:flex;flex-direction:column;gap:18px">
      <section class="glass-panel">
        <h2 class="section-title">Suara &amp; Pemicu</h2>

        <div class="two-col">
          <div class="field">
            <label class="field-label" for="set-stt-model">Model Suara Lokal (Faster-Whisper)</label>
            <select id="set-stt-model" name="stt_model" class="select">
              <option value="tiny"${s.stt_model === "tiny" ? " selected" : ""}>Tiny (Cepat &amp; Ringan · ~75 MB)</option>
              <option value="base"${s.stt_model === "base" ? " selected" : ""}>Base (Seimbang · ~145 MB)</option>
              <option value="small"${s.stt_model === "small" ? " selected" : ""}>Small (Rekomendasi ID/EN · ~465 MB)</option>
              <option value="medium"${s.stt_model === "medium" ? " selected" : ""}>Medium (Akurasi Maksimal · ~1.5 GB)</option>
            </select>
          </div>

          <div class="field">
            <label class="field-label" for="set-clap-preset">Sensitivitas Tepukan</label>
            <select id="set-clap-preset" name="clap_sensitivity_preset" class="select">
              <option value="relaxed"${preset === "relaxed" ? " selected" : ""}>Santai (terbaca lebih jauh &amp; pelan)</option>
              <option value="balanced"${preset === "balanced" ? " selected" : ""}>Seimbang (rekomendasi)</option>
              <option value="strict"${preset === "strict" ? " selected" : ""}>Ketat (tahan bising ruangan ramai)</option>
            </select>
          </div>
        </div>

        <div class="two-col">
          <div class="field">
            <label class="field-label" for="set-hotkey">Shortcut Keyboard</label>
            <input id="set-hotkey" name="fallback_hotkey" class="input" type="text" value="${esc(s.fallback_hotkey)}" />
          </div>
          <div class="field">
            <label class="field-label" for="set-silence">Jeda Sebelum Memproses Suara (detik)</label>
            <input id="set-silence" name="silence_timeout_s" class="input tabular" type="number" step="0.2" min="1.0" max="4.0" value="${s.silence_timeout_s}" />
          </div>
        </div>

        <label class="toggle-row">
          <span>Filter otomatis suara speaker laptop (musik / YouTube)</span>
          <input name="loopback_suppression" type="checkbox"${s.loopback_suppression ? " checked" : ""} />
        </label>
        <label class="toggle-row">
          <span>Wake Word lokal opsional ("Hey Jarvis")</span>
          <input name="wakeword_enabled" type="checkbox"${s.wakeword_enabled ? " checked" : ""} />
        </label>
        <label class="toggle-row">
          <span>Jalankan otomatis saat Windows menyala</span>
          <input name="autostart_windows" type="checkbox"${s.autostart_windows ? " checked" : ""} />
        </label>
        <label class="toggle-row">
          <span>Mute respons suara (hanya tampilkan teks ketikan)</span>
          <input name="tts_muted" type="checkbox"${s.tts_muted ? " checked" : ""} />
        </label>
      </section>

      <section class="glass-panel">
        <h2 class="section-title">Fokus &amp; Gestur Tambahan</h2>
        <div class="two-col">
          <div class="field">
            <label class="field-label" for="set-focus-min">Durasi Fokus Default (menit)</label>
            <input id="set-focus-min" name="focus_pomodoro_min" class="input tabular" type="number" min="5" max="120" value="${s.focus_pomodoro_min ?? 25}" />
          </div>
          <div class="field">
            <label class="field-label" for="set-triple-cmd">Aksi Tepuk 3x</label>
            <input id="set-triple-cmd" name="triple_clap_command" class="input" type="text" value="${esc(s.triple_clap_command ?? "screenshot")}" />
          </div>
        </div>
        <label class="toggle-row">
          <span>Aktifkan tepuk tangan 3x</span>
          <input name="triple_clap_enabled" type="checkbox"${s.triple_clap_enabled !== false ? " checked" : ""} />
        </label>
        <label class="toggle-row">
          <span>Aktifkan aturan otomatis latar belakang</span>
          <input name="proactive_rules_enabled" type="checkbox"${s.proactive_rules_enabled !== false ? " checked" : ""} />
        </label>
      </section>

      <div class="row-wrap">
        <button id="btn-save-settings" class="btn btn-primary" type="submit">${icon("check")}<span>Simpan Pengaturan</span></button>
        <button id="btn-reopen-onboarding" class="btn" type="button">${icon("download")}<span>Kelola Model Lokal</span></button>
      </div>
    </form>

    <details class="advanced-details">
      <summary>Advanced / Pengembang (Workers, DevTools, Speaker ID, OAuth)</summary>
      <div style="display:flex;flex-direction:column;gap:14px">
        <label class="toggle-row">
          <span>Aktifkan Mode Pengembang (tampilkan tombol uji simulasi di Trainer)</span>
          <input id="toggle-dev-mode" type="checkbox"${s.developer_mode ? " checked" : ""} />
        </label>

        ${
          oauthProviders.length
            ? `<div class="glass-panel">
                <h3 class="section-title" style="font-size:14.5px">Akun Terhubung (Opsional)</h3>
                <div class="step-block-list">${oauthProviders
                  .map(
                    (p) => `<div class="step-block" style="justify-content:space-between">
                      <span>${esc(p.provider)}</span>
                      <span class="muted-text">${p.connected ? esc(p.email || "Terhubung") : "Belum terhubung"}</span>
                    </div>`,
                  )
                  .join("")}</div>
              </div>`
            : ""
        }

        ${advancedHtml}
      </div>
    </details>
  `;
}
