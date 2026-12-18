// iOS 26 Liquid Glass real-time optical refraction, sliding droplet switchers,
// draggable edge-snapping islands, and hover-peek auto-collapse controller.
import { computeEdgeSnap } from './workbench-widgets.js';

/** Real-time 0.5x optical refraction + RGB dispersion + curved studio reflections for .lg-glass surfaces. */
export class LiquidGlassOptics {
  constructor() {
    this.sampleCanvas = document.createElement('canvas');
    this.sampleCtx = this.sampleCanvas.getContext('2d', { willReadFrequently: true });
    this.backdrop = document.createElement('canvas');
    this.panelImages = new WeakMap();
    this.lutCache = new Map();
    this.scale = 0.5;
    this.glintBound = false;
    this.lastPanelFrame = -1;
    this.lastTiltX = 0;
    this.lastTiltY = 0;
    this.lastRenderTime = -Infinity;
  }

  initPointerGlint() {
    if (this.glintBound) return;
    this.glintBound = true;
    document.addEventListener('pointermove', e => {
      document.querySelectorAll('.lg-glass').forEach(el => {
        const r = el.getBoundingClientRect();
        if (e.clientX >= r.left - 50 && e.clientX <= r.right + 50 && e.clientY >= r.top - 50 && e.clientY <= r.bottom + 50) {
          el.style.setProperty('--mx', `${((e.clientX - r.left) / Math.max(1, r.width)) * 100}%`);
          el.style.setProperty('--my', `${((e.clientY - r.top) / Math.max(1, r.height)) * 100}%`);
          el.style.setProperty('--glint-opacity', '0.88');
        } else {
          el.style.setProperty('--glint-opacity', '0.45');
        }
      });
    }, { passive: true });
  }

  getSquircleLUT(lw, lh, radCss, bevelCss, refStrength) {
    const key = `${lw}x${lh}_${radCss}_${bevelCss}_${refStrength}`;
    if (this.lutCache.has(key)) return this.lutCache.get(key);
    const s = this.scale;
    const n = lw * lh;
    const dxR = new Int16Array(n), dyR = new Int16Array(n);
    const dxG = new Int16Array(n), dyG = new Int16Array(n);
    const dxB = new Int16Array(n), dyB = new Int16Array(n);
    const spec = new Uint8Array(n), inside = new Uint8Array(n);
    const r = Math.min(radCss * s, Math.min(lw, lh) * 0.48);
    const bevel = Math.min(bevelCss * s, Math.min(lw, lh) * 0.42);
    const ref = refStrength * s;

    for (let y = 0; y < lh; y++) {
      for (let x = 0; x < lw; x++) {
        const i = y * lw + x, px = x + 0.5, py = y + 0.5;
        const cx = Math.max(r, Math.min(lw - r, px)), cy = Math.max(r, Math.min(lh - r, py));
        const d = (px >= r && px <= lw - r && py >= r && py <= lh - r)
          ? Math.min(px, lw - px, py, lh - py)
          : r - Math.hypot(px - cx, py - cy);
        if (d < 0) { inside[i] = 0; continue; }
        inside[i] = 1;

        let nx = px - cx, ny = py - cy;
        if (Math.abs(nx) < 0.01 && Math.abs(ny) < 0.01) {
          const dl = px, dr = lw - px, dt = py, db = lh - py;
          const m = Math.min(dl, dr, dt, db);
          if (m === dl) nx = -1; else if (m === dr) nx = 1; else if (m === dt) ny = -1; else ny = 1;
        }
        const len = Math.hypot(nx, ny) || 1;
        nx /= len; ny /= len;

        const uC = (px - lw * 0.5) * -0.032;
        const vC = (py - lh * 0.5) * -0.032;
        let rimMag = 0, fresnel = 0;
        if (d < bevel) {
          const t = 1 - d / bevel;
          rimMag = Math.pow(t, 1.35) * ref;
          const dirLight = Math.max(0, -(nx * 0.72 + ny * 0.72));
          const bounce = Math.max(0, (nx * 0.65 + ny * 0.65)) * 0.52;
          fresnel = Math.min(255, Math.round(Math.pow(t, 2.1) * (135 * dirLight + 88 * bounce + 26)));
        }

        const dispX = -nx * rimMag + uC, dispY = -ny * rimMag + vC;
        dxR[i] = Math.round(dispX * 1.18); dyR[i] = Math.round(dispY * 1.18);
        dxG[i] = Math.round(dispX); dyG[i] = Math.round(dispY);
        dxB[i] = Math.round(dispX * 0.82); dyB[i] = Math.round(dispY * 0.82);
        spec[i] = fresnel;
      }
    }
    const lut = { lw, lh, dxR, dyR, dxG, dyG, dxB, dyB, spec, inside };
    if (this.lutCache.size > 28) this.lutCache.clear();
    this.lutCache.set(key, lut);
    return lut;
  }

