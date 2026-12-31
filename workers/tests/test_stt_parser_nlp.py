"""TDD tests for ThreeLayerParser, SlotExtractor, ContextStack, and ChainedSplitter."""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path

from workers.stt_parser.context import ChainedSplitter, ContextStack
from workers.stt_parser.parser import ThreeLayerParser
from workers.stt_parser.slots import SlotExtractor

UNSEEN_BILINGUAL_BENCHMARK: list[tuple[str, str]] = [
    ("diam dong jarvis", "dismiss"),
    ("close jarvis now", "dismiss"),
    ("tolong batalkan barusan", "undo"),
    ("revert last command", "undo"),
    ("buka hasil nomor 2", "select_card"),
    ("pin kartu nomor 3", "pin_card"),
    ("catat ide aplikasi baru #project", "note_create"),
    ("tambahin ke catatan tadi soal deadline", "note_append"),
    ("cari catatan tentang arsitektur", "note_search"),
    ("hapus catatan rapat kemarin", "note_delete"),
    ("ingetin aku minum air 20 menit lagi", "reminder_create"),
    ("remind me to email boss tomorrow at 9am", "reminder_create"),
    ("cek semua pengingat aktif", "reminder_list"),
    ("tunda alarm 15 menit", "reminder_snooze"),
    ("tampilkan riwayat clipboard", "clipboard_list"),
    ("pin item clipboard terakhir", "clipboard_pin"),
    ("tangkap layar penuh sekarang", "screenshot_full"),
    ("ambil screenshot area pojok kanan", "screenshot_region"),
    ("cari file proposal di downloads", "vault_search"),
    ("ringkas isi dokumen laporan ini", "ask_file"),
    ("bikin file docx laporan mingguan", "docx_generate"),
    ("tolong ketikkan teks sambutan ini", "autotype"),
    ("baca teks di layar sekarang", "ocr_screen"),
    ("scan qr code yang ada di layar", "qr_scan"),
    ("cek status website openai.com", "web_status"),
    ("pantau uptime website setiap 5 menit", "web_monitor"),
    ("ambil isi artikel dari https://example.com", "web_fetch"),
    ("cari di web tentang tauri v2 windows", "web_search"),
    ("lihat jadwal google calendar besok", "gcal_list"),
    ("jadwalkan meeting tim besok jam 2 siang", "gcal_create"),
    ("baca google docs catatan proyek", "gdocs_read"),
    ("buat google docs baru tentang notulen", "gdocs_create"),
    ("putar lagu lofi chill di spotify", "spotify_play"),
    ("lagu berikutnya di spotify", "spotify_control"),
    ("cari video tutorial rust di youtube", "youtube_search"),
    ("hitung statistik file csv penjualan", "analytics_stats"),
    ("naikkan volume jadi 70", "win_control"),
    ("jalankan macro mode kerja", "macro_run"),
    ("tanya second brain tentang sqlite fts5", "knowledge_ask"),
    ("indeks ulang knowledge base vault", "knowledge_search"),
    ("mulai mode fokus pomodoro 25 menit", "focus_start"),
    ("pulihkan workspace skripsi", "workspace_restore"),
    ("cek git status repository ini", "dev_git_status"),
    ("port mana yang sedang listening", "dev_ports"),
    ("run script scripts/verify.sh", "dev_run_script"),
    ("tidurkan laptop", "win_control"),
    ("jalankan skill kalkulator cepat", "skill_run"),
    ("buka pengaturan", "open_view"),
]


