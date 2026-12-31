# WORKFLOW.md — Engineering & Agentic Execution Standards

> Synthesizes the 4 engineering skill disciplines mandated for **JARVIS Zero**:
> 1. `obra/superpowers` — Strict TDD, systematic debugging, and Verification Before Completion.
> 2. `SteveVitali/agent-skills` — Persistent `docs/build-memory/` ledger and 2-Pass Self-Review.
> 3. `wwewtech/anti-slop-design` — Obsidian-navy aerospace craft and the 7-Axis Pre-Emit Quality Gate.
> 4. `zy839971925-zyy/Agent--deep-research-Workflow-Skills` — Evidence grounding, failure-case testing, and honest environment-gap disclosure.

---

## 1. Per-Ticket Agentic Execution Loop

Every ticket in `ROADMAP.md` (`T1`–`T36`) follows this execution cycle:

```mermaid
flowchart TD
    S1["1. Load Context\nBUILD_INDEX.md + ROADMAP.md + ARCHITECTURE.md"] --> S2["2. TDD Red\nWrite failing unit + failure-case tests first"]
    S2 --> S3["3. Minimal Clean Implementation\nSatisfy tests without over-engineering"]
    S3 --> S4["4. TDD Green & Refactor\nAll unit + subprocess integration tests pass"]
    S4 --> S5{"UI Changed?"}
    S5 -- Yes --> S6["Live Browser Visual Audit (1440x900 & 900x640)\nScore all 7 Anti-Slop Axes >= 4/5 (audit_hud_e2e.py)"]
    S5 -- No --> S7
    S6 --> S7["5. Pass 1 Mechanical Verification\nverify-windows.ps1 or verify.sh (exit 0)"]
    S7 --> S8["6. Pass 2 Staff Engineer Self-Review\nAudit leaks, focus safety, stdout purity, bounds"]
    S8 --> S9["7. Update Build Memory & Commit\nBUILD_INDEX + COVERAGE_MATRIX + DEFERRALS"]
```

---

## 2. TDD & Consequential Failure-Case Rule (`superpowers` + `reasoning-workflow`)

Never test only the "happy path". Every worker and core module MUST include tests for its most consequential failure cases:

| Subsystem | Required Survival Tests | Required Failure-Case Tests |
| :--- | :--- | :--- |
| **Audio/Clap & Speaker ID (`audio_wake`)** | Valid double-clap triggers; 3-step calibration saves & matches; speaker enrollment & verification; additive `triple_clap`/`snap_pair` | Desk thuds (`80–220 Hz`), sustained speech (`>300 ms`), applause, speaker loopback, `<150 ms` / `>650 ms` pairs, cooldown violation, impostor voiceprint rejection, silence rejection |
| **Supervisor (`jarvis-core`)** | Subprocess spawn across 9 slots, `ping`, notification propagation | `SIGKILL` crash triggers bounded auto-restart with incremented `restart_count` and new PID; shutdown kills children cleanly |
| **Storage (`config`/`db`/`db_schema`)** | WAL mode + `busy_timeout=5000`, FTS5 `file_au`/`knowledge_fts` triggers, `CASCADE DELETE`, pruning helpers | Out-of-bounds settings clamped/sanitized cleanly; concurrent read/write safety |
| **STT & Parser (`stt_parser`)** | Bilingual ID/EN 44+ intents (`>= 95%`, `<5 ms`), chained commands, 10-item context `"yang tadi"` | No-speech/cough (`<0.4s`) ignored; ambiguous low-confidence shows top-3 chips; missing slots trigger slot-filling prompt; shared-mic fallback |
| **Productivity & Vision (`productivity`, `vision`)** | Reminders survive restart + recurrence; notes + trash undo; clipboard 500-cap + pin retention; 4 `.docx` templates; multi-QR + OCR | Sensitive clipboard secrets & password managers skipped; `Esc` aborts Auto-Type immediately; `>100`-char Auto-Type blocked without confirm; suspicious/shortener QR URLs flagged |
| **Web & OAuth2 (`web_oauth`)** | Status/SSL/redirect check, clean article/table extract, 5-card search, DPAPI/Fernet roundtrip, GCal/GDocs/Spotify/YouTube | `file://`/`ftp://` scheme rejection, `5 MB` / `5`-redirect bounds, HTTP timeout diagnostics, expired OAuth token raises `OAuthReconnectRequired` cleanly |
| **Knowledge (`knowledge`)** | Chunking across formats, BM25+SVD RRF search, extractive QA citations, wiki-link backlinks, duplicate detection | `CASCADE DELETE` vector cleanup, missing/empty file safety, near-duplicate vs distinct document boundary |
| **Automation (`automation`)** | Rule evaluation + cooldown, Pomodoro Focus Shield, workspace capture/restore, DAG branching & interpolation | Cyclic DAG rejected on save, distraction recording, blocked non-HTTP workspace URLs |
| **DevTools & Skills (`devtools`, `plugin_sdk`)** | Git status/log/diff, ports/processes, log tailer, `quick_calc` AST & `password_gen` CSPRNG | `eval()` prohibited, invalid repo path handled cleanly, undeclared skill permission blocked (`SkillPermissionError`), unconfirmed `dev.run_script` blocked |
| **Dispatcher (`dispatcher`)** | Multi-step chained execution, context stack, macro expansion, 1-click Undo | Double-undo prevented (`undone=true`), irreversible action reports cleanly, high-risk confirmation gate enforced |

