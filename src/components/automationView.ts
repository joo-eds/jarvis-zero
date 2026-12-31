import type { JarvisAppState } from "../state/store";
import { esc } from "../utils/html";
import { icon } from "./icons";

export interface RoutineStepItem {
  type: string;
  value: string | number;
  label?: string;
}

export interface RoutineItem {
  id?: number | null;
  name: string;
  trigger_phrase: string;
  trigger_type?: string;
  icon?: string;
  description?: string;
  steps: RoutineStepItem[];
  enabled?: boolean;
  last_run_at?: string | null;
  last_run_summary?: string | null;
}

export interface AutomationRuleItem {
  id: number;
  name: string;
  trigger_type: string;
  trigger_config: Record<string, unknown>;
  action: Record<string, unknown>;
  cooldown_s: number;
  enabled: boolean;
  last_fired_at?: string | null;
}

export interface WorkspaceSnapshotItem {
  id?: number;
  name: string;
  apps: unknown[];
  urls: string[];
  created_at?: string;
}

export interface MacroItem {
  id: number;
  trigger_phrase: string;
  steps: string[];
  enabled: boolean;
}

export interface TaskItem {
  id: number;
  title: string;
  priority: string;
  status: string;
  due_at?: string | null;
}

export interface LiveTimerItem {
  id: number;
  label: string;
  duration_s: number;
  remaining_s: number;
  status: string;
}

export interface AutomationViewModel {
  presets: RoutineItem[];
  routines: RoutineItem[];
  workspaces: WorkspaceSnapshotItem[];
  rules: AutomationRuleItem[];
  macros: MacroItem[];
  tasks?: TaskItem[];
  activeTimers?: LiveTimerItem[];
  draftNatural?: string;
  draftName: string;
  draftTrigger: string;
  draftSteps: RoutineStepItem[];
}

function formatTimer(sec: number): string {
  const s = Math.max(0, Math.floor(sec));
  const m = Math.floor(s / 60);
  const rem = s % 60;
  return `${String(m).padStart(2, "0")}:${String(rem).padStart(2, "0")}`;
}

/**
 * Clean 1-level Automation view:
 * 1) Routines & Fokus (ready-to-use presets, saved routine cards, Focus Timer, Workspace 1-click, simple block builder & natural sentence creator)
 * 2) Aturan Otomatis (simple human trigger cards)
 * ZERO 4 sub-tabs, ZERO JSON/DAG raw inputs!
 */
