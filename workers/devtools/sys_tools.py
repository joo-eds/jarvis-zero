"""System inspector (listening ports, top processes, log tailer, guarded script runner)."""

from __future__ import annotations

import os
import subprocess
import sys
from collections import deque
from pathlib import Path
from typing import Any

import psutil

MAX_OUTPUT_BYTES = 64 * 1024
SCRIPT_TIMEOUT_S = 15.0


def _truncate_utf8(raw: str, max_bytes: int = MAX_OUTPUT_BYTES) -> tuple[str, bool]:
    encoded = raw.encode("utf-8", errors="replace")
    if len(encoded) <= max_bytes:
        return raw, False
    return encoded[:max_bytes].decode("utf-8", errors="ignore"), True


def list_listening_ports(limit: int = 100) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    try:
        conns = psutil.net_connections(kind="inet")
    except Exception:
        conns = []

    pid_names: dict[int, str] = {}
    for c in conns:
        status = str(getattr(c, "status", "") or "")
        is_udp = c.type == 2  # socket.SOCK_DGRAM
        if status != "LISTEN" and not is_udp:
            continue
        laddr = getattr(c, "laddr", None)
        if not laddr:
            continue
        pid = c.pid
        pname = ""
        if pid is not None:
            if pid not in pid_names:
                try:
                    pid_names[pid] = psutil.Process(pid).name()
                except Exception:
                    pid_names[pid] = ""
            pname = pid_names[pid]
        results.append(
            {
                "ip": str(getattr(laddr, "ip", laddr[0])),
                "port": int(getattr(laddr, "port", laddr[1])),
                "proto": "udp" if is_udp else "tcp",
                "status": status or "OPEN",
                "pid": pid,
                "process": pname,
            }
        )
        if len(results) >= max(1, int(limit)):
            break

    results.sort(key=lambda x: (x["port"], x["proto"]))
    return results


def list_top_processes(limit: int = 20, sort_by: str = "memory") -> list[dict[str, Any]]:
    procs: list[dict[str, Any]] = []
    for p in psutil.process_iter(["pid", "name", "cpu_percent", "memory_info", "status"]):
        try:
            info = p.info
            mem_info = info.get("memory_info")
            mem_mb = round(mem_info.rss / (1024 * 1024), 2) if mem_info else 0.0
            procs.append(
                {
                    "pid": int(info["pid"]),
                    "name": str(info.get("name") or ""),
                    "cpu_percent": round(float(info.get("cpu_percent") or 0.0), 2),
                    "memory_mb": mem_mb,
                    "status": str(info.get("status") or ""),
                }
            )
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue

    key_fn = (lambda x: x["cpu_percent"]) if sort_by == "cpu" else (lambda x: x["memory_mb"])
    procs.sort(key=key_fn, reverse=True)
    return procs[: max(1, int(limit))]


def read_tail(path: Path, lines: int = 100) -> dict[str, Any]:
    resolved = path.resolve()
    if not resolved.is_file():
        raise FileNotFoundError(f"Log file not found: {resolved}")

    n = max(1, min(2000, int(lines)))
    tail_lines: deque[str] = deque(maxlen=n)
    with resolved.open("r", encoding="utf-8", errors="replace") as f:
        for line in f:
            tail_lines.append(line.rstrip("\r\n"))

    joined = "\n".join(tail_lines)
    capped, truncated = _truncate_utf8(joined, MAX_OUTPUT_BYTES)
    return {
        "path": str(resolved),
        "lines_requested": n,
        "lines_returned": len(tail_lines),
        "content": capped,
        "truncated": truncated,
    }


def _is_within_roots(target: Path, allowed_roots: list[Path]) -> bool:
    resolved = target.resolve()
    for root in allowed_roots:
        try:
            resolved.relative_to(root.resolve())
            return True
        except ValueError:
            continue
    return False


def run_script(
    script_path: Path,
    args: list[str] | None = None,
    allowed_roots: list[Path] | None = None,
    confirmed: bool = False,
    timeout_s: float = SCRIPT_TIMEOUT_S,
) -> dict[str, Any]:
    """Execute a validated script with shell=False, 15s timeout, 64 KB cap, and confirmation gate."""
    resolved = script_path.resolve()

    if not confirmed:
        return {
            "executed": False,
            "needs_confirm": True,
            "script_path": str(resolved),
            "reason": "High-risk action: script execution requires confirmed=True",
        }

    roots = allowed_roots or [Path.cwd().resolve()]
    if not _is_within_roots(resolved, roots):
        raise PermissionError(f"Script path '{resolved}' is outside allowed roots")

    if not resolved.is_file():
        raise FileNotFoundError(f"Script not found: {resolved}")

    safe_args = [str(a) for a in (args or [])]
    ext = resolved.suffix.lower()
    if ext == ".py":
        cmd = [sys.executable, "-u", str(resolved), *safe_args]
    elif ext == ".ps1" and os.name == "nt":
        cmd = ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(resolved), *safe_args]
    else:
        cmd = [str(resolved), *safe_args]

    bounded_timeout = max(0.5, min(SCRIPT_TIMEOUT_S, float(timeout_s)))
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(resolved.parent),
            shell=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=bounded_timeout,
        )
        out, trunc_out = _truncate_utf8(proc.stdout or "", MAX_OUTPUT_BYTES)
        err, trunc_err = _truncate_utf8(proc.stderr or "", MAX_OUTPUT_BYTES)
        return {
            "executed": True,
            "needs_confirm": False,
            "ok": proc.returncode == 0,
            "returncode": proc.returncode,
            "script_path": str(resolved),
            "stdout": out,
            "stderr": err,
            "truncated": trunc_out or trunc_err,
        }
    except subprocess.TimeoutExpired as exc:
        out_raw = exc.stdout if isinstance(exc.stdout, str) else (exc.stdout.decode("utf-8", errors="replace") if exc.stdout else "")
        err_raw = exc.stderr if isinstance(exc.stderr, str) else (exc.stderr.decode("utf-8", errors="replace") if exc.stderr else "")
        out, _ = _truncate_utf8(out_raw, MAX_OUTPUT_BYTES)
        err, _ = _truncate_utf8(err_raw, MAX_OUTPUT_BYTES)
        return {
            "executed": True,
            "needs_confirm": False,
            "ok": False,
            "timed_out": True,
            "timeout_s": bounded_timeout,
            "script_path": str(resolved),
            "stdout": out,
            "stderr": err,
            "error": f"Script timed out after {bounded_timeout}s",
        }
