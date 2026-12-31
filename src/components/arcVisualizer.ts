/** 60fps HTML5 Canvas Reactive Arc Ring FFT Visualizer (Q41, Q47).
 * Cancels requestAnimationFrame cleanly when hidden/paused to keep idle GPU near 0%.
 */

export interface ArcRenderParams {
  bands: number[];
  hudState: "standby" | "listening" | "processing" | "confirming" | "stay_idle";
  silenceCountdown: number | null;
  silenceTimeoutS: number;
  pulseSeq: number;
}

export class ArcVisualizer {
  private canvas: HTMLCanvasElement;
  private ctx: CanvasRenderingContext2D;
  private rafId: number | null = null;
  private running = false;
  private lastPulseSeq = 0;
  private shockwave = 0;
  private phase = 0;
  private params: ArcRenderParams;
  private visibilityHandler: () => void;

  constructor(canvas: HTMLCanvasElement, initial: ArcRenderParams) {
    this.canvas = canvas;
    const context = canvas.getContext("2d");
    if (!context) {
      throw new Error("2D canvas context unavailable");
    }
    this.ctx = context;
    this.params = initial;
    this.lastPulseSeq = initial.pulseSeq;
    this.configureDpi();
    this.visibilityHandler = () => {
      if (document.visibilityState !== "visible") {
        this.stop();
      } else if (this.params.hudState !== "standby") {
        this.start();
      }
    };
    document.addEventListener("visibilitychange", this.visibilityHandler);
  }

  private configureDpi(): void {
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const size = 248;
    this.canvas.width = Math.round(size * dpr);
    this.canvas.height = Math.round(size * dpr);
    this.canvas.style.width = `${size}px`;
    this.canvas.style.height = `${size}px`;
    this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }

  public update(params: ArcRenderParams): void {
    this.params = params;
    if (params.pulseSeq !== this.lastPulseSeq) {
      this.lastPulseSeq = params.pulseSeq;
      this.shockwave = 1.0;
    }
    if (!this.running && document.visibilityState === "visible") {
      this.start();
    }
  }

  public start(): void {
    if (this.running) return;
    if (document.visibilityState !== "visible") {
      this.draw();
      return;
    }
    this.running = true;
    const tick = () => {
      if (!this.running) return;
      this.draw();
      // GPU-light idle check: stop RAF when hidden or settled standby with no shockwave/countdown.
      const isDeepStandby =
        this.params.hudState === "standby" &&
        this.shockwave <= 0.001 &&
        this.params.silenceCountdown === null;
      if (document.visibilityState !== "visible" || isDeepStandby) {
        this.stop();
        return;
      }
      this.rafId = window.requestAnimationFrame(tick);
    };
    this.rafId = window.requestAnimationFrame(tick);
  }

  public stop(): void {
    this.running = false;
    if (this.rafId !== null) {
      window.cancelAnimationFrame(this.rafId);
      this.rafId = null;
    }
  }

  public destroy(): void {
    this.stop();
    document.removeEventListener("visibilitychange", this.visibilityHandler);
  }

