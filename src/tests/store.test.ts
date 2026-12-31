import { describe, expect, it } from "vitest";
import { renderDeckView } from "../components/deckView";
import { renderKnowledgeView } from "../components/knowledgeView";
import { DEFAULT_SETTINGS, JarvisStore, type VaultCard } from "../state/store";

describe("JarvisStore state machine & Phase 1 interactions", () => {
  it("transitions cleanly from standby -> listening -> stay_idle -> standby on tutup", () => {
    const store = new JarvisStore();
    expect(store.state.hudState).toBe("standby");

    store.summon("clap.detected");
    expect(store.state.hudState).toBe("listening");
    expect(store.state.hudVisible).toBe(true);
    expect(store.state.pulseSeq).toBe(1);

    // Re-trigger while open keeps HUD open and increments pulse (Q16).
    store.retriggerClap();
    expect(store.state.hudState).toBe("listening");
    expect(store.state.pulseSeq).toBe(2);

    store.markStayIdle("Simulasi tepuk 2x selesai.");
    expect(store.state.hudState).toBe("stay_idle");
    expect(store.state.hudVisible).toBe(true);

    // Dismiss phrase (Q28)
    store.dismissHud();
    expect(store.state.hudState).toBe("standby");
    expect(store.state.hudVisible).toBe(false);
  });

  it("supports [1][2][3] card selection and sticky pinning (Q45 & Q49)", () => {
    const store = new JarvisStore();
    store.setCards([
      { id: 10, title: "Blueprint.md", path: "/vault/blueprint.md", category: "doc", size_bytes: 1200, updated_at: "now", pinned: false },
      { id: 20, title: "Notes.md", path: "/vault/notes.md", category: "note", size_bytes: 400, updated_at: "now", pinned: false },
      { id: 30, title: "Shot.png", path: "/vault/shot.png", category: "image", size_bytes: 9800, updated_at: "now", pinned: false },
    ]);

    expect(store.selectCardByOrder(2)?.id).toBe(20);
    expect(store.state.selectedCardId).toBe(20);

    const pinned = store.togglePinCard(20);
    expect(pinned).toBe(true);
    expect(store.state.cards.find((c) => c.id === 20)?.pinned).toBe(true);
  });

  it("handles tiered safety confirmation state (Q38)", () => {
    const store = new JarvisStore();
    store.summon("manual");
    store.requestConfirm("medium", "Auto-type 64 karakter", "echo hello");
    expect(store.state.hudState).toBe("confirming");
    expect(store.state.pendingConfirm?.countdownSeconds).toBe(3);

    store.cancelConfirm();
    expect(store.state.hudState).toBe("stay_idle");
    expect(store.state.pendingConfirm).toBeNull();

    store.requestConfirm("high", "Hapus file permanen", "del foo");
    expect(store.state.pendingConfirm?.countdownSeconds).toBeNull();
  });
});

