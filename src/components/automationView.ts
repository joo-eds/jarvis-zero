import type { AutomationSubTab, JarvisAppState } from "../state/store";
import { esc } from "../utils/html";
import { icon } from "./icons";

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

export interface DagWorkflowItem {
  id: number;
  name: string;
  trigger_phrase: string;
  nodes: Array<Record<string, unknown>>;
  edges: Array<Record<string, unknown>>;
  enabled: boolean;
}

export interface DagRunItem {
  id: number;
  workflow_id: number;
  status: string;
  trace: Array<Record<string, unknown>>;
  started_at: string;
  finished_at?: string;
}

export interface AutomationViewModel {
  workspaces: WorkspaceSnapshotItem[];
  rules: AutomationRuleItem[];
  macros: MacroItem[];
  workflows: DagWorkflowItem[];
  runs: DagRunItem[];
  lastTrace: DagRunItem | null;
}

function formatTimer(sec: number): string {
  const s = Math.max(0, Math.floor(sec));
  const m = Math.floor(s / 60);
  const rem = s % 60;
  return `${String(m).padStart(2, "0")}:${String(rem).padStart(2, "0")}`;
}

export function renderAutomationView(
  state: JarvisAppState,
  vm: AutomationViewModel,
): string {
  const sub = state.activeSubTabs.automation;
  const subTabs: Array<{ id: AutomationSubTab; label: string; ic: Parameters<typeof icon>[0] }> = [
    { id: "focus", label: "Focus & Pomodoro", ic: "clock" },
    { id: "workspaces", label: "Workspaces", ic: "layers" },
    { id: "rules", label: "Rules & Macros", ic: "zap" },
    { id: "dag", label: "DAG Flows", ic: "git" },
  ];

  const focus = state.focusState;
  const defaultFocusMin = state.settings.focus_pomodoro_min ?? 25;
  const defaultBreakMin = state.settings.focus_break_min ?? 5;
  const remainingS = focus?.remaining_s ?? defaultFocusMin * 60;
  const plannedS = focus?.planned_s ?? defaultFocusMin * 60;
  const pct = plannedS > 0 ? Math.max(0, Math.min(100, Math.round(((plannedS - remainingS) / plannedS) * 100))) : 0;

  let bodyHtml = "";

  if (sub === "focus") {
    bodyHtml = `
      <div class="split-grid">
        <section class="panel-surface" aria-label="Timer Pomodoro">
          <div class="section-header">
            <h2 class="section-title">Focus Shield &amp; Pomodoro</h2>
            <span class="section-meta tabular">${esc(focus?.state ?? "idle")} · ${esc(focus?.mode ?? "focus")}</span>
          </div>
          <div class="pomodoro-clock tabular">${formatTimer(remainingS)}</div>
          <div class="meter-track"><div class="meter-fill" style="width:${pct}%"></div></div>
          <div class="gauge-row">
            <div class="kpi-readout">
              <div class="kpi-value tabular" style="font-size:20px">${focus?.distractions ?? 0}</div>
              <div class="kpi-label">Gangguan Dicegat</div>
            </div>
            <div class="kpi-readout">
              <div class="kpi-value tabular" style="font-size:20px">${focus?.shield_enabled !== false ? "Aktif" : "Nonaktif"}</div>
              <div class="kpi-label">Shield Notifikasi</div>
            </div>
          </div>
          <div class="toast-actions">
            ${
              !focus || focus.state === "idle"
                ? `<button id="btn-focus-start" class="btn btn-primary btn-sm" type="button">${icon("play")}<span>Mulai Fokus</span></button>`
                : focus.paused
                  ? `<button id="btn-focus-resume" class="btn btn-primary btn-sm" type="button">${icon("play")}<span>Lanjutkan</span></button>`
                  : `<button id="btn-focus-pause" class="btn btn-sm" type="button">${icon("pause")}<span>Jeda</span></button>`
            }
            ${
              focus && focus.state !== "idle"
                ? `<button id="btn-focus-stop" class="btn btn-danger btn-sm" type="button">${icon("stop")}<span>Selesai</span></button>`
                : ""
            }
            <button id="btn-focus-refresh" class="btn btn-sm btn-ghost" type="button">${icon("refresh")}<span>Sync</span></button>
          </div>
        </section>

        <section class="panel-surface" aria-label="Konfigurasi sesi fokus">
          <h2 class="section-title">Konfigurasi Sesi Baru</h2>
          <form id="focus-config-form" class="item-list">
            <div class="field-row">
              <label class="field-label" for="inp-focus-min"><span>Durasi Fokus (menit)</span></label>
              <input id="inp-focus-min" name="focus_min" class="field-input tabular" type="number" min="1" max="120" value="${defaultFocusMin}" />
            </div>
            <div class="field-row">
              <label class="field-label" for="inp-break-min"><span>Durasi Istirahat (menit)</span></label>
              <input id="inp-break-min" name="break_min" class="field-input tabular" type="number" min="1" max="45" value="${defaultBreakMin}" />
            </div>
            <label class="toggle-row" for="inp-focus-shield">
              <span>Aktifkan Focus Shield (tahan toast non-kritis)</span>
              <input id="inp-focus-shield" name="shield_enabled" type="checkbox" checked />
            </label>
            <button class="btn btn-primary btn-sm" type="submit">${icon("play")}<span>Mulai Dengan Konfigurasi Ini</span></button>
          </form>
        </section>
      </div>
    `;
  } else if (sub === "workspaces") {
    bodyHtml = `
      <div class="split-grid">
        <section class="panel-surface" aria-label="Simpan snapshot workspace">
          <h2 class="section-title">Tangkap Workspace Snapshot</h2>
          <form id="ws-capture-form" class="item-list">
            <div class="field-row">
              <label class="field-label" for="inp-ws-name"><span>Nama Workspace</span></label>
              <input id="inp-ws-name" name="name" class="field-input" type="text" placeholder="mis. Skripsi, Coding, Riset" required />
            </div>
            <div class="field-row">
              <label class="field-label" for="inp-ws-urls"><span>URL Tambahan (opsional, pisah koma)</span></label>
              <input id="inp-ws-urls" name="urls" class="field-input" type="text" placeholder="https://localhost:5173, https://docs.rs" />
            </div>
            <button class="btn btn-primary btn-sm" type="submit">${icon("layers")}<span>Capture Snapshot Sekarang</span></button>
          </form>
        </section>

        <section class="panel-surface" aria-label="Daftar workspace tersimpan">
          <div class="section-header">
            <h2 class="section-title">Snapshot Tersimpan</h2>
            <span class="section-meta tabular">${vm.workspaces.length} snapshot</span>
          </div>
          <div class="item-list">
            ${
              vm.workspaces.length === 0
                ? `<div class="section-meta">Belum ada workspace snapshot tersimpan.</div>`
                : vm.workspaces
                    .map(
                      (ws) => `
                      <div class="item-row">
                        <div class="item-row-main">
                          <div class="item-row-title">${esc(ws.name)}</div>
                          <div class="item-row-sub tabular">${ws.apps?.length ?? 0} app · ${ws.urls?.length ?? 0} URL</div>
                        </div>
                        <div class="toast-actions">
                          <button class="btn btn-primary btn-sm" type="button" data-action="ws-restore" data-ws-name="${esc(ws.name)}">${icon("play")}<span>Restore</span></button>
                          <button class="btn btn-danger btn-sm" type="button" data-action="ws-delete" data-ws-name="${esc(ws.name)}" aria-label="Hapus ${esc(ws.name)}">${icon("trash")}</button>
                        </div>
                      </div>
                    `,
                    )
                    .join("")
            }
          </div>
        </section>
      </div>
    `;
  } else if (sub === "rules") {
    bodyHtml = `
      <div class="split-grid">
        <section class="panel-surface" aria-label="Aturan proaktif">
          <div class="section-header">
            <h2 class="section-title">Proactive Trigger Rules</h2>
            <span class="section-meta tabular">${vm.rules.length} aturan</span>
          </div>
          <form id="rule-create-form" class="item-list">
            <div class="field-row">
              <label class="field-label" for="inp-rule-name"><span>Nama Aturan</span></label>
              <input id="inp-rule-name" name="name" class="field-input" type="text" placeholder="Alert CPU Tinggi" required />
            </div>
            <div class="settings-grid">
              <div class="field-row">
                <label class="field-label" for="inp-rule-type"><span>Tipe Trigger</span></label>
                <select id="inp-rule-type" name="trigger_type" class="field-select">
                  <option value="cpu_gt">CPU &gt; %</option>
                  <option value="ram_gt">RAM &gt; %</option>
                  <option value="battery_lt">Battery &lt; %</option>
                  <option value="active_window">Active Window</option>
                  <option value="idle_s">Idle Detik</option>
                </select>
              </div>
              <div class="field-row">
                <label class="field-label" for="inp-rule-val"><span>Ambang / Pola</span></label>
                <input id="inp-rule-val" name="threshold" class="field-input tabular" type="text" value="85" required />
              </div>
            </div>
            <div class="field-row">
              <label class="field-label" for="inp-rule-msg"><span>Pesan / Perintah Aksi</span></label>
              <input id="inp-rule-msg" name="action_msg" class="field-input" type="text" placeholder="CPU melebihi batas" required />
            </div>
            <button class="btn btn-primary btn-sm" type="submit">${icon("zap")}<span>Tambah Rule</span></button>
          </form>

          <div class="item-list">
            ${vm.rules
              .map(
                (r) => `
                <div class="item-row">
                  <div class="item-row-main">
                    <div class="item-row-title">${esc(r.name)}</div>
                    <div class="item-row-sub tabular">${esc(r.trigger_type)} · cooldown ${r.cooldown_s}s</div>
                  </div>
                  <div class="toast-actions">
                    <button class="btn btn-sm ${r.enabled ? "btn-primary" : ""}" type="button" data-action="rule-toggle" data-rule-id="${r.id}" data-enabled="${r.enabled ? "1" : "0"}">
                      <span>${r.enabled ? "Aktif" : "Nonaktif"}</span>
                    </button>
                    <button class="btn btn-danger btn-sm" type="button" data-action="rule-delete" data-rule-id="${r.id}" aria-label="Hapus rule ${esc(r.name)}">${icon("trash")}</button>
                  </div>
                </div>
              `,
              )
              .join("")}
          </div>
        </section>

        <section class="panel-surface" aria-label="Macro routines">
          <div class="section-header">
            <h2 class="section-title">Macro Routines</h2>
            <span class="section-meta tabular">${vm.macros.length} macro</span>
          </div>
          <form id="macro-create-form" class="item-list">
            <div class="field-row">
              <label class="field-label" for="inp-macro-phrase"><span>Frasa Pemicu</span></label>
              <input id="inp-macro-phrase" name="trigger_phrase" class="field-input" type="text" placeholder="mode kerja" required />
            </div>
            <div class="field-row">
              <label class="field-label" for="inp-macro-steps"><span>Langkah Perintah (1 per baris)</span></label>
              <textarea id="inp-macro-steps" name="steps" class="field-textarea" placeholder="volume 35&#10;buka workspace coding"></textarea>
            </div>
            <button class="btn btn-primary btn-sm" type="submit">${icon("play")}<span>Simpan Macro</span></button>
          </form>

          <div class="item-list">
            ${vm.macros
              .map(
                (m) => `
                <div class="item-row">
                  <div class="item-row-main">
                    <div class="item-row-title">${esc(m.trigger_phrase)}</div>
                    <div class="item-row-sub tabular">${m.steps.length} langkah</div>
                  </div>
                  <div class="toast-actions">
                    <button class="btn btn-sm" type="button" data-action="macro-run" data-phrase="${esc(m.trigger_phrase)}">${icon("play")}<span>Run</span></button>
                    <button class="btn btn-danger btn-sm" type="button" data-action="macro-delete" data-macro-id="${m.id}" aria-label="Hapus macro ${esc(m.trigger_phrase)}">${icon("trash")}</button>
                  </div>
                </div>
              `,
              )
              .join("")}
          </div>
        </section>
      </div>
    `;
  } else {
    bodyHtml = `
      <div class="split-grid">
        <section class="panel-surface" aria-label="Builder alur DAG">
          <div class="section-header">
            <h2 class="section-title">Visual DAG Workflow Builder</h2>
            <span class="section-meta tabular">${vm.workflows.length} workflow</span>
          </div>
          <form id="dag-save-form" class="item-list">
            <div class="field-row">
              <label class="field-label" for="inp-dag-name"><span>Nama Workflow</span></label>
              <input id="inp-dag-name" name="name" class="field-input" type="text" placeholder="Ringkas Pagi" required />
            </div>
            <div class="field-row">
              <label class="field-label" for="inp-dag-nodes"><span>Nodes JSON (command / condition / delay / notify)</span></label>
              <textarea id="inp-dag-nodes" name="nodes_json" class="field-textarea">[
  {"id": "n1", "type": "set_var", "key": "mode", "value": "fokus"},
  {"id": "n2", "type": "notify", "message": "DAG aktif: {{vars.mode}}"}
]</textarea>
            </div>
            <div class="field-row">
              <label class="field-label" for="inp-dag-edges"><span>Edges JSON</span></label>
              <textarea id="inp-dag-edges" name="edges_json" class="field-textarea" style="min-height:54px">[{"source": "n1", "target": "n2"}]</textarea>
            </div>
            <button class="btn btn-primary btn-sm" type="submit">${icon("check")}<span>Validasi &amp; Simpan DAG</span></button>
          </form>
        </section>

        <section class="panel-surface" aria-label="Daftar workflow dan trace eksekusi">
          <div class="section-header">
            <h2 class="section-title">Workflows &amp; Trace Eksekusi</h2>
            <span class="section-meta tabular">${vm.runs.length} run</span>
          </div>
          <div class="item-list">
            ${
              vm.workflows.length === 0
                ? `<div class="section-meta">Belum ada DAG workflow tersimpan.</div>`
                : vm.workflows
                    .map(
                      (wf) => `
                      <div class="item-row">
                        <div class="item-row-main">
                          <div class="item-row-title">${esc(wf.name)}</div>
                          <div class="item-row-sub tabular">${wf.nodes.length} node · ${wf.edges.length} edge</div>
                        </div>
                        <button class="btn btn-primary btn-sm" type="button" data-action="dag-run" data-wf-id="${wf.id}">${icon("play")}<span>Jalankan</span></button>
                      </div>
                    `,
                    )
                    .join("")
            }
          </div>

          ${
            vm.lastTrace
              ? `
              <div class="section-header">
                <span class="section-title">Trace Terakhir (${esc(vm.lastTrace.status)})</span>
              </div>
              <pre class="code-block">${esc(JSON.stringify(vm.lastTrace.trace, null, 2))}</pre>
            `
              : ""
          }
        </section>
      </div>
    `;
  }

  return `
    <div class="view-header">
      <div>
        <h1 class="view-title">Automation &amp; Focus Studio</h1>
        <p class="view-subtitle">Pomodoro Focus Shield, Workspace Snapshots, Trigger Rules, Macro, dan DAG Workflows lokal.</p>
      </div>
    </div>

    <div class="subtab-bar" role="tablist" aria-label="Sub-menu automasi">
      ${subTabs
        .map(
          (t) => `
          <button
            class="subtab-btn${sub === t.id ? " active" : ""}"
            type="button"
            role="tab"
            aria-selected="${sub === t.id ? "true" : "false"}"
            data-subtab-domain="automation"
            data-subtab="${t.id}"
          >
            ${icon(t.ic)}
            <span>${t.label}</span>
          </button>
        `,
        )
        .join("")}
    </div>

    ${bodyHtml}
  `;
}