  paintBackdrop(ctx, sw, sh, isLight) {
    const bg = ctx.createRadialGradient(sw * 0.5, sh * 0.44, 15, sw * 0.5, sh * 0.48, Math.max(sw, sh) * 0.65);
    if (isLight) { bg.addColorStop(0, '#f0f3f7'); bg.addColorStop(1, '#d5dbe3'); }
    else { bg.addColorStop(0, '#1c222d'); bg.addColorStop(1, '#090b0f'); }
    ctx.fillStyle = bg;
    ctx.fillRect(0, 0, sw, sh);

    // Subtle studio architecture lines + champagne/mint softbox orbs for vivid refraction
    ctx.strokeStyle = isLight ? 'rgba(20, 26, 36, 0.055)' : 'rgba(255, 255, 255, 0.045)';
    ctx.lineWidth = 1;
    for (let x = 22; x < sw; x += 28) { ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, sh); ctx.stroke(); }
    for (let y = 22; y < sh; y += 28) { ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(sw, y); ctx.stroke(); }

    const orb1 = ctx.createRadialGradient(sw * 0.22, sh * 0.24, 4, sw * 0.22, sh * 0.24, sw * 0.28);
    orb1.addColorStop(0, isLight ? 'rgba(140,106,60,0.14)' : 'rgba(216,195,165,0.16)');
    orb1.addColorStop(1, 'transparent');
    ctx.fillStyle = orb1; ctx.fillRect(0, 0, sw, sh);