---

## 3. Anti-Slop 7-Axis Pre-Emit Quality Gate (UI Changes)

Before completing any UI ticket, run `python scripts/audit_hud_e2e.py` (or live browser audit via `dev_bridge.py` + Vite at `1440×900` and `900×640`) and confirm **every axis scores `>= 4/5`**:

1. **Anti-Slop Purity:** Zero purple/indigo blobs, zero raw emojis as functional icons, zero vanity stats, zero screaming all-caps eyebrows.
2. **UX Speed & 1-to-3 Rule:** 1 clear primary action per viewport zone, max 3 secondary actions, compact sub-tabs on dense views (`Automation`, `Dev & Skills`), zero duplicated metric cards.
3. **Typographic Discipline:** Max 2 font families (`Space Grotesk` + `JetBrains Mono`), `font-variant-numeric: tabular-nums` on every metric/timestamp/score, prose capped `<= 75ch`.
4. **Spacing & Chamfer Geometry:** Strict `4px`/`8pt` grid, nested chamfer math respected, minimum `14–16px` card padding, optical icon-text alignment (`15–18px` SVGs).
5. **Micro-Interactions & Motion:** `0ms` on high-frequency switches (nav tabs, sub-tabs, card focus), `120–180ms cubic-bezier(0.23, 1, 0.32, 1)` standard UI, `:active { transform: scale(0.97) }`, zero `ease-in`, canvas `requestAnimationFrame` auto-stopped when hidden.
6. **Accessibility & Keyboard Flow:** Visible `:focus-visible` cyan rings, `<label>` / `aria-label` on all visible inputs/selects/textareas, semantic HTML (`<header>`, `<nav>`, `<main>`, `<section>`, `<aside>`), `Esc` cancels modals/dialogs/STT/drafts.
7. **Layout Integrity & Linearity:** Zero overlapping toasts/headers/cards/nav items, zero horizontal overflow, zero clipped SVGs or telemetry children at both `1440×900` and `900×640`.

---

## 4. Two-Pass Self-Review Checklist

### Pass 1 — Mechanical Gate (Binary Pass/Fail)
Run `.\scripts\verify-windows.ps1` + `python scripts/audit_hud_e2e.py` (on Windows) or `./scripts/verify.sh` (on Linux/CI) fresh and inspect the FULL output:
- [ ] Zero-`print()` AST audit across all 9 `workers/*` runtime packages + `skills/` — 0 violations
- [ ] `pytest workers/tests -v` — 0 failed (`103/103` passed across 19 test modules)
- [ ] `npm run typecheck` — 0 errors
- [ ] `npm run test` — 0 failed (`13/13` passed across 2 files)
- [ ] `npm run build` — exit 0
- [ ] `python scripts/audit_hud_e2e.py` — 0 failed (`77/77` passed, 0 console/page/HTTP errors)
- [ ] `cargo test --manifest-path src-tauri/Cargo.toml -p jarvis-core` & `cargo check` — 0 warnings/errors on Rust-equipped hosts (otherwise explicitly recorded in `docs/build-memory/DEFERRALS.md`)

### Pass 2 — Staff Engineer Design Critique
- [ ] Zero `print()` calls on `stdout` in `workers/` runtime packages and `skills/`
- [ ] Every spawned subprocess drains both `stdout` and `stderr` and shuts down background daemon threads cleanly via `stop_event`
- [ ] Every buffer/cache/log list has an explicit upper bound (500-item clipboard cap, toast cap `<= 4`, context stack `10`, `context_history` pruned to `50`, `workflow_runs` pruned to `200`, `5 MB` HTTP read cap, `64 KB` DevTools output cap)
- [ ] `prev_hwnd` focus capture order preserved before HUD show/focus
- [ ] Host-missing toolchain (`cargo`/`rustc`) and Windows-hardware checks clearly documented in `docs/build-memory/DEFERRALS.md`
- [ ] `docs/build-memory/BUILD_INDEX.md` and `COVERAGE_MATRIX.csv` updated with exact verified counts

---

## 5. Git & Commit Conventions

- Conventional commit prefixes: `feat(phase-5): ...`, `fix(dispatcher): ...`, `docs(memory): ...`, `test(e2e): ...`.
- Never commit `.venv/`, `node_modules/`, `src-tauri/target/`, `dist/`, `*.sqlite`, `*.db`, `clap_profile.json`, `speaker_profile.json`, or `oauth.vault`.
