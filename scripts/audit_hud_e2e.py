"""Live Playwright Chromium E2E + 7-Axis Anti-Slop DOM audit for JARVIS Zero v2.0.

Starts `scripts/dev_bridge.py` (with an isolated temp `JARVIS_DATA_DIR`) and Vite dev server
proxying `/api` + `/ws`, then audits the full-screen 70% overlay, Voice Circle, spatial cards,
4-menu Glass Drawer, simple Routines Automation, 6-pair Clap Trainer, Onboarding, Settings
(with Advanced workers), and Sticky Holo mode at 1440x900 and 900x640.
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
VIEWPORTS: tuple[tuple[int, int], ...] = ((1440, 900), (900, 640))
EXPECTED_WORKERS: tuple[str, ...] = (
    "audio_wake",
    "stt_parser",
    "productivity",
    "vision",
    "web_oauth",
    "knowledge",
    "automation",
    "devtools",
)


def find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def wait_http_ready(url: str, timeout_s: float = 35.0, proc: subprocess.Popen[str] | None = None) -> None:
    deadline = time.monotonic() + timeout_s
    last_err: Exception | None = None
    while time.monotonic() < deadline:
        if proc is not None and proc.poll() is not None:
            raise RuntimeError(f"Server exited early with code {proc.returncode} while waiting for {url}")
        try:
            with urllib.request.urlopen(url, timeout=2.0) as resp:
                if 200 <= resp.status < 500:
                    return
        except Exception as exc:  # noqa: BLE001
            last_err = exc
        time.sleep(0.25)
    raise TimeoutError(f"Timed out waiting for {url}: {last_err}")


def http_post_json(url: str, payload: dict[str, Any]) -> tuple[int, Any]:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15.0) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        try:
            return exc.code, json.loads(body)
        except Exception:  # noqa: BLE001
            return exc.code, body


def write_temp_vite_config(tmp_dir: Path, bridge_port: int, vite_port: int) -> Path:
    cfg = tmp_dir / "vite.audit.config.mjs"
    cfg.write_text(
        f"""
export default {{
  root: {json.dumps(str(REPO_ROOT))},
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
}};
""".strip()
        + "\n",
        encoding="utf-8",
    )
    return cfg


def seed_vault_files(data_dir: Path) -> None:
    notes_dir = data_dir / "Vault" / "notes"
    notes_dir.mkdir(parents=True, exist_ok=True)
    (notes_dir / "arsitektur.md").write_text(
        """# Arsitektur Jarvis Zero v2

Jarvis Zero memakai arsitektur lokal tanpa LLM dengan **BM25** dan **SVD/LSA** untuk pencarian dokumen.
Lihat juga [[catatan-rapat]] dan tag #arsitektur #offline.
""",
        encoding="utf-8",
    )
    (notes_dir / "catatan-rapat.md").write_text(
        """# Catatan Rapat

