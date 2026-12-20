import { TrackPlayer } from './track-player.js';
import { beats, beatDetail, stepStatus, formatTime } from './track-core.mjs';
import { stepAtTime } from './demo-core.mjs';
const el = (tag, props = {}, ...children) => {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children.filter(c => c !== null && c !== undefined && c !== ''));
  return node;
};
const STILL = {
  before: ['静态对照', '剪前', '原来的头发。'], after: ['静态对照', '剪后', '所有步骤做完以后。'], target: ['静态对照', '目标发型', '对齐到这颗头上的目标头发。']
};
function caption(m, at, showing) {
  const head = (eyebrow, title, text) => [el('p', {
      className: 'eyebrow', textContent: eyebrow
    }), el('h3', {
      textContent: title
    }), text ? el('p', {
      textContent: text
    }) : null];
  if (showing !== 'play')
    return head(...STILL[showing]);
  if (at.kind === 'intro')
    return head('剪发方案', m.title, `${m.asset_id} · ${m.total_strands.toLocaleString('zh-CN')} 根发丝 · ${m.steps.length} 步`);
  if (at.kind === 'sections')
    return [...head('准备', '分区', `先把头发分成 ${m.zones.length} 个区，每一步只处理其中一部分，其余的夹起或留在原处。`),
      el('ul', {}, ...m.zones.filter(z => z.share > 0).map(z => el('li', {}, el('i', {
        style: `background:rgb(${z.color.map(c => Math.round(c * 255)).join(',')})`
      }), z.name, el('small', {
        textContent: `${Math.round(z.share * 100)}% 的发丝`
      }))))];
  if (at.kind === 'outro') {
    const s = m.summary, title = beats(m).at(-1).title;
    const lines = [`共 ${s.steps} 步 · ${Math.round(s.shorter_share * 100)}% 的发丝被剪短，平均剪去 ${Math.round(s.removed_mm)} mm。`];
    if (s.styled_share !== null)
      lines.push(`${Math.round(s.styled_share * 100)}% 的发丝${s.styling_only ? '顺着目标发流吹干定型' : '烫出了卷'}。`);
    return head('完成', title, lines.join(''));
  }
  const step = at.step, status = stepStatus(m, step, at.local), nodes = head(`步骤 ${step.index + 1} / ${m.steps.length}${step.phase ? ' · ' + step.phase : ''}`, step.title, step.purpose);
  if (step.technique.length)
    nodes.push(el('dl', {}, ...step.technique.flatMap(([label, body]) => [el('dt', {
        textContent: label
      }), el('dd', {
        textContent: body
      })])));
  if (status.now)
    nodes.push(el('div', {
      className: 'now'
    }, status.swatch ? el('i', {
      className: 'swatch', style: `background:rgb(${status.swatch.map(c => Math.round(c * 255)).join(',')})`
    }) : null, status.now, status.fast ? el('span', {
      className: 'fast', textContent: status.fast
    }) : null));
  if (status.clock)
    nodes.push(el('div', {
      className: 'clock', textContent: status.clock
    }));
  if (status.done)
    nodes.push(el('div', {
      className: 'done'
    }, el('b', {
      textContent: status.done.big
    }), el('span', {}, ...status.done.lines.filter(Boolean).flatMap((line, i) => i ? [el('br'), line] : [line]))));
  return nodes;
}
export class DemoTrackView {
  constructor({ request }) {
    this.request = request;
    this.stage = el('section', {
      id: 'demo-track-stage', hidden: true
    });
    this.canvas = el('canvas', {
      id: 'demo-track-canvas'
    });
    this.labels = el('div', {
      id: 'demo-track-labels'
    });
    this.caption = el('div', {
      id: 'demo-track-caption'
    });
    this.progress = el('p', {
      className: 'demo-track-loading', role: 'status'
    });
    this.stage.append(this.canvas, this.labels, this.caption, this.progress);
    document.body.append(this.stage);
  }
  get player() {
    return this._player;
  }
  async open(sample, density = 50) {
    this.lockWorkbench();
    this.stage.hidden = false;
    document.body.classList.add('demo-track-active');
    this.m = null;
    this.current = -1;
    this.captionKey = '';
    this.labels.replaceChildren();
    this.caption.replaceChildren();
    this.progress.hidden = false;
    try {
      this._player ||= new TrackPlayer(this.canvas, {
        onFrame: state => this.frame(state)
      });
      if (sample.key && sample.canManual && !sample.fullTrack) {
        this.progress.textContent = '首次准备完整发丝数据，生成后可直接回放…';
        const ready = await this.request('/api/restyle/demo-density', {
          method: 'POST', headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({track_id: sample.trackId})
        }).catch(() => null);
        sample.fullTrack = ready?.full_track === true;
      }
      this.player.setDensity(density);
      const m = await this.player.load(`/restyle/${encodeURIComponent(sample.trackId)}/${sample.fullTrack ? 'dense/' : ''}`, (text, value) => {
        this.progress.textContent = `${text} ${Math.round(value * 100)}%`;
      });
      this.m = m;
      this.beats = beats(m);
      this.progress.hidden = true;
      return {
        m, beats: this.beats
      };
    }
    catch (error) {
      this.close();
      throw error;
    }
  }
  frame({ time, at, labels }) {
    if (!this.m || this.stage.hidden)
      return;
    const i = stepAtTime(this.beats.map(b => b.start), time);
    if (i !== this.current) {
      this.current = i;
      this.onStep?.(i);
    }
    const status = at.step ? stepStatus(this.m, at.step, at.local) : null;
    const key = JSON.stringify([this.player.showing, at.kind, at.step?.index, status]);
    if (key !== this.captionKey) {
      this.captionKey = key;
      this.caption.replaceChildren(...caption(this.m, at, this.player.showing).filter(Boolean), el('small', {
        textContent: formatTime(time) + ' · ' + beatDetail(this.beats[i])
      }));
    }
    while (this.labels.children.length > labels.length)
      this.labels.lastChild.remove();
    labels.forEach((label, i) => {
      const node = this.labels.children[i] || this.labels.appendChild(el('span'));
      node.className = label.kind;
      node.textContent = label.text;
      node.style.left = label.x + 'px';
      node.style.top = label.y + 'px';
      node.style.opacity = label.alpha;
    });
    this.onFrame?.();
  }
  lockWorkbench() {
    if (this.lockedControls)
      return;
    this.lockedControls = ['mode-switcher', 'diy-undo', 'diy-redo', 'asset'].map(id => document.getElementById(id)).filter(Boolean).map(node => ({
      node, inert: node.inert
    }));
    this.lockedControls.forEach(({ node }) => {
      node.inert = true;
    });
  }
  close() {
    this.lockedControls?.forEach(({ node, inert }) => {
      node.inert = inert;
    });
    this.lockedControls = null;
    this.player?.pause();
    this.stage.hidden = true;
    document.body.classList.remove('demo-track-active');
  }
}