    const orb2 = ctx.createRadialGradient(sw * 0.80, sh * 0.66, 4, sw * 0.80, sh * 0.66, sw * 0.26);
    orb2.addColorStop(0, isLight ? 'rgba(35,125,101,0.11)' : 'rgba(137,210,189,0.12)');
    orb2.addColorStop(1, 'transparent');
    ctx.fillStyle = orb2; ctx.fillRect(0, 0, sw, sh);
  }

  renderAllPanels(webglCanvas, isLight, tiltX = 0, tiltY = 0, viewportFrame, now = 0) {
    if (document.hidden || !webglCanvas || !this.sampleCtx || document.body.classList.contains('recon-open')) return;
    if (viewportFrame === this.lastPanelFrame && Math.abs(tiltX - this.lastTiltX) < 0.001 && Math.abs(tiltY - this.lastTiltY) < 0.001) return;
    if (now - this.lastRenderTime < 33) return;
    this.lastRenderTime = now;
    this.lastPanelFrame = viewportFrame;
    this.lastTiltX = tiltX;
    this.lastTiltY = tiltY;
    const vw = window.innerWidth, vh = window.innerHeight;
    if (vw < 10 || vh < 10) return;
    const s = this.scale;
    const sw = Math.max(2, Math.round(vw * s));
    const sh = Math.max(2, Math.round(vh * s));
    const resized = this.sampleCanvas.width !== sw || this.sampleCanvas.height !== sh;
    if (resized) {
      this.sampleCanvas.width = sw;
      this.sampleCanvas.height = sh;
    }

    const sctx = this.sampleCtx;
    const backdropChanged = this.backdrop.width !== sw || this.backdrop.height !== sh || this.backdropIsLight !== isLight;
    if (backdropChanged) {
      this.backdrop.width = sw;
      this.backdrop.height = sh;
      this.backdropIsLight = isLight;
      this.paintBackdrop(this.backdrop.getContext('2d'), sw, sh, isLight);
    }
    if (!this.samplePixels || resized || backdropChanged || viewportFrame === undefined || viewportFrame !== this.sampledFrame) {
      sctx.drawImage(this.backdrop, 0, 0);
      const vpRect = webglCanvas.getBoundingClientRect();
      if (vpRect.width > 0 && vpRect.height > 0) {
        try {
          sctx.drawImage(webglCanvas, vpRect.left * s, vpRect.top * s, vpRect.width * s, vpRect.height * s);
        } catch {
          // Ignore transient WebGL context errors
        }
      }
      this.samplePixels = sctx.getImageData(0, 0, sw, sh).data;
      this.sampledFrame = viewportFrame;
    }

    const src = this.samplePixels;
    const sweepShift = tiltX * 0.25 + tiltY * 0.15;

    document.querySelectorAll('.lg-glass').forEach(panel => {
      const lensCanvas = panel.querySelector(':scope > .lg-lens-canvas');
      if (!lensCanvas) return;
      const rect = panel.getBoundingClientRect();
      if (rect.width < 4 || rect.height < 4 || rect.right < 0 || rect.left > vw || rect.bottom < 0 || rect.top > vh) return;
      const cs = getComputedStyle(panel);
      if (cs.opacity === '0' || cs.display === 'none' || cs.visibility === 'hidden') return;

      const lw = Math.max(2, Math.round(rect.width * s));
      const lh = Math.max(2, Math.round(rect.height * s));
      if (lensCanvas.width !== lw || lensCanvas.height !== lh) {
        lensCanvas.width = lw;
        lensCanvas.height = lh;
      }
      const lctx = lensCanvas.getContext('2d');
      if (!lctx) return;
      let outImg = this.panelImages.get(lensCanvas);
      if (outImg?.width !== lw || outImg?.height !== lh) {
        outImg = lctx.createImageData(lw, lh);
        this.panelImages.set(lensCanvas, outImg);
      }
      const out = outImg.data;
      const lut = this.getSquircleLUT(
        lw, lh,
        Number(panel.dataset.lgRad || 24),
        Number(panel.dataset.lgBevel || 20),
        Number(panel.dataset.lgRef || 28),
      );
      const ox = Math.round(rect.left * s), oy = Math.round(rect.top * s);
      const { dxR, dyR, dxG, dyG, dxB, dyB, spec, inside } = lut;

      for (let y = 0; y < lh; y++) {
        const syBase = oy + y, nyNorm = y / lh;
        for (let x = 0; x < lw; x++) {
          const i = y * lw + x;
          if (!inside[i]) {
            out[i * 4 + 3] = 0;
            continue;
          }
          const sxBase = ox + x;
          const rx = Math.max(0, Math.min(sw - 1, sxBase + dxR[i]));
          const ry = Math.max(0, Math.min(sh - 1, syBase + dyR[i]));
          const gx = Math.max(0, Math.min(sw - 1, sxBase + dxG[i]));
          const gy = Math.max(0, Math.min(sh - 1, syBase + dyG[i]));
          const bx = Math.max(0, Math.min(sw - 1, sxBase + dxB[i]));
          const by = Math.max(0, Math.min(sh - 1, syBase + dyB[i]));

          let r = src[(ry * sw + rx) * 4];
          let g = src[(gy * sw + gx) * 4 + 1];
          let b = src[(by * sw + bx) * 4 + 2];

          const lum = r * 0.299 + g * 0.587 + b * 0.114;
          r = Math.min(255, Math.max(0, lum + (r - lum) * 1.24));
          g = Math.min(255, Math.max(0, lum + (g - lum) * 1.24));
          b = Math.min(255, Math.max(0, lum + (b - lum) * 1.24));

          const nxNorm = x / lw;
          const domeDist = Math.abs((nxNorm * 0.65 + nyNorm * 0.85) - (0.34 + sweepShift));
          const domeGlow = Math.pow(Math.max(0, 1 - domeDist * 5.2), 2.2) * (isLight ? 40 : 28);
          const rim = spec[i] * (isLight ? 0.88 : 0.68);
          const o4 = i * 4;
          out[o4] = Math.min(255, r + rim + domeGlow);
          out[o4 + 1] = Math.min(255, g + rim + domeGlow);
          out[o4 + 2] = Math.min(255, b + rim + domeGlow * 1.05);
          out[o4 + 3] = 255;
        }
      }
      lctx.putImageData(outImg, 0, 0);
    });
  }
}

/** iOS 26 sliding transparent glass droplet segmented control with 2x Retina character refraction. */
export class LiquidGlassSegmented {
  constructor(el, { initialValue, onChange }) {
    this.el = el;
    this.onChange = onChange;
    this.thumb = el.querySelector('.lg-droplet-thumb');
    this.canvas = this.thumb.querySelector('.lg-droplet-canvas');
    this.ctx = this.canvas.getContext('2d');
    this.buttons = [...el.querySelectorAll('button[data-value]')];
    this.stripCanvas = document.createElement('canvas');
    this.stripCtx = this.stripCanvas.getContext('2d');

    this.value = String(initialValue);
    this.pos = 0;
    this.targetPos = 0;
    this.vel = 0;
    this.dragLift = 0;
    this.dragging = false;
    this.slots = [];
    this.trackW = 0;
    this.trackH = 0;
    this.lastTheme = '';
    this.needsPaint = true;

    this.bind();
    this.measure();
    const initSlot = this.slots.find(s => s.value === this.value) || this.slots[0];
    if (initSlot) { this.pos = initSlot.cx; this.targetPos = initSlot.cx; }
  }