describe("JarvisStore Phase 2-7 transitions", () => {
  it("preserves Phase 1 settings and exposes Phase 5-7 defaults", () => {
    expect(DEFAULT_SETTINGS.sensitivity_multiplier).toBe(4.0);
    expect(DEFAULT_SETTINGS.stt_model).toBe("base");
    expect(DEFAULT_SETTINGS.focus_pomodoro_min).toBe(25);
    expect(DEFAULT_SETTINGS.focus_break_min).toBe(5);
    expect(DEFAULT_SETTINGS.speaker_verify_enabled).toBe(false);
    expect(DEFAULT_SETTINGS.triple_clap_enabled).toBe(true);
    expect(DEFAULT_SETTINGS.triple_clap_command).toBe("screenshot");
    expect(DEFAULT_SETTINGS.proactive_rules_enabled).toBe(true);
    expect(DEFAULT_SETTINGS.clipboard_poll_ms).toBe(600);
  });

  it("tracks VAD silence countdown, interim transcript, and final transcript", () => {
    const store = new JarvisStore();
    store.summon("clap.detected");
    store.setSttInterim("catat rapat");
    expect(store.state.sttListening).toBe(true);
    expect(store.state.interimTranscript).toBe("catat rapat");

    store.setVadCountdown(1.4);
    expect(store.state.silenceCountdown).toBe(1.4);

    store.setSttFinal("catat rapat arsitektur");
    expect(store.state.sttListening).toBe(false);
    expect(store.state.silenceCountdown).toBeNull();
    expect(store.state.interimTranscript).toBe("");
    expect(store.state.finalTranscript).toBe("catat rapat arsitektur");
    expect(store.state.lastTranscript).toBe("catat rapat arsitektur");
  });

  it("handles Top-3 disambiguation chips and multi-turn slot filling", () => {
    const store = new JarvisStore();
    store.setDisambiguation("buka catatan", [
      { intent: "note.search", label: "Cari Catatan", confidence: 0.58 },
      { intent: "note.create", label: "Buat Catatan", confidence: 0.42 },
      { intent: "vault.search", label: "Cari Vault", confidence: 0.31 },
      { intent: "extra", label: "Dipotong", confidence: 0.1 },
    ]);
    expect(store.state.disambiguation?.candidates).toHaveLength(3);
    expect(store.state.hudState).toBe("stay_idle");

    store.setSlotFilling({
      intent: "reminder.create",
      slotName: "due_at",
      missingSlots: ["due_at"],
      prompt: "Kapan pengingatnya?",
      slots: { message: "Minum air" },
    });
    expect(store.state.disambiguation).toBeNull();
    expect(store.state.slotFilling?.slotName).toBe("due_at");

    store.setSlotFilling(null);
    expect(store.state.slotFilling).toBeNull();
  });

  it("preserves chained step progress with keepChained=true and clears on markProcessing/dismissHud", () => {
    const store = new JarvisStore();
    store.setChainedProgress({ current: 2, total: 2, label: "note.create" });
    expect(store.state.chainedProgress?.current).toBe(2);

    store.markStayIdle("Rantai selesai", true);
    expect(store.state.chainedProgress?.current).toBe(2);
    expect(store.state.chainedProgress?.total).toBe(2);

    store.markStayIdle("Selesai");
    expect(store.state.chainedProgress).toBeNull();

    store.setChainedProgress({ current: 1, total: 3, label: "step1" });
    store.markProcessing("perintah baru");
    expect(store.state.chainedProgress).toBeNull();

    store.setChainedProgress({ current: 2, total: 3, label: "step2" });
    store.dismissHud();
    expect(store.state.chainedProgress).toBeNull();
  });

  it("switches Knowledge/Automation/DevTools views and sub-tabs cleanly", () => {
    const store = new JarvisStore();
    store.setView("knowledge");
    expect(store.state.activeView).toBe("knowledge");

    store.setView("automation");
    store.setSubTab("automation", "dag");
    expect(store.state.activeView).toBe("automation");
    expect(store.state.activeSubTabs.automation).toBe("dag");

    store.setView("devtools");
    store.setSubTab("devtools", "speaker");
    expect(store.state.activeView).toBe("devtools");
    expect(store.state.activeSubTabs.devtools).toBe("speaker");
  });

  it("updates Focus Pomodoro state, Sticky Holo cards, and Region selector mode", () => {
    const store = new JarvisStore();
    store.updateFocusState({
      state: "running",
      mode: "focus",
      paused: false,
      remaining_s: 1490,
      planned_s: 1500,
      distractions: 1,
      shield_enabled: true,
    });
    expect(store.state.focusState?.remaining_s).toBe(1490);
    expect(store.state.focusState?.distractions).toBe(1);

    store.addStickyCard({ id: "c1", title: "Spec", content: "Isi penting", category: "note" });
    store.addStickyCard({ id: "c2", title: "Todo", content: "Checklist", category: "note" });
    expect(store.state.stickyCards.map((c) => c.id)).toEqual(["c2", "c1"]);

    store.removeStickyCard("c1");
    expect(store.state.stickyCards.map((c) => c.id)).toEqual(["c2"]);

    store.openRegionSelector("ocr");
    expect(store.state.regionSelectorMode).toBe("ocr");
    store.closeRegionSelector();
    expect(store.state.regionSelectorMode).toBeNull();
  });

  it("supports reminder toast metadata and capped toast queue (<= 4)", () => {
    const store = new JarvisStore();
    const id1 = store.pushToast({
      kind: "reminder",
      title: "Pengingat",
      message: "Standup meeting",
      reminderId: 42,
      linkedPath: "/vault/notes/standup.md",
    });
    expect(store.state.toasts[0]?.reminderId).toBe(42);
    expect(store.state.toasts[0]?.linkedPath).toBe("/vault/notes/standup.md");

    for (let i = 0; i < 5; i++) {
      store.pushToast({ kind: "info", title: `T${i}`, message: "msg" });
    }
    expect(store.state.toasts).toHaveLength(4);
    expect(store.state.toasts.some((t) => t.id === id1)).toBe(false);
  });

  it("renders Knowledge stats from files_count/chunks_count and guards non-Vault cards in DeckView", () => {
    const html = renderKnowledgeView({
      query: "",
      qaQuestion: "",
      loading: false,
      stats: { files_count: 7, chunks_count: 42 },
      searchResults: [],
      qaResult: null,
      graph: { nodes: [], edges: [] },
      selectedNodeId: null,
      backlinks: [],
      duplicates: [{ type: "near-duplicate", similarity: 0.91, files: ["a.md", "b.md"] }],
    });
    expect(html).toContain("<strong>7</strong> file");
    expect(html).toContain("<strong>42</strong> chunk");
    expect(html).toContain("a.md ↔ b.md");

    const store = new JarvisStore();
    store.setCards([
      { title: "DuckDuckGo Result", url: "https://example.com" } as unknown as VaultCard,
    ]);
    const deckHtml = renderDeckView(store.state);
    expect(deckHtml).toContain("DuckDuckGo Result");
    expect(deckHtml).not.toContain("undefined");
    expect(deckHtml).not.toContain("NaN");
  });
});
