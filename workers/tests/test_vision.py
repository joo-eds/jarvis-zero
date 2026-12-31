"""TDD & integration tests for Phase 3 vision worker: OCR & QR (T17)."""

from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from workers.vision.ocr import OcrEngine
from workers.vision.qr import QrEngine, analyze_qr_payload


def test_qr_suspicious_url_detection_and_multi_qr_decoding(tmp_path: Path) -> None:
    import qrcode
    from PIL import Image

    # Analyze URL security warnings directly
    safe = analyze_qr_payload("https://docs.python.org/3/")
    assert safe["is_url"] is True
    assert safe["suspicious"] is False
    assert safe["warning"] is None

    for bad_url in (
        "https://bit.ly/3xJarvis",
        "https://tinyurl.com/abc123",
        "https://t.co/xyz",
        "https://is.gd/short",
        "https://goo.gl/maps",
        "https://rb.gy/link",
        "http://192.168.1.45/admin",
        "https://xn--pple-43d.com/login",
        "http://example.org/insecure",
    ):
        res = analyze_qr_payload(bad_url)
        assert res["is_url"] is True
        assert res["suspicious"] is True
        assert res["warning"] is not None and len(res["warning"]) > 0
        assert res["security_warning"] == res["warning"]

    plain = analyze_qr_payload("WIFI:T:WPA;S:Lab;P:secret;;")
    assert plain["is_url"] is False
    assert plain["suspicious"] is False

    # Generate & scan multi-QR composite image
    db_path = tmp_path / "jarvis.db"
    vault_dir = tmp_path / "Vault"
    qr_engine = QrEngine(db_path=db_path, vault_dir=vault_dir, headless=True)

    generated = qr_engine.generate("https://jarvis.local/status", filename="safe_qr.png")
    assert Path(generated["file_path"]).exists()
    single_scan = qr_engine.scan(mode="file", path=generated["file_path"])
    assert single_scan["count"] == 1
    assert single_scan["codes"][0]["text"] == "https://jarvis.local/status"
    assert single_scan["codes"][0]["suspicious"] is False

    # Build a multi-QR canvas containing [1] safe HTTPS and [2] suspicious shortener
    q1 = qrcode.make("https://example.org/clean-guide").convert("RGB")
    q2 = qrcode.make("https://bit.ly/suspicious-redirect").convert("RGB")
    canvas = Image.new("RGB", (q1.width + q2.width + 120, max(q1.height, q2.height) + 80), color=(255, 255, 255))
    canvas.paste(q1, (30, 40))
    canvas.paste(q2, (q1.width + 70, 40))
    multi_path = tmp_path / "multi_qr.png"
    canvas.save(multi_path)

    multi_scan = qr_engine.scan(mode="file", path=multi_path)
    assert multi_scan["count"] == 2
    by_text = {c["text"]: c for c in multi_scan["codes"]}
    assert "https://example.org/clean-guide" in by_text
    assert "https://bit.ly/suspicious-redirect" in by_text
    assert by_text["https://example.org/clean-guide"]["suspicious"] is False
    assert by_text["https://bit.ly/suspicious-redirect"]["suspicious"] is True
    assert "shortener" in by_text["https://bit.ly/suspicious-redirect"]["warning"].lower()
    assert [c["index"] for c in multi_scan["codes"]] == [1, 2]


