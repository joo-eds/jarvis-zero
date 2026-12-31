import { esc } from "../utils/html";
import { icon } from "./icons";

export interface KnowledgeSearchHit {
  chunk_id?: number;
  file_path: string;
  heading?: string;
  content: string;
  score?: number;
  bm25_score?: number;
  semantic_score?: number;
  tags?: string;
}

export interface KnowledgeCitation {
  index: number;
  file_path: string;
  line_ref?: string;
  heading?: string;
  snippet?: string;
}

export interface KnowledgeQaResult {
  question: string;
  answer: string;
  citations: KnowledgeCitation[];
  found: boolean;
}

export interface KnowledgeGraphNode {
  id: string;
  label: string;
  type: string;
  degree?: number;
}

export interface KnowledgeGraphEdge {
  source: string;
  target: string;
  link_type?: string;
}

export interface DuplicateGroup {
  type?: string;
  similarity?: number;
  files: string[];
}

export interface KnowledgeViewModel {
  query: string;
  qaQuestion: string;
  loading: boolean;
  stats: {
    files_count?: number;
    chunks_count?: number;
    vectors_count?: number;
    links_count?: number;
    files?: number;
    chunks?: number;
  };
  searchResults: KnowledgeSearchHit[];
  qaResult: KnowledgeQaResult | null;
  graph: {
    nodes: KnowledgeGraphNode[];
    edges: KnowledgeGraphEdge[];
  };
  selectedNodeId: string | null;
  backlinks: Array<Record<string, unknown>>;
  duplicates: DuplicateGroup[];
}

function renderGraphSvg(
  nodes: KnowledgeGraphNode[],
  edges: KnowledgeGraphEdge[],
  selectedNodeId: string | null,
): string {
  const shown = nodes.slice(0, 18);
  if (shown.length === 0) {
    return `<div style="display:flex;align-items:center;justify-content:center;height:240px" class="section-meta">Belum ada tautan <code>[[wiki-link]]</code> atau <code>#tag</code> terindeks.</div>`;
  }

  const w = 520;
  const h = 250;
  const cx = w / 2;
  const cy = h / 2;
  const rx = 185;
  const ry = 88;

  const pos = new Map<string, { x: number; y: number }>();
  shown.forEach((n, idx) => {
    const angle = (idx / shown.length) * Math.PI * 2 - Math.PI / 2;
    const ringScale = n.type === "document" ? 1.0 : 0.62;
    pos.set(n.id, {
      x: cx + Math.cos(angle) * rx * ringScale,
      y: cy + Math.sin(angle) * ry * ringScale,
    });
  });

  const edgeLines = edges
    .map((e) => {
      const a = pos.get(e.source);
      const b = pos.get(e.target);
      if (!a || !b) return "";
      const active = selectedNodeId && (e.source === selectedNodeId || e.target === selectedNodeId);
      return `<line x1="${a.x.toFixed(1)}" y1="${a.y.toFixed(1)}" x2="${b.x.toFixed(1)}" y2="${b.y.toFixed(1)}" stroke="${active ? "#00e5ff" : "rgba(142,169,196,0.28)"}" stroke-width="${active ? "1.8" : "1"}"/>`;
    })
    .join("");

  const nodeCircles = shown
    .map((n) => {
      const p = pos.get(n.id);
      if (!p) return "";
      const isDoc = n.type === "document";
      const isSelected = selectedNodeId === n.id;
      const fill = isSelected ? "#00e5ff" : isDoc ? "#0e2238" : "#0b1a29";
      const stroke = isDoc ? "#00e5ff" : "#38bdf8";
      const textFill = isSelected ? "#031018" : "#eef6ff";
      const shortLabel = n.label.length > 16 ? `${n.label.slice(0, 14)}..` : n.label;
      return `
        <g class="kg-node" data-node-id="${esc(n.id)}" style="cursor:pointer" tabindex="0" role="button" aria-label="Node ${esc(n.label)}">
          <circle cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="${isDoc ? 11 : 8}" fill="${fill}" stroke="${stroke}" stroke-width="1.5"/>
          <text x="${p.x.toFixed(1)}" y="${(p.y + (isDoc ? 22 : 19)).toFixed(1)}" text-anchor="middle" font-size="10" font-family="var(--font-mono)" fill="${isSelected ? "#00e5ff" : textFill}">${esc(shortLabel)}</text>
        </g>
      `;
    })
    .join("");

  return `<svg class="graph-svg" viewBox="0 0 ${w} ${h}" role="img" aria-label="Graf pengetahuan lokal">${edgeLines}${nodeCircles}</svg>`;
}

