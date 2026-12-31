import type { VaultCard } from "../state/store";
import { esc, formatBytes } from "../utils/html";
import { icon } from "./icons";

export interface RichCardItem extends Omit<Partial<VaultCard>, "id"> {
  id: number | string;
  title: string;
  subtitle?: string;
  path?: string;
  category?: string;
  card_type?: string;
  card_kind?: "folder" | "image" | "document" | "media" | "info" | "action" | string;
  extension?: string;
  url?: string;
  domain?: string;
  duration?: string;
  snippet?: string;
  command?: string;
  is_dir?: boolean;
  item_count?: number;
  meta?: Record<string, unknown>;
}

function folderSvg(): string {
  return `
    <svg class="folder-illus" viewBox="0 0 88 68" fill="none" aria-hidden="true">
      <path d="M8 14C8 10.6863 10.6863 8 14 8H31L38 16H74C77.3137 16 80 18.6863 80 22V54C80 57.3137 77.3137 60 74 60H14C10.6863 60 8 57.3137 8 54V14Z" fill="rgba(56,189,248,0.20)" stroke="rgba(125,211,252,0.55)" stroke-width="1.8"/>
      <rect x="16" y="23" width="56" height="29" rx="6" fill="rgba(255,255,255,0.08)" stroke="rgba(255,255,255,0.14)" stroke-width="1.2"/>
      <path d="M8 29C8 25.6863 10.6863 23 14 23H74C77.3137 23 80 25.6863 80 29V54C80 57.3137 77.3137 60 74 60H14C10.6863 60 8 57.3137 8 54V29Z" fill="rgba(56,189,248,0.32)" stroke="rgba(125,211,252,0.72)" stroke-width="1.8"/>
    </svg>
  `;
}

function resolveKind(card: RichCardItem): string {
  if (card.card_kind) return card.card_kind;
  const p = String(card.path ?? card.url ?? "");
  const cat = String(card.category ?? "").toLowerCase();
  if (cat === "info" || card.card_type === "info") return "info";
  if (card.url || card.card_type === "web" || card.card_type === "youtube") return "media";
  if (card.is_dir || cat === "folder" || cat === "vault") return "folder";
  if (cat === "screenshot" || cat === "image" || /\.(png|jpe?g|webp|gif)$/i.test(p)) return "image";
  if (card.command) return "action";
  return "document";
}

function renderCardVisual(card: RichCardItem, kind: string): string {
  const path = String(card.path ?? "");
  if (kind === "image" && path && !path.startsWith("http")) {
    const src = `/api/file/preview?path=${encodeURIComponent(path)}`;
    return `<img src="${esc(src)}" alt="${esc(card.title)}" loading="lazy" />`;
  }
  if (kind === "folder") {
    return folderSvg();
  }
  if (kind === "info") {
    return `<div class="info-orb-big tabular">${esc(card.title)}</div>`;
  }
  if (kind === "media") {
    const label = card.domain || (card.duration ? card.duration : "WEB");
    return `<div class="doc-badge-large">${esc(label)}</div>`;
  }
  if (kind === "action") {
    return `<div class="doc-badge-large">${icon("sparkles")}</div>`;
  }
  const ext = (card.extension || (path.includes(".") ? path.slice(path.lastIndexOf(".")) : ".doc"))
    .replace(/^\./, "")
    .toUpperCase()
    .slice(0, 6);
  return `<div class="doc-badge-large">${esc(ext || "FILE")}</div>`;
}

export function renderSpatialCards(cards: RichCardItem[]): string {
  if (!cards.length) return "";
  const count = cards.length;
  const layoutClass =
    count === 1 ? "count-1" : count === 2 ? "count-2" : count === 3 ? "count-3" : "count-many";

  const itemsHtml = cards
    .map((card, idx) => {
      const kind = resolveKind(card);
      const isHero = count === 1;
      const isInfo = kind === "info";
      const subtitle = String(
        card.subtitle ||
          card.snippet ||
          card.url ||
          (card.size_bytes && card.size_bytes > 0 ? formatBytes(card.size_bytes) : card.path || ""),
      );
      const primaryHint =
        kind === "folder"
          ? "Lihat isi"
          : kind === "image"
            ? "Quick Look"
            : kind === "media"
              ? "Buka link"
              : kind === "action"
                ? "Jalankan"
                : kind === "info"
                  ? "Info lokal"
                  : "Buka file";

      return `
        <article
          class="result-card${isHero ? " hero" : ""}${isInfo ? " info-card" : ""}"
          draggable="${card.path && !String(card.path).startsWith("http") ? "true" : "false"}"
          tabindex="0"
          role="button"
          data-action="open-result-card"
          data-card-idx="${idx}"
          data-card-kind="${esc(kind)}"
          data-card-path="${esc(String(card.path ?? card.url ?? ""))}"
          data-card-command="${esc(String(card.command ?? ""))}"
          data-card-title="${esc(card.title)}"
          aria-label="${esc(card.title)}"
        >
          <div class="result-card-visual">
            ${renderCardVisual(card, kind)}
            <span class="result-card-index tabular">${idx + 1}</span>
            <div class="result-card-hover-actions">
              <button
                class="card-chip-btn"
                type="button"
                title="Salin"
                aria-label="Salin ${esc(card.title)}"
                data-action="copy-result-card"
                data-card-idx="${idx}"
              >${icon("copy")}</button>
              <button
                class="card-chip-btn"
                type="button"
                title="Pin ke layar"
                aria-label="Pin ${esc(card.title)}"
                data-action="pin-result-card"
                data-card-idx="${idx}"
              >${icon("pin")}</button>
            </div>
          </div>
          <div class="result-card-body">
            ${isInfo ? "" : `<div class="result-card-title">${esc(card.title)}</div>`}
            <div class="result-card-sub">${esc(subtitle)}</div>
            <div class="result-card-meta-row">
              <span>${esc(primaryHint)}</span>
              ${
                kind === "folder" && card.item_count != null
                  ? `<span class="tabular">${card.item_count} item</span>`
                  : card.duration
                    ? `<span class="tabular">${esc(card.duration)}</span>`
                    : ""
              }
            </div>
          </div>
        </article>
      `;
    })
    .join("");

  return `
    <section class="spatial-cards-wrap" aria-label="Hasil interaktif">
      <div class="spatial-cards-grid ${layoutClass}">
        ${itemsHtml}
      </div>
    </section>
  `;
}
