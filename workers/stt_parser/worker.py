"""Executable stt_parser sidecar worker (NDJSON JSON-RPC 2.0 over stdio)."""

from __future__ import annotations

import base64
import json
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

import numpy as np

from workers.common.paths import resolve_paths
from workers.common.rpc import JsonRpcServer, RpcError, log_stderr
from workers.stt_parser.context import ChainedSplitter, ContextStack
from workers.stt_parser.model_manager import ModelManager
from workers.stt_parser.parser import ThreeLayerParser
from workers.stt_parser.transcriber import OfflineTranscriber, SharedMicCapture
from workers.stt_parser.tts import OfflineTtsEngine
from workers.stt_parser.vad import FRAME_SAMPLES, SAMPLE_RATE, SileroVadSession, VadEvent


def _read_settings_prefs(settings_db: Path) -> dict[str, Any]:
    try:
        if not settings_db.exists():
            return {}
        conn = sqlite3.connect(str(settings_db), timeout=2.0)
        try:
            row = conn.execute("SELECT value_json FROM settings WHERE key = 'global'").fetchone()
            if row and row[0]:
                return dict(json.loads(row[0]))
        finally:
            conn.close()
    except Exception as exc:  # noqa: BLE001
        log_stderr(f"Could not read settings prefs: {exc}", worker="stt_parser")
    return {}


