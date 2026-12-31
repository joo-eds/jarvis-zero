import type { HudState } from "../state/store";

export interface VoiceCircleFrame {
  bands: number[];
  hudState: HudState;
  pulseSeq: number;
  liveLevel?: number;
}

/**
 * Precision Cyber-Arc Voice Core — luxury dark-vignette luminous orb with
 * counter-rotating segmented orbital rings, 12 cardinal ticks, audio-reactive wave halo,
 * and crystalline core. DPR capped at 1.5 for silky 60fps on WebView2. Auto-stops when hidden.
 */
export class VoiceCircle {
  private canvas: HTMLCanvasElement;
  private ctx: CanvasRenderingContext2D;
  private rafId: number | null = null;
  private smoothedEnergy = 0.08;
  private phase = 0;
  private lastPulseSeq = 0;
  private pulseBoost = 0;
  private active = true;
  private frame: VoiceCircleFrame = {
    bands: Array.from({ length: 32 }, () => 0.04),
    hudState: "standby",
    pulseSeq: 0,
  };

  constructor(canvas: HTMLCanvasElement) {
    this.canvas = canvas;
    const ctx = canvas.getContext("2d");
    if (!ctx) {
      throw new Error("2D Canvas context unavailable for VoiceCircle");
    }
    this.ctx = ctx;
    this.resize();
    this.start();
  }

  public resize(): void {
    const dpr = Math.min(window.devicePixelRatio || 1, 1.5);
    const rect = this.canvas.getBoundingClientRect();
    const w = Math.max(96, Math.round(rect.width));
    const h = Math.max(96, Math.round(rect.height));
    if (this.canvas.width !== Math.round(w * dpr) || this.canvas.height !== Math.round(h * dpr)) {
      this.canvas.width = Math.round(w * dpr);
      this.canvas.height = Math.round(h * dpr);
    }
    this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }

  public update(next: VoiceCircleFrame): void {
    this.frame = next;
    if (next.pulseSeq !== this.lastPulseSeq) {
      this.lastPulseSeq = next.pulseSeq;
      this.pulseBoost = 1.0;
    }
  }

  public start(): void {
    if (this.rafId !== null || document.hidden) return;
    this.active = true;
    const tick = () => {
      if (!this.active || document.hidden) {
        this.rafId = null;
        return;
      }
      this.draw();
      this.rafId = window.requestAnimationFrame(tick);
    };
    this.rafId = window.requestAnimationFrame(tick);
  }

  public stop(): void {
    this.active = false;
    if (this.rafId !== null) {
      window.cancelAnimationFrame(this.rafId);
      this.rafId = null;
    }
  }

  public dispose(): void {
    this.stop();
  }

