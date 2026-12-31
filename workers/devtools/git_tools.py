"""Safe git CLI wrappers (shell=False, 5s timeout, 64 KB output cap)."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

MAX_OUTPUT_BYTES = 64 * 1024
GIT_TIMEOUT_S = 5.0


def _truncate_utf8(raw: str, max_bytes: int = MAX_OUTPUT_BYTES) -> tuple[str, bool]:
    encoded = raw.encode("utf-8", errors="replace")
    if len(encoded) <= max_bytes:
        return raw, False
    truncated = encoded[:max_bytes].decode("utf-8", errors="ignore")
    return truncated, True


def _run_git(repo_path: Path, args: list[str], timeout_s: float = GIT_TIMEOUT_S) -> dict[str, Any]:
    resolved = repo_path.resolve()
    if not resolved.is_dir():
        return {
            "ok": False,
            "repo_path": str(resolved),
            "error": f"Directory not found: {resolved}",
            "stdout": "",
            "stderr": "",
            "truncated": False,
        }

    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(resolved),
            shell=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
        )
        out, trunc_out = _truncate_utf8(proc.stdout or "")
        err, trunc_err = _truncate_utf8(proc.stderr or "")
        return {
            "ok": proc.returncode == 0,
            "returncode": proc.returncode,
            "repo_path": str(resolved),
            "stdout": out,
            "stderr": err,
            "truncated": trunc_out or trunc_err,
        }
    except subprocess.TimeoutExpired:
        return {
            "ok": False,
            "repo_path": str(resolved),
            "error": f"git command timed out after {timeout_s}s",
            "stdout": "",
            "stderr": "",
            "truncated": False,
        }
    except FileNotFoundError:
        return {
            "ok": False,
            "repo_path": str(resolved),
            "error": "git executable not found on PATH",
            "stdout": "",
            "stderr": "",
            "truncated": False,
        }


def git_status(repo_path: Path) -> dict[str, Any]:
    res = _run_git(repo_path, ["status", "--porcelain=v1", "-b"])
    branch = ""
    changes: list[dict[str, str]] = []
    if res["ok"]:
        for line in res["stdout"].splitlines():
            if line.startswith("## "):
                branch = line[3:].strip()
            elif len(line) >= 3:
                changes.append({"code": line[:2], "path": line[3:].strip()})
    res["branch"] = branch
    res["changes"] = changes
    return res


def git_log(repo_path: Path, limit: int = 15) -> dict[str, Any]:
    n = max(1, min(50, int(limit)))
    res = _run_git(repo_path, ["log", f"-n{n}", "--oneline", "--decorate"])
    commits: list[dict[str, str]] = []
    if res["ok"]:
        for line in res["stdout"].splitlines():
            parts = line.split(" ", 1)
            commits.append({"hash": parts[0], "subject": parts[1] if len(parts) > 1 else ""})
    res["commits"] = commits
    return res


def git_diff(repo_path: Path, cached: bool = False) -> dict[str, Any]:
    args = ["diff", "--stat"]
    if cached:
        args.insert(1, "--cached")
    return _run_git(repo_path, args)


def git_branch(repo_path: Path) -> dict[str, Any]:
    res = _run_git(repo_path, ["branch"])
    branches: list[dict[str, Any]] = []
    if res["ok"]:
        for line in res["stdout"].splitlines():
            current = line.startswith("*")
            name = line.lstrip("* ").strip()
            if name:
                branches.append({"name": name, "current": current})
    res["branches"] = branches
    return res