export function renderKnowledgeView(vm: KnowledgeViewModel): string {
  return `
    <div class="view-header">
      <div>
        <h1 class="view-title">Knowledge Brain &amp; Local RAG</h1>
        <p class="view-subtitle">Pencarian hibrida BM25 + SVD semantik dan QA ekstraktif dengan sitasi lokal tanpa LLM.</p>
      </div>
      <div class="toast-actions">
        <span class="metric-cell tabular">
          <strong>${vm.stats.files_count ?? vm.stats.files ?? 0}</strong> file · <strong>${vm.stats.chunks_count ?? vm.stats.chunks ?? 0}</strong> chunk
        </span>
        <button id="btn-kg-reindex" class="btn btn-primary btn-sm" type="button" ${vm.loading ? "disabled" : ""}>
          ${icon("refresh")}
          <span>Index Ulang Vault</span>
        </button>
      </div>
    </div>

    <div class="knowledge-grid">
      <section class="panel-surface" aria-label="Pencarian hibrida dan Tanya Vault">
        <form id="kg-qa-form" class="command-shell" autocomplete="off">
          ${icon("brain")}
          <label for="kg-qa-input" class="sr-only">Tanya Vault</label>
          <input
            id="kg-qa-input"
            class="command-input"
            type="text"
            placeholder="Tanya Vault: mis. apa keputusan rapat arsitektur kemarin?"
            value="${esc(vm.qaQuestion)}"
          />
          <button class="btn btn-primary btn-sm" type="submit">${icon("send")}<span>Tanya Vault</span></button>
        </form>

        ${
          vm.qaResult
            ? `
            <div class="qa-answer-box">
              <div class="section-header">
                <span class="section-title">Jawaban Ekstraktif</span>
                <span class="section-meta tabular">${vm.qaResult.citations.length} sitasi</span>
              </div>
              <p class="qa-text">${esc(vm.qaResult.answer)}</p>
              ${
                vm.qaResult.citations.length > 0
                  ? `
                  <div class="citation-row">
                    ${vm.qaResult.citations
                      .map((c) => {
                        const base = c.file_path.split(/[\\/]/).pop() ?? c.file_path;
                        return `
                          <button class="citation-chip tabular" type="button" data-action="kg-open-citation" data-path="${esc(c.file_path)}" title="${esc(c.snippet ?? c.file_path)}">
                            <span>[${c.index}]</span>
                            <span>${esc(base)} ${esc(c.line_ref ?? "")}</span>
                          </button>
                        `;
                      })
                      .join("")}
                  </div>
                `
                  : ""
              }
            </div>
          `
            : ""
        }

        <form id="kg-search-form" class="command-shell" autocomplete="off">
          ${icon("search")}
          <label for="kg-search-input" class="sr-only">Cari hibrida BM25 dan semantik</label>
          <input
            id="kg-search-input"
            class="command-input"
            type="text"
            placeholder="Cari chunk (BM25 + SVD cosine RRF)..."
            value="${esc(vm.query)}"
          />
          <button class="btn btn-sm" type="submit">${icon("search")}<span>Cari</span></button>
        </form>

        <div class="item-list">
          ${
            vm.searchResults.length === 0
              ? `<div class="section-meta">Masukkan kata kunci untuk mencari fragmen catatan, PDF, atau DOCX di Vault.</div>`
              : vm.searchResults
                  .map((hit, idx) => {
                    const name = hit.file_path.split(/[\\/]/).pop() ?? hit.file_path;
                    return `
                    <div class="item-row">
                      <div class="item-row-main">
                        <div class="item-row-title">
                          <span class="key-badge tabular" style="margin-right:6px">${idx + 1}</span>
                          ${esc(name)}${hit.heading ? ` · ${esc(hit.heading)}` : ""}
                        </div>
                        <div class="item-row-sub">${esc(hit.content.slice(0, 140))}</div>
                      </div>
                      <span class="section-meta tabular">${hit.score != null ? hit.score.toFixed(3) : ""}</span>
                    </div>
                  `;
                  })
                  .join("")
          }
        </div>
      </section>

      <aside class="panel-surface" aria-label="Graf pengetahuan dan detektor duplikat">
        <div class="section-header">
          <h2 class="section-title">Graf Tautan &amp; Tag</h2>
          <span class="section-meta tabular">${vm.graph.nodes.length} node · ${vm.graph.edges.length} edge</span>
        </div>

        <div class="graph-canvas-box">
          ${renderGraphSvg(vm.graph.nodes, vm.graph.edges, vm.selectedNodeId)}
        </div>

        ${
          vm.selectedNodeId
            ? `
            <div class="inline-banner">
              <span class="tabular">Backlinks untuk: ${esc(vm.selectedNodeId.split(/[\\/]/).pop() ?? vm.selectedNodeId)}</span>
              <span class="tabular">${vm.backlinks.length} tautan</span>
            </div>
          `
            : ""
        }

        <div class="section-header">
          <h2 class="section-title">Detektor File Duplikat</h2>
          <button id="btn-kg-dupes" class="btn btn-sm" type="button">${icon("search")}<span>Pindai</span></button>
        </div>
        <div class="item-list">
          ${
            vm.duplicates.length === 0
              ? `<div class="section-meta">Tidak ada duplikat terdeteksi pada pemindaian terakhir.</div>`
              : vm.duplicates
                  .slice(0, 5)
                  .map(
                    (g) => `
                    <div class="item-row">
                      <div class="item-row-main">
                        <div class="item-row-title">${esc(g.files.map((f) => f.split(/[\\/]/).pop()).join(" ↔ "))}</div>
                        <div class="item-row-sub tabular">${esc(g.type ?? "near-duplicate")}${g.similarity != null ? ` · ${(g.similarity * 100).toFixed(0)}%` : ""}</div>
                      </div>
                    </div>
                  `,
                  )
                  .join("")
          }
        </div>
      </aside>
    </div>
  `;
}
