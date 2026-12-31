"""Central Phase 1-7 CommandDispatcher shared by dev_bridge.py and dispatcher_worker.py."""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any, Callable

from workers.common.db_schema import (
    DEFAULT_SETTINGS,
    connect_jarvis_db,
    connect_settings_db,
    init_jarvis_db,
    init_settings_db,
    prune_context_history,
    utc_now_iso,
)
from workers.common.plugin_sdk import PluginManager
from workers.common.rpc import log_stderr

HIGH_RISK_INTENTS: frozenset[str] = frozenset(
    {
        "note_delete",
        "vault_delete",
        "gcal_delete",
        "win_kill_process",
        "win_lock",
        "win_sleep",
        "dev_run_script",
    }
)

MEDIUM_RISK_INTENTS: frozenset[str] = frozenset(
    {
        "gcal_create",
        "gdocs_create",
        "gdocs_append",
        "win_set_volume",
    }
)

MAX_UNCONFIRMED_AUTOTYPE_CHARS = 100

WorkerCaller = Callable[[str, str, dict[str, Any]], Any]


def _extract_skill_expression(text: str) -> str:
    cleaned = re.sub(
        r"^(?:tolong\s+|please\s+)?(?:jalankan\s+skill|run\s+skill|execute\s+plugin|pakai\s+(?:skill|plugin)|hitung(?:\s+pakai\s+quick\s+calc)?|calculate|calc)\s*",
        "",
        text.strip(),
        flags=re.IGNORECASE,
    ).strip()
    return cleaned


