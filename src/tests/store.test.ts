import { describe, expect, it } from "vitest";
import { JarvisStore } from "../state/store";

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