export function renderAutomationView(
  state: JarvisAppState,
  vm: AutomationViewModel,
): string {
  const focus = state.focusState;
  const defaultFocusMin = state.settings.focus_pomodoro_min ?? 25;
  const remainingS = focus?.remaining_s ?? defaultFocusMin * 60;
  const plannedS = focus?.planned_s ?? defaultFocusMin * 60;
  const pct = plannedS > 0 ? Math.max(0, Math.min(100, Math.round(((plannedS - remainingS) / plannedS) * 100))) : 0;

  const draftSteps = vm.draftSteps.length
    ? vm.draftSteps
    : [{ type: "open_app", value: "vscode", label: "Buka VS Code" }];

  return `
    <div>
      <h1 class="view-title">Routines &amp; Automation</h1>
      <p class="muted-text">Satukan beberapa aksi dalam satu ucapan atau jadwal sederhana tanpa pengaturan rumit.</p>
    </div>

    <!-- Section 1: Routines & Fokus -->
    <section class="glass-panel" aria-label="Routines dan Fokus">
      <div class="section-heading">
        <h2 class="section-title">Routines &amp; Resep Cepat</h2>
        <span class="muted-text tabular">${vm.routines.length} tersimpan</span>
      </div>

      <div class="routine-grid">
        ${vm.presets
          .map(
            (p) => `
            <article class="routine-card">
              <div class="section-heading">
                <strong>${esc(p.name)}</strong>
                <span class="muted-text" style="font-size:11.5px">"${esc(p.trigger_phrase)}"</span>
              </div>
              <p class="muted-text" style="font-size:12.5px">${esc(p.description ?? p.steps.map((s) => s.label || s.value).join(" · "))}</p>
              <div class="row-wrap" style="margin-top:auto">
                <button
                  class="btn btn-primary btn-sm"
                  type="button"
                  data-action="run-preset-routine"
                  data-name="${esc(p.name)}"
                >
                  ${icon("play")}
                  <span>Aktifkan</span>
                </button>
              </div>
            </article>
          `,
          )
          .join("")}
      </div>

      ${
        vm.routines.length
          ? `
          <div class="routine-grid" style="margin-top:6px">
            ${vm.routines
              .map(
                (r) => `
                <article class="routine-card">
                  <div class="section-heading">
                    <strong>${esc(r.name)}</strong>
                    <label class="toggle-row" style="padding:0">
                      <input
                        type="checkbox"
                        ${r.enabled !== false ? "checked" : ""}
                        data-action="toggle-routine"
                        data-routine-id="${r.id ?? ""}"
                        aria-label="Aktifkan ${esc(r.name)}"
                      />
                    </label>
                  </div>
                  <div class="muted-text" style="font-size:12px">Ucapkan: "${esc(r.trigger_phrase)}"</div>
                  <div class="muted-text" style="font-size:12px">${r.steps.map((s) => esc(s.label || String(s.value))).join(" → ")}</div>
                  ${r.last_run_summary ? `<div class="muted-text" style="font-size:11.5px;color:var(--accent)">${esc(r.last_run_summary)}</div>` : ""}
                  <div class="row-wrap" style="margin-top:auto">
                    <button class="btn btn-sm" type="button" data-action="run-saved-routine" data-routine-id="${r.id ?? ""}">${icon("play")}<span>Uji Coba</span></button>
                    <button class="btn btn-ghost btn-sm" type="button" data-action="delete-routine" data-routine-id="${r.id ?? ""}">${icon("trash")}<span>Hapus</span></button>
                  </div>
                </article>
              `,
              )
              .join("")}
          </div>
        `
          : ""
      }
    </section>

    <!-- Focus Timer & Workspace Snapshot (Side by Side) -->
    <div class="two-col">
      <section class="glass-panel" aria-label="Focus Timer">
        <div class="section-heading">
          <h2 class="section-title">Mode Fokus (Pomodoro)</h2>
          <span class="muted-text tabular">${esc(focus?.state ?? "idle")}</span>
        </div>
        <div class="info-orb-big tabular" data-live-focus-clock>${formatTimer(remainingS)}</div>
        <div class="progress-track"><div class="progress-fill" style="width:${pct}%"></div></div>
        <p class="muted-text">Otomatis menahan notifikasi non-kritis saat sedang fokus.</p>
        <div class="row-wrap">
          ${
            !focus || focus.state === "idle"
              ? `<button id="btn-focus-start" class="btn btn-primary btn-sm" type="button">${icon("play")}<span>Mulai ${defaultFocusMin} Menit</span></button>`
              : focus.paused
                ? `<button id="btn-focus-resume" class="btn btn-primary btn-sm" type="button">${icon("play")}<span>Lanjutkan</span></button>`
                : `<button id="btn-focus-pause" class="btn btn-sm" type="button">${icon("pause")}<span>Jeda</span></button>`
          }
          ${
            focus && focus.state !== "idle"
              ? `<button id="btn-focus-stop" class="btn btn-danger btn-sm" type="button">${icon("stop")}<span>Selesai</span></button>`
              : ""
          }
        </div>
      </section>

      <section class="glass-panel" aria-label="Workspace Snapshot">
        <h2 class="section-title">Simpan Ruang Kerja</h2>
        <p class="muted-text">Simpan susunan aplikasi aktif lalu pulihkan dengan satu klik.</p>
        <form id="ws-capture-form" style="display:flex;flex-direction:column;gap:10px">
          <input id="inp-ws-name" name="name" class="input" type="text" placeholder="Nama, mis. Proyek Skripsi" required />
          <button class="btn btn-primary btn-sm" type="submit">${icon("layers")}<span>Simpan Snapshot Sekarang</span></button>
        </form>
        ${
          vm.workspaces.length
            ? `<div class="step-block-list">${vm.workspaces
                .slice(0, 4)
                .map(
                  (ws) => `
                  <div class="step-block" style="justify-content:space-between">
                    <span style="font-size:13px">${esc(ws.name)}</span>
                    <button class="btn btn-sm" type="button" data-action="restore-ws" data-name="${esc(ws.name)}">Pulihkan</button>
                  </div>
                `,
                )
                .join("")}</div>`
            : ""
        }
      </section>
    </div>

    <!-- Section 1.5: Daftar Tugas (Tasks) & Timer Aktif -->
    <div class="two-col">
      <section class="glass-panel" aria-label="Daftar Tugas">
        <div class="section-heading">
          <h2 class="section-title">Daftar Tugas</h2>
          <span class="muted-text tabular">${(vm.tasks ?? []).filter((t) => t.status === "todo").length} aktif</span>
        </div>
        <form id="task-quick-form" style="display:flex;gap:8px">
          <input id="inp-task-title" class="input" type="text" placeholder="Tambah tugas baru..." required />
          <button class="btn btn-primary btn-sm" type="submit">${icon("plus")}<span>Tambah</span></button>
        </form>
        <div class="step-block-list">
          ${
            (vm.tasks ?? []).length
              ? (vm.tasks ?? [])
                  .slice(0, 12)
                  .map(
                    (t) => `
                    <div class="task-row${t.status === "done" ? " done" : ""}">
                      <label style="display:flex;align-items:center;gap:9px;flex:1;min-width:0;cursor:pointer">
                        <input type="checkbox" ${t.status === "done" ? "checked" : ""} data-action="toggle-task" data-task-id="${t.id}" />
                        <span class="task-title" style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(t.title)}</span>
                      </label>
                      <span class="task-prio ${esc(t.priority)}">${esc(t.priority)}</span>
                      <button class="btn btn-ghost btn-sm" type="button" data-action="delete-task" data-task-id="${t.id}" aria-label="Hapus tugas">${icon("trash")}</button>
                    </div>
                  `,
                  )
                  .join("")
              : `<p class="muted-text">Belum ada tugas. Tambahkan di atas atau ucapkan "tambah tugas...".</p>`
          }
        </div>
      </section>

      <section class="glass-panel" aria-label="Timer Aktif">
        <div class="section-heading">
          <h2 class="section-title">Timer Aktif</h2>
          <span class="muted-text tabular">${(vm.activeTimers ?? []).length} berjalan</span>
        </div>
        <form id="timer-quick-form" style="display:flex;gap:8px">
          <input id="inp-timer-mins" class="input tabular" type="number" min="1" max="240" value="5" style="max-width:96px" />
          <button class="btn btn-primary btn-sm" type="submit">${icon("clock")}<span>Mulai Timer (mnt)</span></button>
        </form>
        <div class="step-block-list">
          ${
            (vm.activeTimers ?? []).length
              ? (vm.activeTimers ?? [])
                  .map(
                    (tm) => `
                    <div class="task-row">
                      <span>${esc(tm.label)}</span>
                      <div class="row-wrap">
                        <span class="hud-chip-clock" data-live-timer-id="${tm.id}">${formatTimer(tm.remaining_s)}</span>
                        <button class="btn btn-ghost btn-sm" type="button" data-action="cancel-live-timer" data-timer-id="${tm.id}">${icon("close")}</button>
                      </div>
                    </div>
                  `,
                  )
                  .join("")
              : `<p class="muted-text">Tidak ada timer berjalan.</p>`
          }
        </div>
      </section>
    </div>

    <!-- Natural Sentence Routine Creator + Vertical Block Builder -->
    <section class="glass-panel" aria-label="Buat Routine Baru">
      <h2 class="section-title">Buat Routine Baru</h2>
      <form id="routine-natural-form" style="display:flex;gap:8px;flex-wrap:wrap">
        <input
          id="inp-routine-natural"
          class="input"
          style="flex:1;min-width:220px"
          type="text"
          value="${esc(vm.draftNatural ?? "")}"
          placeholder="Contoh: kalau aku bilang mode ngoding, buka vscode terus atur volume 30 lalu mulai fokus 45 menit"
        />
        <button class="btn btn-primary btn-sm" type="submit">${icon("sparkles")}<span>Susun Otomatis</span></button>
      </form>

      <form id="routine-builder-form" style="display:flex;flex-direction:column;gap:12px;margin-top:6px">
        <div class="two-col">
          <div class="field">
            <label class="field-label" for="inp-routine-name">Nama Routine</label>
            <input id="inp-routine-name" class="input" type="text" value="${esc(vm.draftName)}" placeholder="mis. Mode Ngoding" required />
          </div>
          <div class="field">
            <label class="field-label" for="inp-routine-trigger">Ucapan Pemicu</label>
            <input id="inp-routine-trigger" class="input" type="text" value="${esc(vm.draftTrigger)}" placeholder="mis. mode ngoding" required />
          </div>
        </div>

        <div class="field">
          <span class="field-label">Urutan Langkah</span>
          <div id="routine-steps-list" class="step-block-list">
            ${draftSteps
              .map(
                (st, i) => `
                <div class="step-block" data-step-index="${i}">
                  <span class="muted-text tabular" style="width:18px">${i + 1}.</span>
                  <select class="select" data-step-field="type" data-step-index="${i}" style="max-width:170px">
                    <option value="open_app"${st.type === "open_app" ? " selected" : ""}>Buka Aplikasi</option>
                    <option value="set_volume"${st.type === "set_volume" ? " selected" : ""}>Atur Volume (%)</option>
                    <option value="start_focus"${st.type === "start_focus" ? " selected" : ""}>Mulai Fokus (mnt)</option>
                    <option value="open_url"${st.type === "open_url" ? " selected" : ""}>Buka Link Web</option>
                    <option value="create_note"${st.type === "create_note" ? " selected" : ""}>Buat Catatan</option>
                    <option value="notify"${st.type === "notify" ? " selected" : ""}>Tampilkan Pesan</option>
                  </select>
                  <input class="input" data-step-field="value" data-step-index="${i}" type="text" value="${esc(String(st.value ?? ""))}" placeholder="Nilai langkah..." />
                  <button class="btn btn-ghost btn-icon btn-sm" type="button" data-action="remove-draft-step" data-step-index="${i}" aria-label="Hapus langkah">${icon("close")}</button>
                </div>
              `,
              )
              .join("")}
          </div>
        </div>

        <div class="row-wrap">
          <button id="btn-add-routine-step" class="btn btn-sm" type="button">${icon("plus")}<span>Tambah Langkah</span></button>
          <button class="btn btn-primary btn-sm" type="submit">${icon("check")}<span>Simpan Routine</span></button>
        </div>
      </form>
    </section>

    <!-- Section 2: Aturan Otomatis (Simple Triggers) -->
    <section class="glass-panel" aria-label="Aturan Otomatis">
      <div class="section-heading">
        <h2 class="section-title">Aturan Otomatis</h2>
        <span class="muted-text">Pemicu jadwal, baterai, atau clipboard</span>
      </div>
      <form id="rule-simple-form" class="two-col">
        <input id="inp-rule-name" name="name" class="input" type="text" placeholder="Nama aturan, mis. Pengingat Charger" required />
        <select id="inp-rule-type" name="trigger_type" class="select">
          <option value="battery_lt">Saat baterai di bawah (%)</option>
          <option value="schedule_cron">Setiap hari jam tertentu</option>
          <option value="clipboard_regex">Saat menyalin teks/link</option>
          <option value="active_window">Saat membuka aplikasi</option>
        </select>
        <input id="inp-rule-threshold" name="threshold" class="input" type="text" placeholder="mis. 20 atau 09:00" value="20" />
        <div style="display:flex;gap:8px">
          <input id="inp-rule-msg" name="action_msg" class="input" type="text" placeholder="Pesan atau aksi..." required />
          <button class="btn btn-primary btn-sm" type="submit">Simpan</button>
        </div>
      </form>
      ${
        vm.rules.length
          ? `<div class="step-block-list">${vm.rules
              .map(
                (rule) => `
                <div class="step-block" style="justify-content:space-between">
                  <div>
                    <strong style="font-size:13.5px">${esc(rule.name)}</strong>
                    <div class="muted-text" style="font-size:12px">${esc(rule.trigger_type)}</div>
                  </div>
                  <div class="row-wrap">
                    <button class="btn btn-sm" type="button" data-action="toggle-rule" data-rule-id="${rule.id}" data-enabled="${rule.enabled ? "0" : "1"}">${rule.enabled ? "Aktif" : "Mati"}</button>
                    <button class="btn btn-ghost btn-sm" type="button" data-action="delete-rule" data-rule-id="${rule.id}">${icon("trash")}</button>
                  </div>
                </div>
              `,
              )
              .join("")}</div>`
          : `<p class="muted-text">Belum ada aturan otomatis aktif.</p>`
      }
    </section>
  `;
}