class CommandDispatcher:
    """Orchestrates macros, 3-layer parser, safety tiers, 8 workers + skills, context, and Undo."""

    def __init__(
        self,
        db_path: Path,
        settings_db_path: Path | None = None,
        skills_dir: Path | None = None,
        vault_dir: Path | None = None,
        call_worker: WorkerCaller | None = None,
        pre_screenshot_cb: Callable[[], None] | None = None,
        post_screenshot_cb: Callable[[], None] | None = None,
        skip_screenshot_delay: bool = False,
        hide_hud_cb: Callable[[], None] | None = None,
        navigate_cb: Callable[[str], None] | None = None,
        self_hwnd: int = 0,
    ) -> None:
        self.db_path = Path(db_path)
        self.settings_db_path = Path(settings_db_path) if settings_db_path else None
        self.repo_root = Path(__file__).resolve().parents[2]
        self.skills_dir = Path(skills_dir) if skills_dir else (self.repo_root / "skills")
        self.vault_dir = Path(vault_dir) if vault_dir else (self.db_path.parent.parent / "Vault")
        self._call_worker_fn = call_worker
        self.pre_screenshot_cb = pre_screenshot_cb
        self.post_screenshot_cb = post_screenshot_cb
        self.skip_screenshot_delay = bool(skip_screenshot_delay)
        self.hide_hud_cb = hide_hud_cb
        self.navigate_cb = navigate_cb
        self.self_hwnd = int(self_hwnd or 0)

        init_jarvis_db(self.db_path)
        if self.settings_db_path is not None:
            init_settings_db(self.settings_db_path)

        self.plugin_manager = PluginManager(
            skills_dir=self.skills_dir,
            db_path=self.db_path,
            vault_dir=self.vault_dir,
        )
        self._pending_disambiguate: dict[str, Any] | None = None
        self._pending_slot: dict[str, Any] | None = None

    def _call_worker(self, worker: str, method: str, params: dict[str, Any] | None = None) -> Any:
        if self._call_worker_fn is None:
            raise RuntimeError(f"No worker caller configured for {worker}.{method}")
        return self._call_worker_fn(worker, method, params or {})

    def _load_settings(self) -> dict[str, Any]:
        if self.settings_db_path is None:
            return dict(DEFAULT_SETTINGS)
        conn = connect_settings_db(self.settings_db_path)
        try:
            row = conn.execute("SELECT value_json FROM settings WHERE key='global'").fetchone()
            if row:
                return {**DEFAULT_SETTINGS, **json.loads(row["value_json"])}
            return dict(DEFAULT_SETTINGS)
        finally:
            conn.close()

    def _log_action(
        self,
        command_text: str,
        status: str,
        duration_ms: int,
        error_message: str | None = None,
        undo_state: dict[str, Any] | None = None,
    ) -> int:
        conn = connect_jarvis_db(self.db_path)
        try:
            cur = conn.execute(
                """
                INSERT INTO action_log (command_text, status, duration_ms, error_message, undo_state, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    command_text,
                    status,
                    int(duration_ms),
                    error_message,
                    json.dumps(undo_state) if undo_state is not None else None,
                    utc_now_iso(),
                ),
            )
            action_id = int(cur.lastrowid)
            if undo_state is not None:
                enriched = {**undo_state, "action_id": action_id, "undone": False}
                conn.execute(
                    "UPDATE action_log SET undo_state = ? WHERE id = ?",
                    (json.dumps(enriched), action_id),
                )
            conn.commit()
            return action_id
        finally:
            conn.close()

    def _has_undo_available(self) -> bool:
        conn = connect_jarvis_db(self.db_path)
        try:
            row = conn.execute(
                """
                SELECT undo_state FROM action_log
                WHERE lower(trim(command_text)) NOT IN ('undo', 'batalin tadi', 'batalkan aksi terakhir', 'batalkan barusan', 'balikin tadi', 'urungkan')
                  AND (status IN ('ok', 'info') OR undo_state IS NOT NULL)
                ORDER BY id DESC LIMIT 1
                """
            ).fetchone()
            if not row or not row["undo_state"]:
                return False
            try:
                state = json.loads(row["undo_state"])
                return not bool(state.get("undone", False))
            except Exception:
                return False
        finally:
            conn.close()

    def _push_context(
        self,
        item_type: str,
        title: str,
        path: str | None = None,
        text: str | None = None,
        meta: dict[str, Any] | None = None,
    ) -> None:
        try:
            self._call_worker(
                "stt_parser",
                "context.push",
                {
                    "item_type": item_type,
                    "title": title,
                    "path": path,
                    "text": text,
                    "meta": meta or {},
                },
            )
        except Exception as exc:  # noqa: BLE001
            log_stderr(f"context.push skipped: {exc}", worker="dispatcher")

        conn = connect_jarvis_db(self.db_path)
        try:
            payload = {
                "item_type": item_type,
                "title": title,
                "path": path,
                "text": text,
                "meta": meta or {},
            }
            conn.execute(
                "INSERT INTO context_history (item_type, title, payload_json, created_at) VALUES (?, ?, ?, ?)",
                (item_type, title, json.dumps(payload), utc_now_iso()),
            )
            conn.commit()
            prune_context_history(conn, max_rows=50)
        finally:
            conn.close()

    def _latest_context_hint(self) -> dict[str, Any] | None:
        try:
            ctx_res = self._call_worker("stt_parser", "context.list", {})
            items = ctx_res.get("items", []) if isinstance(ctx_res, dict) else []
            if items:
                # stt_parser already holds this item in memory; only pass hint if DB has newer or worker empty
                return None
        except Exception:  # noqa: BLE001
            return None

        conn = connect_jarvis_db(self.db_path)
        try:
            row = conn.execute("SELECT payload_json FROM context_history ORDER BY id DESC LIMIT 1").fetchone()
            if row:
                return json.loads(row["payload_json"])
        except Exception:  # noqa: BLE001
            return None
        finally:
            conn.close()
        return None

    def _latest_context_item(self, item_types: tuple[str, ...] | None = None) -> dict[str, Any] | None:
        try:
            ctx_res = self._call_worker("stt_parser", "context.list", {})
            items = ctx_res.get("items", []) if isinstance(ctx_res, dict) else []
            for item in items:
                if item_types is None or item.get("item_type") in item_types:
                    return item
        except Exception:  # noqa: BLE001
            pass

        conn = connect_jarvis_db(self.db_path)
        try:
            rows = conn.execute("SELECT payload_json FROM context_history ORDER BY id DESC LIMIT 10").fetchall()
            for row in rows:
                item = json.loads(row["payload_json"])
                if item_types is None or item.get("item_type") in item_types:
                    return item
        except Exception:  # noqa: BLE001
            pass
        finally:
            conn.close()
        return None

    def _speak_if_enabled(self, text: str, skip_tts: bool = False) -> None:
        if skip_tts or not text.strip():
            return
        try:
            settings = self._load_settings()
            if settings.get("tts_muted", False):
                return
            self._call_worker("stt_parser", "tts.speak", {"text": text})
        except Exception as exc:  # noqa: BLE001
            log_stderr(f"tts.speak skipped: {exc}", worker="dispatcher")

    def _find_matching_macro(self, command_text: str) -> dict[str, Any] | None:
        phrase = command_text.strip().lower()
        if not phrase:
            return None
        conn = connect_jarvis_db(self.db_path)
        try:
            row = conn.execute(
                "SELECT id, trigger_phrase, steps_json FROM macros WHERE enabled = 1 AND lower(trigger_phrase) = ?",
                (phrase,),
            ).fetchone()
            if not row:
                return None
            return {
                "id": int(row["id"]),
                "trigger_phrase": str(row["trigger_phrase"]),
                "steps": json.loads(row["steps_json"]),
            }
        finally:
            conn.close()

    def _classify_risk(self, intent: str, slots: dict[str, Any], raw_text: str = "") -> tuple[str, str]:
        lower = raw_text.lower()
        effective_intent = intent

        if intent == "win_control":
            if any(k in lower for k in ("kill", "matikan aplikasi", "tutup paksa", "bunuh proses")):
                effective_intent = "win_kill_process"
            elif any(k in lower for k in ("kunci layar", "lock workstation", "lock screen")):
                effective_intent = "win_lock"
            elif any(k in lower for k in ("sleep", "tidurkan", "suspend", "hibernate")):
                effective_intent = "win_sleep"
            elif any(k in lower for k in ("volume", "suara")):
                effective_intent = "win_set_volume"

        if intent == "autotype":
            txt = str(slots.get("text", ""))
            if len(txt) > MAX_UNCONFIRMED_AUTOTYPE_CHARS:
                return (
                    "high",
                    f"Auto-Type {len(txt)} karakter (> {MAX_UNCONFIRMED_AUTOTYPE_CHARS} karakter) ke jendela aktif membutuhkan konfirmasi.",
                )
            return ("medium", f"Auto-Type {len(txt)} karakter ke jendela aktif.")

        if effective_intent in HIGH_RISK_INTENTS:
            return ("high", f"Aksi berisiko tinggi ({effective_intent}) membutuhkan konfirmasi eksplisit.")
        if effective_intent in MEDIUM_RISK_INTENTS:
            return ("medium", f"Aksi berisiko sedang ({effective_intent}) membutuhkan konfirmasi.")
        return ("safe", "")

    def _classify_worker_rpc_risk(self, worker: str, method: str, params: dict[str, Any]) -> tuple[str, str]:
        if worker == "productivity" and method == "autotype.type_text":
            txt = str(params.get("text", ""))
            if len(txt) > MAX_UNCONFIRMED_AUTOTYPE_CHARS:
                return (
                    "high",
                    f"Auto-Type {len(txt)} karakter (> {MAX_UNCONFIRMED_AUTOTYPE_CHARS} karakter) ke jendela aktif membutuhkan konfirmasi.",
                )
            return ("medium", f"Auto-Type {len(txt)} karakter ke jendela aktif.")

        high_rpcs = {
            ("productivity", "note.delete"),
            ("productivity", "vault.delete"),
            ("web_oauth", "gcal.delete_event"),
            ("productivity", "win.kill_process"),
            ("productivity", "win.lock"),
            ("productivity", "win.sleep"),
            ("devtools", "dev.run_script"),
        }
        medium_rpcs = {
            ("web_oauth", "gcal.create_event"),
            ("web_oauth", "gdocs.create"),
            ("web_oauth", "gdocs.append"),
            ("productivity", "win.set_volume"),
        }
        if (worker, method) in high_rpcs:
            return ("high", f"Aksi berisiko tinggi ({worker}.{method}) membutuhkan konfirmasi eksplisit.")
        if (worker, method) in medium_rpcs:
            return ("medium", f"Aksi berisiko sedang ({worker}.{method}) membutuhkan konfirmasi.")
        return ("safe", "")

    @staticmethod
    def _normalize_cards(raw_cards: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Normalize Vault cards and search/QR result cards so no fields are undefined."""
        normalized_all: list[dict[str, Any]] = []
        result_cards: list[dict[str, Any]] = []
        now = utc_now_iso()
        vault_categories = {"note", "screenshot", "doc", "vault", "clip", "export", "user_file", "image", "everything"}

        for idx, raw in enumerate(raw_cards, start=1):
            if not isinstance(raw, dict):
                continue
            item = dict(raw)
            cat = str(item.get("category") or "")
            has_file_path = bool(item.get("file_path") or item.get("path"))
            is_web_like = bool(item.get("url")) or "domain" in item or "channel" in item
            is_qr = "format" in item or "suspicious" in item
            is_knowledge = "score" in item or "chunk_id" in item or "source_path" in item

            if is_web_like:
                card_type = "youtube" if "channel" in item else "web"
            elif is_qr:
                card_type = "qr"
            elif is_knowledge:
                card_type = "knowledge"
            elif cat == "info" or item.get("card_type") == "info":
                card_type = "info"
            elif cat in vault_categories or has_file_path:
                card_type = "vault"
            else:
                card_type = "result"

            resolved_path = str(
                item.get("path")
                or item.get("file_path")
                or item.get("source_path")
                or item.get("url")
                or ""
            )
            ext = Path(resolved_path).suffix.lower() if resolved_path and "://" not in resolved_path else ""
            if item.get("card_kind"):
                card_kind = str(item["card_kind"])
            elif card_type == "info":
                card_kind = "info"
            elif card_type in ("web", "youtube"):
                card_kind = "media"
            elif bool(item.get("is_dir")) or cat in ("folder", "vault"):
                card_kind = "folder"
            elif cat in ("screenshot", "image") or ext in (".png", ".jpg", ".jpeg", ".webp", ".gif"):
                card_kind = "image"
            elif has_file_path or card_type == "knowledge":
                card_kind = "document"
            else:
                card_kind = "action"

            resolved_title = str(
                item.get("title")
                or item.get("heading")
                or item.get("text")
                or (Path(resolved_path).name if resolved_path and "://" not in resolved_path else resolved_path)
                or f"Item {idx}"
            )
            raw_id = item.get("id")
            if raw_id is None:
                raw_id = item.get("chunk_id") if item.get("chunk_id") is not None else item.get("index", idx)

            norm = {
                **item,
                "id": raw_id,
                "title": resolved_title,
                "path": resolved_path,
                "category": cat or card_type,
                "size_bytes": int(item.get("size_bytes") or 0),
                "updated_at": str(item.get("updated_at") or item.get("indexed_at") or item.get("created_at") or now),
                "pinned": bool(item.get("pinned", False)),
                "card_type": card_type,
                "card_kind": card_kind,
                "extension": ext,
            }
            normalized_all.append(norm)
            if card_type != "vault":
                result_cards.append(norm)

        return normalized_all, result_cards

    def _build_result(
        self,
        *,
        action: str,
        message: str,
        status: str,
        duration_ms: int,
        prev_hwnd: int = 0,
        chained: bool = False,
        steps: list[dict[str, Any]] | None = None,
        top_3: list[dict[str, Any]] | None = None,
        slot_prompt: str | None = None,
        pending_intent: str | None = None,
        missing_slots: list[str] | None = None,
        confirm: dict[str, Any] | None = None,
        cards: list[dict[str, Any]] | None = None,
        data: Any = None,
    ) -> dict[str, Any]:
        norm_cards, result_cards = self._normalize_cards(cards or [])
        return {
            "action": action,
            "message": message,
            "status": status,
            "duration_ms": int(duration_ms),
            "prev_hwnd": int(prev_hwnd),
            "chained": bool(chained),
            "steps": steps or [],
            "top_3": top_3 or [],
            "slot_prompt": slot_prompt,
            "pending_intent": pending_intent,
            "missing_slots": missing_slots or [],
            "confirm": confirm,
            "cards": norm_cards,
            "result_cards": result_cards,
            "data": data,
            "undo_available": self._has_undo_available(),
        }

    def execute(
        self,
        command: str,
        *,
        prev_hwnd: int = 0,
        confirmed: bool = False,
        region: dict[str, int] | None = None,
        cards_context: list[dict[str, Any]] | None = None,
        skip_tts: bool = False,
    ) -> dict[str, Any]:
        t0 = time.perf_counter()
        raw_cmd = str(command or "").strip()
        if not raw_cmd:
            return self._build_result(
                action="empty",
                message="Perintah kosong.",
                status="info",
                duration_ms=0,
                prev_hwnd=prev_hwnd,
            )

        # 0. Explicit Undo shortcut (avoid anaphora rewriting "tadi" in "batalin tadi" into a path)
        if re.match(
            r"^(?:undo(?:\s+last\s+action)?|batalin(?:\s+tadi)?|batalkan(?:\s+(?:aksi\s+terakhir|barusan))?|kembalikan\s+yang\s+tadi|balikin\s+tadi|urungkan|revert(?:\s+last\s+command)?)$",
            raw_cmd,
            re.IGNORECASE,
        ):
            res_undo = self.undo(log_entry=True)
            self._speak_if_enabled(res_undo["message"], skip_tts=skip_tts)
            return res_undo

        # 1. Check macro trigger match
        macro = self._find_matching_macro(raw_cmd)
        if macro is not None:
            return self._execute_macro_steps(
                raw_cmd,
                macro,
                prev_hwnd=prev_hwnd,
                confirmed=confirmed,
                region=region,
                cards_context=cards_context,
                skip_tts=skip_tts,
                t0=t0,
            )

        # 2. Call stt_parser first (splits chained commands cleanly before skill fallback)
        context_hint = self._latest_context_hint()
        parse_params: dict[str, Any] = {"text": raw_cmd}
        if context_hint is not None:
            parse_params["context_hint"] = context_hint
        parsed = self._call_worker("stt_parser", "parser.parse", parse_params)
        steps = list(parsed.get("steps", [])) if isinstance(parsed, dict) else []
        chained = bool(parsed.get("chained", len(steps) > 1)) if isinstance(parsed, dict) else False

        if not steps:
            direct_skill = self._match_skill_by_phrase(raw_cmd, allow_substring=False)
            if direct_skill is not None:
                skill_id, cmd_def = direct_skill
                return self._run_matched_skill(
                    raw_cmd,
                    skill_id,
                    cmd_def["intent"],
                    prev_hwnd=prev_hwnd,
                    skip_tts=skip_tts,
                    t0=t0,
                )
            ms = int((time.perf_counter() - t0) * 1000)
            self._log_action(raw_cmd, "info", ms)
            return self._build_result(
                action="unrecognized",
                message="Perintah tidak dikenali.",
                status="info",
                duration_ms=ms,
                prev_hwnd=prev_hwnd,
            )

        # 3. Promote unrecognized / non-regex step to a skill when its prefix matches a skill phrase
        for i, step in enumerate(steps):
            step_raw = str(step.get("raw_text") or "").strip()
            if step_raw and (step.get("disambiguate") or step.get("layer") != "regex"):
                matched_skill = self._match_skill_by_phrase(step_raw, allow_substring=False)
                if matched_skill is not None:
                    skill_id, cmd_def = matched_skill
                    steps[i] = {
                        **step,
                        "intent": "skill_run",
                        "label": cmd_def.get("description", skill_id),
                        "confidence": 0.95,
                        "layer": "skill",
                        "disambiguate": False,
                        "top_3": [],
                        "missing_slots": [],
                        "slot_prompt": None,
                        "slots": {
                            **dict(step.get("slots") or {}),
                            "skill_id": skill_id,
                            "skill_intent": cmd_def["intent"],
                        },
                    }

        # 4. Handle disambiguation
        for step in steps:
            if step.get("disambiguate"):
                top_3 = list(step.get("top_3", []))
                self._pending_disambiguate = {
                    "raw_text": raw_cmd,
                    "top_3": top_3,
                    "prev_hwnd": prev_hwnd,
                    "region": region,
                    "cards_context": cards_context,
                }
                ms = int((time.perf_counter() - t0) * 1000)
                fallback_cards = [
                    {
                        "id": "fb-web",
                        "title": f"Cari \"{raw_cmd}\" di Web",
                        "subtitle": "Jalankan pencarian web cepat",
                        "category": "action",
                        "card_type": "result",
                        "card_kind": "action",
                        "command": f"cari di web {raw_cmd}",
                    },
                    {
                        "id": "fb-note",
                        "title": "Simpan sebagai Catatan Cepat",
                        "subtitle": raw_cmd[:70],
                        "category": "action",
                        "card_type": "result",
                        "card_kind": "document",
                        "command": f"buat catatan {raw_cmd}",
                    },
                ]
                return self._build_result(
                    action="disambiguate",
                    message="Aku kurang yakin maksudnya. Pilih yang paling dekat:",
                    status="disambiguate",
                    duration_ms=ms,
                    prev_hwnd=prev_hwnd,
                    chained=chained,
                    steps=steps,
                    top_3=top_3,
                    cards=fallback_cards,
                )

        # 4.5. Chained-step context inheritance (e.g., "buat catatan rapat terus ingatkan saya 20 menit lagi")
        if len(steps) > 1:
            for idx in range(1, len(steps)):
                cur = steps[idx]
                prev_slots = steps[idx - 1].get("slots", {})
                inherited = prev_slots.get("text") or prev_slots.get("title") or prev_slots.get("query")
                if (
                    cur.get("intent") == "reminder_create"
                    and cur.get("missing_slots") == ["message"]
                    and inherited
                ):
                    cur.setdefault("slots", {})["message"] = str(inherited)
                    cur["missing_slots"] = []
                    cur["slot_prompt"] = None

        # 5. Handle missing slots
        for idx, step in enumerate(steps):
            missing = list(step.get("missing_slots", []))
            if missing:
                self._pending_slot = {
                    "raw_text": raw_cmd,
                    "intent": step["intent"],
                    "slots": dict(step.get("slots", {})),
                    "missing_slots": missing,
                    "remaining_steps": steps[idx + 1 :],
                    "prev_hwnd": prev_hwnd,
                    "region": region,
                    "cards_context": cards_context,
                }
                prompt = step.get("slot_prompt") or f"Mohon lengkapi '{missing[0]}'."
                ms = int((time.perf_counter() - t0) * 1000)
                self._speak_if_enabled(prompt, skip_tts=skip_tts)
                return self._build_result(
                    action="slot_filling",
                    message=prompt,
                    status="slot_filling",
                    duration_ms=ms,
                    prev_hwnd=prev_hwnd,
                    chained=chained,
                    steps=steps,
                    slot_prompt=prompt,
                    pending_intent=step["intent"],
                    missing_slots=missing,
                )

        # 6. Execute validated steps with tiered safety enforcement
        return self._execute_parsed_steps(
            raw_cmd,
            steps,
            chained=chained,
            prev_hwnd=prev_hwnd,
            confirmed=confirmed,
            region=region,
            cards_context=cards_context,
            skip_tts=skip_tts,
            t0=t0,
        )

    def resolve_disambiguation(
        self,
        choice: int | str,
        *,
        prev_hwnd: int = 0,
        confirmed: bool = False,
        skip_tts: bool = False,
    ) -> dict[str, Any]:
        t0 = time.perf_counter()
        sel_res = self._call_worker("stt_parser", "parser.resolve_disambiguation", {"choice": choice})
        selected = sel_res.get("selected") if isinstance(sel_res, dict) else None
        if not isinstance(selected, dict):
            ms = int((time.perf_counter() - t0) * 1000)
            return self._build_result(
                action="disambiguate_error",
                message="Pilihan disambiguasi tidak valid.",
                status="error",
                duration_ms=ms,
                prev_hwnd=prev_hwnd,
            )

        pending = self._pending_disambiguate or {}
        self._pending_disambiguate = None
        eff_hwnd = prev_hwnd or int(pending.get("prev_hwnd", 0))
        raw_text = str(pending.get("raw_text") or selected.get("example_command") or "")

        # Parse example or raw_text to extract slots for selected intent
        parsed = self._call_worker(
            "stt_parser",
            "parser.parse",
            {"text": str(selected.get("example_command") or raw_text)},
        )
        ex_steps = parsed.get("steps", []) if isinstance(parsed, dict) else []
        slots = dict(ex_steps[0].get("slots", {})) if ex_steps else {}
        step = {
            "intent": selected["intent"],
            "label": selected.get("label", selected["intent"]),
            "confidence": float(selected.get("confidence", 0.85)),
            "slots": slots,
            "missing_slots": [],
            "raw_text": raw_text,
        }
        return self._execute_parsed_steps(
            raw_text,
            [step],
            chained=False,
            prev_hwnd=eff_hwnd,
            confirmed=confirmed,
            region=pending.get("region"),
            cards_context=pending.get("cards_context"),
            skip_tts=skip_tts,
            t0=t0,
        )

    def fill_slot(
        self,
        intent: str,
        slot_name: str,
        value: str,
        *,
        slots: dict[str, Any] | None = None,
        prev_hwnd: int = 0,
        confirmed: bool = False,
        skip_tts: bool = False,
    ) -> dict[str, Any]:
        t0 = time.perf_counter()
        pending = self._pending_slot or {}
        merged_slots = dict(pending.get("slots") or {})
        if slots:
            merged_slots.update(slots)

        fill_res = self._call_worker(
            "stt_parser",
            "parser.fill_slot",
            {"intent": intent, "slot_name": slot_name, "value": value, "slots": merged_slots},
        )
        missing = list(fill_res.get("missing_slots", []))
        updated_slots = dict(fill_res.get("slots", {}))
        if missing:
            prompt = fill_res.get("slot_prompt") or f"Mohon lengkapi '{missing[0]}'."
            self._pending_slot = {
                **pending,
                "intent": intent,
                "slots": updated_slots,
                "missing_slots": missing,
            }
            ms = int((time.perf_counter() - t0) * 1000)
            return self._build_result(
                action="slot_filling",
                message=prompt,
                status="slot_filling",
                duration_ms=ms,
                prev_hwnd=prev_hwnd or int(pending.get("prev_hwnd", 0)),
                slot_prompt=prompt,
                pending_intent=intent,
                missing_slots=missing,
            )

        self._pending_slot = None
        eff_hwnd = prev_hwnd or int(pending.get("prev_hwnd", 0))
        raw_text = str(pending.get("raw_text") or f"{intent}: {value}")
        remaining = list(pending.get("remaining_steps") or [])
        step = {
            "intent": intent,
            "slots": updated_slots,
            "missing_slots": [],
            "raw_text": raw_text,
        }
        all_steps = [step, *remaining]
        return self._execute_parsed_steps(
            raw_text,
            all_steps,
            chained=len(all_steps) > 1,
            prev_hwnd=eff_hwnd,
            confirmed=confirmed,
            region=pending.get("region"),
            cards_context=pending.get("cards_context"),
            skip_tts=skip_tts,
            t0=t0,
        )

    def _execute_macro_steps(
        self,
        raw_cmd: str,
        macro: dict[str, Any],
        *,
        prev_hwnd: int,
        confirmed: bool,
        region: dict[str, int] | None,
        cards_context: list[dict[str, Any]] | None,
        skip_tts: bool,
        t0: float,
        log_entry: bool = True,
    ) -> dict[str, Any]:
        # Pre-check tiered safety for dict steps before executing any step
        if not confirmed:
            for step in macro["steps"]:
                if isinstance(step, dict) and step.get("worker") and step.get("method"):
                    w = str(step["worker"])
                    m = str(step["method"])
                    p = dict(step.get("params") or {})
                    risk, summary = self._classify_worker_rpc_risk(w, m, p)
                    if risk in ("high", "medium"):
                        ms = int((time.perf_counter() - t0) * 1000)
                        return self._build_result(
                            action="confirm_required",
                            message=summary,
                            status="confirm_required",
                            duration_ms=ms,
                            prev_hwnd=prev_hwnd,
                            chained=len(macro["steps"]) > 1,
                            confirm={
                                "risk": risk,
                                "summary": summary,
                                "command": raw_cmd,
                                "countdown_s": 3 if risk == "medium" else None,
                                "intent": f"{w}.{m}",
                                "slots": p,
                            },
                        )

        step_results: list[dict[str, Any]] = []
        cards: list[dict[str, Any]] = []
        messages: list[str] = []

        for step in macro["steps"]:
            if isinstance(step, str):
                res = self.execute(
                    step,
                    prev_hwnd=prev_hwnd,
                    confirmed=confirmed,
                    region=region,
                    cards_context=cards_context,
                    skip_tts=True,
                )
                if res.get("status") in ("confirm_required", "disambiguate", "slot_filling"):
                    return {
                        **res,
                        "confirm": (
                            {**res["confirm"], "command": raw_cmd}
                            if isinstance(res.get("confirm"), dict)
                            else res.get("confirm")
                        ),
                    }
                step_results.append({"step": step, "result": res})
                if res.get("cards"):
                    cards.extend(res["cards"])
                if res.get("message"):
                    messages.append(str(res["message"]))
            elif isinstance(step, dict) and step.get("worker") and step.get("method"):
                w = str(step["worker"])
                m = str(step["method"])
                p = dict(step.get("params") or {})
                if confirmed and m in ("autotype.type_text", "win.lock", "win.sleep", "win.kill_process", "dev.run_script", "gcal.delete_event"):
                    p["confirmed"] = True
                out = self._call_worker(w, m, p)
                step_results.append({"step": step, "output": out})
                messages.append(f"{w}.{m} selesai")
            elif isinstance(step, dict) and step.get("command"):
                res = self.execute(
                    str(step["command"]),
                    prev_hwnd=prev_hwnd,
                    confirmed=confirmed,
                    region=region,
                    cards_context=cards_context,
                    skip_tts=True,
                )
                if res.get("status") in ("confirm_required", "disambiguate", "slot_filling"):
                    return {
                        **res,
                        "confirm": (
                            {**res["confirm"], "command": raw_cmd}
                            if isinstance(res.get("confirm"), dict)
                            else res.get("confirm")
                        ),
                    }
                step_results.append({"step": step, "result": res})
                if res.get("cards"):
                    cards.extend(res["cards"])
                if res.get("message"):
                    messages.append(str(res["message"]))

        ms = int((time.perf_counter() - t0) * 1000)
        summary = f"Macro '{macro['trigger_phrase']}' dijalankan ({len(step_results)} langkah)."
        if log_entry:
            self._log_action(raw_cmd, "ok", ms)
            self._speak_if_enabled(summary, skip_tts=skip_tts)
        return self._build_result(
            action="macro",
            message=summary,
            status="ok",
            duration_ms=ms,
            prev_hwnd=prev_hwnd,
            chained=len(step_results) > 1,
            steps=step_results,
            cards=cards,
            data={"macro": macro["trigger_phrase"], "results": step_results, "messages": messages},
        )

    def _execute_parsed_steps(
        self,
        raw_cmd: str,
        steps: list[dict[str, Any]],
        *,
        chained: bool,
        prev_hwnd: int,
        confirmed: bool,
        region: dict[str, int] | None,
        cards_context: list[dict[str, Any]] | None,
        skip_tts: bool,
        t0: float,
    ) -> dict[str, Any]:
        # Tiered safety check across steps before mutating state
        for step in steps:
            intent = str(step.get("intent", ""))
            slots = dict(step.get("slots", {}))
            raw_step = str(step.get("raw_text") or raw_cmd)
            risk, confirm_summary = self._classify_risk(intent, slots, raw_step)
            if risk in ("high", "medium") and not confirmed:
                ms = int((time.perf_counter() - t0) * 1000)
                return self._build_result(
                    action="confirm_required",
                    message=confirm_summary,
                    status="confirm_required",
                    duration_ms=ms,
                    prev_hwnd=prev_hwnd,
                    chained=chained,
                    steps=steps,
                    confirm={
                        "risk": risk,
                        "summary": confirm_summary,
                        "command": raw_cmd,
                        "countdown_s": 3 if risk == "medium" else None,
                        "intent": intent,
                        "slots": slots,
                    },
                )

        executed_steps: list[dict[str, Any]] = []
        all_cards: list[dict[str, Any]] = []
        messages: list[str] = []
        last_action = "ok"
        last_status = "ok"
        last_data: Any = None
        undo_steps: list[dict[str, Any]] = []

        for idx, step in enumerate(steps, start=1):
            intent = str(step.get("intent", ""))
            slots = dict(step.get("slots", {}))
            raw_step = str(step.get("raw_text") or raw_cmd)
            try:
                out = self._dispatch_single_step(
                    intent=intent,
                    slots=slots,
                    raw_text=raw_step,
                    prev_hwnd=prev_hwnd,
                    confirmed=confirmed,
                    region=region,
                    cards_context=cards_context,
                )
            except Exception as exc:  # noqa: BLE001
                ms = int((time.perf_counter() - t0) * 1000)
                err_msg = str(exc)
                partial_undo: dict[str, Any] | None = None
                if len(undo_steps) == 1:
                    partial_undo = undo_steps[0]
                elif len(undo_steps) > 1:
                    partial_undo = {"composite": True, "steps": undo_steps}
                self._log_action(raw_cmd, "error", ms, error_message=err_msg, undo_state=partial_undo)
                return self._build_result(
                    action=f"error:{intent}",
                    message=f"Gagal menjalankan {intent}: {err_msg}",
                    status="error",
                    duration_ms=ms,
                    prev_hwnd=prev_hwnd,
                    chained=chained,
                    steps=executed_steps,
                    cards=all_cards,
                    data={"error": err_msg, "failed_step": idx, "intent": intent},
                )

            last_action = str(out.get("action", intent))
            last_status = str(out.get("status", "ok"))
            last_data = out.get("data")
            if out.get("message"):
                messages.append(str(out["message"]))
            if out.get("cards"):
                all_cards.extend(out["cards"])
            if out.get("undo_state"):
                undo_steps.append(dict(out["undo_state"]))
            executed_steps.append(
                {
                    "step_index": idx,
                    "intent": intent,
                    "action": last_action,
                    "status": last_status,
                    "message": out.get("message", ""),
                    "data": last_data,
                }
            )

        ms = int((time.perf_counter() - t0) * 1000)
        final_msg = " -> ".join(messages) if len(messages) > 1 else (messages[0] if messages else "Selesai.")

        final_undo_state: dict[str, Any] | None = None
        if len(undo_steps) == 1:
            final_undo_state = undo_steps[0]
        elif len(undo_steps) > 1:
            final_undo_state = {"composite": True, "steps": undo_steps}

        # Don't create a redundant undo action_log entry for undo itself
        if last_action != "undo":
            self._log_action(raw_cmd, last_status, ms, undo_state=final_undo_state)

        self._speak_if_enabled(final_msg, skip_tts=skip_tts)
        return self._build_result(
            action=last_action if not chained else "chained",
            message=final_msg,
            status=last_status,
            duration_ms=ms,
            prev_hwnd=prev_hwnd,
            chained=chained,
            steps=executed_steps,
            cards=all_cards,
            data=last_data if not chained else {"steps": executed_steps, "last": last_data},
        )

    def _dispatch_single_step(
        self,
        *,
        intent: str,
        slots: dict[str, Any],
        raw_text: str,
        prev_hwnd: int,
        confirmed: bool,
        region: dict[str, int] | None,
        cards_context: list[dict[str, Any]] | None,
    ) -> dict[str, Any]:
        lower = raw_text.lower()

        if intent == "dismiss":
            if self.hide_hud_cb is not None:
                self.hide_hud_cb()
            return {"action": "hide", "status": "ok", "message": "HUD disembunyikan ke System Tray."}

        if intent == "undo":
            return self.undo(log_entry=False)

        if intent == "select_card":
            ordinal = int(slots.get("ordinal") or slots.get("number") or 1)
            selected = None
            if cards_context and 1 <= ordinal <= len(cards_context):
                selected = cards_context[ordinal - 1]
                if selected.get("path") or selected.get("file_path"):
                    self._push_context(
                        item_type=str(selected.get("category", "file")),
                        title=str(selected.get("title", f"Card {ordinal}")),
                        path=str(selected.get("path") or selected.get("file_path")),
                    )
            return {
                "action": f"select_card:{ordinal}",
                "status": "ok",
                "message": f"Kartu nomor {ordinal} dipilih.",
                "data": {"ordinal": ordinal, "card": selected},
            }

        if intent == "pin_card":
            ordinal = int(slots.get("ordinal") or slots.get("number") or 1)
            selected = None
            if cards_context and 1 <= ordinal <= len(cards_context):
                selected = cards_context[ordinal - 1]
            return {
                "action": f"pin_card:{ordinal}",
                "status": "ok",
                "message": f"Kartu nomor {ordinal} disematkan.",
                "data": {"ordinal": ordinal, "card": selected},
            }

        if intent == "note_create":
            content = str(slots.get("text") or raw_text).strip()
            res = self._call_worker(
                "productivity",
                "note.create",
                {"content": content, "tags": slots.get("tags")},
            )
            self._push_context("note", str(res.get("title", "Note")), path=res.get("file_path"), text=content)
            undo_state = res.get("undo_state") or {
                "worker": "productivity",
                "method": "note.delete",
                "params": {"id": res["id"]},
            }
            return {
                "action": "note_create",
                "status": "ok",
                "message": f"Catatan '{res.get('title', '')}' disimpan.",
                "data": res,
                "undo_state": undo_state,
            }

        if intent == "note_append":
            text = str(slots.get("text") or raw_text).strip()
            ctx_note = self._latest_context_item(("note",))
            identifier: Any = slots.get("id") or (ctx_note.get("path") if ctx_note else None)
            if identifier is None:
                listed = self._call_worker("productivity", "note.list", {"limit": 1})
                notes = listed.get("notes", []) if isinstance(listed, dict) else []
                if not notes:
                    raise ValueError("Belum ada catatan untuk ditambahkan.")
                identifier = notes[0]["id"]
            res = self._call_worker("productivity", "note.append", {"id": identifier, "text": text})
            self._push_context("note", str(res.get("title", "Note")), path=res.get("file_path"), text=text)
            return {
                "action": "note_append",
                "status": "ok",
                "message": f"Teks ditambahkan ke catatan '{res.get('title', '')}'.",
                "data": res,
                "undo_state": res.get("undo_state"),
            }

        if intent == "note_search":
            query = str(slots.get("query") or slots.get("text") or "").strip()
            res = self._call_worker("productivity", "note.search", {"query": query})
            notes = res.get("notes", []) if isinstance(res, dict) else []
            cards = [
                {
                    "id": n.get("id"),
                    "title": n.get("title"),
                    "path": n.get("file_path"),
                    "category": "note",
                    "snippet": n.get("content_preview", ""),
                }
                for n in notes
            ]
            return {
                "action": "note_search",
                "status": "ok",
                "message": f"Ditemukan {len(notes)} catatan untuk '{query}'.",
                "cards": cards,
                "data": res,
            }

        if intent == "note_delete":
            ctx_note = self._latest_context_item(("note",))
            identifier = slots.get("id") or slots.get("query") or (ctx_note.get("path") if ctx_note else None)
            if not identifier:
                listed = self._call_worker("productivity", "note.list", {"limit": 1})
                notes = listed.get("notes", []) if isinstance(listed, dict) else []
                if not notes:
                    raise ValueError("Tidak ada catatan yang ditemukan untuk dihapus.")
                identifier = notes[0]["id"]
            res = self._call_worker("productivity", "note.delete", {"identifier": identifier})
            return {
                "action": "note_delete",
                "status": "ok",
                "message": f"Catatan dipindahkan ke Trash.",
                "data": res,
                "undo_state": res.get("undo_state"),
            }

        if intent == "reminder_create":
            message = str(slots.get("message") or slots.get("text") or "Pengingat").strip()
            due_at = str(slots.get("due_at") or "").strip()
            res = self._call_worker(
                "productivity",
                "reminder.create",
                {
                    "message": message,
                    "due_at": due_at,
                    "recurrence_rule": slots.get("recurrence_rule"),
                },
            )
            self._push_context("reminder", message, text=due_at, meta={"id": res.get("id")})
            undo_state = res.get("undo_state") or {
                "worker": "productivity",
                "method": "reminder.delete",
                "params": {"id": res["id"]},
            }
            return {
                "action": "reminder_create",
                "status": "ok",
                "message": f"Pengingat '{message}' dijadwalkan pada {res.get('due_at', due_at)}.",
                "data": res,
                "undo_state": undo_state,
            }

        if intent == "reminder_list":
            res = self._call_worker("productivity", "reminder.list", {})
            items = res.get("reminders", []) if isinstance(res, dict) else []
            return {
                "action": "reminder_list",
                "status": "ok",
                "message": f"Ada {len(items)} pengingat tercatat.",
                "data": res,
            }

        if intent == "reminder_snooze":
            minutes = int(slots.get("number") or 15)
            rid = slots.get("id")
            if rid is None:
                listed = self._call_worker("productivity", "reminder.list", {})
                items = listed.get("reminders", []) if isinstance(listed, dict) else []
                if not items:
                    raise ValueError("Tidak ada pengingat untuk di-snooze.")
                rid = items[0]["id"]
            res = self._call_worker("productivity", "reminder.snooze", {"id": int(rid), "minutes": minutes})
            return {
                "action": "reminder_snooze",
                "status": "ok",
                "message": f"Pengingat ditunda {minutes} menit.",
                "data": res,
            }

        if intent == "clipboard_list":
            query = str(slots.get("query") or "").strip()
            if query:
                res = self._call_worker("productivity", "clipboard.search", {"query": query})
            else:
                res = self._call_worker("productivity", "clipboard.list", {"limit": 20})
            items = res.get("items", []) if isinstance(res, dict) else []
            return {
                "action": "clipboard_list",
                "status": "ok",
                "message": f"Menampilkan {len(items)} item clipboard.",
                "data": res,
            }

        if intent == "clipboard_pin":
            cid = slots.get("id")
            if cid is None:
                listed = self._call_worker("productivity", "clipboard.list", {"limit": 10})
                items = listed.get("items", []) if isinstance(listed, dict) else []
                if not items:
                    raise ValueError("Riwayat clipboard masih kosong.")
                idx = max(0, int(slots.get("ordinal") or 1) - 1)
                cid = items[min(idx, len(items) - 1)]["id"]
            res = self._call_worker("productivity", "clipboard.pin", {"id": int(cid)})
            return {
                "action": "clipboard_pin",
                "status": "ok",
                "message": "Item clipboard di-pin.",
                "data": res,
                "undo_state": res.get("undo_state"),
            }

        if intent in ("screenshot_full", "screenshot_region"):
            mode = "region" if intent == "screenshot_region" else "fullscreen"
            cap_params: dict[str, Any] = {"mode": mode}
            if mode == "region":
                cap_params["region"] = region or {"x": 0, "y": 0, "w": 640, "h": 480}
            if self.pre_screenshot_cb is not None:
                self.pre_screenshot_cb()
            if not self.skip_screenshot_delay:
                time.sleep(0.15)
            try:
                res = self._call_worker("productivity", "screenshot.capture", cap_params)
            finally:
                if self.post_screenshot_cb is not None:
                    self.post_screenshot_cb()
            shot_path = res.get("file_path") or res.get("path")
            self._push_context("screenshot", str(res.get("title", "Screenshot")), path=shot_path)
            return {
                "action": intent,
                "status": "ok",
                "message": f"Screenshot ({mode}) disimpan.",
                "cards": [{"title": res.get("title", "Screenshot"), "path": shot_path, "category": "screenshot"}],
                "data": res,
            }

        if intent == "vault_search":
            query = str(slots.get("query") or slots.get("text") or "").strip()
            res = self._call_worker("productivity", "vault.search", {"query": query, "include_everything": True})
            files = res.get("files", []) if isinstance(res, dict) else []
            return {
                "action": "vault_search",
                "status": "ok",
                "message": f"Ditemukan {len(files)} file untuk '{query}'.",
                "cards": files,
                "data": res,
            }

        if intent == "vault_delete":
            ctx_file = self._latest_context_item(("file", "doc", "docx", "pdf", "screenshot", "note"))
            identifier = slots.get("path") or slots.get("query") or (ctx_file.get("path") if ctx_file else None)
            if not identifier:
                raise ValueError("File mana yang ingin dihapus dari Vault?")
            res = self._call_worker("productivity", "vault.delete", {"identifier": identifier})
            return {
                "action": "vault_delete",
                "status": "ok",
                "message": "File Vault dipindahkan ke Trash.",
                "data": res,
                "undo_state": res.get("undo_state"),
            }

        if intent == "ask_file":
            ctx_file = self._latest_context_item(("file", "doc", "docx", "pdf", "note", "screenshot"))
            path = str(slots.get("path") or (ctx_file.get("path") if ctx_file else "")).strip()
            if not path:
                raise ValueError("Path file tidak ditemukan untuk dianalisis.")
            res = self._call_worker("productivity", "ask_file.analyze", {"path": path})
            self._push_context("file", Path(path).name, path=path, text=res.get("preview"))
            return {
                "action": "ask_file",
                "status": "ok",
                "message": f"Analisis file '{Path(path).name}' selesai.",
                "data": res,
            }

        if intent == "docx_generate":
            tpl = "laporan"
            if "rapat" in lower or "meeting" in lower:
                tpl = "rapat"
            elif "surat" in lower or "letter" in lower:
                tpl = "surat"
            elif "tabel" in lower or "table" in lower:
                tpl = "tabel"
            title = str(slots.get("text") or "Dokumen JARVIS").strip()
            res = self._call_worker(
                "productivity",
                "docx.generate",
                {"template": tpl, "title": title, "data": {"body": title, "summary": title}},
            )
            doc_path = res.get("file_path") or res.get("path")
            self._push_context("docx", title, path=doc_path)
            return {
                "action": "docx_generate",
                "status": "ok",
                "message": f"Dokumen Word (.docx) '{title}' dibuat.",
                "cards": [{"title": title, "path": doc_path, "category": "doc"}],
                "data": res,
            }

        if intent == "autotype":
            text = str(slots.get("text") or "").strip()
            if text.lower() in ("ini", "itu", "yang tadi", "barusan"):
                ctx = self._latest_context_item()
                if ctx:
                    text = str(ctx.get("text") or ctx.get("title") or text)
            res = self._call_worker(
                "productivity",
                "autotype.type_text",
                {
                    "text": text,
                    "prev_hwnd": int(prev_hwnd),
                    "self_hwnd": int(self.self_hwnd),
                    "confirmed": bool(confirmed),
                },
            )
            if res.get("needs_confirm"):
                return {
                    "action": "confirm_required",
                    "status": "confirm_required",
                    "message": str(res.get("reason", "Konfirmasi Auto-Type diperlukan.")),
                    "data": res,
                }
            if not res.get("typed", False):
                err = res.get("error") or res.get("reason") or "Auto-Type tidak berjalan."
                return {"action": "autotype", "status": "error", "message": str(err), "data": res}
            return {
                "action": "autotype",
                "status": "ok",
                "message": f"Berhasil mengetik {res.get('chars_typed', len(text))} karakter.",
                "data": res,
            }

        if intent == "ocr_screen":
            ctx_shot = self._latest_context_item(("screenshot", "image"))
            path = slots.get("path") or (ctx_shot.get("path") if ctx_shot else None)
            params: dict[str, Any] = {"mode": "file" if path else "full"}
            if path:
                params["path"] = path
            res = self._call_worker("vision", "ocr.read_screen", params)
            ocr_text = str(res.get("text", "")).strip()
            if ocr_text:
                self._push_context("ocr", "Hasil OCR", text=ocr_text)
            return {
                "action": "ocr_screen",
                "status": "ok",
                "message": f"OCR selesai ({len(ocr_text)} karakter).",
                "data": res,
            }

        if intent == "qr_scan":
            if any(k in lower for k in ("buat", "generate")):
                target = str(slots.get("url") or slots.get("text") or "").strip()
                res = self._call_worker("vision", "qr.generate", {"text": target})
                return {
                    "action": "qr_generate",
                    "status": "ok",
                    "message": "QR Code dibuat.",
                    "data": res,
                }
            ctx_shot = self._latest_context_item(("screenshot", "image"))
            path = slots.get("path") or (ctx_shot.get("path") if ctx_shot else None)
            params = {"mode": "file" if path else "screen"}
            if path:
                params["path"] = path
            res = self._call_worker("vision", "qr.scan", params)
            codes = res.get("codes", []) if isinstance(res, dict) else []
            return {
                "action": "qr_scan",
                "status": "ok",
                "message": f"Terdeteksi {len(codes)} QR code.",
                "cards": codes,
                "data": res,
            }

        if intent == "web_status":
            url = str(slots.get("url") or "").strip()
            res = self._call_worker("web_oauth", "web.check_status", {"url": url})
            return {
                "action": "web_status",
                "status": "ok",
                "message": f"Status {url}: HTTP {res.get('status_code', '?')} ({res.get('latency_ms', 0)} ms).",
                "data": res,
            }

        if intent == "web_monitor":
            if any(k in lower for k in ("daftar", "lihat", "list")):
                res = self._call_worker("web_oauth", "web.monitor_list", {})
                return {"action": "web_monitor_list", "status": "ok", "message": "Daftar web monitor.", "data": res}
            if any(k in lower for k in ("cek semua", "check all")):
                res = self._call_worker("web_oauth", "web.monitor_check_all", {})
                return {"action": "web_monitor_check", "status": "ok", "message": "Semua web monitor dicek.", "data": res}
            if any(k in lower for k in ("hapus", "remove")) and slots.get("url"):
                res = self._call_worker("web_oauth", "web.monitor_remove", {"url": slots["url"]})
                return {"action": "web_monitor_remove", "status": "ok", "message": "Web monitor dihapus.", "data": res}
            url = str(slots.get("url") or "https://example.com")
            res = self._call_worker("web_oauth", "web.monitor_add", {"url": url, "label": url})
            return {"action": "web_monitor_add", "status": "ok", "message": f"Monitor ditambahkan untuk {url}.", "data": res}

        if intent == "web_fetch":
            url = str(slots.get("url") or "").strip()
            res = self._call_worker("web_oauth", "web.fetch_extract", {"url": url, "save_to_vault": True})
            self._push_context("web", str(res.get("title", url)), path=res.get("export_path"), text=res.get("text"))
            return {
                "action": "web_fetch",
                "status": "ok",
                "message": f"Konten dari '{res.get('title', url)}' berhasil diambil.",
                "data": res,
            }

        if intent == "web_search":
            query = str(slots.get("query") or slots.get("text") or "").strip()
            res = self._call_worker("web_oauth", "web.search", {"query": query, "limit": 5})
            cards = res.get("cards", []) if isinstance(res, dict) else []
            return {
                "action": "web_search",
                "status": "ok",
                "message": f"Menampilkan {len(cards)} hasil pencarian web untuk '{query}'.",
                "cards": cards,
                "data": res,
            }

        if intent == "gcal_list":
            res = self._call_worker("web_oauth", "gcal.list_events", {})
            return {"action": "gcal_list", "status": "ok", "message": "Jadwal Google Calendar diambil.", "data": res}

        if intent == "gcal_create":
            summary = str(slots.get("summary") or slots.get("text") or "Meeting").strip()
            start = str(slots.get("due_at") or utc_now_iso())
            res = self._call_worker("web_oauth", "gcal.create_event", {"summary": summary, "start": start, "end": start})
            return {"action": "gcal_create", "status": "ok", "message": f"Event '{summary}' dibuat di Google Calendar.", "data": res}

        if intent == "gcal_delete":
            eid = str(slots.get("event_id") or slots.get("text") or "").strip()
            res = self._call_worker("web_oauth", "gcal.delete_event", {"event_id": eid, "confirmed": confirmed})
            return {"action": "gcal_delete", "status": "ok", "message": "Event Google Calendar dihapus.", "data": res}

        if intent == "gdocs_read":
            doc_id = str(slots.get("doc_id") or "").strip()
            if doc_id:
                res = self._call_worker("web_oauth", "gdocs.read", {"doc_id": doc_id})
            else:
                res = self._call_worker("web_oauth", "gdocs.search", {"query": str(slots.get("query") or slots.get("text") or "")})
            return {"action": "gdocs_read", "status": "ok", "message": "Google Docs berhasil diakses.", "data": res}

        if intent == "gdocs_create":
            title = str(slots.get("text") or "Dokumen Baru").strip()
            doc_id = str(slots.get("doc_id") or "").strip()
            if doc_id and any(k in lower for k in ("append", "tambah")):
                res = self._call_worker("web_oauth", "gdocs.append", {"doc_id": doc_id, "text": title})
            else:
                res = self._call_worker("web_oauth", "gdocs.create", {"title": title, "content": title})
            return {"action": "gdocs_create", "status": "ok", "message": f"Google Docs '{title}' berhasil diproses.", "data": res}

        if intent == "spotify_play":
            query = str(slots.get("query") or slots.get("text") or "").strip()
            res = self._call_worker("web_oauth", "spotify.play", {"query": query})
            return {"action": "spotify_play", "status": "ok", "message": f"Memutar '{query}' di Spotify.", "data": res}

        if intent == "spotify_control":
            if any(k in lower for k in ("next", "berikutnya")):
                res = self._call_worker("web_oauth", "spotify.next", {})
                msg = "Lagu berikutnya di Spotify."
            elif any(k in lower for k in ("prev", "sebelumnya")):
                res = self._call_worker("web_oauth", "spotify.previous", {})
                msg = "Lagu sebelumnya di Spotify."
            elif "volume" in lower:
                vol = int(slots.get("number") or 50)
                res = self._call_worker("web_oauth", "spotify.volume", {"percent": vol})
                msg = f"Volume Spotify diatur ke {vol}%."
            elif any(k in lower for k in ("now playing", "lagi main", "sedang")):
                res = self._call_worker("web_oauth", "spotify.now_playing", {})
                msg = "Info lagu Spotify saat ini."
            else:
                res = self._call_worker("web_oauth", "spotify.pause", {})
                msg = "Spotify dijeda."
            return {"action": "spotify_control", "status": "ok", "message": msg, "data": res}

        if intent == "youtube_search":
            query = str(slots.get("query") or slots.get("text") or "").strip()
            res = self._call_worker("web_oauth", "youtube.search", {"query": query, "limit": 3})
            cards = res.get("cards", []) if isinstance(res, dict) else []
            return {
                "action": "youtube_search",
                "status": "ok",
                "message": f"Menampilkan {len(cards)} video YouTube untuk '{query}'.",
                "cards": cards,
                "data": res,
            }

        if intent == "analytics_stats":
            path = str(slots.get("path") or "").strip()
            text = str(slots.get("text") or raw_text)
            if "json" in lower:
                res = self._call_worker("productivity", "analytics.json_format", {"text": text})
            elif "hash" in lower or "checksum" in lower:
                res = self._call_worker("productivity", "analytics.file_hash", {"path": path})
            elif "csv" in lower or "excel" in lower or path.endswith((".csv", ".xlsx")):
                res = self._call_worker("productivity", "analytics.csv_stats", {"source": path or text, "is_path": bool(path)})
            else:
                res = self._call_worker("productivity", "analytics.text_stats", {"text": text})
            return {"action": "analytics_stats", "status": "ok", "message": "Analisis lokal selesai.", "data": res}

        if intent == "win_control":
            if any(k in lower for k in ("kunci layar", "lock workstation", "lock screen")):
                res = self._call_worker("productivity", "win.lock", {"confirmed": confirmed})
                return {"action": "win_lock", "status": "ok", "message": "Perintah lock workstation diproses.", "data": res}
            if any(k in lower for k in ("sleep", "tidurkan")):
                res = self._call_worker("productivity", "win.sleep", {"confirmed": confirmed})
                return {"action": "win_sleep", "status": "ok", "message": "Perintah sleep diproses.", "data": res}
            if any(k in lower for k in ("kill", "matikan aplikasi", "tutup paksa")):
                pid = int(slots.get("number") or 0)
                res = self._call_worker("productivity", "win.kill_process", {"pid": pid, "confirmed": confirmed})
                return {"action": "win_kill_process", "status": "ok", "message": "Proses dihentikan.", "data": res}
            if "volume" in lower:
                pct = int(slots.get("number") or 50)
                res = self._call_worker("productivity", "win.set_volume", {"percent": pct})
                return {"action": "win_set_volume", "status": "ok", "message": f"Volume Windows diatur ke {pct}%.", "data": res}
            if "mute" in lower or "matikan suara" in lower:
                res = self._call_worker("productivity", "win.set_mute", {"muted": True})
                return {"action": "win_mute", "status": "ok", "message": "Suara Windows di-mute.", "data": res}
            if "brightness" in lower or "kecerahan" in lower:
                pct = int(slots.get("number") or 75)
                res = self._call_worker("productivity", "win.set_brightness", {"percent": pct})
                return {"action": "win_brightness", "status": "ok", "message": f"Kecerahan layar diatur ke {pct}%.", "data": res}
            if "timer" in lower:
                mins = int(slots.get("number") or 5)
                res = self._call_worker("productivity", "win.timer_start", {"label": "Timer", "seconds": mins * 60})
                return {"action": "win_timer", "status": "ok", "message": f"Timer {mins} menit dimulai.", "data": res}
            if "battery" in lower or "baterai" in lower or "status" in lower:
                res = self._call_worker("productivity", "win.status", {})
                return {"action": "win_status", "status": "ok", "message": "Status sistem Windows.", "data": res}
            target = str(slots.get("app") or slots.get("text") or "").strip()
            res = self._call_worker("productivity", "win.launch_app", {"target": target})
            return {"action": "win_launch", "status": "ok", "message": f"Membuka aplikasi '{target}'.", "data": res}

        if intent == "macro_run":
            if any(k in lower for k in ("daftar", "list", "lihat")):
                res = self._call_worker("productivity", "macro.list", {})
                return {"action": "macro_list", "status": "ok", "message": "Daftar macro dimuat.", "data": res}
            phrase = str(slots.get("text") or raw_text).strip()
            res = self._call_worker("productivity", "macro.expand", {"trigger_phrase": phrase})
            if res.get("matched"):
                return self._execute_macro_steps(
                    raw_text,
                    res,
                    prev_hwnd=prev_hwnd,
                    confirmed=confirmed,
                    region=region,
                    cards_context=cards_context,
                    skip_tts=True,
                    t0=time.perf_counter(),
                    log_entry=False,
                )
            return {"action": "macro_run", "status": "info", "message": f"Macro '{phrase}' tidak ditemukan.", "data": res}

        if intent == "knowledge_ask":
            question = str(slots.get("query") or slots.get("text") or raw_text).strip()
            res = self._call_worker("knowledge", "knowledge.ask", {"question": question})
            ans = str(res.get("answer", "")).strip()
            if ans:
                self._push_context("knowledge", question, text=ans)
            return {
                "action": "knowledge_ask",
                "status": "ok",
                "message": ans or "Jawaban knowledge base selesai.",
                "cards": res.get("citations", []),
                "data": res,
            }

        if intent == "knowledge_search":
            if any(k in lower for k in ("reindex", "indeks")):
                res = self._call_worker("knowledge", "knowledge.index_vault", {})
                return {"action": "knowledge_index", "status": "ok", "message": "Vault Knowledge diindeks ulang.", "data": res}
            if "graph" in lower:
                res = self._call_worker("knowledge", "knowledge.graph", {})
                return {"action": "knowledge_graph", "status": "ok", "message": "Knowledge graph dimuat.", "data": res}
            if "backlink" in lower:
                ctx = self._latest_context_item()
                target = str(slots.get("path") or (ctx.get("path") if ctx else "") or "")
                res = self._call_worker("knowledge", "knowledge.backlinks", {"target": target})
                return {"action": "knowledge_backlinks", "status": "ok", "message": "Backlinks dimuat.", "data": res}
            if any(k in lower for k in ("duplikat", "duplicate")):
                res = self._call_worker("knowledge", "knowledge.find_duplicates", {})
                return {"action": "knowledge_duplicates", "status": "ok", "message": "Pengecekan duplikat selesai.", "data": res}
            if any(k in lower for k in ("statistik", "stats")):
                res = self._call_worker("knowledge", "knowledge.get_stats", {})
                return {"action": "knowledge_stats", "status": "ok", "message": "Statistik Second Brain.", "data": res}
            query = str(slots.get("query") or slots.get("text") or "").strip()
            res = self._call_worker("knowledge", "knowledge.search", {"query": query})
            return {"action": "knowledge_search", "status": "ok", "message": f"Pencarian knowledge untuk '{query}'.", "cards": res.get("results", []), "data": res}

        if intent in ("focus_start", "focus_pause", "focus_stop", "focus_status") or lower.strip() == "toggle_focus":
            if intent == "focus_stop" or any(k in lower for k in ("henti", "stop")):
                res = self._call_worker("automation", "focus.stop", {})
                return {"action": "focus_stop", "status": "ok", "message": "Sesi fokus dihentikan.", "data": res}
            if intent == "focus_pause" or lower.strip() == "toggle_focus" or any(k in lower for k in ("pause", "jeda")):
                st = self._call_worker("automation", "focus.status", {})
                if st.get("state") == "idle":
                    mins = int(slots.get("number") or self._load_settings().get("focus_pomodoro_min", 25))
                    res = self._call_worker("automation", "focus.start", {"focus_min": mins})
                    return {"action": "focus_start", "status": "ok", "message": f"Focus Shield & Pomodoro {mins} menit dimulai.", "data": res}
                res = self._call_worker("automation", "focus.pause", {})
                msg = "Timer fokus dijeda." if res.get("paused") else "Timer fokus dilanjutkan."
                return {"action": "focus_pause", "status": "ok", "message": msg, "data": res}
            if intent == "focus_status" or "status" in lower or "cek" in lower or "sisa" in lower:
                res = self._call_worker("automation", "focus.status", {})
                rem = int(res.get("remaining_s") or 0)
                if res.get("state") == "idle":
                    msg = "Belum ada sesi fokus aktif."
                else:
                    msg = f"Sesi {res.get('state')} tersisa {rem // 60:02d}:{rem % 60:02d}."
                return {"action": "focus_status", "status": "ok", "message": msg, "data": res}
            mins = int(slots.get("number") or self._load_settings().get("focus_pomodoro_min", 25))
            res = self._call_worker("automation", "focus.start", {"focus_min": mins})
            return {"action": "focus_start", "status": "ok", "message": f"Focus Shield & Pomodoro {mins} menit dimulai.", "data": res}

        if intent == "workspace_restore":
            if any(k in lower for k in ("daftar", "list", "lihat")):
                res = self._call_worker("automation", "workspace.list", {})
                return {"action": "workspace_list", "status": "ok", "message": "Daftar workspace tersimpan.", "data": res}
            name = str(slots.get("text") or "default").strip()
            if any(k in lower for k in ("simpan", "capture", "save")):
                res = self._call_worker("automation", "workspace.capture", {"name": name})
                return {"action": "workspace_capture", "status": "ok", "message": f"Snapshot workspace '{name}' disimpan.", "data": res}
            res = self._call_worker("automation", "workspace.restore", {"name": name})
            return {"action": "workspace_restore", "status": "ok", "message": f"Workspace '{name}' dipulihkan.", "data": res}

        if intent == "dev_git_status":
            if "log" in lower or "commit" in lower:
                res = self._call_worker("devtools", "dev.git_log", {})
                return {"action": "dev_git_log", "status": "ok", "message": "Git log terbaru.", "data": res}
            if "diff" in lower:
                res = self._call_worker("devtools", "dev.git_diff", {})
                return {"action": "dev_git_diff", "status": "ok", "message": "Git diff summary.", "data": res}
            if "branch" in lower:
                res = self._call_worker("devtools", "dev.git_branch", {})
                return {"action": "dev_git_branch", "status": "ok", "message": "Git branch aktif.", "data": res}
            res = self._call_worker("devtools", "dev.git_status", {})
            return {"action": "dev_git_status", "status": "ok", "message": "Git status repository.", "data": res}

        if intent == "dev_ports":
            if "proses" in lower or "process" in lower or "cpu" in lower:
                res = self._call_worker("devtools", "dev.processes", {})
                return {"action": "dev_processes", "status": "ok", "message": "Proses CPU/RAM teratas.", "data": res}
            if "tail" in lower or "log" in lower:
                path = str(slots.get("path") or "").strip()
                res = self._call_worker("devtools", "dev.tail_log", {"path": path})
                return {"action": "dev_tail_log", "status": "ok", "message": "Tail log selesai.", "data": res}
            res = self._call_worker("devtools", "dev.ports", {})
            return {"action": "dev_ports", "status": "ok", "message": "Daftar listening ports aktif.", "data": res}

        if intent == "dev_run_script":
            script_path = str(slots.get("path") or slots.get("text") or "").strip()
            res = self._call_worker("devtools", "dev.run_script", {"script_path": script_path, "confirmed": confirmed})
            return {"action": "dev_run_script", "status": "ok", "message": f"Script '{script_path}' dijalankan.", "data": res}

        if intent == "skill_run":
            if any(k in lower for k in ("daftar", "list", "terpasang", "installed")):
                skills = self.plugin_manager.list_skills()
                return {"action": "skill_list", "status": "ok", "message": f"Ditemukan {len(skills)} skill terpasang.", "data": {"skills": skills}}
            if slots.get("skill_id") and slots.get("skill_intent"):
                skill_id = str(slots["skill_id"])
                cmd_intent = str(slots["skill_intent"])
            else:
                matched = self._match_skill_by_phrase(raw_text, allow_substring=True)
                if matched is None:
                    skills = self.plugin_manager.list_skills()
                    if not skills:
                        raise ValueError("Tidak ada skill terpasang.")
                    skill_id = skills[0]["skill_id"]
                    cmd_intent = skills[0]["manifest"]["commands"][0]["intent"]
                else:
                    skill_id, cmd_def = matched
                    cmd_intent = cmd_def["intent"]
            return self._execute_skill_intent(raw_text, skill_id, cmd_intent, slots)

        if intent == "open_view":
            view = "stage"
            if any(k in lower for k in ("pengaturan", "settings")):
                view = "settings"
            elif "worker" in lower or "log" in lower:
                view = "workers"
            elif "knowledge" in lower or "perpustakaan" in lower or "library" in lower:
                view = "knowledge"
            elif "automation" in lower or "otomasi" in lower or "fokus" in lower or "routine" in lower:
                view = "automation"
            elif "devtool" in lower or "skill" in lower:
                view = "devtools"
            elif "kalibrasi" in lower or "trainer" in lower or "tepuk" in lower:
                view = "trainer"
            if self.navigate_cb is not None:
                self.navigate_cb(view)
            return {"action": f"navigate:{view}", "status": "ok", "message": f"Membuka {view}."}

        # v2.0 Core Everyday OS, Media, Window, Time, SysInfo, Calc, Timer, Routines
        if intent == "app_open":
            app_target = str(slots.get("app") or slots.get("text") or "").strip()
            app_label = str(slots.get("app_label") or app_target)
            res = self._call_worker("productivity", "win.launch_app", {"target": app_target})
            return {
                "action": "app_open",
                "status": "ok",
                "message": f"Siap, {app_label} dibuka.",
                "data": res,
            }

        if intent == "app_close":
            app_target = str(slots.get("app") or slots.get("text") or "").strip()
            app_label = str(slots.get("app_label") or app_target)
            res = self._call_worker("productivity", "win.close_app", {"target": app_target, "confirmed": True})
            if res.get("ok"):
                return {"action": "app_close", "status": "ok", "message": f"{app_label} ditutup.", "data": res}
            return {"action": "app_close", "status": "info", "message": f"{app_label} tidak sedang berjalan.", "data": res}

        if intent == "win_volume":
            v_act = str(slots.get("volume_action") or "")
            if v_act == "mute":
                res = self._call_worker("productivity", "win.set_mute", {"muted": True})
                return {"action": "win_volume", "status": "ok", "message": "Suara dimute.", "data": res}
            if v_act == "unmute":
                res = self._call_worker("productivity", "win.set_mute", {"muted": False})
                return {"action": "win_volume", "status": "ok", "message": "Suara dihidupkan kembali.", "data": res}
            if v_act == "delta":
                delta = int(slots.get("volume_delta", 0))
                res = self._call_worker("productivity", "win.adjust_volume", {"delta": delta})
                return {
                    "action": "win_volume",
                    "status": "ok",
                    "message": f"Volume diubah menjadi {res.get('volume_percent', '?')}%.",
                    "data": res,
                }
            target_pct = int(slots.get("volume_target", slots.get("number", 50)))
            res = self._call_worker("productivity", "win.set_volume", {"percent": target_pct})
            return {
                "action": "win_volume",
                "status": "ok",
                "message": f"Volume diatur ke {res.get('volume_percent', target_pct)}%.",
                "data": res,
            }

        if intent == "win_brightness":
            b_act = str(slots.get("brightness_action") or "")
            if b_act == "delta":
                delta = int(slots.get("brightness_delta", 0))
                res = self._call_worker("productivity", "win.adjust_brightness", {"delta": delta})
                return {
                    "action": "win_brightness",
                    "status": "ok",
                    "message": f"Kecerahan layar menjadi {res.get('brightness_percent', '?')}%.",
                    "data": res,
                }
            target_pct = int(slots.get("brightness_target", slots.get("number", 70)))
            res = self._call_worker("productivity", "win.set_brightness", {"percent": target_pct})
            return {
                "action": "win_brightness",
                "status": "ok",
                "message": f"Kecerahan layar diatur ke {res.get('brightness_percent', target_pct)}%.",
                "data": res,
            }

        if intent == "win_media":
            m_act = str(slots.get("media_action") or "play_pause")
            res = self._call_worker("productivity", "win.media", {"action": m_act})
            labels = {"next": "Lagu berikutnya.", "prev": "Lagu sebelumnya.", "play_pause": "Media di-toggle (play/pause)."}
            return {"action": "win_media", "status": "ok", "message": labels.get(m_act, "Kontrol media dijalankan."), "data": res}

        if intent == "win_window":
            w_act = str(slots.get("window_action") or "maximize")
            res = self._call_worker("productivity", "win.window", {"action": w_act, "prev_hwnd": prev_hwnd})
            labels = {
                "snap_left": "Jendela dirapikan ke kiri.",
                "snap_right": "Jendela dirapikan ke kanan.",
                "minimize_all": "Semua jendela diminimize.",
                "maximize": "Jendela diperbesar.",
                "close_active": "Jendela aktif ditutup.",
            }
            return {"action": "win_window", "status": "ok", "message": labels.get(w_act, "Jendela diatur."), "data": res}

        if intent == "time_now":
            from datetime import datetime

            now = datetime.now()
            days_id = ["Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu"]
            months_id = ["Januari", "Februari", "Maret", "April", "Mei", "Juni", "Juli", "Agustus", "September", "Oktober", "November", "Desember"]
            day_name = days_id[now.weekday()]
            month_name = months_id[now.month - 1]
            clock_str = now.strftime("%H:%M")
            date_str = f"{day_name}, {now.day} {month_name} {now.year}"
            return {
                "action": "time_now",
                "status": "ok",
                "message": f"Sekarang pukul {clock_str} — {date_str}.",
                "cards": [
                    {
                        "id": "clock-now",
                        "title": clock_str,
                        "subtitle": date_str,
                        "category": "info",
                        "card_type": "info",
                        "card_kind": "info",
                        "meta": {"clock": clock_str, "date": date_str},
                    }
                ],
                "data": {"time": clock_str, "date": date_str},
            }

        if intent == "sys_info":
            res = self._call_worker("productivity", "win.status", {})
            batt = res.get("battery")
            batt_txt = f"{batt['percent']:.0f}% ({'charging' if batt.get('power_plugged') else 'baterai'})" if batt else "Desktop / AC"
            cpu = res.get("cpu_percent", 0)
            mem = res.get("memory_percent", 0)
            return {
                "action": "sys_info",
                "status": "ok",
                "message": f"Baterai {batt_txt} · CPU {cpu:.0f}% · RAM {mem:.0f}%.",
                "cards": [
                    {
                        "id": "sys-battery",
                        "title": f"Baterai {batt_txt}",
                        "subtitle": f"CPU {cpu:.0f}% · RAM {mem:.0f}%",
                        "category": "info",
                        "card_type": "info",
                        "card_kind": "info",
                        "meta": res,
                    }
                ],
                "data": res,
            }

        if intent == "calc_eval":
            expr = str(slots.get("expression") or _extract_skill_expression(raw_text) or "").strip()
            out = self.plugin_manager.execute("quick_calc", "calc.eval", {"expression": expr})
            inner = out.get("result") if isinstance(out.get("result"), dict) else out
            val = inner.get("value")
            if isinstance(val, float) and val.is_integer():
                val_str = f"{int(val):,}".replace(",", ".")
            else:
                val_str = str(val)
            return {
                "action": "calc_eval",
                "status": "ok",
                "message": f"Hasilnya {val_str}.",
                "cards": [
                    {
                        "id": "calc-result",
                        "title": val_str,
                        "subtitle": expr,
                        "category": "info",
                        "card_type": "info",
                        "card_kind": "info",
                        "meta": inner,
                    }
                ],
                "data": out,
            }

        if intent == "timer_set":
            secs = int(slots.get("timer_seconds") or (int(slots.get("number") or 5) * 60))
            if secs >= 3600 and secs % 3600 == 0:
                label = f"Timer {secs // 3600} jam"
            elif secs >= 60 and secs % 60 == 0:
                label = f"Timer {secs // 60} menit"
            else:
                label = f"Timer {secs} detik"
            res = self._call_worker("productivity", "win.timer_start", {"label": label, "seconds": float(secs)})
            return {
                "action": "timer_set",
                "status": "ok",
                "message": f"Siap, {label} sudah berjalan.",
                "cards": [
                    {
                        "id": f"timer-{res.get('id', 0)}",
                        "title": label,
                        "subtitle": f"{secs // 60:02d}:{secs % 60:02d}",
                        "category": "info",
                        "card_type": "info",
                        "card_kind": "info",
                        "meta": res,
                    }
                ],
                "data": res,
            }

        if intent == "timer_status":
            res = self._call_worker("productivity", "win.timer_status", {})
            timers = [t for t in (res.get("timers") or []) if t.get("status") == "running"]
            if not timers:
                return {"action": "timer_status", "status": "ok", "message": "Tidak ada timer yang sedang berjalan.", "data": {"timers": []}}
            parts = []
            cards = []
            for t in timers:
                rem = int(round(float(t.get("remaining_s", 0))))
                rem_str = f"{rem // 60:02d}:{rem % 60:02d}"
                parts.append(f"{t.get('label', 'Timer')} sisa {rem_str}")
                cards.append(
                    {
                        "id": f"timer-{t.get('id', 0)}",
                        "title": rem_str,
                        "subtitle": str(t.get("label", "Timer")),
                        "category": "info",
                        "card_type": "info",
                        "card_kind": "info",
                        "meta": t,
                    }
                )
            return {
                "action": "timer_status",
                "status": "ok",
                "message": " · ".join(parts) + ".",
                "cards": cards,
                "data": {"timers": timers},
            }

        if intent == "timer_cancel":
            res = self._call_worker("productivity", "win.timer_cancel_all", {})
            cnt = int(res.get("cancelled_count", 0))
            msg = f"{cnt} timer dibatalkan." if cnt else "Tidak ada timer aktif untuk dibatalkan."
            return {"action": "timer_cancel", "status": "ok", "message": msg, "data": res}

        if intent == "web_open":
            site = str(slots.get("url") or slots.get("site") or slots.get("app") or "").strip()
            browser = str(slots.get("browser") or "").strip() or None
            if not site:
                site = "https://www.google.com"
            res = self._call_worker("productivity", "win.open_url", {"url": site, "browser": browser})
            target_lbl = str(res.get("url") or site)
            via = f" di {browser}" if browser else ""
            return {
                "action": "web_open",
                "status": "ok",
                "message": f"Membuka {target_lbl}{via}.",
                "cards": [
                    {
                        "id": "web-open-card",
                        "title": site.title() if "://" not in site else site,
                        "subtitle": target_lbl,
                        "url": target_lbl,
                        "category": "web",
                        "card_type": "web",
                        "card_kind": "media",
                        "meta": res,
                    }
                ],
                "data": res,
            }

        if intent == "task_create":
            title = str(slots.get("task_title") or slots.get("text") or "").strip()
            if not title:
                title = raw_text
            prio = str(slots.get("task_priority") or "normal")
            res = self._call_worker("productivity", "task.create", {"title": title, "priority": prio})
            return {
                "action": "task_create",
                "status": "ok",
                "message": f"Tugas '{res.get('title', title)}' ditambahkan.",
                "cards": [
                    {
                        "id": f"task-{res.get('id', 0)}",
                        "title": str(res.get("title", title)),
                        "subtitle": f"Prioritas: {res.get('priority', prio)}",
                        "category": "info",
                        "card_type": "info",
                        "card_kind": "info",
                        "meta": res,
                    }
                ],
                "data": res,
                "undo_state": res.get("undo_state"),
            }

        if intent == "task_list":
            res = self._call_worker("productivity", "task.list", {"status": "todo"})
            items = list(res.get("tasks") or [])
            if not items:
                return {"action": "task_list", "status": "ok", "message": "Belum ada tugas yang menunggu. Santai dulu!", "data": res}
            cards = [
                {
                    "id": f"task-{t.get('id')}",
                    "title": str(t.get("title")),
                    "subtitle": f"#{t.get('id')} · Prioritas: {t.get('priority', 'normal')}",
                    "category": "info",
                    "card_type": "info",
                    "card_kind": "info",
                    "meta": t,
                }
                for t in items[:6]
            ]
            return {
                "action": "task_list",
                "status": "ok",
                "message": f"Ada {len(items)} tugas aktif.",
                "cards": cards,
                "data": res,
            }

        if intent == "task_complete":
            tid = slots.get("task_id")
            q = str(slots.get("task_title") or slots.get("query") or "").strip()
            res = self._call_worker("productivity", "task.complete", {"id": int(tid) if tid else None, "query": q or None})
            return {
                "action": "task_complete",
                "status": "ok",
                "message": f"Mantap! Tugas '{res.get('title')}' ditandai selesai.",
                "data": res,
            }

        if intent == "task_delete":
            tid = slots.get("task_id")
            q = str(slots.get("task_title") or slots.get("query") or "").strip()
            res = self._call_worker("productivity", "task.delete", {"id": int(tid) if tid else None, "query": q or None})
            msg = f"Tugas '{res.get('title')}' dihapus." if res.get("deleted") else "Tugas tidak ditemukan."
            return {"action": "task_delete", "status": "ok", "message": msg, "data": res}

        if intent == "unit_convert":
            val = float(slots.get("unit_value", 1.0))
            u_from = str(slots.get("from_unit", "km"))
            u_to = str(slots.get("to_unit", "mi"))
            out = self.plugin_manager.execute("quick_calc", "calc.convert", {"value": val, "from_unit": u_from, "to_unit": u_to})
            inner = out.get("result") if isinstance(out.get("result"), dict) else out
            conv = inner.get("converted")
            return {
                "action": "unit_convert",
                "status": "ok",
                "message": f"{val:g} {u_from} = {conv} {u_to}.",
                "cards": [
                    {
                        "id": "unit-convert",
                        "title": f"{conv} {u_to}",
                        "subtitle": f"{val:g} {u_from}",
                        "category": "info",
                        "card_type": "info",
                        "card_kind": "info",
                        "meta": inner,
                    }
                ],
                "data": out,
            }

        if intent == "greeting_smalltalk":
            if any(k in lower for k in ("terima kasih", "makasih", "thanks", "thank you")):
                msg = "Sama-sama! Siap bantu kapan saja."
            elif "pagi" in lower:
                msg = "Selamat pagi! Ada yang bisa kubantu hari ini?"
            elif "siang" in lower:
                msg = "Selamat siang! Mau mulai apa sekarang?"
            elif "sore" in lower:
                msg = "Selamat sore! Perlu kubantu sesuatu?"
            elif "malam" in lower:
                msg = "Selamat malam! Siap bantu sebelum istirahat."
            elif any(k in lower for k in ("apa kabar", "gimana kabar", "how are you")):
                msg = "Semua sistem lokal sehat dan siap! Kamu gimana?"
            else:
                msg = "Halo! Ada yang bisa kubantu?"
            return {"action": "greeting_smalltalk", "status": "ok", "message": msg}

        if intent == "weather_check":
            city = str(slots.get("city") or "").strip()
            try:
                res = self._call_worker("web_oauth", "web.weather", {"city": city})
            except Exception:  # noqa: BLE001
                return {
                    "action": "weather_check",
                    "status": "info",
                    "message": "Tidak dapat mengecek cuaca saat ini (mode offline).",
                }
            if res.get("ok"):
                temp = res.get("temp_c", "?")
                desc = res.get("condition", "")
                c_name = res.get("city", city or "Lokasi Anda")
                return {
                    "action": "weather_check",
                    "status": "ok",
                    "message": str(res.get("message") or f"Cuaca di {c_name}: {temp}°C ({desc})."),
                    "cards": [
                        {
                            "id": "weather-now",
                            "title": f"{temp}°C · {c_name}",
                            "subtitle": f"{desc} · Kelembapan {res.get('humidity', '?')}% · Angin {res.get('wind_kmph', '?')} km/j",
                            "category": "info",
                            "card_type": "info",
                            "card_kind": "info",
                            "meta": res,
                        }
                    ],
                    "data": res,
                }
            return {
                "action": "weather_check",
                "status": "info",
                "message": str(res.get("message") or "Cek cuaca memerlukan koneksi internet aktif."),
                "data": res,
            }

        if intent == "stopwatch_start":
            res = self._call_worker("productivity", "win.stopwatch_start", {"label": "Stopwatch"})
            return {
                "action": "stopwatch_start",
                "status": "ok",
                "message": f"Stopwatch #{res.get('id', 1)} dimulai.",
                "cards": [
                    {
                        "id": f"stopwatch-{res.get('id', 1)}",
                        "title": "00:00",
                        "subtitle": f"{res.get('label', 'Stopwatch')} · Berjalan",
                        "category": "info",
                        "card_type": "info",
                        "card_kind": "info",
                        "meta": res,
                    }
                ],
                "data": res,
            }

        if intent == "stopwatch_stop":
            st = self._call_worker("productivity", "win.stopwatch_status", {})
            running = [sw for sw in (st.get("stopwatches") or []) if sw.get("running")]
            if not running:
                return {"action": "stopwatch_stop", "status": "info", "message": "Tidak ada stopwatch yang sedang berjalan."}
            latest = running[-1]
            res = self._call_worker("productivity", "win.stopwatch_stop", {"id": int(latest["id"])})
            elapsed = float(res.get("elapsed_s", 0.0))
            mins = int(elapsed // 60)
            secs = elapsed - (mins * 60)
            fmt = f"{mins:02d}:{secs:04.1f}"
            return {
                "action": "stopwatch_stop",
                "status": "ok",
                "message": f"Stopwatch dihentikan di {fmt}.",
                "cards": [
                    {
                        "id": f"stopwatch-{res.get('id', 1)}",
                        "title": fmt,
                        "subtitle": f"{res.get('label', 'Stopwatch')} · Selesai",
                        "category": "info",
                        "card_type": "info",
                        "card_kind": "info",
                        "meta": res,
                    }
                ],
                "data": res,
            }

        if intent == "stopwatch_status":
            st = self._call_worker("productivity", "win.stopwatch_status", {})
            sws = list(st.get("stopwatches") or [])
            if not sws:
                return {"action": "stopwatch_status", "status": "info", "message": "Belum ada stopwatch yang aktif."}
            latest = sws[-1]
            elapsed = float(latest.get("elapsed_s", 0.0))
            mins = int(elapsed // 60)
            secs = elapsed - (mins * 60)
            fmt = f"{mins:02d}:{secs:04.1f}"
            state_lbl = "Berjalan" if latest.get("running") else "Berhenti"
            return {
                "action": "stopwatch_status",
                "status": "ok",
                "message": f"Stopwatch: {fmt} ({state_lbl}).",
                "cards": [
                    {
                        "id": f"stopwatch-{latest.get('id', 1)}",
                        "title": fmt,
                        "subtitle": f"{latest.get('label', 'Stopwatch')} · {state_lbl}",
                        "category": "info",
                        "card_type": "info",
                        "card_kind": "info",
                        "meta": latest,
                    }
                ],
                "data": st,
            }

        if intent == "password_gen":
            is_phrase = bool(slots.get("passphrase"))
            if is_phrase:
                params = {"words": int(slots.get("words") or 4)}
                out = self.plugin_manager.execute("password_gen", "password.passphrase", params)
                inner = out.get("result") if isinstance(out.get("result"), dict) else out
                val = str(inner.get("passphrase") or inner.get("password") or "")
                sub = f"Passphrase {params['words']} kata (CSPRNG lokal)"
            else:
                params = {"length": int(slots.get("length") or 16)}
                out = self.plugin_manager.execute("password_gen", "password.generate", params)
                inner = out.get("result") if isinstance(out.get("result"), dict) else out
                val = str(inner.get("password") or "")
                sub = f"{len(val)} karakter kuat (CSPRNG lokal)"
            return {
                "action": "password_gen",
                "status": "ok",
                "message": "Password kuat dibuat secara lokal. Klik Salin di kartu.",
                "cards": [
                    {
                        "id": "pw-generated",
                        "title": val or "Generated",
                        "subtitle": sub,
                        "snippet": val,
                        "category": "info",
                        "card_type": "info",
                        "card_kind": "info",
                        "meta": inner,
                    }
                ],
                "data": out,
            }

        if intent == "folder_open":
            folder = str(slots.get("folder") or "downloads").strip().lower()
            res = self._call_worker("productivity", "win.open_folder", {"folder": folder})
            lbl = str(res.get("folder") or folder.title())
            p_str = str(res.get("path") or "")
            return {
                "action": "folder_open",
                "status": "ok" if res.get("opened") else "error",
                "message": f"Folder {lbl} dibuka." if res.get("opened") else f"Gagal membuka folder {lbl}: {res.get('error', '')}",
                "cards": [
                    {
                        "id": f"folder-{folder}",
                        "title": lbl,
                        "subtitle": p_str,
                        "path": p_str,
                        "category": "folder",
                        "card_type": "vault",
                        "card_kind": "folder",
                        "is_dir": True,
                        "meta": res,
                    }
                ],
                "data": res,
            }

        if intent == "routine_run":
            r_name = str(slots.get("routine_name") or raw_text).strip()
            res = self._call_worker("automation", "routines.run", {"name_or_phrase": r_name})
            res = self._execute_queued_routine_steps(res)
            return {
                "action": "routine_run",
                "status": "ok",
                "message": str(res.get("summary") or f"Routine '{r_name}' dijalankan."),
                "data": res,
            }

        if intent == "routine_create":
            parsed_r = self._call_worker("automation", "routines.parse_text", {"text": raw_text})
            saved = self._call_worker("automation", "routines.save", parsed_r)
            step_cnt = len(saved.get("steps", []))
            return {
                "action": "routine_create",
                "status": "ok",
                "message": f"Routine '{saved.get('name')}' berhasil dibuat dengan {step_cnt} langkah.",
                "data": saved,
            }

        if intent == "help":
            return {
                "action": "help",
                "status": "ok",
                "message": "Coba ucapkan: buka Chrome, kecilin suara dikit, jam berapa sekarang, cek baterai, hitung 25 kali 48, buat catatan, ingatkan besok, cari file, screenshot, atau aktifkan mode kerja.",
            }

        return {
            "action": f"unhandled:{intent}",
            "status": "info",
            "message": f"Intent '{intent}' dikenali tetapi belum memiliki handler.",
        }

    def _execute_queued_routine_steps(self, routine_res: dict[str, Any]) -> dict[str, Any]:
        steps_exec = list(routine_res.get("steps_executed") or [])
        if not steps_exec:
            return routine_res
        ok_count = 0
        updated: list[dict[str, Any]] = []
        for entry in steps_exec:
            step = dict(entry.get("step") or {})
            res = entry.get("result")
            if isinstance(res, dict) and res.get("queued"):
                stype = str(step.get("type") or "")
                val = step.get("value")
                try:
                    if stype == "open_app":
                        out = self._call_worker("productivity", "win.launch_app", {"target": str(val or "")})
                    elif stype == "set_volume":
                        out = self._call_worker("productivity", "win.set_volume", {"percent": int(val or 50)})
                    elif stype == "create_note":
                        out = self._call_worker("productivity", "note.create", {"title": str(val or "Catatan Routine"), "content": str(val or "")})
                    elif stype == "run_command":
                        out = self.execute(str(val or ""), confirmed=True, skip_tts=True)
                    else:
                        out = res
                    updated.append({"step": step, "ok": True, "result": out})
                    ok_count += 1
                except Exception as exc:  # noqa: BLE001
                    updated.append({"step": step, "ok": False, "error": str(exc)})
            else:
                updated.append(entry)
                if entry.get("ok"):
                    ok_count += 1
        r_name = str((routine_res.get("routine") or {}).get("name") or "Routine")
        return {
            **routine_res,
            "steps_executed": updated,
            "ok_count": ok_count,
            "total": len(updated),
            "summary": f"{r_name} dijalankan — {ok_count}/{len(updated)} aksi berhasil.",
        }

    def _match_skill_by_phrase(
        self,
        raw_text: str,
        *,
        allow_substring: bool = False,
    ) -> tuple[str, dict[str, Any]] | None:
        lower = raw_text.lower().strip()
        if not lower:
            return None
        skills = self.plugin_manager.list_skills()
        for entry in skills:
            if not entry.get("enabled", True):
                continue
            skill_id = entry["skill_id"]
            manifest = entry["manifest"]
            for cmd in manifest.get("commands", []):
                for phrase in cmd.get("phrases", []):
                    p_low = str(phrase).lower().strip()
                    if not p_low:
                        continue
                    if lower == p_low or lower.startswith(p_low + " "):
                        return skill_id, cmd
                    if allow_substring and p_low in lower:
                        return skill_id, cmd
        return None

    def _execute_skill_intent(
        self,
        raw_text: str,
        skill_id: str,
        skill_intent: str,
        slots: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {}
        if skill_intent == "calc.eval":
            expr = _extract_skill_expression(raw_text)
            params["expression"] = expr or "1+1"
        elif skill_intent == "calc.convert":
            m = re.search(r"(-?\d+(?:\.\d+)?)\s*([a-zA-Z]+)\s+(?:ke|to|in)\s+([a-zA-Z]+)", raw_text, re.I)
            if m:
                params = {"value": float(m.group(1)), "from_unit": m.group(2), "to_unit": m.group(3)}
        elif skill_intent == "password.generate":
            if slots and slots.get("number"):
                params["length"] = int(slots["number"])
        elif skill_intent == "password.passphrase":
            if slots and slots.get("number"):
                params["words"] = int(slots["number"])

        out = self.plugin_manager.execute(skill_id, skill_intent, params)
        return {
            "action": f"skill:{skill_id}:{skill_intent}",
            "status": "ok",
            "message": f"Skill '{skill_id}' ({skill_intent}) berhasil dijalankan.",
            "data": out,
        }

    def _run_matched_skill(
        self,
        raw_cmd: str,
        skill_id: str,
        skill_intent: str,
        *,
        prev_hwnd: int,
        skip_tts: bool,
        t0: float,
    ) -> dict[str, Any]:
        try:
            out = self._execute_skill_intent(raw_cmd, skill_id, skill_intent)
            ms = int((time.perf_counter() - t0) * 1000)
            self._log_action(raw_cmd, "ok", ms)
            self._speak_if_enabled(out["message"], skip_tts=skip_tts)
            return self._build_result(
                action=out["action"],
                message=out["message"],
                status="ok",
                duration_ms=ms,
                prev_hwnd=prev_hwnd,
                data=out["data"],
            )
        except Exception as exc:  # noqa: BLE001
            ms = int((time.perf_counter() - t0) * 1000)
            self._log_action(raw_cmd, "error", ms, error_message=str(exc))
            return self._build_result(
                action=f"skill_error:{skill_id}",
                message=f"Skill '{skill_id}' gagal: {exc}",
                status="error",
                duration_ms=ms,
                prev_hwnd=prev_hwnd,
            )

    def undo(self, *, action_id: int | None = None, log_entry: bool = True) -> dict[str, Any]:
        t0 = time.perf_counter()
        conn = connect_jarvis_db(self.db_path)
        try:
            if action_id is not None:
                row = conn.execute("SELECT id, command_text, undo_state FROM action_log WHERE id = ?", (int(action_id),)).fetchone()
            else:
                row = conn.execute(
                    """
                    SELECT id, command_text, undo_state FROM action_log
                    WHERE lower(trim(command_text)) NOT IN ('undo', 'batalin tadi', 'batalkan aksi terakhir', 'batalkan barusan', 'balikin tadi', 'urungkan')
                      AND (status IN ('ok', 'info') OR undo_state IS NOT NULL)
                    ORDER BY id DESC LIMIT 1
                    """
                ).fetchone()

            if row is None:
                ms = int((time.perf_counter() - t0) * 1000)
                return self._build_result(
                    action="undo",
                    message="Tidak ada aksi yang dapat di-undo.",
                    status="info",
                    duration_ms=ms,
                )

            raw_undo = row["undo_state"]
            if not raw_undo:
                ms = int((time.perf_counter() - t0) * 1000)
                return self._build_result(
                    action="undo",
                    message="Aksi ini tidak dapat di-undo.",
                    status="info",
                    duration_ms=ms,
                )

            undo_obj = json.loads(raw_undo)
            if bool(undo_obj.get("undone", False)):
                ms = int((time.perf_counter() - t0) * 1000)
                return self._build_result(
                    action="undo",
                    message="Aksi terakhir sudah di-undo sebelumnya.",
                    status="info",
                    duration_ms=ms,
                )

            if undo_obj.get("composite") and isinstance(undo_obj.get("steps"), list):
                results: list[dict[str, Any]] = []
                for step in reversed(undo_obj["steps"]):
                    w = str(step.get("worker", "productivity"))
                    m = str(step.get("method", ""))
                    p = dict(step.get("params") or {})
                    if m:
                        results.append({"method": m, "result": self._call_worker(w, m, p)})
                res = {"composite": True, "undone_steps": results}
                target_method = "composite"
            else:
                target_worker = str(undo_obj.get("worker", "productivity"))
                target_method = str(undo_obj.get("method", ""))
                target_params = dict(undo_obj.get("params") or {})
                if not target_method:
                    ms = int((time.perf_counter() - t0) * 1000)
                    return self._build_result(
                        action="undo",
                        message="Aksi ini tidak dapat di-undo.",
                        status="info",
                        duration_ms=ms,
                    )
                res = self._call_worker(target_worker, target_method, target_params)

            undo_obj["undone"] = True
            undo_obj["undone_at"] = utc_now_iso()
            conn.execute(
                "UPDATE action_log SET undo_state = ? WHERE id = ?",
                (json.dumps(undo_obj), row["id"]),
            )
            conn.commit()
        finally:
            conn.close()

        ms = int((time.perf_counter() - t0) * 1000)
        msg = f"Undo berhasil untuk '{row['command_text']}'."
        if log_entry:
            self._log_action("undo", "ok", ms)
        return self._build_result(
            action="undo",
            message=msg,
            status="ok",
            duration_ms=ms,
            data={"undone_action_id": int(row["id"]), "method": target_method, "result": res},
        )
