"""Live Browser E2E + Anti-Slop 7-Axis Playwright Chromium Audit for JARVIS Zero HUD.

Starts an isolated `scripts/dev_bridge.py` + Vite dev server using a temporary
`JARVIS_DATA_DIR` and `JARVIS_AUDIO_HEADLESS=1`, audits all views/sub-tabs/modals
and Sticky Holo mode at both 1440x900 and 900x640, checks 7-Axis Anti-Slop DOM
invariants, and cleans up all child processes in `finally`.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from playwright.sync_api import ConsoleMessage, Page, Response, sync_playwright

REPO_ROOT = Path(__file__).resolve().parents[1]

EXPECTED_WORKERS = (
    "audio_wake",
    "stt_parser",
    "productivity",
    "vision",
    "web_oauth",
    "knowledge",
    "automation",
    "devtools",
)

VIEWPORTS: tuple[tuple[int, int], ...] = (
    (1440, 900),
    (900, 640),
)


def find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def wait_http_ready(url: str, timeout_s: float = 35.0, proc: subprocess.Popen[str] | None = None) -> None:
    deadline = time.monotonic() + timeout_s
    last_err: str = ""
    while time.monotonic() < deadline:
        if proc is not None and proc.poll() is not None:
            raise RuntimeError(f"Process exited early (code {proc.returncode}) while waiting for {url}")
        try:
            with urllib.request.urlopen(url, timeout=1.5) as resp:
                if 200 <= resp.status < 400:
                    return
        except Exception as exc:  # noqa: BLE001
            last_err = str(exc)
        time.sleep(0.25)
    raise TimeoutError(f"Timed out waiting for {url} ({last_err})")


def http_post_json(url: str, payload: dict[str, Any], timeout_s: float = 10.0) -> tuple[int, Any]:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            return int(resp.status), json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        body = err.read().decode("utf-8", errors="replace")
        return int(err.code), body


def terminate_process(proc: subprocess.Popen[str] | None, name: str) -> None:
    if proc is None or proc.poll() is not None:
        return
    try:
        proc.terminate()
        proc.wait(timeout=5.0)
    except Exception:  # noqa: BLE001
        try:
            if sys.platform == "win32":
                subprocess.run(
                    ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=False,
                )
            else:
                proc.kill()
            proc.wait(timeout=3.0)
        except Exception:  # noqa: BLE001
            print(f"[warn] Failed to force-kill {name} (pid={proc.pid})", file=sys.stderr)


def seed_vault_files(data_dir: Path) -> None:
    vault_dir = data_dir / "Vault"
    vault_dir.mkdir(parents=True, exist_ok=True)
    (vault_dir / "rapat_arsitektur.md").write_text(
        "# Rapat Arsitektur\n\n"
        "Keputusan rapat arsitektur kemarin adalah memakai Tauri v2 dengan SQLite WAL "
        "dan worker Python NDJSON yang terisolasi tanpa LLM.\n\n"
        "Lihat juga [[desain_sistem]] #arsitektur #rapat\n",
        encoding="utf-8",
    )
    (vault_dir / "desain_sistem.md").write_text(
        "# Desain Sistem JARVIS Zero\n\n"
        "Knowledge engine menggunakan pencarian hibrida BM25 dan SVD semantik lokal.\n"
        "Terhubung dengan [[rapat_arsitektur]] #arsitektur #rag\n",
        encoding="utf-8",
    )


def write_temp_vite_config(tmp_dir: Path, bridge_port: int, vite_port: int) -> Path:
    repo_posix = REPO_ROOT.as_posix()
    cfg_path = tmp_dir / "vite.audit.config.mjs"
    cfg_path.write_text(
        f"""import {{ defineConfig }} from "{repo_posix}/node_modules/vite/dist/node/index.js";

