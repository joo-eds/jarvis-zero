import type { JarvisAppState } from "../state/store";
import { esc } from "../utils/html";
import { icon } from "./icons";

export function renderToastsAndConfirm(state: JarvisAppState): string {
  const confirmHtml = state.pendingConfirm
    ? `
      <div class="jarvis-toast warn" role="alertdialog" aria-label="Konfirmasi keamanan">
        <div class="toast-head">
          <span class="metric-cell" style="color:var(--status-warn)">
            ${icon("shield")}
            <span>Konfirmasi ${state.pendingConfirm.risk === "high" ? "Wajib (Risiko Tinggi)" : "Cepat (3s)"}</span>
          </span>
        </div>
        <div class="toast-body">${esc(state.pendingConfirm.summary)}</div>
        <div class="toast-actions">
          <button id="btn-confirm-yes" class="btn btn-primary btn-sm" type="button">
            ${icon("check")}
            <span class="tabular">${state.pendingConfirm.countdownSeconds !== null ? `Ya (${state.pendingConfirm.countdownSeconds}s)` : "Ya, Jalankan"}</span>
          </button>
          <button id="btn-confirm-cancel" class="btn btn-danger btn-sm" type="button">
            ${icon("close")}
            <span>Batal</span>
          </button>
        </div>
      </div>
    `
    : "";

  const toastHtml = state.toasts
    .map((t) => {
      const isReminder = t.kind === "reminder";
      const isError = t.kind === "error";
      return `
      <div class="jarvis-toast ${esc(t.kind)}" role="${isReminder ? "alert" : "status"}">
        <div class="toast-head">
          <span class="metric-cell">
            ${icon(isError ? "alert" : isReminder ? "bell" : t.kind === "ok" ? "check" : "arc")}
            <span>${esc(t.title)}</span>
          </span>
          <button class="btn btn-icon btn-ghost btn-sm" type="button" data-action="dismiss-toast" data-toast-id="${esc(t.id)}" aria-label="Tutup notifikasi">
            ${icon("close")}
          </button>
        </div>
        <div class="toast-body">${esc(t.message)}</div>
        ${
          isReminder && t.reminderId != null
            ? `
            <div class="toast-actions">
              <button class="btn btn-sm" type="button" data-action="reminder-snooze" data-reminder-id="${t.reminderId}" data-minutes="5" data-toast-id="${esc(t.id)}">Snooze 5m</button>
              <button class="btn btn-sm" type="button" data-action="reminder-snooze" data-reminder-id="${t.reminderId}" data-minutes="15" data-toast-id="${esc(t.id)}">15m</button>
              <button class="btn btn-sm" type="button" data-action="reminder-snooze" data-reminder-id="${t.reminderId}" data-minutes="60" data-toast-id="${esc(t.id)}">1j</button>
              <button class="btn btn-primary btn-sm" type="button" data-action="reminder-complete" data-reminder-id="${t.reminderId}" data-toast-id="${esc(t.id)}">${icon("check")}<span>Selesai</span></button>
              ${t.linkedPath ? `<button class="btn btn-sm" type="button" data-action="reminder-open" data-path="${esc(t.linkedPath)}">${icon("external")}<span>Buka</span></button>` : ""}
            </div>
          `
            : ""
        }
        ${
          isError
            ? `
            <div class="toast-actions">
              ${t.retryCommand ? `<button class="btn btn-primary btn-sm" type="button" data-action="retry-cmd" data-cmd="${esc(t.retryCommand)}" data-toast-id="${esc(t.id)}">${icon("refresh")}<span>Coba Lagi</span></button>` : ""}
              ${t.errorDetail ? `<button class="btn btn-sm" type="button" data-action="copy-error" data-err="${esc(t.errorDetail)}">${icon("copy")}<span>Copy Error</span></button>` : ""}
              <button class="btn btn-sm" type="button" data-action="goto-settings">${icon("settings")}<span>Settings</span></button>
            </div>
          `
            : ""
        }
      </div>
    `;
    })
    .join("");

  return `<div class="toast-layer">${confirmHtml}${toastHtml}</div>`;
}