  private draw(): void {
    const rect = this.canvas.getBoundingClientRect();
    const w = rect.width || 220;
    const h = rect.height || 220;
    const cx = w / 2;
    const cy = h / 2;
    const baseR = Math.min(w, h) * 0.25;

    const ctx = this.ctx;
    ctx.clearRect(0, 0, w, h);

    const avgBand = this.frame.bands.length
      ? this.frame.bands.reduce((a, b) => a + b, 0) / this.frame.bands.length
      : 0.04;
    const micBoost = this.frame.liveLevel ?? 0;
    const targetEnergy =
      this.frame.hudState === "listening"
        ? Math.max(0.20, Math.min(1.0, avgBand * 1.8 + micBoost * 0.95))
        : this.frame.hudState === "processing"
          ? 0.44
          : 0.10;
    this.smoothedEnergy += (targetEnergy - this.smoothedEnergy) * 0.16;
    this.pulseBoost *= 0.92;

    const speed =
      this.frame.hudState === "processing"
        ? 0.046
        : this.frame.hudState === "listening"
          ? 0.032
          : 0.014;
    this.phase += speed;

    const breath = Math.sin(this.phase * 1.25) * 0.036 + this.pulseBoost * 0.16;
    const orbR = baseR * (1 + breath + this.smoothedEnergy * 0.14);

    // State accent palette (refined aerospace ice-blue / cyan / warm amber confirm)
    const isConfirm = this.frame.hudState === "confirming";
    const isListen = this.frame.hudState === "listening";
    const isProc = this.frame.hudState === "processing";
    const glowRgb = isConfirm ? "251, 191, 36" : isListen ? "56, 189, 248" : "125, 211, 252";

    // 1. Deep ambient vignette glow
    const outer = ctx.createRadialGradient(cx, cy, orbR * 0.3, cx, cy, baseR * 1.98);
    outer.addColorStop(0, `rgba(${glowRgb}, ${isListen ? 0.34 : isProc ? 0.30 : 0.18})`);
    outer.addColorStop(0.5, `rgba(${glowRgb}, ${isListen ? 0.12 : 0.06})`);
    outer.addColorStop(1, "rgba(0, 0, 0, 0)");
    ctx.fillStyle = outer;
    ctx.beginPath();
    ctx.arc(cx, cy, baseR * 1.98, 0, Math.PI * 2);
    ctx.fill();

    // 2. Outer precision segmented cyber ring (slow clockwise rotation)
    const ringOuterR = baseR * 1.56;
    ctx.save();
    ctx.translate(cx, cy);
    ctx.rotate(this.phase * 0.28);
    ctx.lineWidth = 1.15;
    for (let s = 0; s < 3; s++) {
      const a0 = (s * Math.PI * 2) / 3 + 0.16;
      const a1 = a0 + 1.38;
      ctx.beginPath();
      ctx.arc(0, 0, ringOuterR, a0, a1);
      ctx.strokeStyle = `rgba(${glowRgb}, ${isListen ? 0.44 : 0.24})`;
      ctx.stroke();
    }
    ctx.restore();

    // 3. 12 Crisp cardinal micro-ticks
    ctx.save();
    ctx.translate(cx, cy);
    for (let i = 0; i < 12; i++) {
      const a = (i / 12) * Math.PI * 2;
      const major = i % 3 === 0;
      const r0 = ringOuterR - (major ? 7 : 3.5);
      const r1 = ringOuterR + (major ? 3.5 : 1.5);
      ctx.beginPath();
      ctx.moveTo(Math.cos(a) * r0, Math.sin(a) * r0);
      ctx.lineTo(Math.cos(a) * r1, Math.sin(a) * r1);
      ctx.strokeStyle = `rgba(${glowRgb}, ${major ? 0.56 : 0.22})`;
      ctx.lineWidth = major ? 1.4 : 0.9;
      ctx.stroke();
    }
    ctx.restore();

    // 4. Inner counter-rotating orbital dashed arc
    const ringMidR = baseR * 1.28;
    ctx.save();
    ctx.translate(cx, cy);
    ctx.rotate(-this.phase * (isProc ? 1.35 : 0.42));
    ctx.setLineDash([12, 10, 4, 10]);
    ctx.beginPath();
    ctx.arc(0, 0, ringMidR, 0, Math.PI * 2);
    ctx.strokeStyle = `rgba(${glowRgb}, ${isListen || isProc ? 0.48 : 0.22})`;
    ctx.lineWidth = 1.25;
    ctx.stroke();
    ctx.setLineDash([]);
    ctx.restore();

    // 5. Organic audio-reactive energy wave halo
    ctx.beginPath();
    const steps = 64;
    for (let i = 0; i <= steps; i++) {
      const a = (i / steps) * Math.PI * 2;
      const bandIdx = i % Math.max(1, this.frame.bands.length);
      const bandBoost = isListen ? ((this.frame.bands[bandIdx] ?? 0) * 0.16 + micBoost * 0.14) : 0;
      const wave =
        Math.sin(a * 3 + this.phase) * (0.025 + this.smoothedEnergy * 0.08) +
        Math.cos(a * 5 - this.phase * 0.8) * (0.015 + this.smoothedEnergy * 0.04) +
        bandBoost;
      const r = orbR * (1.14 + wave);
      const x = cx + Math.cos(a) * r;
      const y = cy + Math.sin(a) * r;
      if (i === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    }
    ctx.closePath();
    ctx.strokeStyle = `rgba(224, 242, 254, ${isListen ? 0.62 : 0.34})`;
    ctx.lineWidth = 1.5;
    ctx.stroke();

    // 6. Crystalline core orb fill
    const inner = ctx.createRadialGradient(cx - orbR * 0.22, cy - orbR * 0.24, orbR * 0.08, cx, cy, orbR);
    if (isConfirm) {
      inner.addColorStop(0, "rgba(254, 243, 199, 0.92)");
      inner.addColorStop(0.45, "rgba(251, 191, 36, 0.45)");
      inner.addColorStop(1, "rgba(180, 83, 9, 0.12)");
    } else if (isProc) {
      inner.addColorStop(0, "rgba(240, 249, 255, 0.96)");
      inner.addColorStop(0.42, "rgba(56, 189, 248, 0.70)");
      inner.addColorStop(1, "rgba(14, 116, 144, 0.20)");
    } else {
      inner.addColorStop(0, "rgba(240, 249, 255, 0.90)");
      inner.addColorStop(0.38, `rgba(${glowRgb}, ${isListen ? 0.62 : 0.42})`);
      inner.addColorStop(1, "rgba(14, 116, 144, 0.12)");
    }
    ctx.fillStyle = inner;
    ctx.beginPath();
    ctx.arc(cx, cy, orbR, 0, Math.PI * 2);
    ctx.fill();

    // Crisp hairline specular edge
    ctx.beginPath();
    ctx.arc(cx, cy, orbR, 0, Math.PI * 2);
    ctx.strokeStyle = `rgba(224, 242, 254, ${isListen ? 0.65 : 0.36})`;
    ctx.lineWidth = 1.1;
    ctx.stroke();

    // 7. Sweeping processing arc
    if (isProc) {
      const arcStart = this.phase * 2.5;
      ctx.beginPath();
      ctx.arc(cx, cy, orbR * 1.24, arcStart, arcStart + Math.PI * 0.6);
      ctx.strokeStyle = "rgba(240, 249, 255, 0.88)";
      ctx.lineWidth = 2.4;
      ctx.lineCap = "round";
      ctx.stroke();
    }
  }
}
