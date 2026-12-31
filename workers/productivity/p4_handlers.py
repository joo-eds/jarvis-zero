"""Phase 4 RPC handler registration for the productivity worker (analytics.*, win.*, macro.*)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from workers.common.db_schema import init_jarvis_db
from workers.common.paths import JarvisPaths
from workers.common.rpc import JsonRpcServer
from workers.productivity import analytics
from workers.productivity.macros import MacroManager
from workers.productivity.win_controls import WinControlsManager


def register_handlers(
    server: JsonRpcServer,
    paths: JarvisPaths | Any,
    *,
    notify_fn: Callable[[str, dict[str, Any]], None] | None = None,
    headless: bool | None = None,
    start_menu_dirs: list[Path] | None = None,
) -> dict[str, Any]:
    """Register all Phase 4 productivity RPCs onto `server` and return manager handles.

    Accepts either a `JarvisPaths` instance or a `ProductivityState` object exposing `.paths`.
    """
    resolved_paths: JarvisPaths = paths.paths if hasattr(paths, "paths") else paths
    if headless is None and hasattr(paths, "headless"):
        headless = bool(paths.headless)

    init_jarvis_db(resolved_paths.jarvis_db)
    emit = notify_fn or server.notify
    win = WinControlsManager(
        resolved_paths.jarvis_db,
        start_menu_dirs=start_menu_dirs,
        headless=headless,
        notify_fn=emit,
    )
    macros = MacroManager(resolved_paths.jarvis_db)

    # Analytics RPCs
    server.register(
        "analytics.csv_stats",
        lambda p: analytics.csv_stats(
            str(p.get("source", "")),
            is_path=p.get("is_path"),
            sheet_name=p.get("sheet_name"),
        ),
    )
    server.register("analytics.text_stats", lambda p: analytics.text_stats(str(p.get("text", ""))))
    server.register(
        "analytics.json_format",
        lambda p: analytics.json_format(str(p.get("text", "")), indent=int(p.get("indent", 2))),
    )
    server.register(
        "analytics.text_diff",
        lambda p: analytics.text_diff(
            str(p.get("a", "")),
            str(p.get("b", "")),
            label_a=str(p.get("label_a", "a")),
            label_b=str(p.get("label_b", "b")),
        ),
    )
    server.register(
        "analytics.file_hash",
        lambda p: analytics.file_hash(str(p.get("path", "")), algos=p.get("algos")),
    )

    # Windows Controls RPCs
    server.register("win.index_apps", lambda p: win.index_start_menu(p.get("dirs")))
    server.register(
        "win.alias_add",
        lambda p: win.add_alias(str(p.get("alias", "")), str(p.get("executable_path", ""))),
    )
    server.register(
        "win.alias_list",
        lambda p: {"aliases": win.list_aliases(query=p.get("query"))},
    )
    server.register("win.alias_remove", lambda p: win.remove_alias(str(p.get("alias", ""))))
    server.register(
        "win.launch_app",
        lambda p: win.launch_app(str(p.get("target", "")), args=p.get("args")),
    )
    server.register(
        "win.open_url",
        lambda p: win.open_url(str(p.get("url", "")), browser=p.get("browser")),
    )
    server.register(
        "win.open_folder",
        lambda p: win.open_folder(str(p.get("folder", "downloads")), vault_dir=resolved_paths.vault_dir),
    )
    server.register(
        "win.close_app",
        lambda p: win.close_app(str(p.get("target", "")), confirmed=bool(p.get("confirmed", True))),
    )
    server.register("win.get_volume", lambda _p: win.get_volume())
    server.register("win.set_volume", lambda p: win.set_volume(int(p.get("percent", 50))))
    server.register("win.adjust_volume", lambda p: win.adjust_volume(int(p.get("delta", 0))))
    server.register("win.set_mute", lambda p: win.set_mute(bool(p.get("muted", True))))
    server.register("win.get_brightness", lambda _p: win.get_brightness())
    server.register("win.set_brightness", lambda p: win.set_brightness(int(p.get("percent", 75))))
    server.register("win.adjust_brightness", lambda p: win.adjust_brightness(int(p.get("delta", 0))))
    server.register("win.media", lambda p: win.control_media(str(p.get("action", "play_pause"))))
    server.register(
        "win.window",
        lambda p: win.control_window(str(p.get("action", "maximize")), prev_hwnd=int(p.get("prev_hwnd", 0))),
    )
    server.register("win.lock", lambda p: win.lock_workstation(confirmed=bool(p.get("confirmed", False))))
    server.register("win.sleep", lambda p: win.sleep_system(confirmed=bool(p.get("confirmed", False))))
    server.register(
        "win.wifi_toggle",
        lambda p: win.toggle_wifi(
            bool(p.get("enabled", True)),
            interface_name=str(p.get("interface_name", "Wi-Fi")),
        ),
    )
    server.register(
        "win.bluetooth_toggle",
        lambda p: win.toggle_bluetooth(bool(p.get("enabled", True))),
    )
    server.register(
        "win.timer_start",
        lambda p: win.timer_start(
            label=str(p.get("label", "Timer")),
            seconds=float(p.get("seconds", 60.0)),
        ),
    )
    server.register("win.timer_status", lambda _p: {"timers": win.timer_status()})
    server.register("win.timer_cancel", lambda p: win.timer_cancel(int(p.get("id", 0))))
    server.register("win.timer_cancel_all", lambda _p: win.timer_cancel_all())
    server.register(
        "win.stopwatch_start",
        lambda p: win.stopwatch_start(label=str(p.get("label", "Stopwatch"))),
    )
    server.register("win.stopwatch_stop", lambda p: win.stopwatch_stop(int(p.get("id", 0))))
    server.register("win.stopwatch_status", lambda _p: {"stopwatches": win.stopwatch_status()})
    server.register(
        "win.list_processes",
        lambda p: {
            "processes": win.list_processes(
                limit=int(p.get("limit", 25)),
                sort_by=str(p.get("sort_by", "memory")),
            )
        },
    )
    server.register(
        "win.kill_process",
        lambda p: win.kill_process(int(p.get("pid", 0)), confirmed=bool(p.get("confirmed", False))),
    )
    server.register("win.status", lambda _p: win.battery_network_status())

    # Macro RPCs
    server.register(
        "macro.create",
        lambda p: macros.create_macro(
            str(p.get("trigger_phrase", "")),
            list(p.get("steps", [])),
            enabled=bool(p.get("enabled", True)),
        ),
    )
    server.register(
        "macro.list",
        lambda p: {"macros": macros.list_macros(enabled_only=bool(p.get("enabled_only", False)))},
    )
    server.register(
        "macro.get",
        lambda p: {
            "macro": macros.get_macro(
                macro_id=p.get("id"),
                trigger_phrase=p.get("trigger_phrase"),
            )
        },
    )
    server.register(
        "macro.toggle",
        lambda p: macros.toggle_macro(
            macro_id=p.get("id"),
            trigger_phrase=p.get("trigger_phrase"),
            enabled=bool(p.get("enabled", True)),
        ),
    )
    server.register(
        "macro.delete",
        lambda p: macros.delete_macro(
            macro_id=p.get("id"),
            trigger_phrase=p.get("trigger_phrase"),
        ),
    )
    server.register(
        "macro.expand",
        lambda p: macros.expand_macro(
            str(p.get("trigger_phrase", "")),
            variables=p.get("variables"),
        ),
    )
    server.register(
        "macro.execute",
        lambda p: macros.execute_macro(
            str(p.get("trigger_phrase", "")),
            variables=p.get("variables"),
        ),
    )

    return {"win_controls": win, "macros": macros}
