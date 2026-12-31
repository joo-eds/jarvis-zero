import type { ViewId } from "../state/store";
import { icon } from "./icons";

export interface DrawerMenuSpec {
  id: ViewId;
  label: string;
  ic: Parameters<typeof icon>[0];
}

// Exactly 4 core daily-user menus (technical menus live inside Pengaturan -> Advanced)
export const DRAWER_CORE_MENUS: readonly DrawerMenuSpec[] = [
  { id: "automation", label: "Routines & Automation", ic: "zap" },
  { id: "knowledge", label: "Perpustakaan & File", ic: "layers" },
  { id: "trainer", label: "Latih Tepukan", ic: "clap" },
  { id: "settings", label: "Pengaturan", ic: "settings" },
];

export function renderGlassDrawer(activeView: ViewId, contentHtml: string): string {
  const navHtml = DRAWER_CORE_MENUS.map(
    (item) => `
      <button
        class="drawer-nav-item${activeView === item.id ? " active" : ""}"
        type="button"
        data-view="${item.id}"
      >
        ${icon(item.ic)}
        <span>${item.label}</span>
      </button>
    `,
  ).join("");

  return `
    <div id="drawer-backdrop" class="drawer-backdrop" role="dialog" aria-modal="true" aria-label="Menu JARVIS">
      <div class="glass-drawer">
        <div class="drawer-header">
          <nav class="drawer-nav" aria-label="Menu utama">
            ${navHtml}
          </nav>
          <button id="btn-close-drawer" class="icon-btn" type="button" title="Kembali ke Voice Circle (Esc)" aria-label="Tutup menu">
            ${icon("close")}
          </button>
        </div>
        <div class="drawer-body">
          ${contentHtml}
        </div>
      </div>
    </div>
  `;
}
