// HAIR LAB · 步骤演示页: the preview gallery (finished results, as a carousel or a grid), the 3D step player with its captions and the
// three-view silhouette comparison, and the restyle form that plans towards a target and opens the result in 3D.
import {TrackPlayer} from './track-player.js';
import {beatDetail, beats, formatTime, maskPixels, stepStatus} from './track-core.mjs';
import {PLANNERS, STATUS, adoptNote, demoMeta, jobLabel} from './restyle-core.mjs';

const $ = id => document.getElementById(id);
const el = (tag, props = {}, ...children) => { const node = Object.assign(document.createElement(tag), props); node.append(...children.filter(c => c !== null && c !== undefined && c !== '')); return node; };
async function json(url, options) {
  const response = await fetch(url, options);
  let body = null;
  try { body = await response.json(); } catch { /* not JSON */ }
  if (!response.ok) throw new Error(body?.error || `请求失败（${response.status}）`);
  return body;
}
const post = (url, body) => json(url, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
const RUNNING = ['queued', 'running'];
const STILL = {before: ['静态对照', '剪前', '原来的头发。'], after: ['静态对照', '剪后', '所有步骤做完以后。'], target: ['静态对照', '目标发型', '对齐到这颗头上的目标头发。']};

const state = {catalog: null, caps: null, demos: null, player: null, track: null, beats: [], captionKey: '', seeking: false, timer: null, job: null, opening: 0,
               focus: 0, layout: 'carousel'};

function fail(error) {
  $('error').textContent = error?.message || String(error);
  $('error').hidden = false;
  console.error(error);
}

// ---- views ----------------------------------------------------------------------------------------------------
function show(view, mode) {
  for (const node of document.querySelectorAll('.view')) node.hidden = node.id !== 'view-' + view;
  for (const link of document.querySelectorAll('.modes a')) link.toggleAttribute('aria-current', false);
  const current = document.querySelector(`.modes a[data-mode="${mode}"]`);
  if (current) current.setAttribute('aria-current', 'page');
  if (view !== 'player' && state.player) state.player.pause();
  $('error').hidden = true;
  document.querySelector('.more').open = false;
}

async function route() {
  const [name, arg] = location.hash.replace(/^#\/?/, '').split('/');
  try {
    if (name === 'demo' && arg) await openDemo(decodeURIComponent(arg));
    else if (name === 'job' && arg) await openJob(arg);
    else if (name === 'restyle') await showRestyle();
    else if (name === 'history') await showHistory();
    else await showPreview();
  } catch (error) { fail(error); }
}

// ---- preview ----------------------------------------------------------------------------------------------------
// The finished results: a carousel that brings one card to the front (drag, arrows, keys, sideways wheel), or a grid.
const LAYOUT_KEY = 'hairlab.preview-layout';
const SLOTS = [0, 62, 100, 128];                 // a card's centre 0, 1, 2, 3 places from the front, in % of the card's width
const reducedMotion = matchMedia('(prefers-reduced-motion: reduce)');
const pad = n => String(n).padStart(2, '0');
const videoHref = demo => demo.film_id ? `/restyle/${demo.film_id}/film_full.mp4` : null;
const demoHref = demo => demo.track_id ? `#/demo/${encodeURIComponent(demo.key)}` : videoHref(demo);

function savedLayout() {
  try { return localStorage.getItem(LAYOUT_KEY) === 'grid' ? 'grid' : 'carousel'; } catch { return 'carousel'; }
}

async function demos() {
  if (!state.demos) state.demos = (await json('/api/restyle/demos')).demos;
  return state.demos;
}

async function showPreview() {
  show('preview', 'preview');
  const list = await demos();
  state.focus = Math.max(0, Math.min(state.focus, list.length - 1));
  $('gallery-empty').hidden = list.length > 0;
  $('gallery').replaceChildren(...list.map((demo, i) => el('li', {}, Object.assign(el('a', {className: 'demo', href: demoHref(demo)},
    demo.poster ? el('img', {src: demo.poster, alt: '', loading: 'lazy', width: 640, height: 360}) : el('i', {className: 'blank'}),
    el('b', {textContent: demo.title}), el('span', {textContent: demo.blurb}), el('small', {textContent: demoMeta(demo).replace('视频 ', '')})),
    {onclick: () => { state.focus = i; }}))));
  $('deck').replaceChildren(...list.map((demo, i) => {
    const card = el('a', {className: 'slide', href: demoHref(demo), draggable: false},
      demo.poster ? el('img', {src: demo.poster, alt: '', width: 1280, height: 720, draggable: false}) : el('i', {className: 'blank'}),
      el('span', {className: 'slide-hint', textContent: demo.track_id ? '打开 3D 演示 →' : '视频演示 →'}));
    card.dataset.index = i;
    card.setAttribute('aria-label', demo.title);
    return card;
  }));
  $('deck-dots').replaceChildren(...list.map((demo, i) => {
    const dot = Object.assign(el('button', {type: 'button'}), {onclick: () => focusDemo(i)});
    dot.setAttribute('aria-label', `${i + 1}. ${demo.title}`);
    return dot;
  }));
  setLayout(state.layout);
}

function setLayout(layout) {
  state.layout = layout;
  try { localStorage.setItem(LAYOUT_KEY, layout); } catch { /* no storage: the choice lasts until the page closes */ }
  const any = $('deck').children.length > 0, deck = $('deck');
  $('layout-switch').hidden = !any;
  $('carousel').hidden = !any || layout !== 'carousel';
  $('gallery').hidden = !any || layout !== 'grid';
  for (const button of $('layout-switch').children) button.setAttribute('aria-pressed', String(button.dataset.layout === layout));
  deck.classList.add('instant');                 // place the cards where they belong without animating them there
  placeSlides();
  void deck.offsetWidth;
  requestAnimationFrame(() => deck.classList.remove('instant'));
  if (layout === 'carousel') showFocus(false);
}

function placeSlides(shift = 0) {                // shift: how far a drag has moved the cards, in places (+ = to the right)
  const cards = [...$('deck').children];
  for (const card of cards) {
    const i = Number(card.dataset.index), o = i - state.focus + shift, a = Math.min(Math.abs(o), 3), k = Math.floor(a);
    const x = Math.sign(o) * (SLOTS[k] + (SLOTS[Math.min(k + 1, 3)] - SLOTS[k]) * (a - k));
    const opacity = a <= 1 ? 1 - .25 * a : a <= 2 ? .75 - .45 * (a - 1) : .3 * (3 - a);
    const tilt = Math.sign(o) * Math.min(a, 1) * 10;                // side cards turn a little towards the front one
    card.style.transform = `translate(-50%, 0) translateX(${x.toFixed(2)}%) scale(${(1 - .18 * Math.min(a, 2)).toFixed(3)}) rotateY(${tilt.toFixed(2)}deg)`;
    card.style.opacity = opacity.toFixed(3);
    card.style.zIndex = String(10 - Math.round(a * 2));
    card.style.visibility = a >= 2.95 ? 'hidden' : 'visible';
    const front = i === state.focus;
    card.classList.toggle('is-focus', front);
    card.tabIndex = front ? 0 : -1;
    if (front) card.removeAttribute('aria-hidden'); else card.setAttribute('aria-hidden', 'true');
  }
  $('deck-prev').disabled = state.focus <= 0;
  $('deck-next').disabled = state.focus >= cards.length - 1;
  [...$('deck-dots').children].forEach((dot, i) => dot.setAttribute('aria-current', String(i === state.focus)));
  [...$('gallery').querySelectorAll('.demo')].forEach((card, i) => card.setAttribute('aria-current', String(i === state.focus)));
}

function focusDemo(index) {
  const count = $('deck').children.length;
  if (!count) return;
  const next = Math.max(0, Math.min(count - 1, index)), direction = Math.sign(next - state.focus);
  state.focus = next;
  placeSlides();
  if (direction) showFocus(true, direction);
}

function showFocus(animate, direction = 0) {     // title, description and actions of the card in front
  const list = state.demos || [], demo = list[state.focus];
  if (!demo) return;
  const video = videoHref(demo), facts = demoMeta(demo).replace('视频 ', '').split(' · ');
  $('focus-info').replaceChildren(
    el('p', {className: 'eyebrow', textContent: `${pad(state.focus + 1)} / ${pad(list.length)}`}),
    el('h2', {textContent: demo.title}),
    el('p', {className: 'blurb', textContent: demo.blurb}),
    el('ul', {className: 'facts'}, ...facts.map(text => el('li', {textContent: text}))),
    el('div', {className: 'focus-actions'},
      el('a', {className: 'button primary', href: demoHref(demo), textContent: demo.track_id ? '打开 3D 演示' : '视频演示'}),
      demo.track_id && video ? el('a', {className: 'button quiet', href: video, target: '_blank', rel: 'noopener', textContent: '视频演示'}) : null));
  if (!animate) return;
  // The text comes in from the side the cards moved towards, line after line; with reduced motion it only fades in.
  const soft = reducedMotion.matches;
  [...$('focus-info').children].forEach((node, i) => node.animate(
    soft ? [{opacity: 0}, {opacity: 1}] : [{opacity: 0, transform: `translateX(${direction * 32}px)`}, {opacity: 1, transform: 'none'}],
    {duration: soft ? 260 : 460, delay: soft ? 0 : 60 + i * 45, easing: 'cubic-bezier(.22,.8,.24,1)', fill: 'backwards'}));
}

function wireGallery() {
  const deck = $('deck');
  for (const button of $('layout-switch').children) button.onclick = () => setLayout(button.dataset.layout);
  $('deck-prev').onclick = () => focusDemo(state.focus - 1);
  $('deck-next').onclick = () => focusDemo(state.focus + 1);

  let drag = null, dragged = false;
  const shiftOf = event => {                     // pointer travel in places, with resistance past the first and last card
    let shift = (event.clientX - drag.x) / (drag.width * SLOTS[1] / 100);
    const low = state.focus - (deck.children.length - 1), high = state.focus;
    if (shift > high) shift = high + (shift - high) * .3;
    else if (shift < low) shift = low + (shift - low) * .3;
    return shift;
  };
  deck.addEventListener('pointerdown', event => {
    if (event.button !== 0 || !event.isPrimary) return;
    drag = {x: event.clientX, y: event.clientY, id: event.pointerId, width: deck.querySelector('.slide')?.offsetWidth || 1, moving: false};
    dragged = false;
  });
  deck.addEventListener('pointermove', event => {
    if (!drag || event.pointerId !== drag.id) return;
    const dx = event.clientX - drag.x;
    if (!drag.moving) {
      if (Math.abs(dx) < 6 || Math.abs(dx) < Math.abs(event.clientY - drag.y)) return;
      drag.moving = dragged = true;
      deck.setPointerCapture(event.pointerId);
      deck.classList.add('dragging');
    }
    placeSlides(shiftOf(event));
  });
  deck.addEventListener('pointerup', event => {
    if (!drag || event.pointerId !== drag.id) return;
    if (drag.moving) {
      const shift = shiftOf(event), steps = Math.abs(shift) > .18 && Math.abs(shift) < .5 ? Math.sign(shift) : Math.round(shift);
      deck.classList.remove('dragging');
      focusDemo(state.focus - steps);
      placeSlides();                             // also settles the cards when the focus did not change
    }
    drag = null;
  });
  deck.addEventListener('pointercancel', () => {
    if (drag?.moving) { deck.classList.remove('dragging'); placeSlides(); }
    drag = null;
  });
  deck.addEventListener('click', event => {
    if (dragged) { event.preventDefault(); dragged = false; return; }
    const card = event.target.closest('.slide');
    if (card && Number(card.dataset.index) !== state.focus) { event.preventDefault(); focusDemo(Number(card.dataset.index)); }
  });
  deck.addEventListener('dragstart', event => event.preventDefault());

  let travel = 0, quietUntil = 0;                // sideways wheel / trackpad swipe: one card per gesture
  deck.addEventListener('wheel', event => {
    if (Math.abs(event.deltaX) <= Math.abs(event.deltaY)) return;
    event.preventDefault();
    if (event.timeStamp < quietUntil) return;
    travel += event.deltaX;
    if (Math.abs(travel) >= 40) { focusDemo(state.focus + Math.sign(travel)); travel = 0; quietUntil = event.timeStamp + 420; }
  }, {passive: false});

  window.addEventListener('keydown', event => {
    if ($('view-preview').hidden || $('carousel').hidden || event.altKey || event.ctrlKey || event.metaKey) return;
    if (/^(INPUT|SELECT|TEXTAREA)$/.test(event.target.tagName)) return;
    const inside = $('carousel').contains(document.activeElement);
    const to = {ArrowLeft: state.focus - 1, ArrowRight: state.focus + 1, ...(inside ? {Home: 0, End: deck.children.length - 1} : {})}[event.key];
    if (to === undefined) return;
    event.preventDefault();
    focusDemo(to);
    if (deck.contains(document.activeElement)) deck.children[state.focus].focus({preventScroll: true});
  });
}

async function openDemo(key) {
  const list = await demos(), demo = list.find(d => d.key === key);
  if (!demo || !demo.track_id) throw new Error('没有找到这个预览');
  state.focus = list.indexOf(demo);
  await openTrack({id: demo.track_id, title: demo.title, planId: demo.plan_id, filmId: demo.film_id, editorPlan: demo.kind === 'editor'});
}

async function openJob(id) {
  if (!/^[a-f0-9]{32}$/.test(id)) throw new Error('任务编号无效');
  const job = await json(`/api/restyle/jobs/${id}`);
  if (RUNNING.includes(job.status)) { await showRestyle(); follow(job); return; }
  if (job.kind === 'film') { location.replace(`/restyle/${job.id}/${job.video}`); return; }
  if (!job.track) {
    if (job.kind !== 'plan' || job.status !== 'completed') throw new Error(job.message || '这个任务没有可以看的结果');
    await showRestyle();                          // an older plan: make its 3D track now
    follow(await post('/api/restyle/tracks', {plan_job: job.id}));
    return;
  }
  await openTrack({id: job.id, title: job.summary?.title || '', planId: job.kind === 'plan' ? job.id : job.plan_job || null, filmId: null, editorPlan: job.source === 'editor'});
}

// ---- the 3D player ------------------------------------------------------------------------------------------
function player() {
  if (!state.player) {
    state.player = new TrackPlayer($('canvas'), {onFrame: frame});
    wireTransport();
  }
  return state.player;
}

async function openTrack(spec) {
  show('player', 'preview');
  const opening = ++state.opening, p = player(), base = `/restyle/${spec.id}/`;
  $('loading').hidden = false; $('caption').replaceChildren(); $('labels').replaceChildren(); state.captionKey = '';
  $('track-title').textContent = spec.title || ''; $('track-meta').textContent = ''; $('beats').replaceChildren();
  for (const id of ['iou', 'agent-note', 'to-editor', 'to-video', 'to-plan']) $(id).hidden = true;
  $('rail-note').textContent = '';
  const m = await p.load(base, (text, value) => { $('loading-text').textContent = text; $('loading-bar').value = value; });
  if (opening !== state.opening) return;          // another track was opened meanwhile
  state.track = {spec, m, base}; state.beats = beats(m);
  $('loading').hidden = true;
  $('track-title').textContent = spec.title || m.title;
  $('track-meta').textContent = [m.target ? `${m.asset_id} → ${m.target.id}` : m.asset_id,
                                 `${m.strands.toLocaleString('zh-CN')} / ${m.total_strands.toLocaleString('zh-CN')} 根发丝`, formatTime(m.duration)].join(' · ');
  $('seek').max = m.duration; $('seek').value = 0;
  $('ticks').replaceChildren(...state.beats.slice(1).map(beat => el('i', {style: `left:${beat.start / m.duration * 100}%`})));
  $('beats').replaceChildren(...state.beats.map(beat => el('li', {}, Object.assign(
    el('button', {type: 'button'}, el('span', {className: 'time', textContent: formatTime(beat.start)}), el('b', {textContent: beat.title}),
       beatDetail(beat) ? el('small', {textContent: beatDetail(beat)}) : null),
    {onclick: () => { p.show('play'); p.seek(beat.start + .02); p.play(); }}))));
  $('show-target').hidden = !m.target;
  await Promise.all([showMasks(p.track, m), showPlan(spec, m)]);
  p.seek(0); p.play();
}

async function showMasks(track, m) {
  if (!m.masks) return;
  const stages = m.masks.stages;
  let current = stages[stages.length - 1].key;
  const paint = async () => {
    const stage = stages.find(s => s.key === current);
    const views = await Promise.all(m.masks.views.map(async (name, i) => {
      const array = await track.array(`mask.${stage.key}.${i}`), [height, width] = track.shape(`mask.${stage.key}.${i}`);
      const canvas = el('canvas', {width, height});
      canvas.getContext('2d').putImageData(new ImageData(maskPixels(array), width, height), 0, 0);
      canvas.setAttribute('role', 'img'); canvas.setAttribute('aria-label', `${name}：轮廓重合 IoU ${stage.iou[i].toFixed(2)}`);
      return el('figure', {}, el('figcaption', {textContent: name}), canvas, el('b', {textContent: `IoU ${stage.iou[i].toFixed(3)}`}));
    }));
    $('iou-views').replaceChildren(...views);
    for (const button of $('iou-stages').children) button.setAttribute('aria-pressed', String(button.dataset.stage === current));
  };
  $('iou-stages').replaceChildren(...stages.map(stage => Object.assign(el('button', {type: 'button', textContent: `${stage.label} ${stage.iou_mean.toFixed(2)}`}),
    {onclick: () => { current = stage.key; paint().catch(fail); }})));
  [...$('iou-stages').children].forEach((button, i) => { button.dataset.stage = stages[i].key; });
  await paint();
  $('iou').hidden = false;
}

async function showPlan(spec, m) {
  const installed = id => Boolean(state.catalog?.assets?.includes(id));
  if (spec.planId) {
    const plan = await json(`/api/restyle/jobs/${spec.planId}`), summary = plan.summary;
    if (summary?.agent) { $('agent-text').textContent = summary.agent.summary || ''; $('agent-note').hidden = !summary.agent.summary; }
    $('to-plan').href = `/restyle/${spec.planId}/plan.json`; $('to-plan').hidden = false;
    const notes = [];
    if (summary?.editable_plan) {
      if (installed(summary.editable_plan.asset_id)) { $('to-editor').href = `workbench.html?adopt=${spec.planId}`; $('to-editor').hidden = false; notes.push(adoptNote(summary)); }
      else notes.push(`这台机器没有安装 ${summary.editable_plan.asset_id}，不能载入编辑器。`);
    }
    $('rail-note').textContent = notes.join(' ');
  } else if (spec.editorPlan) {
    $('to-plan').href = `/restyle/${spec.id}/plan.json`; $('to-plan').hidden = false;
    if (installed(m.asset_id)) { $('to-editor').href = `workbench.html?adopt=${spec.id}`; $('to-editor').hidden = false; }
    else $('rail-note').textContent = `这台机器没有安装 ${m.asset_id}，不能载入编辑器。`;
  }
  if (spec.filmId) {
    try {
      const film = await json(`/api/restyle/jobs/${spec.filmId}`);
      if (film.video) { $('to-video').href = `/restyle/${film.id}/${film.video}`; $('to-video').hidden = false; }
    } catch { /* no film */ }
  }
}

function caption(m, at, showing) {
  const head = (eyebrow, title, text) => [el('p', {className: 'eyebrow', textContent: eyebrow}), el('h3', {textContent: title}), text ? el('p', {textContent: text}) : null];
  if (showing !== 'play') return head(...STILL[showing]);
  if (at.kind === 'intro') return head('剪发方案', m.title, `${m.asset_id} · ${m.total_strands.toLocaleString('zh-CN')} 根发丝 · ${m.steps.length} 步`);
  if (at.kind === 'sections') return [...head('准备', '分区', `先把头发分成 ${m.zones.length} 个区，每一步只处理其中一部分，其余的夹起或留在原处。`),
    el('ul', {}, ...m.zones.filter(z => z.share > 0).map(z => el('li', {}, el('i', {style: `background:rgb(${z.color.map(c => Math.round(c * 255)).join(',')})`}), z.name,
      el('small', {textContent: `${Math.round(z.share * 100)}% 的发丝`}))))];
  if (at.kind === 'outro') {
    const s = m.summary, title = state.beats[state.beats.length - 1].title;
    const lines = [`共 ${s.steps} 步 · ${Math.round(s.shorter_share * 100)}% 的发丝被剪短，平均剪去 ${Math.round(s.removed_mm)} mm。`];
    if (s.styled_share !== null) lines.push(`${Math.round(s.styled_share * 100)}% 的发丝${s.styling_only ? '顺着目标发流吹干定型' : '烫出了卷'}。`);
    return head('完成', title, lines.join(''));
  }
  const step = at.step, status = stepStatus(m, step, at.local), nodes = head(`步骤 ${step.index + 1} / ${m.steps.length}${step.phase ? ' · ' + step.phase : ''}`, step.title, step.purpose);
  if (step.technique.length) nodes.push(el('dl', {}, ...step.technique.flatMap(([label, body]) => [el('dt', {textContent: label}), el('dd', {textContent: body})])));
  if (status.now) nodes.push(el('div', {className: 'now'},
    status.swatch ? el('i', {className: 'swatch', style: `background:rgb(${status.swatch.map(c => Math.round(c * 255)).join(',')})`}) : null,
    status.now, status.fast ? el('span', {className: 'fast', textContent: status.fast}) : null));
  if (status.clock) nodes.push(el('div', {className: 'clock', textContent: status.clock}));
  if (status.done) nodes.push(el('div', {className: 'done'}, el('b', {textContent: status.done.big}), el('span', {}, ...status.done.lines.filter(Boolean).flatMap((line, i) => i ? [el('br'), line] : [line]))));
  return nodes;
}

function frame({time, at, labels}) {            // after every drawn frame: keep the page in step with the player
  const p = state.player, m = state.track?.m;
  if (!m) return;
  if (!state.seeking) $('seek').value = time;
  $('clock').textContent = `${formatTime(time)} / ${formatTime(m.duration)}`;
  $('play').textContent = p.playing ? '❚❚' : '▶'; $('play').setAttribute('aria-label', p.playing ? '暂停' : '播放');
  $('follow').setAttribute('aria-pressed', String(p.follow));
  for (const button of document.querySelectorAll('.transport [data-show]')) button.setAttribute('aria-pressed', String(button.dataset.show === p.showing));
  let current = 0;
  state.beats.forEach((beat, i) => { if (time >= beat.start - .001) current = i; });
  [...$('beats').children].forEach((item, i) => item.firstChild.setAttribute('aria-current', String(p.showing === 'play' && i === current)));
  const status = at.step ? stepStatus(m, at.step, at.local) : null;
  const key = JSON.stringify([p.showing, at.kind, at.step?.index, status?.now, status?.fast, status?.clock, Boolean(status?.done)]);
  if (key !== state.captionKey) { state.captionKey = key; $('caption').replaceChildren(...caption(m, at, p.showing).filter(Boolean)); }
  const host = $('labels');
  while (host.children.length > labels.length) host.lastChild.remove();
  labels.forEach((label, i) => {
    const node = host.children[i] || host.appendChild(document.createElement('span'));
    node.className = label.kind; node.textContent = label.text; node.style.left = label.x + 'px'; node.style.top = label.y + 'px'; node.style.opacity = label.alpha;
  });
}

function wireTransport() {
  const p = state.player;
  $('play').onclick = () => { if (p.playing) p.pause(); else p.play(); };
  $('seek').addEventListener('pointerdown', () => { state.seeking = true; });
  $('seek').addEventListener('input', () => { p.show('play'); p.seek(Number($('seek').value)); });
  $('seek').addEventListener('change', () => { state.seeking = false; });
  $('rate').onchange = () => { p.rate = Number($('rate').value); };
  $('follow').onclick = () => p.setFollow(!p.follow);
  for (const button of document.querySelectorAll('.transport [data-show]')) button.onclick = () => p.show(button.dataset.show);
  $('canvas').addEventListener('dblclick', () => p.setFollow(true));
  window.addEventListener('keydown', event => {
    if ($('view-player').hidden || !state.track || /^(INPUT|SELECT|TEXTAREA|BUTTON|A)$/.test(event.target.tagName)) return;
    if (event.code === 'Space') { event.preventDefault(); if (p.playing) p.pause(); else p.play(); }
    if (event.code === 'ArrowRight' || event.code === 'ArrowLeft') { event.preventDefault(); p.show('play'); p.seek(p.time + (event.code === 'ArrowRight' ? 2 : -2)); }
  });
}

// ---- restyle ----------------------------------------------------------------------------------------------------
function names(id) { const name = state.catalog?.asset_names?.[id]; return name && name !== id ? `${id} · ${name}` : id; }

function syncForm() {
  const source = $('source').value, keep = $('target').value;
  $('target').replaceChildren(...state.catalog.assets.filter(id => id !== source).map(id => new Option(names(id), id)));
  if ([...$('target').options].some(o => o.value === keep)) $('target').value = keep;
  const agent = document.querySelector('input[name="planner"]:checked').value === 'agent';
  for (const id of ['model-field', 'budget-field', 'request-field']) $(id).hidden = !agent;
  $('go').disabled = Boolean(state.job && RUNNING.includes(state.job.status)) || !source || !$('target').value;
}

async function showRestyle() {
  show('restyle', 'restyle');
  if (!$('source').options.length) {
    $('source').replaceChildren(...state.catalog.assets.map(id => new Option(names(id), id)));
    $('model').replaceChildren(...state.caps.models.map(name => new Option(name, name)));
    $('planner-agent').disabled = !state.caps.agent;
    $('caps-note').textContent = state.caps.agent ? '' : state.caps.agent_reason;
    $('source').onchange = syncForm;
    for (const input of document.querySelectorAll('input[name="planner"]')) input.onchange = syncForm;
    $('restyle-form').onsubmit = event => { event.preventDefault(); start().catch(fail); };
    $('job-cancel').onclick = () => { if (state.job) post(`/api/restyle/jobs/${state.job.id}/cancel`, {}).then(follow).catch(fail); };
  }
  syncForm();
}

async function start() {
  const planner = document.querySelector('input[name="planner"]:checked').value;
  const body = {asset_id: $('source').value, target_id: $('target').value, planner, perm: $('perm').checked, track: true};
  if (planner === 'agent') Object.assign(body, {model: $('model').value, budget_usd: Number($('budget').value), request: $('request').value});
  follow(await post('/api/restyle/plans', body));
}

function describe(job) {
  if (job.kind === 'plan') return `${job.asset_id} → ${job.target_id} · ${PLANNERS[job.planner] || job.planner}${job.model ? ` (${job.model})` : ''}`;
  if (job.kind === 'track') return `3D 演示 · ${job.target_id ? `${job.asset_id} → ${job.target_id}` : `编辑器方案 · ${job.asset_id}`}`;
  return jobLabel(job);
}

function follow(job) {                           // show a job's progress; open its 3D track when it is done
  state.job = job;
  $('job').hidden = false;
  $('job-label').textContent = `${describe(job)} · ${STATUS[job.status] || job.status}`;
  $('job-bar').value = job.progress || 0;
  $('job-message').textContent = job.message || '';
  $('job-cancel').hidden = !RUNNING.includes(job.status);
  $('job-log').textContent = (job.log || []).join('\n');
  clearTimeout(state.timer);
  if (RUNNING.includes(job.status)) {
    state.timer = setTimeout(() => json(`/api/restyle/jobs/${job.id}`).then(follow).catch(fail), 1500);
  } else if (job.status === 'completed' && job.track && !$('view-restyle').hidden) {
    state.demos = null;
    location.hash = `#/job/${job.id}`;
  }
  if (!$('view-restyle').hidden) syncForm();
}

// ---- history ----------------------------------------------------------------------------------------------------
async function showHistory() {
  show('history', '');
  const {jobs} = await json('/api/restyle/jobs');
  const rows = jobs.map(job => {
    const text = [el('b', {textContent: describe(job)}), el('small', {textContent: `${STATUS[job.status] || job.status} · ${(job.created_at || '').replace('T', ' ')}`})];
    const open = job.status === 'completed' && (job.kind !== 'film' || job.video) || RUNNING.includes(job.status);
    return el('li', {}, open ? el('a', {href: `#/job/${job.id}`}, ...text) : el('div', {}, ...text));
  });
  $('history').replaceChildren(...(rows.length ? rows : [el('li', {}, el('div', {}, el('small', {textContent: '还没有生成过结果。'})))]));
}

// ---- start ----------------------------------------------------------------------------------------------------
window.hairLab = state;                          // for debugging from the console
try {
  state.layout = savedLayout();
  wireGallery();
  [state.catalog, state.caps] = await Promise.all([json('/api/catalog'), json('/api/restyle/capabilities')]);
  window.addEventListener('hashchange', route);
  await route();
} catch (error) { fail(error); }
