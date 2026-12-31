import type { JarvisAppState } from "../state/store";
import { esc, formatBytes } from "../utils/html";
import { icon } from "./icons";

export function renderDeckView(state: JarvisAppState): string {
  const cards = state.cards.slice(0, 4);
  const pinnedCards = state.cards.filter((c) => c.pinned);
  const recent = state.actions.slice(0, 6);

  return `
    <div class="deck-grid">
      <section class="deck-focal" aria-label="Pusat kendali perintah">
        <div class="arc-stage">
          <div class="arc-canvas-wrap">
            <canvas id="arc-canvas" class="arc-canvas" aria-label="Visualizer Arc Ring FFT"></canvas>
            <div class="arc-overlay-readout">
              <div class="arc-state-label">${esc(state.statusHeadline)}</div>
              <div class="arc-sub-label tabular">${state.liveDb.toFixed(1)} dB</div>
              <div class="arc-floor-label tabular">Floor ${state.noiseFloorDb.toFixed(0)} dB</div>
            </div>
          </div>
          <div class="arc-quick-bar">
            <button id="btn-sim-clap" class="btn btn-primary btn-sm" type="button">
              ${icon("clap")}
              <span>Simulasi Prok-Prok</span>
            </button>
            <button id="btn-open-trainer" class="btn btn-sm" type="button">
              ${icon("play")}
              <span>Latih Tepukan</span>
            </button>
            <button id="btn-demo-confirm" class="btn btn-sm btn-ghost" type="button" title="Uji kartu konfirmasi keamanan 3 detik">
              ${icon("shield")}
              <span>Uji Konfirmasi</span>
            </button>
          </div>
        </div>

        <form id="command-form" class="command-shell" autocomplete="off">
          ${icon("terminal")}
          <label for="command-input" class="sr-only" style="position:absolute;left:-9999px">Perintah teks atau suara</label>
          <input
            id="command-input"
            class="command-input"
            type="text"
            placeholder="Perintah: training, settings, workers, test clap, tutup..."
            value=""
          />
          <button id="btn-send-cmd" class="btn btn-primary btn-sm" type="submit" aria-label="Kirim perintah">
            ${icon("send")}
            <span>Kirim</span>
          </button>
        </form>

        <div class="command-feedback">${esc(state.statusDetail)}</div>

        <div class="section-header">
          <h2 class="section-title">Riwayat Aksi Lokal</h2>
          <span class="section-meta tabular">${state.actions.length} tercatat</span>
        </div>
        <div class="feed-list" role="log" aria-live="polite">
          ${
            recent.length === 0
              ? `<div class="feed-row"><span class="section-meta">Belum ada perintah yang dieksekusi di sesi ini.</span></div>`
              : recent
                  .map(
                    (a) => `
                  <div class="feed-row">
                    <div class="feed-cmd">
                      <span class="status-dot ${a.status === "ok" ? "ok" : a.status === "error" ? "err" : "warn"}"></span>
                      <span>${esc(a.command_text)}</span>
                    </div>
                    <span class="section-meta tabular">${a.duration_ms} ms</span>
                  </div>
                `,
                  )
                  .join("")
          }
        </div>
      </section>

      <aside class="deck-side" aria-label="Kartu Vault melayang">
        <div class="section-header">
          <h2 class="section-title">Kartu Vault &amp; Artefak</h2>
          <span class="section-meta">${state.profileLoaded ? "Profil tepuk aktif" : "Belum dikalibrasi"}</span>
        </div>

        <div class="cards-stack">
          ${
            cards.length === 0
              ? `<div class="panel-surface"><span class="section-meta">Folder Vault siap digunakan untuk notes, screenshots, dan dokumen pada Fase 3.</span></div>`
              : cards
                  .map((card, idx) => {
                    const selected = state.selectedCardId === card.id;
                    return `
                      <article
                        class="holo-card${selected ? " selected" : ""}"
                        draggable="true"
                        data-card-id="${card.id}"
                        data-card-path="${esc(card.path)}"
                        data-card-order="${idx + 1}"
                      >
                        <div class="holo-card-top">
                          <div class="holo-card-title-row">
                            <span class="key-badge tabular">${idx + 1}</span>
                            <div style="min-width:0">
                              <div class="holo-card-title">${esc(card.title)}</div>
                              <div class="holo-card-path tabular">${esc(card.category)} · ${formatBytes(card.size_bytes)}</div>
                            </div>
                          </div>
                          ${card.pinned ? `<span class="status-dot listening" title="Dipin sebagai Sticky Holo"></span>` : ""}
                        </div>
                        <div class="holo-card-path tabular" title="${esc(card.path)}">${esc(card.path)}</div>
                        <div class="holo-card-actions">
                          <button class="btn btn-sm" type="button" data-action="copy-card" data-card-path="${esc(card.path)}">
                            ${icon("copy")}
                            <span>Copy Path</span>
                          </button>
                          <button class="btn btn-sm ${card.pinned ? "btn-primary" : ""}" type="button" data-action="pin-card" data-card-id="${card.id}">
                            ${icon("pin")}
                            <span>${card.pinned ? "Lepas Pin" : "Pin"}</span>
                          </button>
                        </div>
                      </article>
                    `;
                  })
                  .join("")
          }
        </div>

        ${
          !state.profileLoaded
            ? `
            <div class="inline-banner">
              <span>Kalibrasi tepuk 2x (prok-prok) agar akurasi maksimal di mic laptopmu.</span>
              <button id="btn-banner-train" class="btn btn-sm btn-primary" type="button">Mulai</button>
            </div>
          `
            : ""
        }
      </aside>
    </div>

    ${
      pinnedCards.length > 0
        ? `
        <div class="pinned-dock" aria-label="Sticky Holo Cards">
          ${pinnedCards
            .slice(0, 2)
            .map(
              (pc) => `
              <div class="sticky-holo">
                <div class="sticky-holo-text">
                  <div class="sticky-holo-title">${esc(pc.title)}</div>
                  <div class="sticky-holo-sub tabular">Pinned · ${esc(pc.category)}</div>
                </div>
                <button class="btn btn-icon btn-ghost btn-sm" type="button" data-action="pin-card" data-card-id="${pc.id}" aria-label="Lepas pin ${esc(pc.title)}">
                  ${icon("close")}
                </button>
              </div>
            `,
            )
            .join("")}
        </div>
      `
        : ""
    }
  `;
}