  measure() {
    const w = this.el.clientWidth, h = this.el.clientHeight;
    if (w < 10 || h < 10) return;
    this.trackW = w;
    this.trackH = h;
    this.slots = this.buttons.map(btn => ({
      btn,
      value: btn.dataset.value,
      disabled: btn.disabled,
      left: btn.offsetLeft,
      width: btn.offsetWidth,
      cx: btn.offsetLeft + btn.offsetWidth / 2,
      text: btn.textContent.trim(),
    }));
    const active = this.slots.find(s => s.value === this.value) || this.slots[0];
    if (active && !this.dragging) {
      this.targetPos = active.cx;
      if (this.pos === 0) this.pos = active.cx;
    }
    this.rebuildStrip();
  }

  rebuildStrip() {
    if (!this.trackW || !this.trackH || !this.buttons.length) return;
    const DPR = 2;
    const sw = Math.round(this.trackW * DPR);
    const sh = Math.round(this.trackH * DPR);
    this.stripCanvas.width = sw;
    this.stripCanvas.height = sh;
    const sctx = this.stripCtx;
    sctx.setTransform(DPR, 0, 0, DPR, 0, 0);

    const isLight = document.documentElement.getAttribute('data-theme') === 'light';
    this.lastTheme = isLight ? 'light' : 'dark';

    sctx.fillStyle = isLight ? '#e4e8ee' : '#232935';
    sctx.fillRect(0, 0, this.trackW, this.trackH);

    sctx.strokeStyle = isLight ? 'rgba(20,24,32,0.06)' : 'rgba(255,255,255,0.06)';
    sctx.lineWidth = 1;
    for (let x = 10; x < this.trackW; x += 14) {
      sctx.beginPath(); sctx.moveTo(x, 4); sctx.lineTo(x, this.trackH - 4); sctx.stroke();
    }

    const cs = getComputedStyle(this.buttons[0]);
    sctx.font = `600 ${cs.fontSize} ${cs.fontFamily}`;
    sctx.textAlign = 'center';
    sctx.textBaseline = 'middle';
    const cy = this.trackH / 2;

    for (const slot of this.slots) {
      const dis = slot.btn.disabled;
      sctx.fillStyle = dis
        ? (isLight ? 'rgba(22,24,29,0.34)' : 'rgba(243,246,250,0.34)')
        : (isLight ? '#16181d' : '#f4f7fb');
      sctx.fillText(slot.text, slot.cx, cy + 0.5);
    }
    this.stripImgData = sctx.getImageData(0, 0, sw, sh);
    this.needsPaint = true;
  }

  refreshStates() {
    this.slots.forEach(s => { s.disabled = s.btn.disabled; });
    this.rebuildStrip();
  }

  setValue(val, { silent = false } = {}) {
    val = String(val);
    const targetBtn = this.buttons.find(b => b.dataset.value === val);
    if (targetBtn?.disabled) return;
    this.value = val;
    this.buttons.forEach(b => b.setAttribute('aria-pressed', String(b.dataset.value === val)));
    const slot = this.slots.find(s => s.value === val);
    if (slot) this.targetPos = slot.cx;
    this.needsPaint = true;
    if (!silent) this.onChange?.(val);
  }

  enabledRange() {
    const enabled = this.slots.filter(s => !s.btn.disabled);
    if (!enabled.length) return [this.pos, this.pos, enabled];
    return [enabled[0].cx, enabled[enabled.length - 1].cx, enabled];
  }

