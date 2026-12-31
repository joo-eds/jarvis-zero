# WORKFLOW.md — Engineering & Agentic Execution Standards

> Synthesizes the 4 engineering skill disciplines mandated for **JARVIS Zero**:
> 1. `obra/superpowers` — Strict TDD, systematic debugging, and Verification Before Completion.
> 2. `SteveVitali/agent-skills` — Persistent `docs/build-memory/` ledger and 2-Pass Self-Review.
> 3. `wwewtech/anti-slop-design` — Obsidian-navy aerospace craft and the 7-Axis Pre-Emit Quality Gate.
> 4. `zy839971925-zyy/Agent--deep-research-Workflow-Skills` — Evidence grounding, failure-case testing, and honest environment-gap disclosure.

---

## 1. Per-Ticket Agentic Execution Loop

Every ticket in `ROADMAP.md` (`T1`–`T24`) MUST follow this exact cycle:

```mermaid
flowchart TD
    S1["1. Load Context\nBUILD_INDEX.md + ROADMAP.md + ARCHITECTURE.md"] --> S2["2. TDD Red\nWrite failing unit + failure-case tests first"]
    S2 --> S3["3. Minimal Clean Implementation\nSatisfy tests without over-engineering"]
    S3 --> S4["4. TDD Green & Refactor\nAll unit + integration tests pass"]
    S4 --> S5{"UI Changed?"}
    S5 -- Yes --> S6["Live Browser Visual Audit (1440x900)\nScore all 7 Anti-Slop Axes >= 4/5"]
    S5 -- No --> S7
    S6 --> S7["5. Pass 1 Mechanical Verification\nRun fresh ./scripts/verify.sh (exit 0)"]
    S7 --> S8["6. Pass 2 Staff Engineer Self-Review\nAudit leaks, focus safety, stdout purity, bounds"]
    S8 --> S9["7. Update Build Memory & Commit\nBUILD_INDEX + COVERAGE_MATRIX + DEFERRALS"]
```

---

## 2. TDD & Consequential Failure-Case Rule (`superpowers` + `reasoning-workflow`)

Never test only the "happy path". Every worker and core module MUST include tests for its most consequential failure cases:

| Subsystem | Required Survival Tests | Required Failure-Case Tests |
| :--- | :--- | :--- |
| **Audio/Clap (`audio_wake`)** | Valid double-clap triggers; 3-step calibration saves & matches | Desk thuds (`80–220 Hz`), sustained speech (`>300 ms`), white noise/applause, loud speaker loopback, too-fast (`<150 ms`) & too-slow (`>650 ms`) pairs, cooldown violation |
| **Supervisor (`jarvis-core`)** | Subprocess spawn, `ping`, notification propagation | `SIGKILL` crash triggers bounded auto-restart with incremented `restart_count` and new PID; shutdown kills children cleanly |
| **Storage (`config`/`db`)** | WAL mode enabled, FTS5 search, round-trip persistence | Out-of-bounds settings clamped/sanitized cleanly |
| **STT & Parser (Phase 2)** | Bilingual ID/EN commands, chained commands, context `"yang tadi"` | No-speech/cough (`<0.4s`) ignored; ambiguous low-confidence shows top-3 chips instead of guessing blindly; missing slots trigger slot-filling prompt |
| **Productivity & Auto-Type (Phase 3)** | Reminders survive restart, clipboard dedupe, OCR/QR accuracy | Sensitive clipboard secrets skipped; `Esc` aborts Auto-Type immediately; destructive/long Auto-Type blocked without explicit confirm |
| **Web & OAuth2 (Phase 4)** | Status/SSL/redirect check, clean article extract, OAuth CRUD | HTTP timeouts handled gracefully with retry toast; suspicious/shortener QR URLs flagged; expired OAuth token prompts clean reconnect without crashing worker |

---

## 3. Anti-Slop 7-Axis Pre-Emit Quality Gate (UI Changes)

Before completing any UI ticket, audit the live rendered view via `dev_bridge.py` + Vite at `1440×900` and confirm **every axis scores `>= 4/5`**:

1. **Anti-Slop Purity:** Zero purple/indigo blobs, zero raw emojis as functional icons, zero vanity stats, zero screaming all-caps eyebrows.
2. **UX Speed & 1-to-3 Rule:** 1 clear primary action per viewport zone, max 3 secondary actions, zero duplicated metric cards.
3. **Typographic Discipline:** Max 2 font families (`Space Grotesk` + `JetBrains Mono`), `font-variant-numeric: tabular-nums` on every metric/timestamp/score, prose capped `<= 75ch`.
4. **Spacing & Chamfer Geometry:** Strict `4px`/`8pt` grid, nested chamfer math respected, minimum `14–16px` card padding, optical icon-text alignment (`15–18px` SVGs).
5. **Micro-Interactions & Motion:** `0ms` on high-frequency switches (nav tabs, card focus), `120–180ms cubic-bezier(0.23, 1, 0.32, 1)` standard UI, `:active { transform: scale(0.97) }`, zero `ease-in`, canvas `requestAnimationFrame` auto-stopped when hidden.
6. **Accessibility & Keyboard Flow:** Visible `:focus-visible` cyan rings, `<label>` on all inputs, `aria-label` on icon-only buttons, semantic HTML (`<header>`, `<nav>`, `<main>`, `<section>`, `<aside>`), `Esc` cancels dialogs/clears input.
7. **Layout Integrity & Linearity:** Zero overlapping toasts/headers/cards, zero clipped SVGs or truncated placeholders, responsive vertical stacking under `980px`.

---

## 4. Two-Pass Self-Review Checklist

### Pass 1 — Mechanical Gate (Binary Pass/Fail)
Run `./scripts/verify.sh` fresh and inspect the FULL output:
- [ ] `pytest workers/tests -v` — 0 failed
- [ ] `npm run typecheck` — 0 errors
- [ ] `npm run test` — 0 failed
- [ ] `npm run build` — exit 0
- [ ] `cargo test --manifest-path src-tauri/Cargo.toml -p jarvis-core` — 0 failed
- [ ] `cargo check --manifest-path src-tauri/Cargo.toml` — 0 warnings, 0 errors

### Pass 2 — Staff Engineer Design Critique
- [ ] Zero `print()` calls on `stdout` in `workers/` (`rg '\bprint\s*\(' workers/audio_wake workers/common`)
- [ ] Every spawned subprocess drains both `stdout` and `stderr` and is terminated on `Drop`/shutdown
- [ ] Every buffer/cache/log list has an explicit upper bound (ring buffers, 500-item clipboard cap, toast cap `<= 4`)
- [ ] `prev_hwnd` focus capture order preserved before HUD show/focus
- [ ] Windows-only runtime behavior clearly distinguished from Linux-verified tests in `docs/build-memory/DEFERRALS.md`
- [ ] `docs/build-memory/BUILD_INDEX.md` and `COVERAGE_MATRIX.csv` updated with exact verified counts

---

## 5. Git & Commit Conventions

- Conventional commit prefixes: `feat(phase-2): ...`, `fix(audio): ...`, `docs(memory): ...`, `test(parser): ...`.
- One focused commit per completed ticket or tightly coupled milestone.
- Never commit `.venv/`, `node_modules/`, `src-tauri/target/`, `dist/`, `*.sqlite`, `*.db`, `clap_profile.json`, or `oauth.vault`.