def test_ocr_engine_modes_and_injectable_backend(tmp_path: Path) -> None:
    from PIL import Image, ImageDraw

    img_path = tmp_path / "sample_ocr.png"
    img = Image.new("RGB", (400, 120), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.text((20, 40), "JARVIS TELEMETRY OK", fill=(0, 0, 0))
    img.save(img_path)

    captured_calls: list[tuple[str, str]] = []

    def fake_backend(path: Path, language: str) -> dict:
        assert path.exists()
        captured_calls.append((str(path), language))
        return {
            "text": "JARVIS TELEMETRY OK\nSTATUS NOMINAL",
            "lines": ["JARVIS TELEMETRY OK", "STATUS NOMINAL"],
            "language": "en-US" if language == "en" else "id-ID",
            "confidence": 0.96,
        }

    engine = OcrEngine(backend_fn=fake_backend, headless=True)

    res_file = engine.read_screen(mode="file", path=img_path, language="en")
    assert res_file["mode"] == "file"
    assert "JARVIS TELEMETRY OK" in res_file["text"]
    assert res_file["lines"] == ["JARVIS TELEMETRY OK", "STATUS NOMINAL"]
    assert res_file["language"] == "en-US"

    res_full = engine.read_screen(mode="full", language="id")
    assert res_full["mode"] == "full"
    assert res_full["language"] == "id-ID"
    # Temp capture file cleaned up after OCR
    assert not Path(captured_calls[-1][0]).exists()

    res_reg = engine.read_screen(mode="region", region={"x": 0, "y": 0, "w": 220, "h": 90})
    assert res_reg["mode"] == "region"
    assert not Path(captured_calls[-1][0]).exists()

    with pytest.raises(FileNotFoundError):
        engine.read_screen(mode="file", path=tmp_path / "missing.png")


@pytest.mark.skipif(sys.platform != "win32", reason="Windows.Media.Ocr only runs on Windows")
def test_ocr_windows_media_ocr_smoke(tmp_path: Path) -> None:
    from PIL import Image, ImageDraw, ImageFont

    img_path = tmp_path / "win_ocr_smoke.png"
    img = Image.new("RGB", (600, 160), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("arial.ttf", 44)
    except Exception:
        font = ImageFont.load_default()
    draw.text((30, 50), "JARVIS 2026", fill=(0, 0, 0), font=font)
    img.save(img_path)

    engine = OcrEngine(headless=True)
    try:
        res = engine.read_screen(mode="file", path=img_path, language="en")
        assert isinstance(res["text"], str)
        assert isinstance(res["lines"], list)
    except RuntimeError as exc:
        if "No Windows.Media.Ocr language pack" in str(exc):
            pytest.skip("No Windows.Media.Ocr language pack installed in this environment")
        raise


def test_vision_worker_subprocess_ndjson_roundtrip(tmp_path: Path) -> None:
    env = os.environ.copy()
    env["JARVIS_DATA_DIR"] = str(tmp_path)
    env["JARVIS_VISION_HEADLESS"] = "1"
    repo_root = Path(__file__).resolve().parents[2]
    env["PYTHONPATH"] = str(repo_root)

    qr_target = tmp_path / "Vault" / "exports" / "rpc_qr.png"
    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "ping", "params": {}},
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "qr.generate",
            "params": {"text": "http://tinyurl.com/jarvis-test", "filename": "rpc_qr.png"},
        },
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "qr.scan",
            "params": {"mode": "file", "path": str(qr_target)},
        },
        {"jsonrpc": "2.0", "id": 4, "method": "shutdown", "params": {}},
    ]
    stdin_payload = "\n".join(json.dumps(r) for r in requests) + "\n"

    proc = subprocess.run(
        [sys.executable, "-u", "-m", "workers.vision.worker"],
        input=stdin_payload,
        capture_output=True,
        text=True,
        env=env,
        cwd=str(repo_root),
        timeout=10.0,
    )
    assert proc.returncode == 0
    lines = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
    by_id = {msg["id"]: msg for msg in lines if "id" in msg}
    assert by_id[1]["result"]["status"] == "ok"
    assert by_id[1]["result"]["worker"] == "vision"
    assert Path(by_id[2]["result"]["file_path"]).exists()
    scan_res = by_id[3]["result"]
    assert scan_res["count"] == 1
    assert scan_res["codes"][0]["suspicious"] is True
    assert by_id[4]["result"] == {"bye": True}


def test_no_print_statements_in_vision_package() -> None:
    vision_dir = Path(__file__).resolve().parents[1] / "vision"
    for py_file in vision_dir.glob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "print":
                pytest.fail(f"Forbidden print() call in {py_file}:{node.lineno}")