  bind() {
    this.el.addEventListener('pointerdown', e => {
      if (e.button !== 0) return;
      this.measure();
      const [minX, maxX, enabled] = this.enabledRange();
      if (!enabled.length || enabled.length < 2) return;
      e.preventDefault();
      e.stopPropagation();
      this.dragging = true;
      this.el.setPointerCapture(e.pointerId);
      const rect = this.el.getBoundingClientRect();
      const localX = e.clientX - rect.left;
      this.targetPos = Math.max(minX - 6, Math.min(maxX + 6, localX));
      this.needsPaint = true;
    });

    this.el.addEventListener('pointermove', e => {
      if (!this.dragging) return;
      const [minX, maxX] = this.enabledRange();
      const rect = this.el.getBoundingClientRect();
      const localX = e.clientX - rect.left;
      let clamped = localX;
      if (localX < minX) clamped = minX - Math.min(8, (minX - localX) * 0.28);
      else if (localX > maxX) clamped = maxX + Math.min(8, (localX - maxX) * 0.28);
      this.targetPos = clamped;
      this.needsPaint = true;
    });

    const endSlide = e => {
      if (!this.dragging) return;
      this.dragging = false;
      const [, , enabled] = this.enabledRange();
      const rect = this.el.getBoundingClientRect();
      const refX = e.clientX - rect.left;
      let best = enabled[0], bestDist = Infinity;
      for (const s of enabled) {
        const d = Math.abs(refX - s.cx);
        if (d < bestDist) { bestDist = d; best = s; }
      }
      if (best) {
        const changed = best.value !== this.value;
        this.setValue(best.value, { silent: !changed });
      }
      this.needsPaint = true;
    };
    this.el.addEventListener('pointerup', endSlide);
    this.el.addEventListener('pointercancel', () => { this.dragging = false; this.setValue(this.value, { silent: true }); });

    new ResizeObserver(() => this.measure()).observe(this.el);
  }

  tick(dt) {
    if (!this.trackW || !this.slots.length) return;
    const curTheme = document.documentElement.getAttribute('data-theme') === 'light' ? 'light' : 'dark';
    if (curTheme !== this.lastTheme) this.rebuildStrip();

    const reduced = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
    if (reduced) {
      this.pos = this.targetPos;
      this.vel = 0;
      this.dragLift = 0;
    } else {
      const targetLift = this.dragging ? 1 : 0;
      this.dragLift += (targetLift - this.dragLift) * (1 - Math.exp(-dt * 16));
      const stiffness = this.dragging ? 780 : 420;
      const damping = this.dragging ? 38 : 26;
      const force = (this.targetPos - this.pos) * stiffness - this.vel * damping;
      this.vel += force * dt;
      this.pos += this.vel * dt;
    }

    const moving = this.dragging || Math.abs(this.vel) > 0.4 || Math.abs(this.targetPos - this.pos) > 0.2 || this.dragLift > 0.01;
    if (!moving && !this.needsPaint) return;
    this.needsPaint = false;

    const activeSlot = this.slots.find(s => s.value === this.value) || this.slots[0];
    const baseW = activeSlot.width;
    const dropletW = baseW + this.dragLift * 8;
    const thumbH = this.trackH - 6;

    const speed = Math.abs(this.vel);
    const velStretch = reduced ? 0 : Math.min(0.24, speed * 0.00042);
    const scaleX = (1 + velStretch) * (1 + this.dragLift * 0.05);
    const scaleY = (1 + this.dragLift * 0.22) / (1 + velStretch * 0.45);
    const skewDeg = reduced ? 0 : Math.max(-7.5, Math.min(7.5, -this.vel * 0.006));

    const leftPx = this.pos - dropletW / 2;
    this.thumb.style.width = `${dropletW.toFixed(1)}px`;
    this.thumb.style.transform = `translate3d(${leftPx.toFixed(2)}px, 0, 0) scale(${scaleX.toFixed(4)}, ${scaleY.toFixed(4)}) skewX(${skewDeg.toFixed(2)}deg)`;

    this.paintDropletOptics(leftPx, dropletW, thumbH, curTheme === 'light');
  }

