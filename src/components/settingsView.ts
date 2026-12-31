import type { JarvisAppState } from "../state/store";
import { esc } from "../utils/html";
import { icon } from "./icons";

export interface OAuthProviderStatus {
  provider: string;
  connected?: boolean;
  expires_at?: string | null;
}

export function renderSettingsView(
  state: JarvisAppState,
  oauthProviders: OAuthProviderStatus[] = [],
): string {
  const s = state.settings;
  const focusMin = s.focus_pomodoro_min ?? 25;
  const breakMin = s.focus_break_min ?? 5;
  const clipboardPollMs = s.clipboard_poll_ms ?? 600;
  const tripleCmd = s.triple_clap_command ?? "screenshot";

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

        <div class="field-row">
          <label class="field-label" for="set-focus-min"><span>Durasi Pomodoro Fokus (menit)</span></label>
          <input id="set-focus-min" class="field-input tabular" name="focus_pomodoro_min" type="number" min="5" max="90" step="5" value="${focusMin}" />
        </div>

        <div class="field-row">
          <label class="field-label" for="set-break-min"><span>Durasi Istirahat Fokus (menit)</span></label>
          <input id="set-break-min" class="field-input tabular" name="focus_break_min" type="number" min="1" max="30" step="1" value="${breakMin}" />
        </div>

        <div class="field-row">
          <label class="field-label" for="set-triple-cmd"><span>Aksi Gestur Triple-Clap</span></label>
          <input id="set-triple-cmd" class="field-input tabular" name="triple_clap_command" type="text" value="${esc(tripleCmd)}" />
        </div>

        <div class="field-row">
          <label class="field-label" for="set-clip-poll"><span>Interval Poll Clipboard (ms)</span></label>
          <input id="set-clip-poll" class="field-input tabular" name="clipboard_poll_ms" type="number" min="250" max="5000" step="50" value="${clipboardPollMs}" />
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
        <label class="toggle-row" for="set-speaker-verify">
          <span>Verifikasi Sidik Suara Speaker ID (Fase 7)</span>
          <input id="set-speaker-verify" name="speaker_verify_enabled" type="checkbox" ${s.speaker_verify_enabled ? "checked" : ""} />
        </label>
        <label class="toggle-row" for="set-triple-clap">
          <span>Aktifkan Gestur Triple-Clap (Fase 7)</span>
          <input id="set-triple-clap" name="triple_clap_enabled" type="checkbox" ${s.triple_clap_enabled !== false ? "checked" : ""} />
        </label>
        <label class="toggle-row" for="set-proactive-rules">
          <span>Aturan Otomasi Proaktif (Fase 6)</span>
          <input id="set-proactive-rules" name="proactive_rules_enabled" type="checkbox" ${s.proactive_rules_enabled !== false ? "checked" : ""} />
        </label>
      </div>

      <div class="toast-actions" style="justify-content:flex-end">
        <button id="btn-save-settings" class="btn btn-primary" type="submit">
          ${icon("check")}
          <span>Simpan Pengaturan</span>
        </button>
      </div>
    </form>

    <section class="panel-surface">
      <div class="section-header">
        <h2 class="section-title">Status Koneksi OAuth2 Lokal (DPAPI Vault)</h2>
        <button id="btn-refresh-oauth" class="btn btn-sm" type="button">${icon("refresh")}<span>Cek Status</span></button>
      </div>
      ${
        oauthProviders.length === 0
          ? `<div class="section-meta">Belum ada token OAuth2 tersimpan di <code>oauth.vault</code> (Google Calendar, Google Docs, Spotify bersifat opsional).</div>`
          : `<div class="item-list">
              ${oauthProviders
                .map(
                  (p) => `
                  <div class="item-row">
                    <div class="item-row-main">
                      <span class="item-row-title">${esc(p.provider)}</span>
                      <span class="item-row-sub tabular">${p.expires_at ? `Kadaluarsa: ${esc(p.expires_at)}` : "Token lokal terenkripsi"}</span>
                    </div>
                    <span class="metric-cell"><span class="status-dot ${p.connected !== false ? "ok" : "warn"}"></span><strong>${p.connected !== false ? "Terhubung" : "Perlu Reconnect"}</strong></span>
                  </div>
                `,
                )
                .join("")}
            </div>`
      }
    </section>
  `;
}
