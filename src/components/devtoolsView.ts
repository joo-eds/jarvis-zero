import type { DevToolsSubTab, JarvisAppState, SkillEntry } from "../state/store";
import { esc } from "../utils/html";
import { icon } from "./icons";

export interface DevToolsViewModel {
  repoPath: string;
  gitStatus: {
    ok?: boolean;
    branch?: string;
    changes?: Array<{ code: string; path: string }>;
    stdout?: string;
    error?: string;
  } | null;
  gitDiff: string;
  ports: Array<{ ip: string; port: number; proto: string; status: string; pid: number | null; process: string }>;
  processes: Array<{ pid: number; name: string; cpu_percent: number; memory_mb: number; status: string }>;
  logPath: string;
  logTail: string;
  scriptPath: string;
  scriptOutput: string;
  skills: SkillEntry[];
  skillOutput: string;
  speakerStatus: {
    enrolled: boolean;
    speaker_id: string | null;
    samples_count: number;
    threshold?: number | null;
  };
  speakerVerifyResult: {
    verified?: boolean;
    score?: number;
    threshold?: number;
    speaker_id?: string;
  } | null;
}

export function renderDevToolsView(
  state: JarvisAppState,
  vm: DevToolsViewModel,
): string {
  const sub = state.activeSubTabs.devtools;
  const subTabs: Array<{ id: DevToolsSubTab; label: string; ic: Parameters<typeof icon>[0] }> = [
    { id: "git", label: "Git & Ports", ic: "git" },
    { id: "logs", label: "Logs & Runner", ic: "terminal" },
    { id: "skills", label: "Skills SDK", ic: "code" },
    { id: "speaker", label: "Speaker ID", ic: "shield" },
  ];

  let bodyHtml = "";

  if (sub === "git") {
    const changes = vm.gitStatus?.changes ?? [];
    bodyHtml = `
      <div class="split-grid">
        <section class="panel-surface" aria-label="Status repositori Git">
          <div class="section-header">
            <h2 class="section-title">Git Repository</h2>
            <button id="btn-dev-git-refresh" class="btn btn-sm" type="button">${icon("refresh")}<span>Cek Git</span></button>
          </div>
          <div class="inline-banner">
            <span class="tabular">Branch: <strong>${esc(vm.gitStatus?.branch || "—")}</strong></span>
            <span class="section-meta tabular">${changes.length} perubahan</span>
          </div>
          ${
            vm.gitStatus?.error
              ? `<div class="diag-card"><span>${esc(vm.gitStatus.error)}</span></div>`
              : changes.length === 0
                ? `<div class="section-meta">Working tree bersih atau klik "Cek Git" untuk memindai.</div>`
                : `<div class="item-list">
                    ${changes
                      .slice(0, 8)
                      .map(
                        (c) => `
                        <div class="item-row">
                          <span class="item-row-title tabular">${esc(c.path)}</span>
                          <span class="perm-badge">${esc(c.code.trim() || "M")}</span>
                        </div>
                      `,
                      )
                      .join("")}
                  </div>`
          }
          ${
            vm.gitDiff
              ? `<pre class="code-block" style="max-height:140px">${esc(vm.gitDiff)}</pre>`
              : `<button id="btn-dev-git-diff" class="btn btn-sm" type="button">${icon("code")}<span>Lihat Diff --stat</span></button>`
          }
        </section>

        <section class="panel-surface" aria-label="Port listening dan proses teratas">
          <div class="section-header">
            <h2 class="section-title">Listening Ports &amp; Top Processes</h2>
            <button id="btn-dev-sys-refresh" class="btn btn-sm" type="button">${icon("refresh")}<span>Scan OS</span></button>
          </div>
          <div class="table-wrap" style="max-height:165px;overflow-y:auto">
            <table class="hud-table">
              <thead>
                <tr><th>Port</th><th>Proto</th><th>PID</th><th>Proses</th></tr>
              </thead>
              <tbody>
                ${
                  vm.ports.length === 0
                    ? `<tr><td colspan="4" class="section-meta">Klik Scan OS untuk melihat port aktif.</td></tr>`
                    : vm.ports
                        .slice(0, 12)
                        .map(
                          (p) => `
                          <tr>
                            <td class="tabular">${p.port}</td>
                            <td class="tabular">${esc(p.proto)}</td>
                            <td class="tabular">${p.pid ?? "—"}</td>
                            <td>${esc(p.process || p.ip)}</td>
                          </tr>
                        `,
                        )
                        .join("")
                }
              </tbody>
            </table>
          </div>

          <div class="table-wrap" style="max-height:165px;overflow-y:auto">
            <table class="hud-table">
              <thead>
                <tr><th>Proses</th><th>PID</th><th>RAM</th><th>CPU</th></tr>
              </thead>
              <tbody>
                ${
                  vm.processes.length === 0
                    ? `<tr><td colspan="4" class="section-meta">Belum ada data proses.</td></tr>`
                    : vm.processes
                        .slice(0, 10)
                        .map(
                          (pr) => `
                          <tr>
                            <td>${esc(pr.name)}</td>
                            <td class="tabular">${pr.pid}</td>
                            <td class="tabular">${pr.memory_mb.toFixed(1)} MB</td>
                            <td class="tabular">${pr.cpu_percent.toFixed(1)}%</td>
                          </tr>
                        `,
                        )
                        .join("")
                }
              </tbody>
            </table>
          </div>
        </section>
      </div>
    `;
  } else if (sub === "logs") {
    bodyHtml = `
      <div class="split-grid">
        <section class="panel-surface" aria-label="Log tailer">
          <h2 class="section-title">Log File Tailer</h2>
          <form id="dev-tail-form" class="slot-inline-form">
            <label for="inp-log-path" class="sr-only">Path file log</label>
            <input id="inp-log-path" name="path" class="field-input" style="flex:1;min-width:180px" type="text" value="${esc(vm.logPath)}" placeholder="Path file log..." required />
            <button class="btn btn-primary btn-sm" type="submit">${icon("eye")}<span>Tail 80 Baris</span></button>
          </form>
          <pre class="code-block">${esc(vm.logTail || "Masukkan path file log lalu klik Tail.")}</pre>
        </section>

        <section class="panel-surface" aria-label="Safe script runner">
          <h2 class="section-title">Safe Script Runner (Allowlist)</h2>
          <form id="dev-script-form" class="item-list">
            <div class="field-row">
              <label class="field-label" for="inp-script-path"><span>Script Path (dalam repo/skills/vault)</span></label>
              <input id="inp-script-path" name="script_path" class="field-input" type="text" value="${esc(vm.scriptPath)}" placeholder="scripts/verify.sh atau skills/..." required />
            </div>
            <button class="btn btn-primary btn-sm" type="submit">${icon("play")}<span>Jalankan Dengan Konfirmasi</span></button>
          </form>
          <pre class="code-block">${esc(vm.scriptOutput || "Eksekusi script membutuhkan konfirmasi keamanan (high-risk).")}</pre>
        </section>
      </div>
    `;
  } else if (sub === "skills") {
    bodyHtml = `
      <section class="panel-surface" aria-label="Drop-in skills registry">
        <div class="section-header">
          <h2 class="section-title">Drop-In Skills SDK Registry</h2>
          <button id="btn-skills-refresh" class="btn btn-sm" type="button">${icon("refresh")}<span>Scan skills/</span></button>
        </div>

        <div class="item-list">
          ${
            vm.skills.length === 0
              ? `<div class="section-meta">Belum ada skill terdaftar atau sedang memuat dari <code>skills/*/manifest.json</code>.</div>`
              : vm.skills
                  .map((sk) => {
                    const firstCmd = sk.manifest.commands?.[0]?.intent ?? "run";
                    return `
                    <div class="item-row" style="align-items:flex-start;flex-wrap:wrap">
                      <div class="item-row-main" style="flex:1;min-width:220px">
                        <div class="item-row-title">${esc(sk.manifest.name)} <span class="section-meta tabular">v${esc(sk.manifest.version)}</span></div>
                        <div class="item-row-sub">${esc(sk.manifest.description)}</div>
                        <div class="citation-row" style="margin-top:6px">
                          ${sk.permissions.map((p) => `<span class="perm-badge">${esc(p)}</span>`).join("")}
                        </div>
                      </div>
                      <div class="toast-actions">
                        <button class="btn btn-sm ${sk.enabled ? "btn-primary" : ""}" type="button" data-action="skill-toggle" data-skill-id="${esc(sk.skill_id)}" data-enabled="${sk.enabled ? "1" : "0"}">
                          <span>${sk.enabled ? "Aktif" : "Nonaktif"}</span>
                        </button>
                        <button class="btn btn-sm" type="button" data-action="skill-test" data-skill-id="${esc(sk.skill_id)}" data-intent="${esc(firstCmd)}">
                          ${icon("play")}
                          <span>Uji (${esc(firstCmd)})</span>
                        </button>
                      </div>
                    </div>
                  `;
                  })
                  .join("")
          }
        </div>

        ${
          vm.skillOutput
            ? `<pre class="code-block" style="max-height:140px">${esc(vm.skillOutput)}</pre>`
            : ""
        }
      </section>
    `;
  } else {
    bodyHtml = `
      <div class="split-grid">
        <section class="panel-surface" aria-label="Pendaftaran sidik suara Speaker ID">
          <div class="section-header">
            <h2 class="section-title">Acoustic Speaker ID (MFCC Voiceprint)</h2>
            <span class="section-meta tabular">${vm.speakerStatus.enrolled ? "Terdaftar" : "Belum enrolled"}</span>
          </div>
          <div class="gauge-row">
            <div class="kpi-readout">
              <div class="kpi-value tabular" style="font-size:22px">${vm.speakerStatus.samples_count}</div>
              <div class="kpi-label">Sampel Suara Tersimpan</div>
            </div>
            <div class="kpi-readout">
              <div class="kpi-value tabular" style="font-size:22px">${vm.speakerStatus.threshold != null ? `${Math.round(vm.speakerStatus.threshold * 100)}%` : "—"}</div>
              <div class="kpi-label">Threshold Cosine</div>
            </div>
          </div>
          <div class="toast-actions">
            <button id="btn-spk-enroll" class="btn btn-primary btn-sm" type="button">${icon("mic")}<span>Rekam / Tambah Sampel</span></button>
            <button id="btn-spk-finalize" class="btn btn-sm" type="button">${icon("check")}<span>Simpan Profil Suara</span></button>
            <button id="btn-spk-verify" class="btn btn-sm" type="button">${icon("shield")}<span>Uji Verifikasi</span></button>
          </div>
          ${
            vm.speakerVerifyResult
              ? `<div class="diag-card" style="border-color:${vm.speakerVerifyResult.verified ? "var(--status-standby)" : "var(--status-warn)"};background:${vm.speakerVerifyResult.verified ? "var(--status-standby-dim)" : "var(--status-warn-dim)"}">
                  <span>${vm.speakerVerifyResult.verified ? "TERVERIFIKASI — cocok dengan voiceprint utama." : "DITOLAK — skor di bawah ambang batas."}</span>
                  <strong class="tabular">${Math.round((vm.speakerVerifyResult.score ?? 0) * 100)}%</strong>
                </div>`
              : ""
          }
        </section>

        <section class="panel-surface" aria-label="Informasi privasi Speaker ID">
          <h2 class="section-title">Privasi &amp; Cara Kerja</h2>
          <p class="qa-text">Ekstraksi 52-dimensi (13 MFCC + 13 delta-MFCC mean/std) menggunakan NumPy lokal tanpa cloud. Profil disimpan di <code>config/speaker_profile.json</code> dan tabel <code>speaker_profiles</code>.</p>
        </section>
      </div>
    `;
  }

  return `
    <div class="view-header">
      <div>
        <h1 class="view-title">DevTools, Skills SDK &amp; Speaker ID</h1>
        <p class="view-subtitle">Inspeksi Git/Port lokal, tail log, drop-in sandboxed skills, dan verifikasi suara akustik tanpa LLM.</p>
      </div>
    </div>

    <div class="subtab-bar" role="tablist" aria-label="Sub-menu devtools">
      ${subTabs
        .map(
          (t) => `
          <button
            class="subtab-btn${sub === t.id ? " active" : ""}"
            type="button"
            role="tab"
            aria-selected="${sub === t.id ? "true" : "false"}"
            data-subtab-domain="devtools"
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