  paintDropletOptics(leftPx, dropletW, thumbH, isLight) {
    if (!this.stripImgData) return;
    const DPR = 2;
    const cw = Math.max(4, Math.round(dropletW * DPR));
    const ch = Math.max(4, Math.round(thumbH * DPR));
    if (this.canvas.width !== cw || this.canvas.height !== ch) {
      this.canvas.width = cw;
      this.canvas.height = ch;
    }

    const outImg = this.ctx.createImageData(cw, ch);
    const out = outImg.data;
    const src = this.stripImgData.data;
    const sw = this.stripImgData.width;
    const sh = this.stripImgData.height;

    const r = ch * 0.5;
    const bevel = ch * (0.34 + this.dragLift * 0.14);
    const refMax = (11 + this.dragLift * 14) * DPR * 0.55;
    const centerMag = 0.045 + this.dragLift * 0.095;
    const velShift = Math.max(-0.25, Math.min(0.25, this.vel * 0.0004));
    const ox = leftPx * DPR, oy = 3 * DPR;

    for (let y = 0; y < ch; y++) {
      const py = y + 0.5, nyNorm = py / ch;
      for (let x = 0; x < cw; x++) {
        const px = x + 0.5;
        const cx = Math.max(r, Math.min(cw - r, px)), cy = r;
        const dist = Math.hypot(px - cx, py - cy);
        const d = r - dist;
        if (d < 0) continue;
        const nx = (px - cx) / (dist || 1), ny = (py - cy) / (dist || 1);

        const uC = (px - cw * 0.5) * -centerMag;
        const vC = (py - ch * 0.5) * -centerMag * 1.35;
        let rimMag = 0, fresnel = 0;
        if (d < bevel) {
          const t = 1 - d / bevel;
          rimMag = Math.pow(t, 1.3) * refMax;
          const dirLight = Math.max(0, -(nx * 0.65 + ny * 0.76));
          const bounce = Math.max(0, (nx * 0.55 + ny * 0.80)) * 0.6;
          fresnel = Math.min(255, Math.pow(t, 1.9) * (150 * dirLight + 95 * bounce + 32));
        }

        const dx = -nx * rimMag + uC, dy = -ny * rimMag + vC;
        const sxR = Math.max(0, Math.min(sw - 1, Math.round(ox + px + dx * 1.24)));
        const syR = Math.max(0, Math.min(sh - 1, Math.round(oy + py + dy * 1.24)));
        const sxG = Math.max(0, Math.min(sw - 1, Math.round(ox + px + dx)));
        const syG = Math.max(0, Math.min(sh - 1, Math.round(oy + py + dy)));
        const sxB = Math.max(0, Math.min(sw - 1, Math.round(ox + px + dx * 0.76)));
        const syB = Math.max(0, Math.min(sh - 1, Math.round(oy + py + dy * 0.76)));

        const rr = src[(syR * sw + sxR) * 4];
        const gg = src[(syG * sw + sxG) * 4 + 1];
        const bb = src[(syB * sw + sxB) * 4 + 2];

        const nxNorm = px / cw;
        const topArc = Math.max(0, 1 - Math.abs(nyNorm - 0.18) * 5.2) * Math.max(0, 1 - Math.abs(nxNorm - (0.48 + velShift)) * 1.6);
        const diagSweep = Math.pow(Math.max(0, 1 - Math.abs((nxNorm * 0.7 + nyNorm * 0.6) - (0.38 + velShift)) * 4.5), 2.0);
        const glassGlow = topArc * (isLight ? 90 : 72) + diagSweep * (isLight ? 52 : 38);
        const lift = isLight ? 24 : 26;

        const o4 = (y * cw + x) * 4;
        out[o4] = Math.min(255, rr + lift + fresnel * 0.78 + glassGlow);
        out[o4 + 1] = Math.min(255, gg + lift + fresnel * 0.80 + glassGlow);
        out[o4 + 2] = Math.min(255, bb + lift + fresnel * 0.86 + glassGlow * 1.05);
        out[o4 + 3] = 255;
      }
    }
    this.ctx.putImageData(outImg, 0, 0);
  }
}

/** Draggable floating glass panels with velocity-reactive reflections & magnetic edge snapping. */
export class DragManager {
  constructor({ resetButton, snapGuideLeft, snapGuideRight, onSnapChange }) {
    this.resetButton = resetButton;
    this.snapGuideLeft = snapGuideLeft;
    this.snapGuideRight = snapGuideRight;
    this.onSnapChange = onSnapChange;
    this.stateMap = new Map();
    this.activeDrag = null;
    this.tiltX = 0;
    this.tiltY = 0;
  }

  applyOffset(el, x, y, scale = 1, snappedSide = null) {
    el.style.setProperty('--drag-x', `${Math.round(x)}px`);
    el.style.setProperty('--drag-y', `${Math.round(y)}px`);
    el.style.setProperty('--drag-scale', String(scale));
    const cur = this.stateMap.get(el.id) || { x: 0, y: 0, homeSide: 'left', side: 'left' };
    cur.x = x; cur.y = y;
    if (snappedSide) cur.side = snappedSide;
    this.stateMap.set(el.id, cur);
    const anyMoved = [...this.stateMap.values()].some(v => Math.abs(v.x) > 2 || Math.abs(v.y) > 2);
    if (this.resetButton) this.resetButton.hidden = !anyMoved;
  }

  hideSnapGuides() {
    this.snapGuideLeft?.classList.remove('is-active');
    this.snapGuideRight?.classList.remove('is-active');
  }