  private draw(): void {
    const ctx = this.ctx;
    const size = 248;
    const cx = size / 2;
    const cy = size / 2;

    ctx.clearRect(0, 0, size, size);

    const isWarn = this.params.hudState === "confirming";
    const isListening = this.params.hudState === "listening";
    const isProcessing = this.params.hudState === "processing";
    const accent = isWarn ? "#f59e0b" : isListening || isProcessing ? "#00e5ff" : "#38bdf8";
    const dimAccent = isWarn ? "rgba(245, 158, 11, 0.25)" : "rgba(0, 229, 255, 0.22)";

    this.phase += isListening ? 0.024 : isProcessing ? 0.032 : 0.006;
    if (this.shockwave > 0.001) {
      this.shockwave *= 0.92;
    } else {
      this.shockwave = 0;
    }

    // Outer technical degree ring
    ctx.save();
    ctx.translate(cx, cy);
    ctx.strokeStyle = "rgba(142, 169, 196, 0.18)";
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.arc(0, 0, 108, 0, Math.PI * 2);
    ctx.stroke();

    // 48 subtle radial tick marks
    for (let i = 0; i < 48; i++) {
      const a = (i / 48) * Math.PI * 2;
      const inner = i % 6 === 0 ? 100 : 104;
      ctx.beginPath();
      ctx.moveTo(Math.cos(a) * inner, Math.sin(a) * inner);
      ctx.lineTo(Math.cos(a) * 108, Math.sin(a) * 108);
      ctx.strokeStyle = i % 6 === 0 ? "rgba(0, 229, 255, 0.42)" : "rgba(142, 169, 196, 0.16)";
      ctx.stroke();
    }

    // Silence countdown ring (2.0s -> 0s, Q24)
    if (this.params.silenceCountdown !== null && this.params.silenceTimeoutS > 0) {
      const frac = Math.max(0, Math.min(1, this.params.silenceCountdown / this.params.silenceTimeoutS));
      ctx.beginPath();
      ctx.arc(0, 0, 115, 0, Math.PI * 2);
      ctx.strokeStyle = "rgba(245, 158, 11, 0.16)";
      ctx.lineWidth = 3;
      ctx.stroke();

      ctx.beginPath();
      ctx.arc(0, 0, 115, -Math.PI / 2, -Math.PI / 2 + frac * Math.PI * 2);
      ctx.strokeStyle = "#f59e0b";
      ctx.lineWidth = 3.2;
      ctx.stroke();
    }

    // Rotating segmented aerospace arc
    ctx.save();
    ctx.rotate(this.phase);
    ctx.strokeStyle = accent;
    ctx.lineWidth = 2.5;
    for (let s = 0; s < 3; s++) {
      const start = (s * Math.PI * 2) / 3 + 0.16;
      const end = ((s + 1) * Math.PI * 2) / 3 - 0.16;
      ctx.beginPath();
      ctx.arc(0, 0, 92, start, end);
      ctx.stroke();
    }
    ctx.restore();

    // Counter-rotating inner dashed ring
    ctx.save();
    ctx.rotate(-this.phase * 1.4);
    ctx.strokeStyle = dimAccent;
    ctx.lineWidth = 1.5;
    ctx.setLineDash([7, 8]);
    ctx.beginPath();
    ctx.arc(0, 0, 66, 0, Math.PI * 2);
    ctx.stroke();
    ctx.setLineDash([]);
    ctx.restore();

    // 32-band live radial FFT bars
    const bands = this.params.bands;
    const barCount = Math.max(16, Math.min(32, bands.length || 32));
    for (let i = 0; i < barCount; i++) {
      const angle = (i / barCount) * Math.PI * 2 - Math.PI / 2;
      const raw = bands[i] ?? 0;
      const wave = isListening ? 0.05 + Math.sin(this.phase * 3 + i * 0.45) * 0.03 : 0.02;
      const val = Math.max(0.03, Math.min(1, raw + wave));
      const innerR = 71;
      const outerR = innerR + 4 + val * 17;

      ctx.beginPath();
      ctx.moveTo(Math.cos(angle) * innerR, Math.sin(angle) * innerR);
      ctx.lineTo(Math.cos(angle) * outerR, Math.sin(angle) * outerR);
      ctx.strokeStyle = raw > 0.35 ? accent : "rgba(0, 229, 255, 0.48)";
      ctx.lineWidth = 2.2;
      ctx.stroke();
    }

    // Core inner reactor ring
    ctx.beginPath();
    ctx.arc(0, 0, 58, 0, Math.PI * 2);
    ctx.fillStyle = "rgba(4, 14, 24, 0.90)";
    ctx.fill();
    ctx.strokeStyle = accent;
    ctx.lineWidth = 1.5;
    ctx.stroke();

    // Double-clap shockwave pulse
    if (this.shockwave > 0.01) {
      const r = 56 + (1 - this.shockwave) * 62;
      ctx.beginPath();
      ctx.arc(0, 0, r, 0, Math.PI * 2);
      ctx.strokeStyle = `rgba(0, 229, 255, ${(this.shockwave * 0.85).toFixed(3)})`;
      ctx.lineWidth = 2.5;
      ctx.stroke();
    }

    ctx.restore();
  }
}
