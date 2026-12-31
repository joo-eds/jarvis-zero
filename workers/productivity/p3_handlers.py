"""Phase 3 RPC handler registration for the productivity worker."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from workers.common.paths import JarvisPaths
from workers.common.rpc import JsonRpcServer, RpcError
from workers.productivity.ask_file import AskFileAnalyzer
from workers.productivity.autotype import AutoTyper
from workers.productivity.clipboard import ClipboardManager
from workers.productivity.docx_gen import DocxGenerator
from workers.productivity.notes import NotesManager
from workers.productivity.reminders import ReminderManager
from workers.productivity.screenshot import ScreenshotManager
from workers.productivity.tasks import TaskManager
from workers.productivity.vault import VaultManager, everything_status


@dataclass
class ProductivityState:
    paths: JarvisPaths
    reminders: ReminderManager
    notes: NotesManager
    clipboard: ClipboardManager
    screenshot: ScreenshotManager
    vault: VaultManager
    ask_file: AskFileAnalyzer
    docx_gen: DocxGenerator
    autotyper: AutoTyper
    tasks: TaskManager
    headless: bool = False


def create_p3_state(paths: JarvisPaths, headless: bool | None = None) -> ProductivityState:
    return ProductivityState(
        paths=paths,
        reminders=ReminderManager(paths.jarvis_db),
        notes=NotesManager(paths.jarvis_db, paths.vault_dir),
        clipboard=ClipboardManager(paths.jarvis_db),
        screenshot=ScreenshotManager(paths.jarvis_db, paths.vault_dir, headless=headless),
        vault=VaultManager(paths.jarvis_db, paths.vault_dir),
        ask_file=AskFileAnalyzer(),
        docx_gen=DocxGenerator(paths.jarvis_db, paths.vault_dir),
        autotyper=AutoTyper(headless=headless),
        tasks=TaskManager(paths.jarvis_db),
        headless=bool(headless),
    )


def register_p3_handlers(server: JsonRpcServer, state: ProductivityState) -> None:
    """Register all Phase 3 productivity RPC methods onto `server`."""

    # --- Reminders ---
    def _reminder_create(params: dict[str, Any]) -> dict[str, Any]:
        msg = params.get("message")
        due_at = params.get("due_at")
        if not msg or not due_at:
            raise RpcError(-32602, "reminder.create requires 'message' and 'due_at'")
        try:
            return state.reminders.create(
                message=str(msg),
                due_at=str(due_at),
                recurrence_rule=params.get("recurrence_rule"),
                linked_path=params.get("linked_path"),
            )
        except ValueError as exc:
            raise RpcError(-32602, str(exc)) from exc

    def _reminder_list(params: dict[str, Any]) -> dict[str, Any]:
        items = state.reminders.list_reminders(
            status=params.get("status"),
            limit=int(params.get("limit", 100)),
        )
        return {"reminders": items, "count": len(items)}

    def _reminder_check_due(params: dict[str, Any]) -> dict[str, Any]:
        due = state.reminders.check_due(
            now=params.get("now"),
            overdue_grace_s=float(params.get("overdue_grace_s", 5.0)),
        )
        for item in due:
            server.notify("reminder.due", item)
        return {"due": due, "count": len(due)}

    def _reminder_snooze(params: dict[str, Any]) -> dict[str, Any]:
        rid = params.get("id")
        if rid is None:
            raise RpcError(-32602, "reminder.snooze requires 'id'")
        try:
            return state.reminders.snooze(
                reminder_id=int(rid),
                minutes=int(params.get("minutes", 5)),
                now=params.get("now"),
            )
        except KeyError as exc:
            raise RpcError(-32004, str(exc)) from exc
        except ValueError as exc:
            raise RpcError(-32602, str(exc)) from exc

    def _reminder_complete(params: dict[str, Any]) -> dict[str, Any]:
        rid = params.get("id")
        if rid is None:
            raise RpcError(-32602, "reminder.complete requires 'id'")
        try:
            return state.reminders.complete(int(rid))
        except KeyError as exc:
            raise RpcError(-32004, str(exc)) from exc

    def _reminder_restore_status(params: dict[str, Any]) -> dict[str, Any]:
        rid = params.get("id")
        status = params.get("status")
        if rid is None or not status:
            raise RpcError(-32602, "reminder.restore_status requires 'id' and 'status'")
        try:
            return state.reminders.restore_status(int(rid), str(status))
        except KeyError as exc:
            raise RpcError(-32004, str(exc)) from exc

    def _reminder_delete(params: dict[str, Any]) -> dict[str, Any]:
        rid = params.get("id")
        if rid is None:
            raise RpcError(-32602, "reminder.delete requires 'id'")
        try:
            return state.reminders.delete(int(rid))
        except KeyError as exc:
            raise RpcError(-32004, str(exc)) from exc

    def _reminder_restore(params: dict[str, Any]) -> dict[str, Any]:
        snap = params.get("snapshot")
        if not isinstance(snap, dict):
            raise RpcError(-32602, "reminder.restore requires 'snapshot' dict")
        return state.reminders.restore(snap)

    server.register("reminder.create", _reminder_create)
    server.register("reminder.list", _reminder_list)
    server.register("reminder.check_due", _reminder_check_due)
    server.register("reminder.snooze", _reminder_snooze)
    server.register("reminder.complete", _reminder_complete)
    server.register("reminder.restore_status", _reminder_restore_status)
    server.register("reminder.delete", _reminder_delete)
    server.register("reminder.restore", _reminder_restore)

    # --- Notes ---
    def _note_create(params: dict[str, Any]) -> dict[str, Any]:
        content = params.get("content")
        if not content:
            raise RpcError(-32602, "note.create requires 'content'")
        try:
            return state.notes.create(
                content=str(content),
                title=params.get("title"),
                tags=params.get("tags"),
            )
        except ValueError as exc:
            raise RpcError(-32602, str(exc)) from exc

    def _note_append(params: dict[str, Any]) -> dict[str, Any]:
        identifier = params.get("id", params.get("identifier", params.get("title")))
        text = params.get("text")
        if identifier is None or not text:
            raise RpcError(-32602, "note.append requires 'id'/'identifier'/'title' and 'text'")
        try:
            return state.notes.append_note(identifier, str(text))
        except KeyError as exc:
            raise RpcError(-32004, str(exc)) from exc
        except ValueError as exc:
            raise RpcError(-32602, str(exc)) from exc

    def _note_restore_content(params: dict[str, Any]) -> dict[str, Any]:
        nid = params.get("id")
        if nid is None or "previous_raw" not in params:
            raise RpcError(-32602, "note.restore_content requires 'id' and 'previous_raw'")
        try:
            return state.notes.restore_content(
                note_id=int(nid),
                previous_raw=str(params["previous_raw"]),
                previous_tags=str(params.get("previous_tags", "")),
                previous_preview=str(params.get("previous_preview", "")),
                previous_updated_at=str(params.get("previous_updated_at", "")),
            )
        except KeyError as exc:
            raise RpcError(-32004, str(exc)) from exc

    def _note_search(params: dict[str, Any]) -> dict[str, Any]:
        notes = state.notes.search_notes(
            query=str(params.get("query", "")),
            limit=int(params.get("limit", 20)),
        )
        return {"notes": notes, "count": len(notes)}

    def _note_get(params: dict[str, Any]) -> dict[str, Any]:
        identifier = params.get("id", params.get("identifier", params.get("title")))
        if identifier is None:
            raise RpcError(-32602, "note.get requires 'id' or 'identifier'")
        note = state.notes.get(identifier)
        if note is None:
            raise RpcError(-32004, f"Note '{identifier}' not found")
        return note

    def _note_list(params: dict[str, Any]) -> dict[str, Any]:
        notes = state.notes.list_notes(limit=int(params.get("limit", 50)))
        return {"notes": notes, "count": len(notes)}

    def _note_delete(params: dict[str, Any]) -> dict[str, Any]:
        identifier = params.get("id", params.get("identifier", params.get("title")))
        if identifier is None:
            raise RpcError(-32602, "note.delete requires 'id' or 'identifier'")
        try:
            return state.notes.delete_note(identifier)
        except KeyError as exc:
            raise RpcError(-32004, str(exc)) from exc

    def _note_restore(params: dict[str, Any]) -> dict[str, Any]:
        snap = params.get("snapshot")
        if not isinstance(snap, dict):
            raise RpcError(-32602, "note.restore requires 'snapshot' dict")
        try:
            return state.notes.restore_note(snap, trash_path=params.get("trash_path"))
        except ValueError as exc:
            raise RpcError(-32602, str(exc)) from exc

    server.register("note.create", _note_create)
    server.register("note.append", _note_append)
    server.register("note.restore_content", _note_restore_content)
    server.register("note.search", _note_search)
    server.register("note.get", _note_get)
    server.register("note.list", _note_list)
    server.register("note.delete", _note_delete)
    server.register("note.restore", _note_restore)

    # --- Clipboard ---
    def _clipboard_inject(params: dict[str, Any]) -> dict[str, Any]:
        return state.clipboard.inject(
            text=str(params.get("text", "")),
            item_type=params.get("item_type"),
            file_path=params.get("file_path"),
            source_window=str(params.get("source_window", "")),
        )

    def _clipboard_list(params: dict[str, Any]) -> dict[str, Any]:
        items = state.clipboard.list_items(
            limit=int(params.get("limit", 50)),
            pinned_only=bool(params.get("pinned_only", False)),
        )
        return {"items": items, "count": len(items)}

    def _clipboard_search(params: dict[str, Any]) -> dict[str, Any]:
        items = state.clipboard.search(
            query=str(params.get("query", "")),
            limit=int(params.get("limit", 30)),
        )
        return {"items": items, "count": len(items)}

    def _clipboard_pin(params: dict[str, Any]) -> dict[str, Any]:
        cid = params.get("id")
        if cid is None:
            raise RpcError(-32602, "clipboard.pin requires 'id'")
        try:
            pinned = params.get("pinned")
            return state.clipboard.pin(int(cid), pinned=None if pinned is None else bool(pinned))
        except KeyError as exc:
            raise RpcError(-32004, str(exc)) from exc

    def _clipboard_delete(params: dict[str, Any]) -> dict[str, Any]:
        cid = params.get("id")
        if cid is None:
            raise RpcError(-32602, "clipboard.delete requires 'id'")
        try:
            return state.clipboard.delete(int(cid))
        except KeyError as exc:
            raise RpcError(-32004, str(exc)) from exc

    server.register("clipboard.inject", _clipboard_inject)
    server.register("clipboard.list", _clipboard_list)
    server.register("clipboard.search", _clipboard_search)
    server.register("clipboard.pin", _clipboard_pin)
    server.register("clipboard.delete", _clipboard_delete)

    # --- Screenshot ---
    def _screenshot_capture(params: dict[str, Any]) -> dict[str, Any]:
        try:
            return state.screenshot.capture(
                mode=str(params.get("mode", "fullscreen")),
                region=params.get("region"),
                copy_clipboard=bool(params.get("copy_clipboard", True)),
                headless=params.get("headless"),
            )
        except ValueError as exc:
            raise RpcError(-32602, str(exc)) from exc

    server.register("screenshot.capture", _screenshot_capture)

    # --- Vault ---
    def _vault_index(params: dict[str, Any]) -> dict[str, Any]:
        return state.vault.index_vault(
            include_user_dirs=bool(params.get("include_user_dirs", False)),
            extra_roots=params.get("extra_roots"),
        )

    def _vault_search(params: dict[str, Any]) -> dict[str, Any]:
        files = state.vault.search(
            query=str(params.get("query", "")),
            category=params.get("category"),
            limit=int(params.get("limit", 30)),
            include_everything=bool(params.get("include_everything", False)),
        )
        return {"files": files, "count": len(files)}

    def _vault_list(params: dict[str, Any]) -> dict[str, Any]:
        files = state.vault.list_files(
            category=params.get("category"),
            limit=int(params.get("limit", 50)),
        )
        return {"files": files, "count": len(files)}

    def _vault_delete(params: dict[str, Any]) -> dict[str, Any]:
        identifier = params.get("id", params.get("identifier", params.get("file_path")))
        if identifier is None:
            raise RpcError(-32602, "vault.delete requires 'id', 'identifier', or 'file_path'")
        try:
            return state.vault.soft_delete(identifier)
        except KeyError as exc:
            raise RpcError(-32004, str(exc)) from exc
        except PermissionError as exc:
            raise RpcError(-32003, str(exc)) from exc

    def _vault_toggle_pin(params: dict[str, Any]) -> dict[str, Any]:
        vid = params.get("id")
        if vid is None:
            raise RpcError(-32602, "vault.toggle_pin requires 'id'")
        pinned = params.get("pinned")
        try:
            return state.vault.toggle_pin(int(vid), pinned=None if pinned is None else bool(pinned))
        except ValueError as exc:
            raise RpcError(-32602, str(exc)) from exc

    def _vault_restore(params: dict[str, Any]) -> dict[str, Any]:
        snap = params.get("snapshot")
        if not isinstance(snap, dict):
            raise RpcError(-32602, "vault.restore requires 'snapshot' dict")
        try:
            return state.vault.restore_file(snap, trash_path=params.get("trash_path"))
        except ValueError as exc:
            raise RpcError(-32602, str(exc)) from exc

    server.register("vault.index", _vault_index)
    server.register("vault.search", _vault_search)
    server.register("vault.list", _vault_list)
    server.register("vault.toggle_pin", _vault_toggle_pin)
    server.register("vault.delete", _vault_delete)
    server.register("vault.restore", _vault_restore)

    # --- Ask File ---
    def _ask_file_analyze(params: dict[str, Any]) -> dict[str, Any]:
        path = params.get("path")
        if not path:
            raise RpcError(-32602, "ask_file.analyze requires 'path'")
        try:
            return state.ask_file.analyze(
                path=str(path),
                search_pattern=params.get("search_pattern"),
                top_k_keywords=int(params.get("top_k_keywords", 8)),
                preview_chars=int(params.get("preview_chars", 1200)),
            )
        except FileNotFoundError as exc:
            raise RpcError(-32004, str(exc)) from exc
        except ValueError as exc:
            raise RpcError(-32602, str(exc)) from exc

    server.register("ask_file.analyze", _ask_file_analyze)

    # --- DOCX Generator ---
    def _docx_generate(params: dict[str, Any]) -> dict[str, Any]:
        template = params.get("template")
        if not template:
            raise RpcError(-32602, "docx.generate requires 'template'")
        try:
            return state.docx_gen.generate(
                template=str(template),
                title=params.get("title"),
                data=params.get("data"),
                filename=params.get("filename"),
            )
        except ValueError as exc:
            raise RpcError(-32602, str(exc)) from exc

    server.register("docx.generate", _docx_generate)

    # --- Auto-Type ---
    def _autotype_type_text(params: dict[str, Any]) -> dict[str, Any]:
        text = params.get("text")
        if text is None:
            raise RpcError(-32602, "autotype.type_text requires 'text'")
        return state.autotyper.type_text(
            text=str(text),
            prev_hwnd=int(params.get("prev_hwnd", 0) or 0),
            self_hwnd=int(params.get("self_hwnd", 0) or 0),
            confirmed=bool(params.get("confirmed", False)),
            chars_per_sec=float(params.get("chars_per_sec", 45.0)),
            headless=params.get("headless"),
        )

    server.register("autotype.type_text", _autotype_type_text)

    # --- Tasks / To-Do (v3.0) ---
    def _task_create(params: dict[str, Any]) -> dict[str, Any]:
        title = str(params.get("title") or params.get("text") or "").strip()
        if not title:
            raise RpcError(-32602, "task.create requires 'title'")
        try:
            return state.tasks.create_task(
                title=title,
                notes=str(params.get("notes") or ""),
                priority=str(params.get("priority") or "normal"),
                due_at=params.get("due_at"),
                tags=params.get("tags") if isinstance(params.get("tags"), list) else None,
            )
        except ValueError as exc:
            raise RpcError(-32602, str(exc)) from exc

    def _task_list(params: dict[str, Any]) -> dict[str, Any]:
        items = state.tasks.list_tasks(
            status=params.get("status"),
            limit=int(params.get("limit", 50)),
        )
        return {"tasks": items, "stats": state.tasks.stats()}

    def _task_complete(params: dict[str, Any]) -> dict[str, Any]:
        try:
            return state.tasks.complete_task(
                task_id=int(params["id"]) if params.get("id") is not None else None,
                query=str(params.get("query") or "") or None,
            )
        except KeyError as exc:
            raise RpcError(-32004, str(exc)) from exc

    def _task_toggle(params: dict[str, Any]) -> dict[str, Any]:
        tid = params.get("id")
        if tid is None:
            raise RpcError(-32602, "task.toggle requires 'id'")
        try:
            return state.tasks.toggle_task(int(tid))
        except KeyError as exc:
            raise RpcError(-32004, str(exc)) from exc

    def _task_delete(params: dict[str, Any]) -> dict[str, Any]:
        return state.tasks.delete_task(
            task_id=int(params["id"]) if params.get("id") is not None else None,
            query=str(params.get("query") or "") or None,
        )

    server.register("task.create", _task_create)
    server.register("task.list", _task_list)
    server.register("task.complete", _task_complete)
    server.register("task.toggle", _task_toggle)
    server.register("task.delete", _task_delete)
    server.register("task.clear_done", lambda _p: state.tasks.clear_done())
    server.register("vault.everything_status", lambda _p: everything_status())

    # --- Local Undo Executor ---
    _undo_dispatch = {
        "reminder.delete": _reminder_delete,
        "reminder.restore": _reminder_restore,
        "reminder.restore_status": _reminder_restore_status,
        "note.delete": _note_delete,
        "note.restore": _note_restore,
        "note.restore_content": _note_restore_content,
        "clipboard.pin": _clipboard_pin,
        "vault.delete": _vault_delete,
        "vault.restore": _vault_restore,
        "task.delete": _task_delete,
    }

    def _undo_execute(params: dict[str, Any]) -> dict[str, Any]:
        undo_state = params.get("undo_state", params)
        if not isinstance(undo_state, dict):
            raise RpcError(-32602, "undo.execute requires 'undo_state' object")
        method = undo_state.get("method")
        undo_params = undo_state.get("params") or {}
        if not isinstance(method, str) or method not in _undo_dispatch:
            raise RpcError(-32602, f"Unsupported undo method: {method}")
        result = _undo_dispatch[method](dict(undo_params))
        return {"undone": True, "method": method, "result": result}

    server.register("undo.execute", _undo_execute)


def register_handlers(server: JsonRpcServer, state: ProductivityState) -> None:
    """Alias matching p4_handlers extensibility convention."""
    register_p3_handlers(server, state)
