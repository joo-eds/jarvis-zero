import type { HudState } from "../state/store";

export interface VoiceCircleFrame {
  bands: number[];
  hudState: HudState;
  pulseSeq: number;
  liveLevel?: number;
}

/**
 * Fluid Organic Voice Circle — soft luminous breathing orb on HTML5 Canvas.
 * Zero rigid radar ticks, zero technical dB text, auto-stops rAF when hidden.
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
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const rect = this.canvas.getBoundingClientRect();
    const w = Math.max(96, Math.round(rect.width));
    const h = Math.max(96, Math.round(rect.height));
    if (this.canvas.width !== w * dpr || this.canvas.height !== h * dpr) {
      this.canvas.width = w * dpr;
      this.canvas.height = h * dpr;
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
    const baseR = Math.min(w, h) * 0.28;

    const ctx = this.ctx;
    ctx.clearRect(0, 0, w, h);

    // Smooth energy from FFT bands
    const avgBand = this.frame.bands.length
      ? this.frame.bands.reduce((a, b) => a + b, 0) / this.frame.bands.length
      : 0.04;
    const targetEnergy =
      this.frame.hudState === "listening"
        ? Math.max(0.18, Math.min(1.0, avgBand * 1.9 + (this.frame.liveLevel ?? 0)))
        : this.frame.hudState === "processing"
          ? 0.42
          : 0.1;
    this.smoothedEnergy += (targetEnergy - this.smoothedEnergy) * 0.14;
    this.pulseBoost *= 0.92;

    const speed =
      this.frame.hudState === "processing"
        ? 0.055
        : this.frame.hudState === "listening"
          ? 0.042
          : 0.018;
    this.phase += speed;

    const breath = Math.sin(this.phase * 1.4) * 0.05 + this.pulseBoost * 0.18;
    const orbR = baseR * (1 + breath + this.smoothedEnergy * 0.18);

    // Soft outer ambient glow (ice-blue / cyan, zero harsh neon)
    const outer = ctx.createRadialGradient(cx, cy, orbR * 0.2, cx, cy, orbR * 2.15);
    const alphaCore = this.frame.hudState === "listening" ? 0.42 : this.frame.hudState === "processing" ? 0.36 : 0.24;
    outer.addColorStop(0, `rgba(125, 211, 252, ${alphaCore})`);
    outer.addColorStop(0.45, `rgba(56, 189, 248, ${alphaCore * 0.42})`);
    outer.addColorStop(1, "rgba(56, 189, 248, 0)");
    ctx.fillStyle = outer;
    ctx.beginPath();
    ctx.arc(cx, cy, orbR * 2.15, 0, Math.PI * 2);
    ctx.fill();

    // Organic multi-layer wave halos
    const layers = this.frame.hudState === "listening" ? 3 : 2;
    for (let l = 0; l < layers; l++) {
      const layerPhase = this.phase * (l % 2 === 0 ? 1 : -1.25) + l * 1.7;
      const amp = (0.04 + this.smoothedEnergy * 0.12) * (l + 1) * 0.55;
      ctx.beginPath();
      const steps = 84;
      for (let i = 0; i <= steps; i++) {
        const a = (i / steps) * Math.PI * 2;
        const bandIdx = i % Math.max(1, this.frame.bands.length);
        const bandBoost =
          this.frame.hudState === "listening" ? (this.frame.bands[bandIdx] ?? 0) * 0.14 : 0;
        const wave =
          Math.sin(a * 3 + layerPhase) * amp +
          Math.cos(a * 5 - layerPhase * 0.7) * (amp * 0.45) +
          bandBoost;
        const r = orbR * (1.06 + l * 0.12 + wave);
        const x = cx + Math.cos(a) * r;
        const y = cy + Math.sin(a) * r;
        if (i === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      }
      ctx.closePath();
      ctx.strokeStyle =
        l === 0
          ? "rgba(224, 242, 254, 0.58)"
          : l === 1
            ? "rgba(125, 211, 252, 0.30)"
            : "rgba(56, 189, 248, 0.18)";
      ctx.lineWidth = l === 0 ? 2.0 : 1.4;
      ctx.stroke();
    }

    // Core fluid orb fill
    const inner = ctx.createRadialGradient(
      cx - orbR * 0.24,
      cy - orbR * 0.24,
      orbR * 0.1,
      cx,
      cy,
      orbR,
    );
    if (this.frame.hudState === "processing") {
      inner.addColorStop(0, "rgba(240, 249, 255, 0.94)");
      inner.addColorStop(0.45, "rgba(125, 211, 252, 0.68)");
      inner.addColorStop(1, "rgba(14, 165, 233, 0.28)");
    } else if (this.frame.hudState === "confirming") {
      inner.addColorStop(0, "rgba(254, 243, 199, 0.90)");
      inner.addColorStop(0.5, "rgba(251, 191, 36, 0.42)");
      inner.addColorStop(1, "rgba(217, 119, 6, 0.14)");
    } else {
      inner.addColorStop(0, "rgba(240, 249, 255, 0.90)");
      inner.addColorStop(0.42, "rgba(125, 211, 252, 0.52)");
      inner.addColorStop(1, "rgba(56, 189, 248, 0.16)");
    }
    ctx.fillStyle = inner;
    ctx.beginPath();
    ctx.arc(cx, cy, orbR, 0, Math.PI * 2);
    ctx.fill();

    // Subtle orbital sheen while thinking
    if (this.frame.hudState === "processing") {
      const arcStart = this.phase * 2.2;
      ctx.beginPath();
      ctx.arc(cx, cy, orbR * 1.18, arcStart, arcStart + Math.PI * 0.65);
      ctx.strokeStyle = "rgba(240, 249, 255, 0.85)";
      ctx.lineWidth = 2.6;
      ctx.lineCap = "round";
      ctx.stroke();
    }
  }
}