export default defineConfig({{
  root: "{repo_posix}",
  clearScreen: false,
  server: {{
    host: "127.0.0.1",
    port: {vite_port},
    strictPort: true,
    proxy: {{
      "/api": {{
        target: "http://127.0.0.1:{bridge_port}",
        changeOrigin: true,
      }},
      "/ws": {{
        target: "ws://127.0.0.1:{bridge_port}",
        ws: true,
      }},
    }},
  }},
}});
""",
        encoding="utf-8",
    )
    return cfg_path


@dataclass
class AuditReport:
    failures: list[str] = field(default_factory=list)
    checks_passed: list[str] = field(default_factory=list)
    console_errors: list[str] = field(default_factory=list)
    page_errors: list[str] = field(default_factory=list)
    http_5xx: list[str] = field(default_factory=list)
    http_4xx: list[str] = field(default_factory=list)

    def ok(self, label: str) -> None:
        self.checks_passed.append(label)

    def fail(self, label: str, detail: str) -> None:
        self.failures.append(f"{label}: {detail}")


DOM_AUDIT_JS = r"""
(label) => {
  const issues = [];
  const docEl = document.documentElement;
  if (docEl.scrollWidth > window.innerWidth + 1) {
    issues.push(`horizontal overflow: scrollWidth=${docEl.scrollWidth} > innerWidth=${window.innerWidth}`);
  }

  const isVisible = (el) => {
    if (!el) return false;
    const style = window.getComputedStyle(el);
    if (style.display === "none" || style.visibility === "hidden" || style.opacity === "0") {
      return false;
    }
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  };

  // 1. Zero raw emoji characters in visible UI text
  const emojiRegex = /[\p{Emoji_Presentation}\u{1F300}-\u{1FAFF}]/u;
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  let node;
  while ((node = walker.nextNode())) {
    const val = (node.nodeValue || "").trim();
    if (!val) continue;
    const parent = node.parentElement;
    if (!parent || !isVisible(parent)) continue;
    if (emojiRegex.test(val)) {
      issues.push(`raw emoji detected in visible text: ${JSON.stringify(val.slice(0, 60))}`);
      break;
    }
  }

  // 2. Zero overlapping nav items
  const navItems = Array.from(document.querySelectorAll(".nav-item")).filter(isVisible);
  for (let i = 0; i < navItems.length; i++) {
    const a = navItems[i].getBoundingClientRect();
    for (let j = i + 1; j < navItems.length; j++) {
      const b = navItems[j].getBoundingClientRect();
      const ix = Math.max(0, Math.min(a.right, b.right) - Math.max(a.left, b.left));
      const iy = Math.max(0, Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top));
      if (ix > 1 && iy > 1) {
        issues.push(`overlapping nav items: "${navItems[i].textContent?.trim()}" and "${navItems[j].textContent?.trim()}"`);
      }
    }
  }

  // 3. Telemetry strip overflow check (when present)
  const bar = document.querySelector(".telemetry-bar");
  if (bar && isVisible(bar)) {
    const barRect = bar.getBoundingClientRect();
    if (bar.scrollWidth > bar.clientWidth + 2) {
      issues.push(`telemetry bar overflows horizontally: scrollWidth=${bar.scrollWidth} > clientWidth=${bar.clientWidth}`);
    }
    if (barRect.right > window.innerWidth + 1) {
      issues.push(`telemetry bar extends past viewport right: ${barRect.right.toFixed(1)} > ${window.innerWidth}`);
    }
    const children = Array.from(bar.children).filter(isVisible);
    for (const ch of children) {
      const r = ch.getBoundingClientRect();
      if (r.right > barRect.right + 2 || r.left < barRect.left - 2) {
        issues.push(`telemetry child "${ch.className}" outside bar bounds`);
      }
    }
  }

  // 4. All visible input/select/textarea must have <label> or aria-label/aria-labelledby
  const controls = Array.from(document.querySelectorAll("input, select, textarea")).filter(isVisible);
  for (const el of controls) {
    const aria = el.getAttribute("aria-label") || el.getAttribute("aria-labelledby");
    const hasWrappingLabel = Boolean(el.closest("label"));
    const id = el.getAttribute("id");
    const hasForLabel = id ? Boolean(document.querySelector(`label[for="${CSS.escape(id)}"]`)) : false;
    if (!aria && !hasWrappingLabel && !hasForLabel) {
      issues.push(`unlabeled visible form control: <${el.tagName.toLowerCase()} id="${id || ""}" name="${el.getAttribute("name") || ""}">`);
    }
  }

  // 5. Visible SVGs & canvases should not have zero dimensions or clip outside viewport
  const svgs = Array.from(document.querySelectorAll("svg")).filter(isVisible);
  for (const svg of svgs) {
    const r = svg.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0) {
      issues.push(`zero-size visible SVG (${svg.className?.baseVal || ""})`);
    }
    if (r.right > window.innerWidth + 2) {
      issues.push(`SVG clipped past right edge of viewport (${svg.className?.baseVal || ""})`);
    }
  }

  return { label, issues };
}
"""


def run_dom_audit(page: Page, report: AuditReport, scope: str) -> None:
    res = page.evaluate(DOM_AUDIT_JS, scope)
    issues = res.get("issues", [])
    if issues:
        for iss in issues:
            report.fail(f"7-Axis DOM [{scope}]", iss)
    else:
        report.ok(f"7-Axis DOM [{scope}]")


def run_viewport_audit(
    page: Page,
    base_url: str,
    bridge_url: str,
    vp_w: int,
    vp_h: int,
    report: AuditReport,
    is_first_viewport: bool,
) -> None:
    vp_tag = f"{vp_w}x{vp_h}"
    page.set_viewport_size({"width": vp_w, "height": vp_h})
    page.goto(base_url, wait_until="networkidle")
    page.wait_for_selector("#command-input", timeout=15000)
    page.wait_for_selector(".telemetry-bar", timeout=10000)
    # Wait briefly for initial bridge sync (workers/telemetry)
    page.wait_for_function(
        "() => document.querySelectorAll('.metric-cell').length >= 4",
        timeout=10000,
    )

    run_dom_audit(page, report, f"{vp_tag}:deck:initial")

    # 1. Command Deck: chained command + undo + region selector + confirm modal
    cmd_text = "buat catatan rapat arsitektur terus ingatkan saya 20 menit lagi"
    page.fill("#command-input", cmd_text)
    with page.expect_response(
        lambda r: "/api/command" in r.url and r.request.method == "POST",
        timeout=15000,
    ) as cmd_resp_info:
        page.click("#btn-send-cmd")
    cmd_resp = cmd_resp_info.value
    cmd_json = cmd_resp.json()
    page.wait_for_function(
        """(rawCmd) => {
          const fb = document.querySelector('.command-feedback');
          const st = document.querySelector('.arc-state-label');
          return fb && fb.textContent && fb.textContent.trim() !== rawCmd
            && (!st || !st.textContent.includes('Memproses'));
        }""",
        arg=cmd_text,
        timeout=15000,
    )
    feedback = (page.text_content(".command-feedback") or "").strip()
    feed_text = (page.text_content(".feed-list") or "").strip()
    if "Gagal" in feedback or not feed_text or cmd_json.get("status") != "ok":
        report.fail(f"{vp_tag}:deck:chained_cmd", f"unexpected feedback={feedback!r} status={cmd_json.get('status')!r}")
    else:
        report.ok(f"{vp_tag}:deck:chained_cmd ({feedback[:60]})")

    if page.locator(".step-pill").count() > 0:
        step_txt = (page.text_content(".step-pill") or "").strip()
        report.ok(f"{vp_tag}:deck:chained_step_pill ({step_txt})")
    else:
        report.fail(f"{vp_tag}:deck:chained_step_pill", f"missing .step-pill for chained command (resp chained={cmd_json.get('chained')!r}, steps={len(cmd_json.get('steps', []))})")

    run_dom_audit(page, report, f"{vp_tag}:deck:after_command")

    # Undo via #btn-undo-last
    with page.expect_response(
        lambda r: "/api/undo" in r.url and r.request.method == "POST",
        timeout=10000,
    ):
        page.click("#btn-undo-last")
    page.wait_for_timeout(250)
    undo_fb = (page.text_content(".command-feedback") or "").strip()
    if "Undo Gagal" in undo_fb:
        report.fail(f"{vp_tag}:deck:undo_btn", undo_fb)
    else:
        report.ok(f"{vp_tag}:deck:undo_btn ({undo_fb[:60]})")

    # Undo via command "batalin tadi"
    page.fill("#command-input", "batalin tadi")
    with page.expect_response(
        lambda r: "/api/undo" in r.url and r.request.method == "POST",
        timeout=10000,
    ):
        page.click("#btn-send-cmd")
    page.wait_for_timeout(200)
    report.ok(f"{vp_tag}:deck:undo_text_cmd")

    # Region selector open & Esc cancel
    page.click("#btn-region-shot")
    page.wait_for_selector("#region-modal", timeout=5000)
    run_dom_audit(page, report, f"{vp_tag}:deck:region_modal")
    page.keyboard.press("Escape")
    page.wait_for_selector("#region-modal", state="detached", timeout=5000)
    report.ok(f"{vp_tag}:deck:region_open_esc_cancel")

    # Confirm modal check (Command Deck high-risk command cancel + DevTools script cancel)
    if page.locator("#btn-demo-confirm").count() > 0:
        page.click("#btn-demo-confirm")
        page.wait_for_selector("[role='alertdialog']", timeout=5000)
        page.click("#btn-confirm-cancel")
        page.wait_for_selector("[role='alertdialog']", state="detached", timeout=5000)
        report.ok(f"{vp_tag}:deck:demo_confirm_cancel")
    else:
        # Command Deck high-risk command ("kunci layar windows") -> confirm modal -> cancel via POST /api/confirm (approved=false)
        page.fill("#command-input", "kunci layar windows")
        page.click("#btn-send-cmd")
        page.wait_for_selector("[role='alertdialog']", timeout=8000)
        run_dom_audit(page, report, f"{vp_tag}:confirm_modal")
        with page.expect_response(
            lambda r: "/api/confirm" in r.url and r.request.method == "POST",
            timeout=5000,
        ) as confirm_resp_info:
            page.click("#btn-confirm-cancel")
        confirm_resp = confirm_resp_info.value
        confirm_req_body = json.loads(confirm_resp.request.post_data or "{}")
        confirm_res_body = confirm_resp.json()
        if confirm_req_body.get("approved") is not False or confirm_res_body.get("action") != "cancelled":
            report.fail(
                f"{vp_tag}:confirm_modal_cancel_safety",
                f"req={confirm_req_body!r} res={confirm_res_body!r}",
            )
        else:
            report.ok(f"{vp_tag}:confirm_modal_cancel_safety (action=cancelled, not executed)")
        page.wait_for_selector("[role='alertdialog']", state="detached", timeout=5000)

        # Also test DevTools safe script runner confirm modal cancel (source=dev_script)
        page.click(".nav-item[data-view='devtools']")
        page.wait_for_selector("[data-subtab-domain='devtools']", timeout=5000)
        page.click("[data-subtab-domain='devtools'][data-subtab='logs']")
        page.wait_for_selector("#dev-script-form", timeout=5000)
        page.fill("#inp-script-path", "scripts/verify.sh")
        page.click("#dev-script-form button[type='submit']")
        page.wait_for_selector("[role='alertdialog']", timeout=5000)
        page.click("#btn-confirm-cancel")
        page.wait_for_selector("[role='alertdialog']", state="detached", timeout=5000)
        report.ok(f"{vp_tag}:confirm_modal_cancel")

    # 2. Knowledge view
    page.click(".nav-item[data-view='knowledge']")
    page.wait_for_selector("#btn-kg-reindex", timeout=8000)
    page.click("#btn-kg-reindex")
    page.wait_for_function(
        """() => {
          const btn = document.getElementById('btn-kg-reindex');
          return btn && !btn.disabled;
        }""",
        timeout=20000,
    )
    page.wait_for_timeout(300)
    run_dom_audit(page, report, f"{vp_tag}:knowledge:reindexed")

    page.fill("#kg-search-input", "arsitektur")
    page.click("#kg-search-form button[type='submit']")
    page.wait_for_selector(".item-list .item-row", timeout=10000)
    report.ok(f"{vp_tag}:knowledge:search")

    page.fill("#kg-qa-input", "apa keputusan rapat arsitektur?")
    page.click("#kg-qa-form button[type='submit']")
    page.wait_for_selector(".qa-answer-box .qa-text", timeout=10000)
    qa_text = (page.text_content(".qa-answer-box .qa-text") or "").strip()
    if not qa_text:
        report.fail(f"{vp_tag}:knowledge:qa", "empty extractive QA answer")
    else:
        report.ok(f"{vp_tag}:knowledge:qa")

    page.click("#btn-kg-dupes")
    page.wait_for_timeout(400)
    if page.locator(".graph-canvas-box").count() > 0:
        graph_box = page.locator(".graph-canvas-box").bounding_box()
        if not graph_box or graph_box["width"] <= 0 or graph_box["height"] <= 0:
            report.fail(f"{vp_tag}:knowledge:graph_box", f"invalid graph box: {graph_box}")
        else:
            report.ok(f"{vp_tag}:knowledge:graph_and_dupes")
    else:
        report.fail(f"{vp_tag}:knowledge:graph_box", "missing .graph-canvas-box")
    run_dom_audit(page, report, f"{vp_tag}:knowledge:qa_and_graph")

    # 3. Automation view (all 4 sub-tabs + Focus timer start/stop + live telemetry pill)
    page.click(".nav-item[data-view='automation']")
    page.wait_for_selector("[data-subtab-domain='automation']", timeout=8000)
    for sub in ("focus", "workspaces", "rules", "dag"):
        page.click(f"[data-subtab-domain='automation'][data-subtab='{sub}']")
        page.wait_for_timeout(200)
        run_dom_audit(page, report, f"{vp_tag}:automation:{sub}")

    page.click("[data-subtab-domain='automation'][data-subtab='focus']")
    page.wait_for_selector("#btn-focus-start", timeout=5000)
    page.click("#btn-focus-start")
    page.wait_for_selector("#btn-telemetry-focus", timeout=8000)
    pill_text = (page.text_content("#btn-telemetry-focus") or "").strip()
    if "Focus" not in pill_text:
        report.fail(f"{vp_tag}:automation:focus_pill", f"unexpected pill text={pill_text!r}")
    else:
        report.ok(f"{vp_tag}:automation:focus_pill ({pill_text})")
    run_dom_audit(page, report, f"{vp_tag}:automation:focus_running")

    page.click("#btn-focus-stop")
    page.wait_for_selector("#btn-telemetry-focus", state="detached", timeout=8000)
    report.ok(f"{vp_tag}:automation:focus_stop")

    # 4. DevTools & Skills view (all 4 sub-tabs + quick_calc skill)
    page.click(".nav-item[data-view='devtools']")
    page.wait_for_selector("[data-subtab-domain='devtools']", timeout=8000)
    for sub in ("git", "logs", "skills", "speaker"):
        page.click(f"[data-subtab-domain='devtools'][data-subtab='{sub}']")
        page.wait_for_timeout(250)
        run_dom_audit(page, report, f"{vp_tag}:devtools:{sub}")

    page.click("[data-subtab-domain='devtools'][data-subtab='skills']")
    page.wait_for_selector("[data-action='skill-test'][data-skill-id='quick_calc']", timeout=8000)
    page.click("[data-action='skill-test'][data-skill-id='quick_calc']")
    page.wait_for_timeout(600)
    if page.locator(".code-block").count() > 0:
        skill_out = (page.text_content(".code-block") or "").strip()
        if "22" in skill_out or "value" in skill_out:
            report.ok(f"{vp_tag}:devtools:ui_quick_calc")
        else:
            report.fail(f"{vp_tag}:devtools:ui_quick_calc", f"unexpected output: {skill_out!r}")
    else:
        report.fail(
            f"{vp_tag}:devtools:ui_quick_calc",
            "Clicking 'Uji (calc.eval)' did not render .code-block output (check /api/skills/{id}/run route vs jarvisBridge.ts)",
        )

    if is_first_viewport:
        status_code, skill_resp = http_post_json(
            f"{bridge_url}/api/skills/quick_calc/run",
            {"intent": "calc.eval", "params": {"expression": "2 + 3 * 4"}},
        )
        if status_code == 200 and isinstance(skill_resp, dict) and skill_resp.get("result", {}).get("value") == 14.0:
            report.ok("api:quick_calc_2_plus_3_mul_4==14")
        elif status_code == 200 and isinstance(skill_resp, dict) and skill_resp.get("value") == 14.0:
            report.ok("api:quick_calc_2_plus_3_mul_4==14")
        else:
            report.fail("api:quick_calc_2_plus_3_mul_4", f"status={status_code} resp={skill_resp!r}")

    # 5. Clap Trainer view
    page.click(".nav-item[data-view='trainer']")
    page.wait_for_selector(".stepper", timeout=8000)
    step_count = page.locator(".stepper .step-item").count()
    if step_count != 3:
        report.fail(f"{vp_tag}:trainer:steps", f"expected 3 steps, got {step_count}")
    else:
        report.ok(f"{vp_tag}:trainer:3_step_wizard")
    run_dom_audit(page, report, f"{vp_tag}:trainer")

    # 6. Workers & Log view
    page.click(".nav-item[data-view='workers']")
    page.wait_for_selector("table.hud-table", timeout=8000)
    workers_text = page.text_content("table.hud-table") or ""
    missing_workers = [w for w in EXPECTED_WORKERS if w not in workers_text]
    if missing_workers:
        report.fail(f"{vp_tag}:workers:list", f"missing workers: {missing_workers}")
    else:
        report.ok(f"{vp_tag}:workers:all_8_present")
    run_dom_audit(page, report, f"{vp_tag}:workers")

    # 7. Settings view
    page.click(".nav-item[data-view='settings']")
    page.wait_for_selector("#btn-save-settings", timeout=8000)
    with page.expect_response(
        lambda r: "/api/settings" in r.url and r.request.method == "PUT",
        timeout=8000,
    ):
        page.click("#btn-save-settings")
    page.wait_for_function(
        """() => Array.from(document.querySelectorAll('.jarvis-toast.ok')).some(
            el => (el.textContent || '').includes('Pengaturan Disimpan')
        )""",
        timeout=8000,
    )
    report.ok(f"{vp_tag}:settings:save_toast")
    run_dom_audit(page, report, f"{vp_tag}:settings")

    # 8. Sticky Holo mode (?sticky=1)
    page.goto(f"{base_url}/?sticky=1&title=Sticky+Audit&content=Detached+Holo+Card", wait_until="networkidle")
    page.wait_for_selector(".sticky-window-shell", timeout=8000)
    sticky_title = (page.text_content(".sticky-window-head") or "").strip()
    sticky_body = (page.text_content(".sticky-window-body") or "").strip()
    if "Sticky Audit" not in sticky_title or "Detached Holo Card" not in sticky_body:
        report.fail(f"{vp_tag}:sticky_mode", f"title={sticky_title!r} body={sticky_body!r}")
    else:
        report.ok(f"{vp_tag}:sticky_mode")
    run_dom_audit(page, report, f"{vp_tag}:sticky_mode")


def main() -> int:
    bridge_port = int(os.environ.get("AUDIT_BRIDGE_PORT") or find_free_port())
    vite_port = int(os.environ.get("AUDIT_VITE_PORT") or find_free_port())
    node_exe = shutil.which("node")
    if not node_exe:
        print("FAIL: 'node' executable not found on PATH", file=sys.stderr)
        return 2

    vite_bin = REPO_ROOT / "node_modules" / "vite" / "bin" / "vite.js"
    if not vite_bin.exists():
        print(f"FAIL: Vite binary not found at {vite_bin}", file=sys.stderr)
        return 2

    report = AuditReport()
    bridge_proc: subprocess.Popen[str] | None = None
    vite_proc: subprocess.Popen[str] | None = None

    with tempfile.TemporaryDirectory(prefix="jarvis_hud_audit_") as tmp_str:
        tmp_dir = Path(tmp_str)
        data_dir = tmp_dir / "jarvis_data"
        seed_vault_files(data_dir)
        vite_cfg = write_temp_vite_config(tmp_dir, bridge_port, vite_port)

        env = os.environ.copy()
        env["PYTHONPATH"] = str(REPO_ROOT)
        env["JARVIS_DATA_DIR"] = str(data_dir)
        env["JARVIS_AUDIO_HEADLESS"] = "1"
        env["JARVIS_BRIDGE_HEADLESS"] = "1"
        env["PYTHONUNBUFFERED"] = "1"

        bridge_log = tmp_dir / "bridge.log"
        vite_log = tmp_dir / "vite.log"

        try:
            with bridge_log.open("w", encoding="utf-8") as b_out, vite_log.open("w", encoding="utf-8") as v_out:
                bridge_proc = subprocess.Popen(
                    [
                        sys.executable,
                        "-m",
                        "uvicorn",
                        "scripts.dev_bridge:app",
                        "--host",
                        "127.0.0.1",
                        "--port",
                        str(bridge_port),
                    ],
                    cwd=str(REPO_ROOT),
                    env=env,
                    stdout=b_out,
                    stderr=subprocess.STDOUT,
                    text=True,
                )
                wait_http_ready(f"http://127.0.0.1:{bridge_port}/api/workers", timeout_s=35.0, proc=bridge_proc)

                vite_proc = subprocess.Popen(
                    [
                        node_exe,
                        str(vite_bin),
                        "--config",
                        str(vite_cfg),
                        "--host",
                        "127.0.0.1",
                        "--port",
                        str(vite_port),
                        "--strictPort",
                    ],
                    cwd=str(REPO_ROOT),
                    env=env,
                    stdout=v_out,
                    stderr=subprocess.STDOUT,
                    text=True,
                )
                wait_http_ready(f"http://127.0.0.1:{vite_port}/", timeout_s=25.0, proc=vite_proc)

                base_url = f"http://127.0.0.1:{vite_port}"
                bridge_url = f"http://127.0.0.1:{bridge_port}"

                with sync_playwright() as p:
                    browser = p.chromium.launch(headless=True)
                    try:
                        for idx, (vp_w, vp_h) in enumerate(VIEWPORTS):
                            context = browser.new_context(viewport={"width": vp_w, "height": vp_h})
                            page = context.new_page()

                            def on_console(msg: ConsoleMessage, tag: str = f"{vp_w}x{vp_h}") -> None:
                                if msg.type == "error":
                                    report.console_errors.append(f"[{tag}] {msg.text}")

                            def on_pageerror(err: Exception, tag: str = f"{vp_w}x{vp_h}") -> None:
                                report.page_errors.append(f"[{tag}] {err}")

                            def on_response(resp: Response, tag: str = f"{vp_w}x{vp_h}") -> None:
                                if resp.status >= 500:
                                    report.http_5xx.append(f"[{tag}] {resp.status} {resp.url}")
                                elif resp.status >= 400:
                                    report.http_4xx.append(f"[{tag}] {resp.status} {resp.url}")

                            page.on("console", on_console)
                            page.on("pageerror", on_pageerror)
                            page.on("response", on_response)

                            try:
                                run_viewport_audit(
                                    page,
                                    base_url=base_url,
                                    bridge_url=bridge_url,
                                    vp_w=vp_w,
                                    vp_h=vp_h,
                                    report=report,
                                    is_first_viewport=(idx == 0),
                                )
                            finally:
                                context.close()
                    finally:
                        browser.close()
        finally:
            terminate_process(vite_proc, "vite")
            terminate_process(bridge_proc, "dev_bridge")

    if report.console_errors:
        report.fail("console.error", f"{len(report.console_errors)} error(s): {report.console_errors}")
    else:
        report.ok("console.error == 0")

    if report.page_errors:
        report.fail("pageerror", f"{len(report.page_errors)} error(s): {report.page_errors}")
    else:
        report.ok("pageerror == 0")

    if report.http_5xx:
        report.fail("http_5xx", f"{len(report.http_5xx)} error(s): {report.http_5xx}")
    else:
        report.ok("http >=500 == 0")

    if report.http_4xx:
        report.fail("http_4xx", f"{len(report.http_4xx)} error(s): {report.http_4xx}")
    else:
        report.ok("http 4xx == 0")

    summary = {
        "passed_count": len(report.checks_passed),
        "failed_count": len(report.failures),
        "console_errors": report.console_errors,
        "page_errors": report.page_errors,
        "http_5xx": report.http_5xx,
        "http_4xx": report.http_4xx,
        "failures": report.failures,
        "checks_passed": report.checks_passed,
    }
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0 if not report.failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