  register(panelEl, handleEl, { edgeSnap = false, homeSide = 'left' } = {}) {
    if (!panelEl || !handleEl) return;
    this.stateMap.set(panelEl.id, { x: 0, y: 0, homeSide, side: homeSide });

    handleEl.addEventListener('pointerdown', e => {
      if (e.button !== 0 || e.target.closest('button,select,input')) return;
      if (window.innerWidth <= 720) return; // Mobile uses docked bottom sheets
      e.preventDefault();
      const cur = this.stateMap.get(panelEl.id) || { x: 0, y: 0, homeSide, side: homeSide };
      const rect = panelEl.getBoundingClientRect();
      const homeLeft = rect.left - cur.x;
      const homeTop = rect.top - cur.y;
      this.activeDrag = {
        el: panelEl, handle: handleEl, edgeSnap, homeSide, homeLeft, homeTop,
        w: panelEl.offsetWidth, h: panelEl.offsetHeight,
        startX: e.clientX, startY: e.clientY, baseX: cur.x, baseY: cur.y,
        lastX: e.clientX, lastY: e.clientY,
      };
      panelEl.classList.add('is-panel-dragging');
      this.applyOffset(panelEl, cur.x, cur.y, 1.015);
      handleEl.setPointerCapture(e.pointerId);
    });

    handleEl.addEventListener('pointermove', e => {
      if (!this.activeDrag || this.activeDrag.el !== panelEl) return;
      const dx = e.clientX - this.activeDrag.startX, dy = e.clientY - this.activeDrag.startY;
      const vx = e.clientX - this.activeDrag.lastX, vy = e.clientY - this.activeDrag.lastY;
      this.activeDrag.lastX = e.clientX; this.activeDrag.lastY = e.clientY;
      this.tiltX = Math.max(-1, Math.min(1, this.tiltX + vx * 0.03));
      this.tiltY = Math.max(-1, Math.min(1, this.tiltY + vy * 0.03));

      const { homeLeft, homeTop, w, h, baseX, baseY } = this.activeDrag;
      const nx = Math.max(0, Math.min(Math.max(0, window.innerWidth - w), homeLeft + baseX + dx)) - homeLeft;
      const ny = Math.max(16, Math.min(Math.max(16, window.innerHeight - h - 16), homeTop + baseY + dy)) - homeTop;
      this.applyOffset(panelEl, nx, ny, 1.015);

      if (this.activeDrag.edgeSnap) {
        const snap = computeEdgeSnap(this.activeDrag.homeLeft, nx, ny, this.activeDrag.w, this.activeDrag.h, window.innerWidth, window.innerHeight, 92);
        if (this.snapGuideLeft) {
          this.snapGuideLeft.style.width = `${this.activeDrag.w}px`;
          this.snapGuideLeft.style.height = `${this.activeDrag.h}px`;
          this.snapGuideLeft.classList.toggle('is-active', snap.snapLeft);
        }
        if (this.snapGuideRight) {
          this.snapGuideRight.style.width = `${this.activeDrag.w}px`;
          this.snapGuideRight.style.height = `${this.activeDrag.h}px`;
          this.snapGuideRight.classList.toggle('is-active', snap.snapRight);
        }
      }
    });

    const endDrag = () => {
      if (!this.activeDrag || this.activeDrag.el !== panelEl) return;
      const cur = this.stateMap.get(panelEl.id) || { x: 0, y: 0, homeSide };
      let finalX = cur.x, finalY = cur.y, finalSide = cur.side;
      if (this.activeDrag.edgeSnap) {
        const snap = computeEdgeSnap(this.activeDrag.homeLeft, cur.x, cur.y, this.activeDrag.w, this.activeDrag.h, window.innerWidth, window.innerHeight, 92);
        finalX = snap.targetX; finalY = snap.targetY; finalSide = snap.snappedSide;
        this.hideSnapGuides();
      }
      panelEl.classList.remove('is-panel-dragging');
      this.applyOffset(panelEl, finalX, finalY, 1, finalSide);
      this.activeDrag = null;
      this.onSnapChange?.();
    };
    handleEl.addEventListener('pointerup', endDrag);
    handleEl.addEventListener('pointercancel', endDrag);
    handleEl.addEventListener('dblclick', e => {
      if (e.target.closest('button,select,input')) return;
      this.applyOffset(panelEl, 0, 0, 1, homeSide);
      this.onSnapChange?.();
    });
  }

  resetAll() {
    for (const [id, info] of this.stateMap.entries()) {
      const el = document.getElementById(id);
      if (el) this.applyOffset(el, 0, 0, 1, info.homeSide);
    }
    this.onSnapChange?.();
  }

  getSide(id, fallback) { return this.stateMap.get(id)?.side || fallback; }
  tickTilt(dt) { this.tiltX *= Math.exp(-dt * 6); this.tiltY *= Math.exp(-dt * 6); return { tiltX: this.tiltX, tiltY: this.tiltY }; }
  isDragging() { return !!this.activeDrag; }
}