class SttParserWorker:
    def __init__(self) -> None:
        self.paths = resolve_paths()
        self.rpc = JsonRpcServer(worker_name="stt_parser")
        self._lock = threading.Lock()
        self._last_level_emit_ts: float = 0.0

        prefs = _read_settings_prefs(self.paths.settings_db)
        configured_model = str(prefs.get("stt_model") or "small")
        raw_mic = prefs.get("mic_device_index")
        configured_mic_idx = int(raw_mic) if isinstance(raw_mic, (int, float)) else None

        silero_path = self.paths.models_dir / "silero_vad.onnx"
        self.vad = SileroVadSession(model_path=silero_path)
        self.transcriber = OfflineTranscriber(
            models_dir=self.paths.models_dir,
            model_size=configured_model,
            defer_load=True,
        )
        self.model_manager = ModelManager(
            models_dir=self.paths.models_dir,
            notify_fn=lambda evt, payload: self.rpc.notify(evt, payload),
            on_stt_downloaded=self._on_stt_model_downloaded,
        )
        self.parser = ThreeLayerParser(
            db_path=self.paths.jarvis_db,
            models_dir=self.paths.models_dir,
            skills_dir=self.paths.skills_dir,
        )
        self.context = ContextStack(max_items=10)
        self.splitter = ChainedSplitter()
        self.tts = OfflineTtsEngine(models_dir=self.paths.models_dir)
        self.tts.set_muted(bool(prefs.get("tts_muted", True)))  # v3 silent-first typewriter mode
        self.mic = SharedMicCapture(on_frame=self._on_mic_frame, device_index=configured_mic_idx)

        self._elapsed_listen_s: float = 0.0
        self._pending_slots_by_intent: dict[str, dict[str, Any]] = {}
        self._register_handlers()

        # Non-blocking background load so boot & ping respond in <100ms even for medium (1.5GB)!
        self.transcriber.warm_load_async(
            model_size=configured_model,
            on_done=self._on_warm_load_done,
        )

    def _on_warm_load_done(self, info: dict[str, Any]) -> None:
        self.rpc.notify("models.ready", info)
        if (
            not info.get("loaded")
            and self.transcriber.oom_fallback_needed
            and os.environ.get("JARVIS_STT_HEADLESS") != "1"
            and os.environ.get("JARVIS_AUTO_OOM_FALLBACK", "1") != "0"
        ):
            installed = self.model_manager.status().get("installed_whisper", [])
            if "base" not in installed:
                log_stderr(
                    "Whisper model hit OOM on host commit budget; auto-downloading Whisper base (145 MB) for self-healing offline STT",
                    worker="stt_parser",
                )
                self.model_manager.start_download(stt_model="base", include_embedding=False)

    def _on_stt_model_downloaded(self, model_size: str) -> None:
        self.transcriber.warm_load_async(
            model_size=model_size,
            on_done=self._on_warm_load_done,
        )

    def _register_handlers(self) -> None:
        self.rpc.register("ping", self._handle_ping)
        self.rpc.register("stt.start_listening", self._handle_start_listening)
        self.rpc.register("stt.feed_audio", self._handle_feed_audio)
        self.rpc.register("stt.flush_now", self._handle_flush_now)
        self.rpc.register("stt.cancel", self._handle_cancel)
        self.rpc.register("stt.transcribe_wav", self._handle_transcribe_wav)
        self.rpc.register("stt.inject_utterance", self._handle_inject_utterance)
        self.rpc.register("parser.parse", self._handle_parse)
        self.rpc.register("parser.resolve_disambiguation", self._handle_resolve_disambiguation)
        self.rpc.register("parser.fill_slot", self._handle_fill_slot)
        self.rpc.register("context.push", self._handle_context_push)
        self.rpc.register("context.list", self._handle_context_list)
        self.rpc.register("tts.speak", self._handle_tts_speak)
        self.rpc.register("tts.interrupt", self._handle_tts_interrupt)
        self.rpc.register("tts.set_muted", self._handle_tts_set_muted)
        self.rpc.register("models.status", self._handle_models_status)
        self.rpc.register("models.download", self._handle_models_download)
        self.rpc.register("stt.switch_model", self._handle_switch_model)
        self.rpc.register("stt.list_devices", self._handle_list_devices)
        self.rpc.register("stt.select_device", self._handle_select_device)
        self.rpc.register("nlu.learn_correction", self._handle_learn_correction)
        self.rpc.register("nlu.list_corrections", self._handle_list_corrections)
        self.rpc.register("nlu.delete_correction", self._handle_delete_correction)
        self.rpc.register("shutdown", self._handle_shutdown)

    def _emit_vad_events(self, events: list[VadEvent]) -> None:
        for evt in events:
            self.rpc.notify(evt.event, evt.params)

    def _on_mic_frame(self, frame: np.ndarray) -> None:
        # Called on dedicated consumer thread (NOT PortAudio realtime callback!).
        finalize_buf: np.ndarray | None = None
        should_stop_mic = False
        with self._lock:
            out = self._process_audio_step(
                pcm=frame,
                rms=None,
                duration_s=None,
                is_speech=None,
                timestamp_s=None,
                defer_finalize=True,
            )
            finalize_buf = out.pop("_finalize_buf", None)
            should_stop_mic = bool(out.pop("_stop_mic", False))

        if should_stop_mic:
            # Stop PortAudio outside self._lock and outside callback thread!
            threading.Thread(target=self.mic.stop, name="jarvis-mic-stop", daemon=True).start()
        if finalize_buf is not None:
            self._run_finalize_and_emit(finalize_buf)

    def _process_audio_step(
        self,
        pcm: np.ndarray | None,
        rms: float | None,
        duration_s: float | None,
        is_speech: bool | None,
        timestamp_s: float | None,
        defer_finalize: bool = False,
    ) -> dict[str, Any]:
        # Emit throttled real-time mic level (~12Hz) for smooth Voice Circle reactivity
        if pcm is not None and pcm.size > 0:
            now_mono = time.monotonic()
            if now_mono - self._last_level_emit_ts >= 0.08:
                self._last_level_emit_ts = now_mono
                frame_rms = float(np.sqrt(np.mean(pcm * pcm)))
                self.rpc.notify("stt.level", {"level": round(min(1.0, frame_rms * 35.0), 3)})

        events = self.vad.process_frame(pcm=pcm, rms=rms, duration_s=duration_s, is_speech=is_speech)
        self._emit_vad_events(events)

        step_s = (
            float(duration_s)
            if duration_s is not None
            else (float(pcm.size) / float(SAMPLE_RATE) if pcm is not None else float(FRAME_SAMPLES) / float(SAMPLE_RATE))
        )
        if timestamp_s is not None:
            self._elapsed_listen_s = float(timestamp_s)
        else:
            self._elapsed_listen_s += step_s

        interim_payload: dict[str, Any] | None = None
        final_payload: dict[str, Any] | None = None
        finalize_buf: np.ndarray | None = None
        stop_mic = False

        if self.vad.state in ("speech_active", "silence_countdown"):
            # Skip heavy interim Whisper passes on small/medium CPU models to prevent stutter before finalization.
            heavy_cpu_model = (
                self.transcriber._mock_fn is None
                and self.transcriber.loaded_model_size in ("small", "medium")
            )
            if not heavy_cpu_model:
                buf = self.vad.get_audio_buffer()
                if buf.size >= int(0.3 * SAMPLE_RATE) and self.transcriber.should_emit_interim(self._elapsed_listen_s):
                    res = self.transcriber.transcribe_pcm(buf, sample_rate=SAMPLE_RATE, is_interim=True)
                    if not res.dropped and res.text:
                        interim_payload = {"text": res.text}
                        self.rpc.notify("stt.interim", interim_payload)

        elif self.vad.state == "finalized":
            stop_mic = True
            if defer_finalize:
                finalize_buf = self.vad.get_audio_buffer().copy()
            else:
                self.mic.stop()
                final_payload = self._finalize_buffered_audio()

        elif self.vad.state in ("no_speech", "aborted"):
            stop_mic = True
            if not defer_finalize:
                self.mic.stop()

        res_dict: dict[str, Any] = {
            "vad": self.vad.snapshot(),
            "events": [{"event": e.event, "params": e.params} for e in events],
            "interim": interim_payload,
            "final": final_payload,
        }
        if defer_finalize:
            res_dict["_finalize_buf"] = finalize_buf
            res_dict["_stop_mic"] = stop_mic
        return res_dict

    def _run_finalize_and_emit(self, buf: np.ndarray) -> dict[str, Any] | None:
        if buf.size == 0:
            return None
        res = self.transcriber.transcribe_pcm(buf, sample_rate=SAMPLE_RATE, is_interim=False)
        if res.dropped or not res.text:
            payload: dict[str, Any] = {
                "dropped": True,
                "no_speech_prob": round(res.no_speech_prob, 3),
                "text": "",
                "backend": res.backend,
            }
            if res.error:
                payload["error"] = res.error
                self.rpc.notify("stt.error", {"backend": res.backend, "message": res.error})
            return payload
        payload = {
            "text": res.text,
            "language": res.language,
            "duration_s": round(res.duration_s, 3),
            "no_speech_prob": round(res.no_speech_prob, 3),
            "backend": res.backend,
        }
        self.rpc.notify("stt.final", payload)
        return payload

    def _finalize_buffered_audio(self) -> dict[str, Any] | None:
        return self._run_finalize_and_emit(self.vad.get_audio_buffer())

    def _handle_ping(self, _params: dict[str, Any]) -> dict[str, Any]:
        return {
            "status": "ok",
            "worker": "stt_parser",
            "vad_state": self.vad.state,
            "vad_backend": self.vad.backend_name,
            "stt_backend": self.transcriber.backend_name,
            "tts_backend": self.tts.backend_name,
            "intents_count": len(self.parser.intent_meta),
            "timestamp": time.time(),
        }

    def _handle_start_listening(self, params: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            timeout_s = params.get("silence_timeout_s")
            model = params.get("model")
            if isinstance(model, str) and model != self.transcriber.model_size:
                self.transcriber.load_model(model)
            self.vad.start_listening(silence_timeout_s=float(timeout_s) if timeout_s is not None else None)
            self._elapsed_listen_s = 0.0
            self.transcriber.reset_interim_clock(0.0)
            mic_active = self.mic.start()
            return {
                "listening": True,
                "mic_active": mic_active,
                "fallback": "stt.feed_audio" if not mic_active else None,
                "vad": self.vad.snapshot(),
                "model": self.transcriber.model_size,
            }

    def _handle_feed_audio(self, params: dict[str, Any]) -> dict[str, Any]:
        pcm: np.ndarray | None = None
        pcm_b64 = params.get("pcm_b64")
        if isinstance(pcm_b64, str) and pcm_b64:
            raw = base64.b64decode(pcm_b64)
            pcm_fmt = str(params.get("pcm_format", "float32")).lower()
            if pcm_fmt == "int16":
                pcm = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
            else:
                pcm = np.frombuffer(raw, dtype=np.float32).copy()

        rms = float(params["rms"]) if params.get("rms") is not None else None
        duration_s = float(params["duration_s"]) if params.get("duration_s") is not None else None
        is_speech = bool(params["is_speech"]) if params.get("is_speech") is not None else None
        timestamp_s = float(params["timestamp_s"]) if params.get("timestamp_s") is not None else None

        with self._lock:
            return self._process_audio_step(
                pcm=pcm,
                rms=rms,
                duration_s=duration_s,
                is_speech=is_speech,
                timestamp_s=timestamp_s,
            )

    def _handle_flush_now(self, _params: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            events = self.vad.force_flush()
            self._emit_vad_events(events)
            should_finalize = self.vad.state == "finalized"
            buf = self.vad.get_audio_buffer().copy() if should_finalize else np.zeros(0, dtype=np.float32)
            vad_snap = self.vad.snapshot()
        self.mic.stop()
        final_payload = self._run_finalize_and_emit(buf) if should_finalize else None
        return {
            "flushed": True,
            "vad": vad_snap,
            "final": final_payload,
        }

    def _handle_cancel(self, _params: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            self.vad.abort()
            self.mic.stop()
            return {"cancelled": True, "vad": self.vad.snapshot()}

    def _handle_transcribe_wav(self, params: dict[str, Any]) -> dict[str, Any]:
        path = params.get("path")
        if not isinstance(path, str) or not path.strip():
            raise RpcError(-32602, "Invalid Params: 'path' is required")
        language = params.get("language")
        res = self.transcriber.transcribe_wav(path, language_hint=str(language) if language else None)
        return res.to_dict()

    def _handle_inject_utterance(self, params: dict[str, Any]) -> dict[str, Any]:
        text = str(params.get("text", "")).strip()
        if not text:
            raise RpcError(-32602, "Invalid Params: 'text' is required")
        language = str(params.get("language", "id"))
        duration_s = float(params.get("duration_s", max(0.5, len(text.split()) * 0.25)))
        with self._lock:
            self.mic.stop()
            self.vad.reset()
        payload = {
            "text": text,
            "language": language,
            "duration_s": round(duration_s, 3),
            "no_speech_prob": 0.02,
        }
        self.rpc.notify("stt.final", payload)
        parsed = self._handle_parse({"text": text})
        return {**payload, "parsed": parsed}

    def _handle_parse(self, params: dict[str, Any]) -> dict[str, Any]:
        text = str(params.get("text", "")).strip()
        context_hint = params.get("context_hint")
        with self._lock:
            if isinstance(context_hint, dict) and context_hint.get("item_type") and context_hint.get("title"):
                self.context.push(
                    item_type=str(context_hint["item_type"]),
                    title=str(context_hint["title"]),
                    path=context_hint.get("path"),
                    text=context_hint.get("text"),
                    meta=context_hint.get("meta"),
                )
            segments = self.splitter.split(text)
            if not segments:
                segments = [text]

            steps: list[dict[str, Any]] = []
            for seg in segments:
                # 1. Classify intent & extract explicit slots on the ORIGINAL step text
                res = self.parser.parse(seg)
                # 2. Resolve anaphora into slots AFTER intent classification
                resolved_slots, step_ref = self.context.resolve_anaphora_for_step(seg, res.intent, res.slots)
                missing_slots, slot_prompt = (
                    ([], None)
                    if res.disambiguate
                    else self.parser.slot_extractor.validate_slots(res.intent, resolved_slots)
                )

                res_dict = res.to_dict()
                res_dict["slots"] = resolved_slots
                res_dict["missing_slots"] = missing_slots
                res_dict["slot_prompt"] = slot_prompt
                if step_ref is not None:
                    res_dict["resolved_ref"] = step_ref
                if missing_slots:
                    self._pending_slots_by_intent[res.intent] = dict(resolved_slots)
                steps.append(res_dict)

            # Non-destructive metadata preview of resolved text
            resolved_text, resolved_ref = self.context.resolve_anaphora(text)
            return {
                "steps": steps,
                "chained": len(steps) > 1,
                "resolved_text": resolved_text,
                "resolved_ref": resolved_ref,
            }

    def _handle_resolve_disambiguation(self, params: dict[str, Any]) -> dict[str, Any]:
        choice = params.get("choice")
        if choice is None:
            raise RpcError(-32602, "Invalid Params: 'choice' is required")
        with self._lock:
            selected = self.parser.resolve_disambiguation(choice)
        if selected is None:
            raise RpcError(-32602, f"Invalid disambiguation choice: {choice}")
        return {"selected": selected}

    def _handle_fill_slot(self, params: dict[str, Any]) -> dict[str, Any]:
        intent = str(params.get("intent", "")).strip()
        slot_name = str(params.get("slot_name", "")).strip()
        value = str(params.get("value", "")).strip()
        if not intent or not slot_name:
            raise RpcError(-32602, "Invalid Params: 'intent' and 'slot_name' are required")

        with self._lock:
            base_slots = dict(params.get("slots") or self._pending_slots_by_intent.get(intent, {}))
            if slot_name == "due_at":
                due_at, rec, _ = self.parser.slot_extractor.extract_time(value)
                base_slots["due_at"] = due_at or value
                if rec:
                    base_slots["recurrence_rule"] = rec
            elif slot_name == "ordinal":
                extracted = self.parser.slot_extractor.extract_slots(value, intent=intent)
                base_slots["ordinal"] = extracted.get("ordinal", value)
            else:
                base_slots[slot_name] = value

            missing, prompt = self.parser.slot_extractor.validate_slots(intent, base_slots)
            if missing:
                self._pending_slots_by_intent[intent] = base_slots
            else:
                self._pending_slots_by_intent.pop(intent, None)

            return {
                "intent": intent,
                "slots": base_slots,
                "missing_slots": missing,
                "slot_prompt": prompt,
                "complete": len(missing) == 0,
            }

    def _handle_context_push(self, params: dict[str, Any]) -> dict[str, Any]:
        item_type = str(params.get("item_type", "")).strip()
        title = str(params.get("title", "")).strip()
        if not item_type or not title:
            raise RpcError(-32602, "Invalid Params: 'item_type' and 'title' are required")
        with self._lock:
            item = self.context.push(
                item_type=item_type,
                title=title,
                path=params.get("path"),
                text=params.get("text"),
                meta=params.get("meta"),
            )
            items = self.context.list_items()
        return {"pushed": item.to_dict(), "count": len(items)}

    def _handle_context_list(self, _params: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            items = self.context.list_items()
        return {"items": items, "count": len(items), "max_items": self.context.max_items}

    def _handle_tts_speak(self, params: dict[str, Any]) -> dict[str, Any]:
        text = str(params.get("text", ""))
        sfx = params.get("sfx")
        return self.tts.speak(
            text=text,
            sfx=str(sfx) if sfx else None,
            on_started=lambda info: self.rpc.notify("tts.started", info),
            on_stopped=lambda info: self.rpc.notify("tts.stopped", info),
        )

    def _handle_tts_interrupt(self, _params: dict[str, Any]) -> dict[str, Any]:
        return self.tts.interrupt()

    def _handle_tts_set_muted(self, params: dict[str, Any]) -> dict[str, Any]:
        muted = bool(params.get("muted", not self.tts.muted))
        return {"muted": self.tts.set_muted(muted)}

    def _handle_models_status(self, _params: dict[str, Any]) -> dict[str, Any]:
        st = self.model_manager.status(active_stt_model=self.transcriber.loaded_model_size or self.transcriber.model_size)
        st["stt_loaded"] = self.transcriber.is_loaded
        st["stt_usable"] = self.transcriber.is_loaded
        st["stt_loading"] = self.transcriber.is_loading
        st["stt_oom"] = self.transcriber.oom_fallback_needed
        st["stt_backend"] = self.transcriber.backend_name
        st["stt_error"] = self.transcriber.load_error
        st["loaded_model_size"] = self.transcriber.loaded_model_size
        st["onnx_ready"] = self.parser.onnx_matcher.ready
        return st

    def _handle_models_download(self, params: dict[str, Any]) -> dict[str, Any]:
        stt_model = str(params.get("stt_model", self.transcriber.model_size or "small"))
        raw_inc = params.get("include_embedding")
        include_emb = bool(raw_inc) if raw_inc is not None else None
        return self.model_manager.start_download(stt_model=stt_model, include_embedding=include_emb)

    def _handle_switch_model(self, params: dict[str, Any]) -> dict[str, Any]:
        target = str(params.get("model", "base")).strip().lower()
        if target not in ("tiny", "base", "small", "medium"):
            raise RpcError(-32602, f"Unsupported Whisper model: {target}")
        st = self.model_manager.status(active_stt_model=self.transcriber.loaded_model_size or self.transcriber.model_size)
        if target in st.get("installed_whisper", []):
            self.transcriber.warm_load_async(model_size=target, on_done=self._on_warm_load_done)
            try:
                if self.paths.settings_db.exists():
                    conn = sqlite3.connect(str(self.paths.settings_db), timeout=2.0)
                    try:
                        row = conn.execute("SELECT value_json FROM settings WHERE key = 'global'").fetchone()
                        cur = dict(json.loads(row[0])) if row and row[0] else {}
                        cur["stt_model"] = target
                        conn.execute("UPDATE settings SET value_json = ? WHERE key = 'global'", (json.dumps(cur),))
                        conn.commit()
                    finally:
                        conn.close()
            except Exception as exc:  # noqa: BLE001
                log_stderr(f"Could not persist switched stt_model: {exc}", worker="stt_parser")
            return {"switching": True, "model": target, "downloading": False}
        dl = self.model_manager.start_download(stt_model=target, include_embedding=False)
        return {"switching": False, "model": target, "downloading": True, "status": dl}

    def _handle_list_devices(self, _params: dict[str, Any]) -> dict[str, Any]:
        return {"devices": self.mic.list_input_devices()}

    def _handle_select_device(self, params: dict[str, Any]) -> dict[str, Any]:
        raw_idx = params.get("device_index")
        idx = int(raw_idx) if raw_idx is not None else None
        return self.mic.set_device(idx)

    def _handle_learn_correction(self, params: dict[str, Any]) -> dict[str, Any]:
        phrase = str(params.get("phrase", "")).strip()
        target_intent = str(params.get("target_intent", "")).strip()
        target_slots = params.get("target_slots") if isinstance(params.get("target_slots"), dict) else {}
        if not phrase or not target_intent:
            raise RpcError(-32602, "Invalid Params: 'phrase' and 'target_intent' are required")
        return self.parser.corrections.learn(phrase, target_intent, target_slots)

    def _handle_list_corrections(self, params: dict[str, Any]) -> dict[str, Any]:
        limit = int(params.get("limit", 50))
        return {"corrections": self.parser.corrections.list_all(limit=limit)}

    def _handle_delete_correction(self, params: dict[str, Any]) -> dict[str, Any]:
        cid = params.get("id")
        if cid is None:
            raise RpcError(-32602, "Invalid Params: 'id' is required")
        return {"deleted": self.parser.corrections.delete(int(cid))}

    def _handle_shutdown(self, _params: dict[str, Any]) -> dict[str, Any]:
        self.mic.stop()
        self.tts.interrupt()
        self.rpc.request_stop()
        return {"bye": True}

    def run(self) -> None:
        try:
            self.rpc.serve_forever()
        finally:
            self.mic.stop()
            self.tts.interrupt()
            log_stderr("Worker shut down cleanly", worker="stt_parser")


def main() -> None:
    worker = SttParserWorker()
    worker.run()


if __name__ == "__main__":
    main()
