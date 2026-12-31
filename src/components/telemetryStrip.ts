import type { JarvisAppState } from "../state/store";
import { esc } from "../utils/html";
import { icon } from "./icons";

export function renderTelemetryStrip(state: JarvisAppState, nowClock: string): string {
  const t = state.telemetry;
  const cpu = t ? `${t.cpu_percent.toFixed(0)}%` : "—";
  const ram = t ? `${(t.ram_used_mb / 1024).toFixed(1)}/${(t.ram_total_mb / 1024).toFixed(0)}G` : "—";
  const jarvisRam = t ? `${t.jarvis_ram_mb.toFixed(0)} MB` : "—";
  const gpu = t?.gpu_percent != null ? `${t.gpu_percent.toFixed(0)}%` : "N/A";
  const tempBat = [
    t?.temp_celsius != null ? `${t.temp_celsius.toFixed(0)}°C` : null,
    t?.battery_percent != null ? `${t.battery_percent.toFixed(0)}%` : null,
  ]
    .filter(Boolean)
    .join(" · ");
  const net = t ? `↓${t.net_rx_kbps.toFixed(0)} ↑${t.net_tx_kbps.toFixed(0)} KB/s` : "—";

  const activeWorkers = state.workers.filter((w) => w.state === "running").length;
  const dotClass = state.settings.mic_muted
    ? "muted"
    : state.hudState === "listening"
      ? "listening"
      : state.bridgeMode === "offline"
        ? "err"
        : "ok";

  return `
    <header class="telemetry-bar" data-tauri-drag-region>
      <div class="brand-mark">
        ${icon("arc")}
        <div>
          <div class="brand-name">JARVIS Zero</div>
          <div class="brand-mode">${esc(state.bridgeMode === "tauri" ? "DESKTOP" : state.bridgeMode === "dev-bridge" ? "LIVE BRIDGE" : "OFFLINE")} · ZERO-LLM</div>
        </div>
      </div>

      <div class="telemetry-metrics tabular" aria-label="Telemetri sistem langsung">
        <span class="metric-cell" title="Status daemon & mikrofon">
          <span class="status-dot ${dotClass}"></span>
          <strong>${state.settings.mic_muted ? "Mute" : activeWorkers > 0 ? `${activeWorkers} Worker` : "Idle"}</strong>
        </span>
        <span class="metric-cell">CPU <strong>${esc(cpu)}</strong></span>
        <span class="metric-cell">RAM <strong>${esc(ram)}</strong></span>
        <span class="metric-cell" title="Penggunaan memori Jarvis + worker">Jarvis <strong>${esc(jarvisRam)}</strong></span>
        <span class="metric-cell" title="GPU sensor opsional (NVML/PDH di Windows)">GPU <strong>${esc(gpu)}</strong></span>
        ${tempBat ? `<span class="metric-cell">Temp/Bat <strong>${esc(tempBat)}</strong></span>` : ""}
        <span class="metric-cell">Net <strong>${esc(net)}</strong></span>
      </div>

      <div class="telemetry-controls">
        <span class="clock-readout tabular">${esc(nowClock)}</span>
        <button
          id="btn-toggle-mute"
          class="btn btn-icon btn-ghost"
          type="button"
          aria-label="${state.settings.mic_muted ? "Aktifkan mikrofon" : "Bisukan mikrofon"}"
          title="${state.settings.mic_muted ? "Unmute mic" : "Mute mic"}"
        >
          ${icon(state.settings.mic_muted ? "micOff" : "mic")}
        </button>
        <button
          id="btn-close-hud"
          class="btn btn-icon btn-ghost"
          type="button"
          aria-label="Sembunyikan HUD ke System Tray"
          title="Sembunyikan ke System Tray (tutup)"
        >
          ${icon("close")}
        </button>
      </div>
    </header>
  `;
}