/** Auto-collapse left/right sidebars in Process/Compare modes and auto-expand on pointer hover. */
export class HoverAutoCollapse {
  constructor({ leftRail, rightRail, leftTab, rightTab, dragManager, isBusyOrBlocked }) {
    this.leftRail = leftRail;
    this.rightRail = rightRail;
    this.leftTab = leftTab;
    this.rightTab = rightTab;
    this.dragManager = dragManager;
    this.isBusyOrBlocked = isBusyOrBlocked;
    this.mode = 'edit';
    this.peekLeft = false;
    this.peekRight = false;
    this.lIn = null; this.lOut = null;
    this.rIn = null; this.rOut = null;

    this.leftTab?.addEventListener('click', () => {
      this.peekLeft = true; this.sync();
      this.leftRail.querySelector('.operation-select')?.focus({ preventScroll: true });
    });
    this.rightTab?.addEventListener('click', () => {
      this.peekRight = true; this.sync();
      this.rightRail.querySelector('#operation-type')?.focus({ preventScroll: true });
    });
    document.addEventListener('pointermove', e => this.onPointerMove(e), { passive: true });
    window.addEventListener('resize', () => this.sync());
  }

  setMode(mode) {
    this.mode = mode;
    this.peekLeft = false;
    this.peekRight = false;
    this.sync();
  }

  sync() {
    if (window.innerWidth <= 720) return;
    const auto = this.mode === 'process' || this.mode === 'compare';
    const lSide = this.dragManager.getSide(this.leftRail.id, 'left');
    const rSide = this.dragManager.getSide(this.rightRail.id, 'right');

    this.leftRail.classList.toggle('is-collapsed-left', auto && lSide === 'left');
    this.leftRail.classList.toggle('is-collapsed-right', auto && lSide === 'right');
    this.rightRail.classList.toggle('is-collapsed-left', auto && rSide === 'left');
    this.rightRail.classList.toggle('is-collapsed-right', auto && rSide === 'right');

    this.leftRail.classList.toggle('is-peek', auto && this.peekLeft);
    this.rightRail.classList.toggle('is-peek', auto && this.peekRight);

    for (const [tab, side, peek] of [[this.leftTab, lSide, this.peekLeft], [this.rightTab, rSide, this.peekRight]]) {
      tab.classList.toggle('left', side === 'left');
      tab.classList.toggle('right', side === 'right');
      tab.classList.toggle('is-visible', auto && !peek);
    }
    this.rightTab.classList.toggle('is-stacked', lSide === rSide && !this.peekLeft);
  }

  onPointerMove(e) {
    if (window.innerWidth <= 720) return;
    if (this.mode === 'edit' || this.dragManager.isDragging() || this.isBusyOrBlocked?.()) return;
    const vw = window.innerWidth, vh = window.innerHeight;
    const inBandY = e.clientY >= 74 && e.clientY <= vh - 18;

    const lSide = this.dragManager.getSide(this.leftRail.id, 'left');
    const rSide = this.dragManager.getSide(this.rightRail.id, 'right');

    const leftZoneX = lSide === 'left' ? e.clientX <= 260 : e.clientX >= vw - 260;
    const rightZoneX = rSide === 'right' ? e.clientX >= vw - 334 : e.clientX <= 334;

    if (inBandY && leftZoneX) {
      clearTimeout(this.lOut); this.lOut = null;
      if (!this.peekLeft && !this.lIn) {
        this.lIn = setTimeout(() => { this.lIn = null; this.peekLeft = true; this.sync(); }, 60);
      }
    } else {
      clearTimeout(this.lIn); this.lIn = null;
      if (this.peekLeft && !this.lOut) {
        this.lOut = setTimeout(() => { this.lOut = null; this.peekLeft = false; this.sync(); }, 260);
      }
    }

    const rFocused = this.rightRail.contains(document.activeElement) && document.activeElement.matches('input,select,textarea');
    if ((inBandY && rightZoneX) || rFocused) {
      clearTimeout(this.rOut); this.rOut = null;
      if (!this.peekRight && !this.rIn) {
        this.rIn = setTimeout(() => { this.rIn = null; this.peekRight = true; this.sync(); }, 60);
      }
    } else {
      clearTimeout(this.rIn); this.rIn = null;
      if (this.peekRight && !this.rOut) {
        this.rOut = setTimeout(() => { this.rOut = null; this.peekRight = false; this.sync(); }, 260);
      }
    }
  }
}
