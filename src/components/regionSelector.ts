import type { RegionCaptureMode } from "../state/store";
import { icon } from "./icons";

export interface RegionRect {
  x: number;
  y: number;
  w: number;
  h: number;
}

export function renderRegionSelector(mode: RegionCaptureMode | null): string {
  if (!mode) return "";
  const titleMap: Record<RegionCaptureMode, string> = {
    screenshot: "Screenshot Area (Drag kotak lalu klik Tangkap)",
    ocr: "OCR Area Layar (Drag area teks)",
    qr: "Scan QR Area Layar (Drag kotak QR)",
  };
  return `
    <div id="region-modal" class="region-backdrop" role="dialog" aria-modal="true" aria-label="Pemilih area layar">
      <div class="region-hud-bar">
        <span class="metric-cell">
          ${icon("crop")}
          <strong>${titleMap[mode]}</strong>
        </span>
        <span id="region-coords" class="tabular section-meta">x: 120, y: 80, w: 480, h: 300</span>
        <div class="toast-actions">
          <button id="btn-region-confirm" class="btn btn-primary btn-sm" type="button">
            ${icon("check")}
            <span>Tangkap Area</span>
          </button>
          <button id="btn-region-cancel" class="btn btn-sm" type="button">
            ${icon("close")}
            <span>Batal (Esc)</span>
          </button>
        </div>
      </div>
      <div id="region-stage" class="region-stage" tabindex="0">
        <div id="region-selection" class="region-selection" style="left:120px;top:80px;width:480px;height:300px"></div>
      </div>
    </div>
  `;
}

export function bindRegionSelector(
  onConfirm: (rect: RegionRect) => void,
  onCancel: () => void,
): void {
  const stage = document.getElementById("region-stage");
  const box = document.getElementById("region-selection");
  const coordsEl = document.getElementById("region-coords");
  if (!stage || !box) return;

  let current: RegionRect = { x: 120, y: 80, w: 480, h: 300 };
  let dragging = false;
  let startX = 0;
  let startY = 0;

  const updateBox = (rect: RegionRect) => {
    const stageW = Math.max(48, stage.clientWidth || 860);
    const stageH = Math.max(48, stage.clientHeight || 480);
    const x = Math.max(0, Math.min(stageW - 24, Math.round(rect.x)));
    const y = Math.max(0, Math.min(stageH - 24, Math.round(rect.y)));
    const w = Math.max(24, Math.min(stageW - x, Math.round(rect.w)));
    const h = Math.max(24, Math.min(stageH - y, Math.round(rect.h)));
    current = { x, y, w, h };
    box.style.left = `${current.x}px`;
    box.style.top = `${current.y}px`;
    box.style.width = `${current.w}px`;
    box.style.height = `${current.h}px`;
    if (coordsEl) {
      coordsEl.textContent = `x: ${current.x}, y: ${current.y}, w: ${current.w}, h: ${current.h}`;
    }
  };

  stage.addEventListener("pointerdown", (e) => {
    const r = stage.getBoundingClientRect();
    startX = e.clientX - r.left;
    startY = e.clientY - r.top;
    dragging = true;
    stage.setPointerCapture(e.pointerId);
    updateBox({ x: startX, y: startY, w: 24, h: 24 });
  });

  stage.addEventListener("pointermove", (e) => {
    if (!dragging) return;
    const r = stage.getBoundingClientRect();
    const curX = Math.max(0, Math.min(r.width, e.clientX - r.left));
    const curY = Math.max(0, Math.min(r.height, e.clientY - r.top));
    updateBox({
      x: Math.min(startX, curX),
      y: Math.min(startY, curY),
      w: Math.abs(curX - startX),
      h: Math.abs(curY - startY),
    });
  });

  stage.addEventListener("pointerup", () => {
    dragging = false;
  });

  document.getElementById("btn-region-confirm")?.addEventListener("click", () => {
    onConfirm(current);
  });
  document.getElementById("btn-region-cancel")?.addEventListener("click", () => {
    onCancel();
  });
}
