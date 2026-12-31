"""Local offline model manager for Faster-Whisper INT8 & optional ONNX multilingual embeddings."""

from __future__ import annotations

import ctypes
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

from workers.common.rpc import log_stderr


class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_ulong),
        ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


def get_memory_budget() -> dict[str, Any]:
    """Return host physical & commit/pagefile memory budget + recommended Whisper model."""
    avail_commit_gb: float | None = None
    total_commit_gb: float | None = None
    avail_phys_gb: float | None = None
    total_phys_gb: float | None = None

    if sys.platform == "win32":
        try:
            stat = _MEMORYSTATUSEX()
            stat.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                gb = float(1024**3)
                avail_commit_gb = round(stat.ullAvailPageFile / gb, 2)
                total_commit_gb = round(stat.ullTotalPageFile / gb, 2)
                avail_phys_gb = round(stat.ullAvailPhys / gb, 2)
                total_phys_gb = round(stat.ullTotalPhys / gb, 2)
        except Exception:  # noqa: BLE001
            pass
    else:
        try:
            meminfo = Path("/proc/meminfo").read_text(encoding="utf-8")
            vals: dict[str, int] = {}
            for line in meminfo.splitlines():
                parts = line.split()
                if len(parts) >= 2 and parts[1].isdigit():
                    vals[parts[0].rstrip(":")] = int(parts[1])
            kb_to_gb = float(1024 * 1024)
            if "MemAvailable" in vals:
                avail_phys_gb = round(vals["MemAvailable"] / kb_to_gb, 2)
                avail_commit_gb = avail_phys_gb
            if "MemTotal" in vals:
                total_phys_gb = round(vals["MemTotal"] / kb_to_gb, 2)
                total_commit_gb = total_phys_gb
        except Exception:  # noqa: BLE001
            pass

    if avail_commit_gb is None or avail_commit_gb >= 2.2:
        recommended = "small"
    elif avail_commit_gb >= 0.9:
        recommended = "base"
    else:
        recommended = "tiny"

    return {
        "avail_commit_gb": avail_commit_gb,
        "total_commit_gb": total_commit_gb,
        "avail_phys_gb": avail_phys_gb,
        "total_phys_gb": total_phys_gb,
        "recommended_model": recommended,
    }


WHISPER_MODELS: dict[str, dict[str, Any]] = {
    "tiny": {
        "repo_id": "Systran/faster-whisper-tiny",
        "dir_name": "faster-whisper-tiny",
        "size_mb": 75,
        "min_commit_gb": 0.25,
        "label": "Tiny (Cepat & Ringan · ~75 MB)",
        "recommended": False,
    },
    "base": {
        "repo_id": "Systran/faster-whisper-base",
        "dir_name": "faster-whisper-base",
        "size_mb": 145,
        "min_commit_gb": 0.45,
        "label": "Base (Seimbang Cepat · ~145 MB)",
        "recommended": False,
    },
    "small": {
        "repo_id": "Systran/faster-whisper-small",
        "dir_name": "faster-whisper-small",
        "size_mb": 465,
        "min_commit_gb": 0.95,
        "label": "Small (Rekomendasi ID/EN · ~465 MB)",
        "recommended": True,
    },
    "medium": {
        "repo_id": "Systran/faster-whisper-medium",
        "dir_name": "faster-whisper-medium",
        "size_mb": 1500,
        "min_commit_gb": 2.6,
        "label": "Medium (Akurasi Maksimal · ~1.5 GB)",
        "recommended": False,
    },
}

EMBEDDING_MODEL: dict[str, Any] = {
    "repo_id": "Xenova/paraphrase-multilingual-MiniLM-L12-v2",
    "dir_name": "multilingual-minilm-onnx",
    "size_mb": 118,
    "label": "Semantic NLU Multilingual ONNX (~118 MB)",
}


def find_whisper_model_dir(models_dir: Path | None, model_size: str) -> Path | None:
    if models_dir is None or not models_dir.exists():
        return None
    candidates = [
        models_dir / f"faster-whisper-{model_size}",
        models_dir / f"whisper-{model_size}",
        models_dir / model_size,
    ]
    for cand in candidates:
        if cand.exists() and (cand / "model.bin").exists():
            return cand
    return None


def find_embedding_model_dir(models_dir: Path | None) -> Path | None:
    if models_dir is None or not models_dir.exists():
        return None
    cand = models_dir / EMBEDDING_MODEL["dir_name"]
    if not cand.exists():
        return None
    has_tok = (cand / "tokenizer.json").exists()
    has_onnx = (cand / "model_quantized.onnx").exists() or (cand / "onnx" / "model_quantized.onnx").exists() or (cand / "model.onnx").exists()
    return cand if (has_tok and has_onnx) else None


