import type { JarvisAppState } from "../state/store";
import { esc, formatBytes } from "../utils/html";
import { icon } from "./icons";

export function renderDeckView(state: JarvisAppState): string {
  const cards = state.cards.slice(0, 4);
  const pinnedCards = state.cards.filter((c) => c.pinned);
  const recent = state.actions.slice(0, 6);

  const transcriptText = state.interimTranscript
    ? state.interimTranscript
    : state.finalTranscript
      ? state.finalTranscript
      : state.lastTranscript;
  const isInterim = Boolean(state.interimTranscript);

  const ask = state.askFileResult;

  return `
    <div class="deck-grid">
      <section class="deck-focal" aria-label="Pusat kendali perintah">
        <div class="arc-stage">
          <div class="arc-canvas-wrap">
            <canvas id="arc-canvas" class="arc-canvas" aria-label="Visualizer Arc Ring FFT"></canvas>
            <div class="arc-overlay-readout">
              <div class="arc-state-label">${esc(state.statusHeadline)}</div>
              <div class="arc-sub-label tabular">${
                state.silenceCountdown !== null
                  ? `${state.silenceCountdown.toFixed(1)}s`
                  : `${state.liveDb.toFixed(1)} dB`
              }</div>
              <div class="arc-floor-label tabular">Floor ${state.noiseFloorDb.toFixed(0)} dB</div>
            </div>
          </div>
          <div class="arc-quick-bar">
            <button id="btn-stt-listen" class="btn btn-primary btn-sm" type="button">
              ${icon("mic")}
              <span>${state.sttListening ? "Flush STT" : "Dengar Suara"}</span>
            </button>
            <button id="btn-sim-clap" class="btn btn-sm" type="button">
              ${icon("clap")}
              <span>Simulasi Prok-Prok</span>
            </button>
            <button id="btn-region-shot" class="btn btn-sm" type="button" title="Screenshot area layar">
              ${icon("crop")}
              <span>Screenshot Area</span>
            </button>
            <button id="btn-undo-last" class="btn btn-sm btn-ghost" type="button" title="Batalkan aksi terakhir yang dapat di-undo">
              ${icon("undo")}
              <span>Undo Terakhir</span>
            </button>
          </div>
        </div>

        ${
          transcriptText || state.chainedProgress || state.silenceCountdown !== null
            ? `
            <div class="transcript-strip" aria-live="polite">
              <span class="transcript-text ${isInterim ? "interim" : "final"}">
                ${transcriptText ? esc(transcriptText) : "Mendengarkan ucapan..."}
              </span>
              <div class="toast-actions">
                ${
                  state.silenceCountdown !== null
                    ? `<span class="step-pill tabular">Jeda ${state.silenceCountdown.toFixed(1)}s</span>`
                    : ""
                }
                ${
                  state.chainedProgress
                    ? `<span class="step-pill tabular">Step ${state.chainedProgress.current}/${state.chainedProgress.total} · ${esc(state.chainedProgress.label)}</span>`
                    : ""
                }
              </div>
            </div>
          `
            : ""
        }

        ${
          state.disambiguation
            ? `
            <div class="disambig-row" role="region" aria-label="Pilihan klarifikasi perintah">
              <div class="section-header">
                <span class="section-title">Klarifikasi: "${esc(state.disambiguation.originalText)}"</span>
                <button id="btn-clear-disambig" class="btn btn-icon btn-ghost btn-sm" type="button" aria-label="Tutup klarifikasi">${icon("close")}</button>
              </div>
              <div class="disambig-chips">
                ${state.disambiguation.candidates
                  .map(
                    (c, idx) => `
                    <button class="disambig-chip" type="button" data-action="pick-disambig" data-choice="${idx + 1}">
                      <span class="key-badge tabular">${idx + 1}</span>
                      <span>${esc(c.label || c.intent)}</span>
                      <span class="section-meta tabular">${Math.round((c.confidence ?? 0) * 100)}%</span>
                    </button>
                  `,
                  )
                  .join("")}
              </div>
            </div>
          `
            : ""
        }

        ${
          state.slotFilling
            ? `
            <div class="slot-prompt-bar" role="region" aria-label="Isi detail perintah">
              <div class="section-header">
                <span class="section-title">${esc(state.slotFilling.prompt)}</span>
                <button id="btn-clear-slot" class="btn btn-icon btn-ghost btn-sm" type="button" aria-label="Batalkan pengisian slot">${icon("close")}</button>
              </div>
              <form id="slot-fill-form" class="slot-inline-form">
                <label for="slot-fill-input" class="sr-only">Nilai untuk ${esc(state.slotFilling.slotName)}</label>
                <input
                  id="slot-fill-input"
                  class="field-input"
                  style="flex:1;min-width:180px"
                  type="text"
                  placeholder="Isi ${esc(state.slotFilling.slotName)}..."
                  required
                />
                <button class="btn btn-primary btn-sm" type="submit">${icon("check")}<span>Lanjutkan</span></button>
              </form>
            </div>
          `
            : ""
        }

        <form id="command-form" class="command-shell" autocomplete="off">
          ${icon("terminal")}
          <label for="command-input" class="sr-only">Perintah teks atau suara</label>
          <input
            id="command-input"
            class="command-input"
            type="text"
            placeholder="Perintah ID/EN: catat rapat, ingatkan jam 3, cari vault, tanya file, tutup..."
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

        ${
          ask
            ? `
            <div class="qa-answer-box">
              <div class="section-header">
                <span class="section-title">Analisa File: ${esc(String(ask.title ?? ask.path ?? "Dokumen"))}</span>
                <button id="btn-close-askfile" class="btn btn-icon btn-ghost btn-sm" type="button" aria-label="Tutup analisa file">${icon("close")}</button>
              </div>
              <div class="section-meta tabular">
                ${ask.word_count != null ? `${ask.word_count} kata` : ""}${ask.line_count != null ? ` · ${ask.line_count} baris` : ""}${ask.page_count != null ? ` · ${ask.page_count} hal` : ""}
              </div>
              ${
                Array.isArray(ask.keywords) && ask.keywords.length > 0
                  ? `<div class="citation-row">${(ask.keywords as string[]).slice(0, 6).map((kw) => `<span class="perm-badge">${esc(kw)}</span>`).join("")}</div>`
                  : ""
              }
              <pre class="code-block" style="max-height:120px">${esc(String(ask.preview ?? ask.summary ?? ""))}</pre>
            </div>
          `
            : ""
        }

        <div class="cards-stack">
          ${
            cards.length === 0
              ? `<div class="panel-surface"><span class="section-meta">Folder Vault siap menampung notes, screenshots, dan dokumen.</span></div>`
              : cards
                  .map((card, idx) => {
                    const rawCard = card as unknown as Record<string, unknown>;
                    const hasNumericId = typeof card.id === "number" && Number.isFinite(card.id);
                    const cardId = hasNumericId ? card.id : idx + 1;
                    const cardTitle = String(card.title ?? rawCard.name ?? `Kartu ${idx + 1}`);
                    const cardPath = String(card.path ?? rawCard.url ?? "");
                    const cardCat = String(card.category ?? (rawCard.url ? "web" : "result"));
                    const sizeBytes = typeof card.size_bytes === "number" ? card.size_bytes : 0;
                    const metaSub = sizeBytes > 0 ? `${cardCat} · ${formatBytes(sizeBytes)}` : cardCat;
                    const selected = hasNumericId && state.selectedCardId === card.id;
                    return `
                      <article
                        class="holo-card${selected ? " selected" : ""}"
                        draggable="true"
                        data-card-id="${cardId}"
                        data-card-path="${esc(cardPath)}"
                        data-card-order="${idx + 1}"
                      >
                        <div class="holo-card-top">
                          <div class="holo-card-title-row">
                            <span class="key-badge tabular">${idx + 1}</span>
                            <div style="min-width:0">
                              <div class="holo-card-title">${esc(cardTitle)}</div>
                              <div class="holo-card-path tabular">${esc(metaSub)}</div>
                            </div>
                          </div>
                          ${card.pinned ? `<span class="status-dot listening" title="Dipin sebagai Sticky Holo"></span>` : ""}
                        </div>
                        ${cardPath ? `<div class="holo-card-path tabular" title="${esc(cardPath)}">${esc(cardPath)}</div>` : ""}
                        <div class="holo-card-actions">
                          ${
                            cardPath
                              ? `<button class="btn btn-sm" type="button" data-action="copy-card" data-card-path="${esc(cardPath)}">
                                  ${icon("copy")}
                                  <span>Copy</span>
                                </button>`
                              : ""
                          }
                          ${
                            hasNumericId
                              ? `<button class="btn btn-sm ${card.pinned ? "btn-primary" : ""}" type="button" data-action="pin-card" data-card-id="${card.id}">
                                  ${icon("pin")}
                                  <span>${card.pinned ? "Unpin" : "Pin"}</span>
                                </button>`
                              : ""
                          }
                          <button class="btn btn-sm" type="button" data-action="sticky-card" data-card-id="${cardId}" data-card-title="${esc(cardTitle)}" data-card-path="${esc(cardPath)}" data-card-category="${esc(cardCat)}">
                            ${icon("external")}
                            <span>Sticky</span>
                          </button>
                          ${
                            cardPath && !cardPath.startsWith("http://") && !cardPath.startsWith("https://")
                              ? `<button class="btn btn-sm" type="button" data-action="ask-card" data-card-path="${esc(cardPath)}">
                                  ${icon("eye")}
                                  <span>Tanya</span>
                                </button>`
                              : ""
                          }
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
      pinnedCards.length > 0 || state.stickyCards.length > 0
        ? `
        <div class="pinned-dock" aria-label="Sticky Holo Cards">
          ${state.stickyCards
            .slice(0, 2)
            .map(
              (sc) => `
              <div class="sticky-holo">
                <div class="sticky-holo-text">
                  <div class="sticky-holo-title">${esc(sc.title)}</div>
                  <div class="sticky-holo-sub tabular">Sticky · ${esc(sc.category)}</div>
                </div>
                <button class="btn btn-icon btn-ghost btn-sm" type="button" data-action="close-sticky" data-sticky-id="${esc(sc.id)}" aria-label="Tutup sticky ${esc(sc.title)}">
                  ${icon("close")}
                </button>
              </div>
            `,
            )
            .join("")}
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