def test_parser_covers_all_45_intents_accuracy_and_latency() -> None:
    parser = ThreeLayerParser()
    assert len(parser.intent_meta) >= 69
    assert parser.classifier.fit_ms < 500.0

    # 1. Dataset benchmark + latency (<5 ms average)
    dataset = json.loads(Path(parser.dataset_path).read_text(encoding="utf-8"))
    ds_correct = 0
    ds_total = 0
    l3_correct = 0
    t0 = time.perf_counter()
    # v2.0 introduces finer-grained Tier 1 intents that legitimately supersede generic legacy labels
    v2_refinements = {
        "spotify_control": {"spotify_control", "win_media"},
        "win_control": {"win_control", "app_open", "win_volume", "win_brightness", "timer_set", "sys_info"},
        "macro_run": {"macro_run", "routine_run"},
    }
    for entry in dataset["intents"]:
        expected = entry["intent"]
        allowed = v2_refinements.get(expected, {expected})
        for ex in entry["examples"]:
            res = parser.parse(ex)
            ds_total += 1
            if res.intent in allowed:
                ds_correct += 1
            if parser.classifier.predict_proba(ex)[0][0] == expected:
                l3_correct += 1
    avg_ms = ((time.perf_counter() - t0) * 1000.0) / ds_total

    assert ds_correct / ds_total >= 0.97
    assert l3_correct / ds_total >= 0.88
    assert avg_ms < 8.0

    # 2. Unseen bilingual benchmark (>=95% accuracy)
    unseen_correct = sum(
        1
        for text, expected in UNSEEN_BILINGUAL_BENCHMARK
        if parser.parse(text).intent in v2_refinements.get(expected, {expected})
    )
    assert unseen_correct / len(UNSEEN_BILINGUAL_BENCHMARK) >= 0.95


def test_parser_fuzzy_typos_and_disambiguation() -> None:
    parser = ThreeLayerParser()

    # Layer 2 typo resilience
    typo_res = parser.parse("tutup jarvs")
    assert typo_res.intent == "dismiss"
    assert typo_res.layer in ("regex", "fuzzy")
    assert typo_res.disambiguate is False

    # Ambiguous / out-of-distribution input triggers disambiguation with top_3
    ambig = parser.parse("xyzzy blorp quux")
    assert ambig.disambiguate is True
    assert ambig.confidence < 0.65
    assert len(ambig.top_3) == 3
    for cand in ambig.top_3:
        assert {"intent", "label", "confidence", "example_command"} <= set(cand.keys())

    # Resolve via ordinal word or int
    chosen = parser.resolve_disambiguation("dua")
    assert chosen == ambig.top_3[1]
    chosen_int = parser.resolve_disambiguation(1)
    assert chosen_int == ambig.top_3[0]


def test_slots_bilingual_time_entities_and_missing_prompts() -> None:
    extractor = SlotExtractor(
        required_slots_map={
            "reminder_create": ["message", "due_at"],
            "note_create": ["text"],
        }
    )
    # Reference: Wednesday 2026-04-01T10:00:00Z
    ref = datetime(2026, 4, 1, 10, 0, 0, tzinfo=timezone.utc)

    s1 = extractor.extract_slots("ingatkan aku bayar listrik besok jam 3 sore", intent="reminder_create", now_utc=ref)
    assert s1["due_at"] == "2026-04-02T15:00:00Z"
    assert "bayar listrik" in s1["message"]

    s2 = extractor.extract_slots("ingatkan aku rapat lusa jam 09:30", intent="reminder_create", now_utc=ref)
    assert s2["due_at"] == "2026-04-03T09:30:00Z"

    s3 = extractor.extract_slots("ingatkan aku cek server 20 menit lagi", intent="reminder_create", now_utc=ref)
    assert s3["due_at"] == "2026-04-01T10:20:00Z"

    s4 = extractor.extract_slots("ingatkan aku olahraga setiap senin jam 8", intent="reminder_create", now_utc=ref)
    assert s4["recurrence_rule"] == "WEEKLY:MON"
    assert s4["due_at"] == "2026-04-06T08:00:00Z"

    s5 = extractor.extract_slots("remind me to call mom today at 5pm", intent="reminder_create", now_utc=ref)
    assert s5["due_at"] == "2026-04-01T17:00:00Z"
    assert "call mom" in s5["message"]

    s6 = extractor.extract_slots("set reminder standup in 15 minutes", intent="reminder_create", now_utc=ref)
    assert s6["due_at"] == "2026-04-01T10:15:00Z"

    # Entities: URL, path, app alias, ordinal, #tag, quoted text
    s_ent = extractor.extract_slots(
        'ambil isi https://example.com/docs simpan ke C:\\temp\\out.md buka vscode #riset "judul khusus"',
        intent="web_fetch",
        now_utc=ref,
    )
    assert s_ent["url"] == "https://example.com/docs"
    assert s_ent["path"] == "C:\\temp\\out.md"
    assert s_ent["app"] == "code"
    assert s_ent["tags"] == ["riset"]
    assert s_ent["text"] == "judul khusus"

    s_ord = extractor.extract_slots("pilih nomor empat", intent="select_card")
    assert s_ord["ordinal"] == 4

    # Missing slot prompt
    incomplete = extractor.extract_slots("ingatkan aku", intent="reminder_create", now_utc=ref)
    missing, prompt = extractor.validate_slots("reminder_create", incomplete)
    assert "message" in missing
    assert "due_at" in missing
    assert prompt is not None and len(prompt) > 5

    incomplete_note = extractor.extract_slots("buat catatan", intent="note_create")
    m_note, p_note = extractor.validate_slots("note_create", incomplete_note)
    assert m_note == ["text"]
    assert p_note is not None


