import type { JarvisAppState } from "../state/store";
import { esc } from "../utils/html";
import { icon } from "./icons";

export function renderWorkersView(state: JarvisAppState, logQuery = ""): string {
  const q = logQuery.trim().toLowerCase();
  const filteredActions = q
    ? state.actions.filter(
        (a) =>
          a.command_text.toLowerCase().includes(q) ||
          a.status.toLowerCase().includes(q) ||
          (a.error_message ?? "").toLowerCase().includes(q),
      )
    : state.actions;
  const errors = state.actions.filter((a) => a.status === "error" || a.error_message);

  return `
    <div class="view-header">
      <div>
        <h1 class="view-title">Modular Workers &amp; Log Aksi</h1>
        <p class="view-subtitle">Isolasi proses per domain skill (8 worker + dispatcher): crash satu worker tidak menjatuhkan HUD atau daemon Rust.</p>
      </div>
      <div class="toast-actions">
        <button id="btn-workers-diag" class="btn btn-sm" type="button">
          ${icon("activity")}
          <span>Self-Diagnostics</span>
        </button>
        <button id="btn-refresh-workers" class="btn btn-primary btn-sm" type="button">
          ${icon("refresh")}
          <span>Refresh</span>
        </button>
      </div>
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
                      : w.state === "stopped"
                        ? "Standby"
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
      <h2 class="section-title">Riwayat Action Log &amp; Undo</h2>
      <div class="toast-actions">
        <label for="worker-log-search" class="sr-only">Cari action log</label>
        <input id="worker-log-search" class="field-input" style="height:30px;width:210px" type="search" placeholder="Cari log perintah..." value="${esc(logQuery)}" />
      </div>
    </div>

    <div class="table-wrap">
      <table class="hud-table">
        <thead>
          <tr>
            <th>Perintah</th>
            <th>Status</th>
            <th>Durasi</th>
            <th>Waktu</th>
            <th>Undo</th>
          </tr>
        </thead>
        <tbody>
          ${
            filteredActions.length === 0
              ? `<tr><td colspan="5" class="section-meta">Tidak ada log perintah yang cocok.</td></tr>`
              : filteredActions
                  .slice(0, 15)
                  .map((a) => {
                    let canUndo = false;
                    if (a.undo_state) {
                      try {
                        const parsed = JSON.parse(a.undo_state) as { undone?: boolean };
                        canUndo = !parsed.undone;
                      } catch {
                        canUndo = false;
                      }
                    }
                    return `
                      <tr>
                        <td>${esc(a.command_text)}</td>
                        <td><span class="status-dot ${a.status === "ok" ? "ok" : a.status === "error" ? "err" : "warn"}"></span> ${esc(a.status)}</td>
                        <td class="tabular">${a.duration_ms} ms</td>
                        <td class="tabular section-meta">${esc(a.created_at)}</td>
                        <td>
                          ${
                            canUndo
                              ? `<button class="btn btn-sm" type="button" data-action="undo-entry" data-action-id="${a.id}">${icon("undo")}<span>Undo</span></button>`
                              : `<span class="section-meta">—</span>`
                          }
                        </td>
                      </tr>
                    `;
                  })
                  .join("")
          }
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
            .slice(0, 6)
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
