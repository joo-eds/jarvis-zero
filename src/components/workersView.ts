import type { JarvisAppState } from "../state/store";
import { esc } from "../utils/html";
import { icon } from "./icons";

export function renderWorkersView(state: JarvisAppState): string {
  const errors = state.actions.filter((a) => a.status === "error" || a.error_message);

  return `
    <div class="view-header">
      <div>
        <h1 class="view-title">Modular Workers &amp; Diagnostik</h1>
        <p class="view-subtitle">Isolasi proses per domain skill: crash satu worker tidak menjatuhkan HUD atau daemon inti Rust.</p>
      </div>
      <button id="btn-refresh-workers" class="btn btn-sm" type="button">
        ${icon("refresh")}
        <span>Refresh Status</span>
      </button>
    </div>

    <div class="table-wrap">
      <table class="hud-table">
        <thead>
          <tr>
            <th>Worker</th>
            <th>Fase</th>
            <th>Status</th>
            <th>PID</th>
            <th>Uptime</th>
            <th>Restart</th>
            <th>Aksi</th>
          </tr>
        </thead>
        <tbody>
          ${state.workers
            .map((w) => {
              const dot =
                w.state === "running"
                  ? "ok"
                  : w.state === "planned"
                    ? "muted"
                    : w.state === "crashed"
                      ? "err"
                      : "warn";
              const label =
                w.state === "running"
                  ? "Aktif"
                  : w.state === "planned"
                    ? "Terjadwal"
                    : w.state === "crashed"
                      ? "Crash"
                      : w.state;
              return `
                <tr>
                  <td>
                    <div style="font-weight:600">${esc(w.name)}</div>
                    <div class="section-meta">${esc(w.description)}</div>
                  </td>
                  <td class="tabular">${esc(w.phase)}</td>
                  <td>
                    <span class="metric-cell"><span class="status-dot ${dot}"></span><strong>${esc(label)}</strong></span>
                  </td>
                  <td class="tabular">${w.pid ?? "—"}</td>
                  <td class="tabular">${w.state === "running" ? `${w.uptime_s}s` : "—"}</td>
                  <td class="tabular">${w.restart_count}</td>
                  <td>
                    ${
                      w.state === "planned"
                        ? `<span class="section-meta">Belum aktif</span>`
                        : `<button class="btn btn-sm" type="button" data-action="restart-worker" data-worker="${esc(w.name)}">${icon("refresh")}<span>Restart</span></button>`
                    }
                  </td>
                </tr>
              `;
            })
            .join("")}
        </tbody>
      </table>
    </div>

    <div class="section-header">
      <h2 class="section-title">Panel Error &amp; Self-Diagnostics</h2>
      <span class="section-meta tabular">${errors.length} insiden</span>
    </div>

    ${
      errors.length === 0
        ? `<div class="panel-surface"><span class="section-meta">Semua subsistem berjalan tanpa error tercatat.</span></div>`
        : errors
            .map(
              (err) => `
              <div class="diag-card">
                <div>
                  <div style="font-weight:600">${esc(err.command_text)}</div>
                  <div class="section-meta tabular">${esc(err.error_message ?? "Unknown error")}</div>
                </div>
                <div class="toast-actions">
                  <button class="btn btn-sm" type="button" data-action="copy-error" data-err="${esc(err.error_message ?? err.command_text)}">${icon("copy")}<span>Copy Error</span></button>
                  <button class="btn btn-sm" type="button" data-action="goto-settings">${icon("settings")}<span>Settings</span></button>
                </div>
              </div>
            `,
            )
            .join("")
    }
  `;
}