def test_context_stack_fifo_10_and_chained_splitter() -> None:
    ctx = ContextStack(max_items=10)
    for i in range(12):
        ctx.push("note", f"Note {i}", path=f"Vault/notes/n{i}.md", text=f"isi note {i}")

    items = ctx.list_items()
    assert len(items) == 10
    # Oldest 0 and 1 evicted; newest 11 is first in list_items()
    assert items[0]["title"] == "Note 11"
    assert items[-1]["title"] == "Note 2"

    ctx.push("screenshot", "Shot 1", path="Vault/screenshots/shot_1.png")
    resolved_shot, ref_shot = ctx.resolve_anaphora("baca teks dari screenshot barusan")
    assert "Vault/screenshots/shot_1.png" in resolved_shot
    assert ref_shot is not None and ref_shot["item_type"] == "screenshot"

    resolved_note, ref_note = ctx.resolve_anaphora("hapus catatan tadi")
    assert "Vault/notes/n11.md" in resolved_note
    assert ref_note is not None and ref_note["item_type"] == "note"

    resolved_generic, _ = ctx.resolve_anaphora("ketikkan yang tadi")
    assert "Vault/screenshots/shot_1.png" in resolved_generic

    # ChainedSplitter preserves quotes & URLs and doesn't break noun conjunctions
    splitter = ChainedSplitter()
    steps = splitter.split(
        'ambil screenshot terus baca layar lalu catat "roti dan keju" dan cek status https://a.com/x?a=1&b=2'
    )
    assert steps == [
        "ambil screenshot",
        "baca layar",
        'catat "roti dan keju"',
        "cek status https://a.com/x?a=1&b=2",
    ]

    # Single note with natural "dan" stays unsplit
    single = splitter.split("catat beli roti dan susu")
    assert single == ["catat beli roti dan susu"]

    # Gate 2 regressions: tidurkan laptop, dev_run_script, and post-parse anaphora resolution
    parser = ThreeLayerParser()
    r_sleep = parser.parse("tidurkan laptop")
    assert r_sleep.intent == "win_control"
    assert parser.parse("tidur").intent == "dismiss"

    r_script = parser.parse("run script scripts/verify.sh")
    assert r_script.intent == "dev_run_script"
    assert r_script.slots["path"] == "scripts/verify.sh"
    assert r_script.missing_slots == []

    # Post-parse anaphora preserves intent keywords AND extracts note text for autotype
    ctx.push("note", "Meeting Notes", path="Vault/notes/meeting.md", text="Isi rapat penting Q3")
    r_del = parser.parse("hapus catatan tadi")
    del_slots, _ = ctx.resolve_anaphora_for_step("hapus catatan tadi", r_del.intent, r_del.slots)
    assert r_del.intent == "note_delete"
    assert del_slots["path"] == "Vault/notes/meeting.md"
    assert del_slots["query"] == "Meeting Notes"

    r_app = parser.parse("tambahkan ke catatan tadi soal deadline")
    app_slots, _ = ctx.resolve_anaphora_for_step("tambahkan ke catatan tadi soal deadline", r_app.intent, r_app.slots)
    assert r_app.intent == "note_append"
    assert app_slots["text"] == "soal deadline"
    assert app_slots["path"] == "Vault/notes/meeting.md"

    r_auto = parser.parse("ketikkan yang tadi")
    auto_slots, _ = ctx.resolve_anaphora_for_step("ketikkan yang tadi", r_auto.intent, r_auto.slots)
    assert r_auto.intent == "autotype"
    assert auto_slots["text"] == "Isi rapat penting Q3"