class ModelManager:
    """Thread-safe download & readiness tracker for strictly local non-LLM models."""

    def __init__(
        self,
        models_dir: Path,
        notify_fn: Callable[[str, dict[str, Any]], None] | None = None,
        on_stt_downloaded: Callable[[str], None] | None = None,
    ) -> None:
        self.models_dir = Path(models_dir)
        self.models_dir.mkdir(parents=True, exist_ok=True)
        self._notify_fn = notify_fn
        self._on_stt_downloaded = on_stt_downloaded
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._downloading = False
        self._current_model: str | None = None
        self._progress_pct: float = 0.0
        self._stage: str = "idle"
        self._error: str | None = None
        self._message: str = ""

    def _emit(self) -> None:
        if self._notify_fn is not None:
            try:
                self._notify_fn("models.progress", self.status())
            except Exception as exc:  # noqa: BLE001
                log_stderr(f"models.progress emit error: {exc}", worker="stt_parser")

    def status(self, active_stt_model: str = "small") -> dict[str, Any]:
        installed_whisper: list[str] = [
            name for name in WHISPER_MODELS if find_whisper_model_dir(self.models_dir, name) is not None
        ]
        emb_ready = find_embedding_model_dir(self.models_dir) is not None
        stt_ready = len(installed_whisper) > 0
        with self._lock:
            return {
                "models_dir": str(self.models_dir),
                "stt_ready": stt_ready,
                "active_stt_model": active_stt_model,
                "installed_whisper": installed_whisper,
                "embedding_ready": emb_ready,
                "downloading": self._downloading,
                "current_model": self._current_model,
                "progress_pct": round(self._progress_pct, 1),
                "stage": self._stage,
                "message": self._message,
                "error": self._error,
                "memory_budget": get_memory_budget(),
                "catalog": {
                    "whisper": WHISPER_MODELS,
                    "embedding": EMBEDDING_MODEL,
                },
            }

    def start_download(
        self,
        stt_model: str = "small",
        include_embedding: bool | None = None,
    ) -> dict[str, Any]:
        if stt_model not in WHISPER_MODELS:
            stt_model = "small"
        if include_embedding is None:
            avail = get_memory_budget().get("avail_commit_gb")
            include_embedding = True if avail is None else avail >= 2.4

        if os.environ.get("JARVIS_STT_HEADLESS") == "1":
            with self._lock:
                self._downloading = False
                self._stage = "skipped_headless"
                self._message = "Mode headless aktif — unduhan model dilewati."
                self._error = None
            return self.status(stt_model)

        with self._lock:
            if self._downloading:
                return self.status(stt_model)
            self._downloading = True
            self._current_model = stt_model
            self._progress_pct = 2.0
            self._stage = "starting"
            self._error = None
            self._message = f"Menyiapkan unduhan Faster-Whisper {stt_model}..."

        self._emit()
        self._thread = threading.Thread(
            target=self._download_worker,
            args=(stt_model, include_embedding),
            name="jarvis-model-dl",
            daemon=True,
        )
        self._thread.start()
        return self.status(stt_model)

    def _download_worker(self, stt_model: str, include_embedding: bool) -> None:
        try:
            from huggingface_hub import snapshot_download  # type: ignore[import-not-found]
        except Exception as exc:  # noqa: BLE001
            with self._lock:
                self._downloading = False
                self._stage = "error"
                self._error = f"huggingface_hub tidak tersedia: {exc}"
                self._message = self._error
            self._emit()
            return

        spec = WHISPER_MODELS[stt_model]
        target_dir = self.models_dir / spec["dir_name"]

        try:
            with self._lock:
                self._stage = "downloading_stt"
                self._current_model = stt_model
                self._progress_pct = 12.0
                self._message = f"Mengunduh Faster-Whisper ({stt_model}, ~{spec['size_mb']} MB)..."
            self._emit()

            snapshot_download(
                repo_id=spec["repo_id"],
                local_dir=str(target_dir),
                allow_patterns=["*.bin", "*.json", "*.txt", "*.model"],
            )

            with self._lock:
                self._progress_pct = 72.0 if include_embedding else 95.0
                self._stage = "stt_downloaded"
                self._message = f"Model suara {stt_model} selesai diunduh."
            self._emit()

            if self._on_stt_downloaded is not None:
                try:
                    self._on_stt_downloaded(stt_model)
                except Exception as exc:  # noqa: BLE001
                    log_stderr(f"Failed to warm-load STT after download: {exc}", worker="stt_parser")

            if include_embedding:
                emb_dir = self.models_dir / EMBEDDING_MODEL["dir_name"]
                with self._lock:
                    self._stage = "downloading_embedding"
                    self._current_model = "embedding"
                    self._progress_pct = 78.0
                    self._message = "Mengunduh model pemahaman bahasa lokal (~118 MB)..."
                self._emit()
                try:
                    snapshot_download(
                        repo_id=EMBEDDING_MODEL["repo_id"],
                        local_dir=str(emb_dir),
                        allow_patterns=[
                            "tokenizer.json",
                            "tokenizer_config.json",
                            "special_tokens_map.json",
                            "config.json",
                            "onnx/model_quantized.onnx",
                            "model_quantized.onnx",
                        ],
                    )
                except Exception as emb_exc:  # noqa: BLE001
                    log_stderr(f"Optional embedding download failed: {emb_exc}", worker="stt_parser")

            with self._lock:
                self._downloading = False
                self._progress_pct = 100.0
                self._stage = "complete"
                self._current_model = stt_model
                self._error = None
                self._message = "Model lokal siap digunakan 100% offline."
            self._emit()
            time.sleep(0.05)
        except Exception as exc:  # noqa: BLE001
            log_stderr(f"Model download failed: {exc}", worker="stt_parser")
            with self._lock:
                self._downloading = False
                self._stage = "error"
                self._error = str(exc)
                self._message = f"Gagal mengunduh model: {exc}"
            self._emit()