Keputusan rapat arsitektur minggu ini: utamakan Voice Circle minimalis dan uji E2E Playwright.
Terkait: [[arsitektur]] #arsitektur #rapat
""",
        encoding="utf-8",
    )


@dataclass
class AuditReport:
    passed: list[str] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)
    console_errors: list[str] = field(default_factory=list)
    page_errors: list[str] = field(default_factory=list)
    http_5xx: list[str] = field(default_factory=list)
    http_4xx: list[str] = field(default_factory=list)

    def ok(self, label: str) -> None:
        self.passed.append(label)

    def fail(self, label: str, reason: str) -> None:
        self.failures.append(f"{label}: {reason}")


DOM_AUDIT_JS = r"""
() => {
  const issues = [];
  const docEl = document.documentElement;
  if (docEl.scrollWidth > window.innerWidth + 1) {
    issues.push(`horizontal_overflow: scrollWidth=${docEl.scrollWidth} > innerWidth=${window.innerWidth}`);
  }
  const hasVisibleText = (node) => {
    const t = (node.textContent || "").trim();
    return /\b(undefined|NaN|\[object Object\])\b/.test(t);
  };
  for (const el of document.querySelectorAll("body *")) {
    if (el.children.length > 0) continue;
    const style = window.getComputedStyle(el);
    if (style.display === "none" || style.visibility === "hidden") continue;
    if (hasVisibleText(el)) {
      issues.push(`bad_token in <${el.tagName.toLowerCase()}>: ${(el.textContent || "").trim().slice(0, 60)}`);
    }
  }
  return issues;
}
"""


def run_dom_audit(page: Page, report: AuditReport, label: str) -> None:
    issues: list[str] = page.evaluate(DOM_AUDIT_JS)
    if issues:
        report.fail(f"7-Axis DOM [{label}]", "; ".join(issues[:5]))
    else:
        report.ok(f"7-Axis DOM [{label}]")


def run_viewport_audit(
    page: Page,
    *,
    base_url: str,
    bridge_url: str,
    vp_w: int,
    vp_h: int,
    report: AuditReport,
    is_first_viewport: bool,
) -> None:
    vp_tag = f"{vp_w}x{vp_h}"
    page.goto(base_url, wait_until="networkidle")
    page.wait_for_selector("#jarvis-overlay", timeout=10000)

    # 1. Onboarding on fresh first-run DB
    if page.locator(".onboarding-card").count() > 0:
        onb_text = page.text_content(".onboarding-card") or ""
        if "Faster-Whisper" not in onb_text or "Belum diunduh" not in onb_text:
            report.fail(f"{vp_tag}:onboarding", f"missing honest STT model status: {onb_text[:120]!r}")
        else:
            report.ok(f"{vp_tag}:onboarding:honest_status")
        run_dom_audit(page, report, f"{vp_tag}:onboarding")
        page.click("#btn-onb-finish")
        page.wait_for_selector("#voice-circle-canvas", timeout=8000)
        report.ok(f"{vp_tag}:onboarding:finish")
    else:
        page.wait_for_selector("#voice-circle-canvas", timeout=8000)
        report.ok(f"{vp_tag}:stage:direct_load")

    # 2. Full-screen 70% overlay & minimalist Voice Circle checks (after fade-in scale settles)
    page.wait_for_timeout(300)
    box = page.locator("#jarvis-overlay").bounding_box()
    if not box or box["width"] < vp_w - 2 or box["height"] < vp_h - 2:
        report.fail(f"{vp_tag}:fullscreen_overlay", f"overlay box={box!r} expected ~{vp_w}x{vp_h}")
    else:
        report.ok(f"{vp_tag}:fullscreen_overlay")

    page_text = page.text_content("#jarvis-overlay") or ""
    if page.locator(".sidebar").count() > 0:
        report.fail(f"{vp_tag}:minimal_no_sidebar", "legacy .sidebar still present")
    elif page.locator(".hud-reticle").count() < 4:
        report.fail(f"{vp_tag}:cyber_vignette_reticles", "expected 4 cyber-vignette corner reticles")
    elif "Simulasi Prok-Prok" in page_text:
        report.fail(f"{vp_tag}:minimal_no_dummy_btns", "legacy simulation button visible on main stage")
    else:
        report.ok(f"{vp_tag}:minimal_cyber_vignette_stage")
    run_dom_audit(page, report, f"{vp_tag}:stage:initial")

    # 3. Natural command: time_now -> typewriter response + Info card
    page.fill("#command-input", "jam berapa sekarang")
    with page.expect_response(lambda r: "/api/command" in r.url and r.request.method == "POST", timeout=10000):
        page.click("#btn-send-cmd")
    page.wait_for_selector(".spatial-cards-grid .result-card.info-card", timeout=8000)
    page.wait_for_timeout(350)
    report.ok(f"{vp_tag}:natural_time_now_card")

    # 4. Natural command: calc_eval -> "1.200"
    page.fill("#command-input", "hitung 25 kali 48")
    with page.expect_response(lambda r: "/api/command" in r.url and r.request.method == "POST", timeout=10000):
        page.click("#btn-send-cmd")
    page.wait_for_function(
        "() => (document.querySelector('.stage-response')?.textContent || '').includes('1.200')",
        timeout=8000,
    )
    report.ok(f"{vp_tag}:natural_calc_eval")

    # 4b. Live Timer + Task command via natural language -> live HUD strip chips appear
    page.fill("#command-input", "buatkan alaram untuk 5 menit")
    with page.expect_response(lambda r: "/api/command" in r.url and r.request.method == "POST", timeout=10000):
        page.click("#btn-send-cmd")
    page.wait_for_selector(".live-hud-strip [data-live-timer-id]", timeout=8000)
    report.ok(f"{vp_tag}:live_timer_hud_chip")

    page.fill("#command-input", "tambah tugas cek email penting")
    with page.expect_response(lambda r: "/api/command" in r.url and r.request.method == "POST", timeout=10000):
        page.click("#btn-send-cmd")
    page.wait_for_function(
        "() => (document.querySelector('.live-hud-strip')?.textContent || '').includes('tugas')",
        timeout=8000,
    )
    report.ok(f"{vp_tag}:live_task_hud_chip")

    page.fill("#command-input", "batalkan timer")
    with page.expect_response(lambda r: "/api/command" in r.url and r.request.method == "POST", timeout=10000):
        page.click("#btn-send-cmd")
    report.ok(f"{vp_tag}:cancel_timer_cmd")

    # 5. Chained command + Undo
    page.fill("#command-input", "buat catatan rapat v2 terus ingatkan minum air 20 menit lagi")
    with page.expect_response(lambda r: "/api/command" in r.url and r.request.method == "POST", timeout=15000):
        page.click("#btn-send-cmd")
    page.wait_for_selector("#btn-undo-last", timeout=8000)
    report.ok(f"{vp_tag}:chained_cmd_and_undo_pill")
    with page.expect_response(lambda r: "/api/undo" in r.url and r.request.method == "POST", timeout=10000):
        page.click("#btn-undo-last")
    report.ok(f"{vp_tag}:undo_btn")

    # 6. Region screenshot open & Esc cancel
    page.click("#btn-region-shot")
    page.wait_for_selector("#region-modal", timeout=5000)
    page.keyboard.press("Escape")
    page.wait_for_selector("#region-modal", state="detached", timeout=5000)
    report.ok(f"{vp_tag}:region_modal_esc")

    # 7. High-risk inline confirm modal cancel safety
    page.fill("#command-input", "kunci layar windows")
    page.click("#btn-send-cmd")
    page.wait_for_selector("[role='alertdialog']", timeout=8000)
    run_dom_audit(page, report, f"{vp_tag}:inline_confirm")
    with page.expect_response(lambda r: "/api/confirm" in r.url and r.request.method == "POST", timeout=5000) as ci:
        page.click("#btn-confirm-cancel")
    req_body = json.loads(ci.value.request.post_data or "{}")
    res_body = ci.value.json()
    if req_body.get("approved") is not False or res_body.get("action") != "cancelled":
        report.fail(f"{vp_tag}:confirm_cancel_safety", f"req={req_body!r} res={res_body!r}")
    else:
        report.ok(f"{vp_tag}:confirm_cancel_safety")
    page.wait_for_selector("[role='alertdialog']", state="detached", timeout=5000)

    # 8. Glass Drawer with EXACTLY 4 core menus
    page.click("#btn-open-drawer")
    page.wait_for_selector(".glass-drawer", timeout=8000)
    nav_count = page.locator(".drawer-nav .drawer-nav-item").count()
    if nav_count != 4:
        report.fail(f"{vp_tag}:drawer_4_menus", f"expected 4 menus, got {nav_count}")
    else:
        report.ok(f"{vp_tag}:drawer_4_menus")

    # 8a. Automation (simple 1-level, presets, natural sentence creator, Focus Timer, NO JSON/DAG textareas)
    page.click(".drawer-nav-item[data-view='automation']")
    page.wait_for_selector("#routine-natural-form", timeout=8000)
    page.wait_for_selector(".routine-card", timeout=10000)
    auto_text = page.text_content(".drawer-body") or ""
    if "edges_json" in auto_text or "DAG" in auto_text or page.locator("textarea").count() > 0:
        report.fail(f"{vp_tag}:automation_simple", "unexpected JSON/DAG editor or textarea in Automation view")
    else:
        report.ok(f"{vp_tag}:automation_simple_no_dag")
    run_dom_audit(page, report, f"{vp_tag}:automation")

    page.fill("#inp-routine-natural", "kalau aku bilang mode ngoding, buka vscode terus atur volume 30 lalu mulai fokus 45 menit")
    with page.expect_response(lambda r: "/api/routines/parse" in r.url and r.request.method == "POST", timeout=8000):
        page.click("#routine-natural-form button[type='submit']")
    page.wait_for_function(
        "() => (document.getElementById('inp-routine-name')?.value || '').toLowerCase().includes('ngoding')",
        timeout=5000,
    )
    report.ok(f"{vp_tag}:automation_natural_parse_persists")

    # 8b. Library / Perpustakaan & File
    page.click(".drawer-nav-item[data-view='knowledge']")
    page.wait_for_selector("#btn-lib-reindex", timeout=8000)
    page.click("#btn-lib-reindex")
    page.wait_for_function("() => !document.getElementById('btn-lib-reindex')?.disabled", timeout=20000)
    page.fill("#lib-search-input", "BM25")
    with page.expect_response(lambda r: "knowledge.search" in r.url or "/api/worker/" in r.url, timeout=10000):
        page.click("#lib-search-form button[type='submit']")
    page.wait_for_timeout(300)
    run_dom_audit(page, report, f"{vp_tag}:library")

    # 8c. Clap Trainer v2 (6 pulse orbs, NO dB/1-4kHz jargon, NO simulation buttons in normal mode)
    page.click(".drawer-nav-item[data-view='trainer']")
    page.wait_for_selector("#btn-tr-noise-start", timeout=8000)
    trainer_text = page.text_content(".drawer-body") or ""
    if "1–4 kHz" in trainer_text or "Simulasi (Dev)" in trainer_text:
        report.fail(f"{vp_tag}:trainer_clean", "technical jargon or dev sim button leaked in normal mode")
    else:
        report.ok(f"{vp_tag}:trainer_clean_no_jargon")
    run_dom_audit(page, report, f"{vp_tag}:trainer")

    # 8d. Settings + collapsible Advanced (8 workers present)
    page.click(".drawer-nav-item[data-view='settings']")
    page.wait_for_selector("#btn-save-settings", timeout=8000)
    with page.expect_response(lambda r: "/api/settings" in r.url and r.request.method == "PUT", timeout=8000):
        page.click("#btn-save-settings")
    page.wait_for_function(
        """() => Array.from(document.querySelectorAll('.jarvis-toast.ok')).some(
            el => (el.textContent || '').includes('Pengaturan Disimpan')
        )""",
        timeout=8000,
    )
    report.ok(f"{vp_tag}:settings_save_toast")
    page.click("details.advanced-details > summary")
    page.wait_for_selector("table.simple-table", timeout=8000)
    adv_text = page.text_content("table.simple-table") or ""
    missing = [w for w in EXPECTED_WORKERS if w not in adv_text]
    if missing:
        report.fail(f"{vp_tag}:settings_advanced_workers", f"missing workers: {missing}")
    else:
        report.ok(f"{vp_tag}:settings_advanced_8_workers")
    run_dom_audit(page, report, f"{vp_tag}:settings")

    # Esc closes drawer back to Voice Circle
    page.keyboard.press("Escape")
    page.wait_for_selector(".glass-drawer", state="detached", timeout=5000)
    report.ok(f"{vp_tag}:drawer_esc_close")

    if is_first_viewport:
        status_code, skill_resp = http_post_json(
            f"{bridge_url}/api/skills/quick_calc/run",
            {"intent": "calc.eval", "params": {"expression": "2 + 3 * 4"}},
        )
        val = (skill_resp.get("result") or {}).get("value") if isinstance(skill_resp, dict) else None
        if status_code == 200 and val == 14.0:
            report.ok("api:quick_calc_2_plus_3_mul_4==14")
        else:
            report.fail("api:quick_calc", f"status={status_code} resp={skill_resp!r}")

    # 9. Sticky Holo mode (?sticky=1)
    page.goto(f"{base_url}/?sticky=1&title=Sticky+Audit&content=Detached+Holo+Card", wait_until="networkidle")
    page.wait_for_selector(".sticky-window-shell", timeout=8000)
    st_title = (page.text_content(".sticky-window-head") or "").strip()
    st_body = (page.text_content(".sticky-window-body") or "").strip()
    if "Sticky Audit" not in st_title or "Detached Holo Card" not in st_body:
        report.fail(f"{vp_tag}:sticky_mode", f"title={st_title!r} body={st_body!r}")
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

    with tempfile.TemporaryDirectory(prefix="jarvis_hud_audit_v2_") as tmp_str:
        tmp_dir = Path(tmp_str)
        data_dir = tmp_dir / "jarvis_data"
        seed_vault_files(data_dir)
        vite_cfg = write_temp_vite_config(tmp_dir, bridge_port, vite_port)

        env = os.environ.copy()
        env["PYTHONPATH"] = str(REPO_ROOT)
        env["JARVIS_DATA_DIR"] = str(data_dir)
        env["JARVIS_AUDIO_HEADLESS"] = "1"
        env["JARVIS_STT_HEADLESS"] = "1"
        env["JARVIS_BRIDGE_HEADLESS"] = "1"
        env["PYTHONUNBUFFERED"] = "1"

        bridge_log = tmp_dir / "bridge.log"
        vite_log = tmp_dir / "vite.log"

        try:
            with bridge_log.open("w", encoding="utf-8") as b_out, vite_log.open("w", encoding="utf-8") as v_out:
                bridge_proc = subprocess.Popen(
                    [sys.executable, "-m", "uvicorn", "scripts.dev_bridge:app", "--host", "127.0.0.1", "--port", str(bridge_port)],
                    cwd=str(REPO_ROOT),
                    env=env,
                    stdout=b_out,
                    stderr=subprocess.STDOUT,
                    text=True,
                )
                wait_http_ready(f"http://127.0.0.1:{bridge_port}/api/workers", timeout_s=35.0, proc=bridge_proc)

                vite_proc = subprocess.Popen(
                    [node_exe, str(vite_bin), "--config", str(vite_cfg), "--host", "127.0.0.1", "--port", str(vite_port), "--strictPort"],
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
                            except Exception as exc:  # noqa: BLE001
                                report.fail(f"{vp_w}x{vp_h}:unhandled", repr(exc))
                            finally:
                                context.close()
                    finally:
                        browser.close()
        finally:
            for proc in (vite_proc, bridge_proc):
                if proc is not None and proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()

    if report.console_errors:
        report.fail("console.error == 0", f"{len(report.console_errors)} error(s)")
    else:
        report.ok("console.error == 0")
    if report.page_errors:
        report.fail("pageerror == 0", f"{len(report.page_errors)} error(s)")
    else:
        report.ok("pageerror == 0")
    if report.http_5xx:
        report.fail("http >=500 == 0", f"{len(report.http_5xx)} error(s)")
    else:
        report.ok("http >=500 == 0")
    if report.http_4xx:
        report.fail("http 4xx == 0", f"{len(report.http_4xx)} error(s)")
    else:
        report.ok("http 4xx == 0")

    summary = {
        "passed_count": len(report.passed),
        "failed_count": len(report.failures),
        "console_errors": report.console_errors,
        "page_errors": report.page_errors,
        "http_5xx": report.http_5xx,
        "http_4xx": report.http_4xx,
        "failures": report.failures,
        "checks_passed": report.passed,
    }
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0 if not report.failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
