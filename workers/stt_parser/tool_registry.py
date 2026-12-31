"""Declarative Unified Tool Registry covering Tier 1-3 intents + dynamic skills/ manifests."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class ToolSpec:
    intent: str
    label: str
    tier: int
    description: str
    example_command: str
    examples: tuple[str, ...] = ()
    required_slots: tuple[str, ...] = ()
    risk: str = "low"
    skill_id: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


CORE_TOOLS: tuple[ToolSpec, ...] = (
    # Tier 1: Core Everyday OS, Apps, Windows, Media, Quick Local Info
    ToolSpec(
        intent="app_open",
        label="Buka Aplikasi",
        tier=1,
        description="Membuka aplikasi Windows yang terpasang (Chrome, VS Code, Notepad, Spotify, Explorer, dll.)",
        example_command="buka chrome",
        examples=(
            "buka chrome",
            "buka google chrome",
            "buka vscode",
            "buka vs code",
            "buka notepad",
            "buka spotify",
            "buka discord",
            "buka whatsapp",
            "buka file explorer",
            "buka explorer",
            "buka kalkulator",
            "buka terminal",
            "buka word",
            "buka excel",
            "buka edge",
            "buka firefox",
            "open chrome",
            "launch spotify",
            "start notepad",
            "eh buka chrome dong",
            "jalanin vscode",
        ),
        required_slots=("app",),
    ),
    ToolSpec(
        intent="app_close",
        label="Tutup Aplikasi",
        tier=1,
        description="Menutup aplikasi Windows yang sedang berjalan",
        example_command="tutup chrome",
        examples=(
            "tutup chrome",
            "tutup notepad",
            "tutup spotify",
            "tutup vscode",
            "tutup discord",
            "close chrome",
            "close notepad",
            "matikan spotify",
            "hentikan aplikasi chrome",
        ),
        required_slots=("app",),
    ),
    ToolSpec(
        intent="win_volume",
        label="Atur Volume",
        tier=1,
        description="Menaikkan, menurunkan, mute, unmute, atau mengatur persentase volume sistem",
        example_command="turunkan volume sedikit",
        examples=(
            "turunkan volume",
            "turunkan volume sedikit",
            "kecilin suara",
            "kecilin dikit suaranya",
            "naikkan volume",
            "besarin suaranya",
            "kencengin volume",
            "atur volume 50 persen",
            "set volume 40",
            "mute volume",
            "bisuin suara",
            "unmute volume",
            "turn down volume",
            "turn up volume",
            "volume 30",
        ),
    ),
    ToolSpec(
        intent="win_brightness",
        label="Atur Kecerahan Layar",
        tier=1,
        description="Menaikkan, menurunkan, atau mengatur kecerahan layar laptop",
        example_command="turunkan kecerahan layar",
        examples=(
            "turunkan kecerahan",
            "turunkan kecerahan layar",
            "redupin layar",
            "gelapin layar dikit",
            "naikkan kecerahan",
            "terangin layar",
            "atur brightness 70 persen",
            "set brightness 50",
            "lower brightness",
            "increase brightness",
        ),
    ),
    ToolSpec(
        intent="win_media",
        label="Kontrol Media",
        tier=1,
        description="Play, pause, next, atau previous media yang sedang diputar di Windows",
        example_command="pause musik",
        examples=(
            "pause musik",
            "jeda video",
            "lanjutkan musik",
            "play pause",
            "lagu selanjutnya",
            "skip lagu",
            "next song",
            "lagu sebelumnya",
            "previous track",
        ),
    ),
    ToolSpec(
        intent="win_window",
        label="Kontrol Jendela Desktop",
        tier=1,
        description="Snap jendela kiri/kanan, maximize, minimize semua, atau tutup jendela aktif",
        example_command="snap jendela ke kiri",
        examples=(
            "snap jendela ke kiri",
            "geser jendela ke kanan",
            "taruh jendela di kiri",
            "taruh jendela di kanan",
            "maximize jendela",
            "perbesar jendela ini",
            "minimize semua jendela",
            "tampilkan desktop",
            "bersihkan layar desktop",
            "tutup jendela ini",
        ),
    ),
    ToolSpec(
        intent="time_now",
        label="Jam & Tanggal",
        tier=1,
        description="Menampilkan jam, hari, dan tanggal saat ini",
        example_command="jam berapa sekarang",
        examples=(
            "jam berapa sekarang",
            "sekarang jam berapa",
            "jam brp",
            "pukul berapa sekarang",
            "hari ini tanggal berapa",
            "tanggal berapa sekarang",
            "what time is it",
            "what date is today",
            "hari apa sekarang",
        ),
    ),
    ToolSpec(
        intent="sys_info",
        label="Info Sistem & Baterai",
        tier=1,
        description="Menampilkan status baterai, CPU, RAM, dan kondisi komputer",
        example_command="cek baterai laptop",
        examples=(
            "cek baterai",
            "cek baterai laptop",
            "sisa baterai berapa",
            "status sistem",
            "cek cpu dan ram",
            "kondisi laptop",
            "check battery",
            "system status",
            "cek ram",
            "spek komputer",
        ),
    ),
    ToolSpec(
        intent="calc_eval",
        label="Kalkulator & Konversi",
        tier=1,
        description="Menghitung operasi matematika natural atau konversi satuan secara lokal",
        example_command="hitung 25 * 48",
        examples=(
            "hitung 25 * 48",
            "hitung 150000 ditambah 45000",
            "berapa 12 kali 8",
            "calculate 2 + 3 * 4",
            "konversi 10 km ke m",
            "100 usd berapa",
            "hitung 20 persen dari 500000",
        ),
        required_slots=("expression",),
    ),
    ToolSpec(
        intent="timer_set",
        label="Pasang Timer",
        tier=1,
        description="Memasang timer hitung mundur sederhana (detik/menit/jam)",
        example_command="set timer 5 menit",
        examples=(
            "set timer 5 menit",
            "pasang timer 10 menit",
            "hitung mundur 30 detik",
            "timer 2 menit",
            "start a timer for 5 minutes",
        ),
    ),
    ToolSpec(
        intent="routine_run",
        label="Jalankan Routine",
        tier=1,
        description="Menjalankan preset atau routine otomatisasi tersimpan",
        example_command="aktifkan mode kerja",
        examples=(
            "aktifkan mode kerja",
            "jalankan mode fokus",
            "mode belajar",
            "mode presentasi",
            "mode istirahat",
            "mulai routine pagi",
            "run my work routine",
        ),
    ),
    ToolSpec(
        intent="routine_create",
        label="Buat Routine Baru",
        tier=1,
        description="Membuat routine otomatisasi langsung dari kalimat natural",
        example_command="kalau aku bilang mode ngoding buka vscode terus atur volume 30",
        examples=(
            "kalau aku bilang mode ngoding buka vscode terus atur volume 30",
            "jika saya bilang mode santai buka spotify lalu mulai fokus 25 menit",
            "buat routine mode pagi buka chrome terus buat catatan",
        ),
    ),
    ToolSpec(
        intent="smart_fallback",
        label="Aksi Cerdas Lainnya",
        tier=1,
        description="Menawarkan pencarian web cepat atau simpan catatan jika kalimat belum dikenali",
        example_command="cari di web",
    ),
)


def load_skill_tools(skills_dir: Path | None) -> list[ToolSpec]:
    """Read drop-in skills/*/manifest.json files into unified ToolSpec entries."""
    if skills_dir is None or not skills_dir.exists():
        return []
    specs: list[ToolSpec] = []
    for manifest_path in sorted(skills_dir.glob("*/manifest.json")):
        try:
            data = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        skill_id = str(data.get("id") or manifest_path.parent.name).strip()
        if not skill_id:
            continue
        for cmd in data.get("commands", []):
            cmd_intent = str(cmd.get("intent") or "").strip()
            if not cmd_intent:
                continue
            phrases = tuple(str(p) for p in cmd.get("phrases", []) if str(p).strip())
            specs.append(
                ToolSpec(
                    intent=f"skill_run",
                    label=str(data.get("name") or skill_id),
                    tier=2,
                    description=str(cmd.get("description") or data.get("description") or skill_id),
                    example_command=phrases[0] if phrases else f"jalankan skill {skill_id}",
                    examples=phrases,
                    skill_id=skill_id,
                    metadata={"command_intent": cmd_intent},
                )
            )
    return specs


class UnifiedToolRegistry:
    """Single source of truth combining core Phase 1-7 intents, v2 tools, and skills/."""

    def __init__(self, skills_dir: Path | None = None) -> None:
        self.tools: list[ToolSpec] = list(CORE_TOOLS)
        self.skill_tools: list[ToolSpec] = load_skill_tools(skills_dir)
        self._by_intent: dict[str, ToolSpec] = {t.intent: t for t in self.tools}

    def get(self, intent: str) -> ToolSpec | None:
        return self._by_intent.get(intent)

    def as_dataset_entries(self) -> list[dict[str, Any]]:
        entries: list[dict[str, Any]] = []
        for tool in self.tools:
            if not tool.examples:
                continue
            entries.append(
                {
                    "intent": tool.intent,
                    "label": tool.label,
                    "example_command": tool.example_command,
                    "required_slots": list(tool.required_slots),
                    "examples": list(tool.examples),
                }
            )
        return entries

    def all_skill_phrases(self) -> list[tuple[str, str]]:
        pairs: list[tuple[str, str]] = []
        for spec in self.skill_tools:
            for ex in spec.examples:
                pairs.append((ex, spec.intent))
        return pairs
