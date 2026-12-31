import { describe, expect, it } from "vitest";
import { renderDeckView } from "../components/deckView";
import { renderDevToolsView, type DevToolsViewModel } from "../components/devtoolsView";
import { renderKnowledgeView, type KnowledgeViewModel } from "../components/knowledgeView";
import { renderToastsAndConfirm } from "../components/toastManager";
import { renderWorkersView } from "../components/workersView";
import { JarvisStore } from "../state/store";

describe("Gate 2 Regression & XSS Escaping Probes", () => {
  it("retriggerClap() clears pendingConfirm, disambiguation, and slotFilling so cut-off instructions cannot execute", () => {
    const store = new JarvisStore();
    store.summon("clap.detected");
    store.requestConfirm("medium", "Auto-Type 20 chars", "ketik halo dunia");
    expect(store.state.pendingConfirm).not.toBeNull();

    // Q16: re-trigger while open must abort previous instruction/confirmation state
    store.retriggerClap();
    expect(store.state.hudState).toBe("listening");
    expect(store.state.pendingConfirm).toBeNull();
    expect(store.state.disambiguation).toBeNull();
    expect(store.state.slotFilling).toBeNull();
  });

  it("escapes crafted XSS payloads in card titles, paths, action logs, errors, and toasts", () => {
    const store = new JarvisStore();
    const xss = `<img src=x onerror="alert(1)"><script>evil()</script>`;
    store.setCards([
      {
        id: 1,
        title: xss,
        path: `C:\\Vault\\${xss}.md`,
        category: `note${xss}`,
        size_bytes: 128,
        updated_at: "2026-01-01T00:00:00Z",
        pinned: true,
      },
    ]);
    store.patch({
      statusHeadline: xss,
      statusDetail: xss,
      lastTranscript: xss,
      actions: [
        {
          id: 99,
          command_text: xss,
          status: "error",
          duration_ms: 12,
          error_message: xss,
          undo_state: null,
          created_at: xss,
        },
      ],
    });
    store.pushToast({
      kind: "error",
      title: xss,
      message: xss,
      errorDetail: xss,
      retryCommand: xss,
      linkedPath: xss,
    });
    store.requestConfirm("high", xss, xss);

    const deckHtml = renderDeckView(store.state);
    const workersHtml = renderWorkersView(store.state, xss);
    const overlayHtml = renderToastsAndConfirm(store.state);

    for (const html of [deckHtml, workersHtml, overlayHtml]) {
      expect(html).not.toContain("<script>");
      expect(html).not.toContain("<img src=x");
    }

    const kgVm: KnowledgeViewModel = {
      query: xss,
      qaQuestion: xss,
      loading: false,
      stats: { files: 1, chunks: 1 },
      searchResults: [{ file_path: xss, heading: xss, content: xss, score: 0.9 }],
      qaResult: {
        question: xss,
        answer: xss,
        found: true,
        citations: [{ index: 1, file_path: xss, line_ref: xss, snippet: xss }],
      },
      graph: { nodes: [{ id: xss, label: xss, type: "document" }], edges: [] },
      selectedNodeId: xss,
      backlinks: [],
      duplicates: [{ type: "exact", files: [xss, xss] }],
    };
    const kgHtml = renderKnowledgeView(kgVm);
    expect(kgHtml).not.toContain("<script>");
    expect(kgHtml).not.toContain("<img src=x");

    const devVm: DevToolsViewModel = {
      repoPath: xss,
      gitStatus: { ok: false, branch: xss, error: xss, changes: [{ code: "M", path: xss }] },
      gitDiff: xss,
      ports: [{ ip: xss, port: 8080, proto: xss, status: "LISTEN", pid: 1, process: xss }],
      processes: [{ pid: 1, name: xss, cpu_percent: 1.0, memory_mb: 10.0, status: "running" }],
      logPath: xss,
      logTail: xss,
      scriptPath: xss,
      scriptOutput: xss,
      skills: [
        {
          skill_id: xss,
          enabled: true,
          updated_at: "now",
          permissions: [xss],
          manifest: { id: xss, name: xss, version: "1.0", description: xss, permissions: [xss], commands: [{ intent: xss }] },
        },
      ],
      skillOutput: xss,
      speakerStatus: { enrolled: false, speaker_id: null, samples_count: 0 },
      speakerVerifyResult: null,
    };
    const devHtml = renderDevToolsView(store.state, devVm);
    expect(devHtml).not.toContain("<script>");
    expect(devHtml).not.toContain("<img src=x");
  });
});
