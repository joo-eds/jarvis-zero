"""TDD tests for Phase 7 DevTools, Plugin SDK permission sandbox, and bundled skills."""

from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
from pathlib import Path

from workers.common.plugin_sdk import (
    ManifestError,
    PluginManager,
    SkillContext,
    SkillPermissionError,
)
from workers.devtools.git_tools import git_branch, git_diff, git_log, git_status
from workers.devtools.sys_tools import (
    list_listening_ports,
    list_top_processes,
    read_tail,
    run_script,
)


def test_git_tools_against_repo_and_invalid_dir(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parents[2]
    st = git_status(repo_root)
    assert st["ok"] is True
    assert isinstance(st["changes"], list)

    lg = git_log(repo_root, limit=5)
    assert lg["ok"] is True
    assert len(lg["commits"]) >= 1

    df = git_diff(repo_root)
    assert df["ok"] is True

    br = git_branch(repo_root)
    assert br["ok"] is True

    bad = git_status(tmp_path / "does_not_exist")
    assert bad["ok"] is False
    assert "error" in bad


def test_sys_tools_ports_processes_tail_and_script_guards(tmp_path: Path) -> None:
    ports = list_listening_ports(limit=20)
    assert isinstance(ports, list)

    procs = list_top_processes(limit=10, sort_by="memory")
    assert len(procs) >= 1
    assert procs[0]["memory_mb"] >= procs[-1]["memory_mb"]

    log_file = tmp_path / "app.log"
    log_file.write_text("\n".join(f"line-{i}" for i in range(1, 201)), encoding="utf-8")
    tail = read_tail(log_file, lines=5)
    assert tail["lines_returned"] == 5
    assert tail["content"].splitlines() == ["line-196", "line-197", "line-198", "line-199", "line-200"]

    allowed_dir = tmp_path / "scripts"
    allowed_dir.mkdir()
    ok_script = allowed_dir / "hello.py"
    ok_script.write_text("print('hello-from-script')", encoding="utf-8")

    # 1. Refuses without confirmed=True
    need_conf = run_script(ok_script, allowed_roots=[allowed_dir], confirmed=False)
    assert need_conf["executed"] is False
    assert need_conf["needs_confirm"] is True

    # 2. Blocks path traversal outside allowed_roots even if confirmed=True
    outside_script = tmp_path / "outside.py"
    outside_script.write_text("print('bad')", encoding="utf-8")
    try:
        run_script(outside_script, allowed_roots=[allowed_dir], confirmed=True)
        raise AssertionError("Expected PermissionError for outside script")
    except PermissionError:
        pass

    # 3. Executes safely with confirmed=True
    ran = run_script(ok_script, allowed_roots=[allowed_dir], confirmed=True)
    assert ran["executed"] is True
    assert ran["ok"] is True
    assert "hello-from-script" in ran["stdout"]

    # 4. Caps oversized stdout at 64 KB
    noisy_script = allowed_dir / "noisy.py"
    noisy_script.write_text("print('X' * 100000)", encoding="utf-8")
    noisy_res = run_script(noisy_script, allowed_roots=[allowed_dir], confirmed=True)
    assert noisy_res["truncated"] is True
    assert len(noisy_res["stdout"].encode("utf-8")) <= 64 * 1024


def test_plugin_sdk_discovery_permissions_and_bundled_skills(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parents[2]
    skills_dir = repo_root / "skills"
    db_path = tmp_path / "jarvis.db"
    vault_dir = tmp_path / "Vault"
    vault_dir.mkdir()

    pm = PluginManager(skills_dir=skills_dir, db_path=db_path, vault_dir=vault_dir)
    disc = pm.discover()
    assert disc["errors"] == {}
    ids = {m["id"] for m in disc["discovered"]}
    assert {"quick_calc", "password_gen"} <= ids

    # Test quick_calc (AST arithmetic + unit conversion, no eval)
    calc_res = pm.execute("quick_calc", "calc.eval", {"expression": "2 + 3 * sqrt(16)"})
    assert calc_res["result"]["value"] == 14.0

    round_res = pm.execute("quick_calc", "calc.eval", {"expression": "round(3.14159, 2)"})
    assert round_res["result"]["value"] == 3.14

    for bad_expr in ("10**1000", "1/0", "1//0", "1%0", "0**-1", "(-1)**0.5"):
        try:
            pm.execute("quick_calc", "calc.eval", {"expression": bad_expr})
            raise AssertionError(f"Expected ValueError for {bad_expr}")
        except ValueError:
            pass

    try:
        pm.execute(
            "quick_calc",
            "calc.convert",
            {"value": float("nan"), "from_unit": "km", "to_unit": "m"},
        )
        raise AssertionError("Expected ValueError for NaN unit conversion")
    except ValueError:
        pass

    conv_res = pm.execute(
        "quick_calc",
        "calc.convert",
        {"value": 100.0, "from_unit": "c", "to_unit": "f"},
    )
    assert conv_res["result"]["converted"] == 212.0

    try:
        pm.execute("quick_calc", "calc.eval", {"expression": "__import__('os').system('echo pwn')"})
        raise AssertionError("Expected ValueError for disallowed AST expression")
    except ValueError:
        pass

    # Test password_gen (CSPRNG)
    pwd_res = pm.execute("password_gen", "password.generate", {"length": 20})
    assert len(pwd_res["result"]["password"]) == 20

    phrase_res = pm.execute("password_gen", "password.passphrase", {"words": 4, "separator": "_"})
    assert len(phrase_res["result"]["passphrase"].split("_")) == 4

    # Enforce permission sandbox: quick_calc has [] permissions
    try:
        pm.execute("quick_calc", "calc.eval", {"expression": "1+1"}, required_permission="net.http")
        raise AssertionError("Expected SkillPermissionError")
    except SkillPermissionError:
        pass

    ctx = SkillContext(skill_id="quick_calc", granted_permissions=[], vault_dir=vault_dir)
    try:
        ctx.read_vault_file("secret.txt")
        raise AssertionError("Expected SkillPermissionError for fs.vault_read")
    except SkillPermissionError:
        pass

    # Disable skill in registry -> execution blocked
    pm.set_enabled("quick_calc", False)
    try:
        pm.execute("quick_calc", "calc.eval", {"expression": "1+1"})
        raise AssertionError("Expected SkillPermissionError for disabled skill")
    except SkillPermissionError:
        pass
    pm.set_enabled("quick_calc", True)

    # Disallowed manifest permission rejected
    bad_skills = tmp_path / "bad_skills"
    evil = bad_skills / "evil"
    evil.mkdir(parents=True)
    (evil / "skill.py").write_text("def handle(i, p, c): return {}\n", encoding="utf-8")
    (evil / "manifest.json").write_text(
        json.dumps(
            {
                "id": "evil",
                "name": "Evil",
                "version": "1.0.0",
                "description": "Bad",
                "permissions": ["os.root_shell"],
                "commands": [{"intent": "evil.run"}],
                "entrypoint": "skill.py",
            }
        ),
        encoding="utf-8",
    )
    bad_pm = PluginManager(skills_dir=bad_skills, db_path=tmp_path / "bad.db")
    bad_disc = bad_pm.discover()
    assert bad_disc["discovered"] == []
    assert len(bad_disc["errors"]) == 1


def test_devtools_worker_subprocess_and_zero_print_audit(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parents[2]

    # Zero-print() AST audit across all M4 runtime modules & skills
    for folder in ("common", "audio_wake", "knowledge", "automation", "devtools"):
        for py_file in (repo_root / "workers" / folder).glob("*.py"):
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "print":
                    raise AssertionError(f"Forbidden print() call in {py_file}:{node.lineno}")
    for py_file in (repo_root / "skills").rglob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "print":
                raise AssertionError(f"Forbidden print() call in {py_file}:{node.lineno}")

    env = os.environ.copy()
    env["JARVIS_DATA_DIR"] = str(tmp_path)
    env["PYTHONPATH"] = str(repo_root)

    proc = subprocess.Popen(
        [sys.executable, "-u", "-m", "workers.devtools.worker"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )
    assert proc.stdin is not None and proc.stdout is not None

    def send(msg_id: int, method: str, params: dict | None = None) -> None:
        proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": msg_id, "method": method, "params": params or {}}) + "\n")
        proc.stdin.flush()

    def recv(target_id: int) -> dict:
        while True:
            raw = proc.stdout.readline()
            assert raw
            data = json.loads(raw)
            if data.get("id") == target_id:
                return data

    try:
        send(1, "ping")
        assert recv(1)["result"]["worker"] == "devtools"

        send(2, "dev.git_status", {"repo_path": str(repo_root)})
        assert recv(2)["result"]["ok"] is True

        send(3, "dev.processes", {"limit": 5})
        assert len(recv(3)["result"]["processes"]) >= 1

        log_p = tmp_path / "sample.log"
        log_p.write_text("alpha\nbeta\ngamma\n", encoding="utf-8")
        send(4, "dev.tail_log", {"path": str(log_p), "lines": 2})
        assert recv(4)["result"]["content"].splitlines() == ["beta", "gamma"]

        send(5, "dev.run_script", {"script_path": str(repo_root / "scripts" / "dev_bridge.py"), "confirmed": False})
        assert recv(5)["result"]["needs_confirm"] is True

        # Caller cannot override allowed_roots in dev.run_script
        rogue_script = tmp_path / "rogue.py"
        rogue_script.write_text("x = 1\n", encoding="utf-8")
        send(
            6,
            "dev.run_script",
            {
                "script_path": str(rogue_script),
                "allowed_roots": [str(tmp_path)],
                "confirmed": True,
            },
        )
        r6 = recv(6)
        assert "error" in r6

        # dev.tail_log rejects arbitrary paths outside allowed roots
        outside_log = tmp_path.parent / "outside_forbidden.log"
        send(7, "dev.tail_log", {"path": str(outside_log), "lines": 5})
        r7 = recv(7)
        assert "error" in r7

        send(8, "shutdown")
        assert recv(8)["result"]["bye"] is True
        proc.wait(timeout=5)
        assert proc.returncode == 0
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=3)
