import { appendBrushCenters, strokeSamples } from './diy-brush-stroke.mjs';

/** A pointer stroke is a temporary preview until one atomic commit on release. */
export class LocalBrush {
  constructor(canvas, { tool, size, radius, cursor, getContext, isCurrent, pick, preview, commit, restore, lock, message }) {
    Object.assign(this, { canvas, tool, size, radius, cursor, getContext, isCurrent, pick, preview, commit, restore, lock, message });
    this.lastPoint = null;

    canvas.addEventListener('pointerdown', event => this.down(event), true);
    canvas.addEventListener('pointermove', event => this.move(event), true);
    canvas.addEventListener('pointerup', event => this.up(event), true);
    canvas.addEventListener('pointercancel', () => this.cancel());
    canvas.addEventListener('lostpointercapture', () => { if (this.stroke) this.cancel(); });
    canvas.addEventListener('pointerleave', () => {
      if (!this.stroke) {
        this.cursor.hidden = true;
        this.lastPoint = null;
      }
    });
    window.addEventListener('blur', () => this.cancel());
    document.addEventListener('visibilitychange', () => { if (document.hidden) this.cancel(); });

    canvas.addEventListener('wheel', event => {
      if (this.tool.value !== 'region' && !this.size.disabled && event.shiftKey && event.deltaY !== 0) {
        event.preventDefault();
        event.stopImmediatePropagation();
        this.nudgeSize(event.deltaY < 0 ? 4 : -4);
        return;
      }
      if (this.stroke) {
        event.preventDefault();
        event.stopImmediatePropagation();
      }
    }, { capture: true, passive: false });

    document.addEventListener('keydown', event => {
      if (this.stroke && (event.key === 'Escape' || ((event.ctrlKey || event.metaKey) && ['z', 'y'].includes(event.key.toLowerCase())))) {
        event.preventDefault();
        event.stopImmediatePropagation();
        this.cancel();
        this.message('本笔已取消，之前的选区保留。');
        return;
      }
      if (this.tool.value !== 'region' && !this.size.disabled && (event.key === '[' || event.key === ']')) {
        const target = event.target;
        const editable = !!(target?.isContentEditable || target?.closest?.('input,textarea,select,[role="textbox"]'));
        if (editable) return;
        event.preventDefault();
        this.nudgeSize(event.key === ']' ? 4 : -4);
      }
    }, true);

    tool.addEventListener('change', () => {
      this.cancel();
      this.cursor.hidden = true;
      this.lastPoint = null;
      this.canvas.classList.toggle('brush-active', tool.value !== 'region');
    });
  }

  get active() { return !!this.stroke; }

  nudgeSize(delta) {
    const min = Number(this.size.min || 12);
    const max = Number(this.size.max || 100);
    const step = Number(this.size.step || 2);
    const cur = Number(this.size.value || 24);
    const next = Math.max(min, Math.min(max, Math.round((cur + delta) / step) * step));
    if (next === cur) return;
    this.size.value = String(next);
    this.size.dispatchEvent(new Event('input', { bubbles: true }));
    if (!this.cursor.hidden && this.lastPoint) this.showCursor(this.lastPoint);
  }

  point(event) {
    const box = this.canvas.getBoundingClientRect();
    return { x: event.clientX - box.left, y: event.clientY - box.top, width: box.width, height: box.height };
  }

  showCursor(point) {
    this.lastPoint = point;
    const box = this.canvas.getBoundingClientRect();
    const diameter = Number(this.size.value);
    this.cursor.hidden = false;
    this.cursor.style.width = diameter + 'px';
    this.cursor.style.height = diameter + 'px';
    this.cursor.style.left = (box.left + point.x) + 'px';
    this.cursor.style.top = (box.top + point.y) + 'px';
    this.cursor.classList.toggle('subtract', this.tool.value === 'subtract');
  }

  down(event) {
    if (this.tool.value === 'region' || event.button !== 0) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    if (this.stroke) return;
    try {
      const context = this.getContext();
      if (!context) return;
      const mode = this.tool.value;
      const stamps = context.operation.selection?.root_brush;
      if (mode === 'subtract' && !stamps?.length) {
        this.message('请先用“画笔添加”涂出局部选区，再使用减去画笔。');
        return;
      }
      const point = this.point(event);
      this.stroke = {
        context,
        mode,
        stamps: structuredClone(stamps || []),
        original: JSON.stringify(stamps || []),
        id: event.pointerId,
        last: point,
        queued: null,
        changed: false,
      };
      this.lock(true);
      this.canvas.setPointerCapture(event.pointerId);
      this.showCursor(point);
      this.paint(point);
    } catch (error) {
      this.cancel();
      this.message(error.message, true);
    }
  }

  move(event) {
    if (this.tool.value === 'region') return;
    const point = this.point(event);
    this.showCursor(point);
    if (!this.stroke || event.pointerId !== this.stroke.id) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    this.stroke.queued = point;
    if (!this.timer) this.timer = setTimeout(() => { this.timer = null; this.flush(); }, 50);
  }

  paint(point) {
    const stroke = this.stroke;
    if (!stroke || !this.isCurrent(stroke.context)) {
      this.cancel();
      return;
    }
    const diameter = Number(this.size.value);
    const centers = this.pick(
      {
        ...point,
        radius: diameter / 2,
        maxCenters: Math.max(4, Math.min(24, Math.round(diameter / 4))),
        minRootDistanceMm: Number(this.radius.value),
      },
      stroke.context.operation.selection || {},
    );
    const next = appendBrushCenters(stroke.stamps, centers, Number(this.radius.value), stroke.mode);
    if (JSON.stringify(next) !== JSON.stringify(stroke.stamps)) {
      stroke.stamps = next;
      stroke.changed = JSON.stringify(next) !== stroke.original;
      this.preview(stroke.context, next);
    }
  }

  flush() {
    if (!this.stroke?.queued) return;
    const stroke = this.stroke;
    const to = stroke.queued;
    stroke.queued = null;
    try {
      for (const point of strokeSamples(stroke.last, to, Number(this.size.value) / 2)) {
        if (!this.stroke) break;
        this.paint({ ...point, width: to.width, height: to.height });
      }
      if (this.stroke) this.stroke.last = to;
    } catch (error) {
      this.cancel();
      this.message(error.message, true);
    }
  }

  up(event) {
    if (!this.stroke || event.pointerId !== this.stroke.id) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    this.stroke.queued = this.point(event);
    this.flush();
    if (!this.stroke) return;
    const stroke = this.stroke;
    this.finish();
    try {
      if (stroke.changed) {
        this.commit(stroke.context, stroke.stamps);
        this.message('这一笔已保存，可以撤销。');
      } else {
        this.restore();
        this.message(
          stroke.context.operation.selection?.root_brush === undefined
            ? '这一笔没有选中发丝，局部选区尚未创建；当前仍按区域处理。'
            : '这一笔没有新增选点。请对准头发，并检查当前区域限制。',
        );
      }
    } catch (error) {
      this.restore();
      this.message(error.message, true);
    }
  }

  finish() {
    const id = this.stroke?.id;
    this.stroke = null;
    if (this.timer) {
      clearTimeout(this.timer);
      this.timer = null;
    }
    if (id !== undefined && this.canvas.hasPointerCapture(id)) this.canvas.releasePointerCapture(id);
    this.lock(false);
  }

  cancel() {
    if (!this.stroke) return;
    this.finish();
    this.restore();
  }
}
