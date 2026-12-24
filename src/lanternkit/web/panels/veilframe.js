import { h, say } from '/static/app.js';

export function mount(box, result, api) {
  const d = result.data, masks = structuredClone(d.masks);
  let frame = 0, selected = null, drag = null, dirty = false;
  const pad = n => String(n).padStart(5, '0');
  const img = h('img', { alt: 'Current frame of your original file', draggable: false });
  const stage = h('div', { className: 'stage', role: 'group', 'aria-label': 'Frame with masks. Drag on it to draw a new mask.' }, img);
  const scrub = h('input', { type: 'range', className: 'scrub', id: 'scrub', min: 0, max: d.frames - 1, value: 0, oninput: () => go(+scrub.value) });
  const where = h('output', { htmlFor: 'scrub' });
  const list = h('ul', { className: 'masks' });
  const from = h('input', { type: 'number', id: 'from', min: 1, max: d.frames, value: 1 }), to = h('input', { type: 'number', id: 'to', min: 1, max: d.frames, value: d.frames });
  const save = h('button', { className: 'main', type: 'button', onclick: () => api.act('apply', { masks }) }, 'Export with these masks');
  const touched = () => { dirty = true; save.textContent = 'Export with your changes'; };
  const at = m => m.boxes[frame];

  function go(n) { frame = Math.max(0, Math.min(d.frames - 1, n)); scrub.value = frame; img.src = api.file(`private/frames/${pad(frame)}.jpg`); where.textContent = d.still ? '' : `Frame ${frame + 1} of ${d.frames}, ${(frame / d.fps).toFixed(2)}s`; paint(); }
  function paint() {
    const focus = document.activeElement?.dataset?.id;
    stage.querySelectorAll('.mask').forEach(n => n.remove());
    for (const m of masks) {
      const b = at(m); if (!b) continue;
      const node = h('button', { type: 'button', className: `mask${m.on ? '' : ' off'}${m.sure ? '' : ' ask'}`, 'aria-pressed': String(selected === m), 'aria-label': `${m.kind}, mask ${m.on ? 'on' : 'off'}. Arrow keys move it, Enter turns it on or off.`, onclick: () => pick(m), onkeydown: e => keys(e, m) });
      node.dataset.id = m.id;
      Object.assign(node.style, { left: `${b[0] / d.width * 100}%`, top: `${b[1] / d.height * 100}%`, width: `${(b[2] - b[0]) / d.width * 100}%`, height: `${(b[3] - b[1]) / d.height * 100}%` });
      stage.append(node);
    }
    if (focus) stage.querySelector(`[data-id="${focus}"]`)?.focus();
    list.replaceChildren(...masks.map(m => h('li', {}, h('input', { type: 'checkbox', checked: m.on, 'aria-label': `Mask ${m.kind}`, onchange: e => { m.on = e.target.checked; touched(); paint(); } }),
      h('button', { type: 'button', onclick: () => { const f = Object.keys(m.boxes).map(Number); if (!at(m)) go(f[Math.floor(f.length / 2)]); pick(m); } }, h('b', {}, m.kind), ` ${m.hint} `, m.sure ? '' : h('mark', {}, 'check'), h('br'), m.why))));
  }
  function pick(m) { selected = m; paint(); say(`${m.kind} selected`); }
  function toggle(m) { m.on = !m.on; touched(); paint(); say(`${m.kind} mask ${m.on ? 'on' : 'off'}`); }
  function keys(e, m) {
    const step = e.shiftKey ? 10 : 2, move = { ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, -step], ArrowDown: [0, step] }[e.key];
    if (move) { e.preventDefault(); for (const b of Object.values(m.boxes)) { b[0] += move[0]; b[2] += move[0]; b[1] += move[1]; b[3] += move[1]; } touched(); paint(); }
    if (e.key === 'Enter') { e.preventDefault(); toggle(m); }
    if (e.key === 'Delete' || e.key === 'Backspace') { e.preventDefault(); m.on = false; touched(); paint(); say(`${m.kind} mask off`); }
  }
  const spot = e => { const r = stage.getBoundingClientRect(); return [(e.clientX - r.left) / r.width * d.width, (e.clientY - r.top) / r.height * d.height].map(Math.round); };
  stage.addEventListener('pointerdown', e => { if (e.target !== img) return; e.preventDefault(); stage.setPointerCapture(e.pointerId); const p = spot(e); drag = { start: p, node: h('div', { className: 'mask' }) }; stage.append(drag.node); });
  stage.addEventListener('pointermove', e => { if (!drag) return; const p = spot(e), [x, y] = drag.start; drag.box = [Math.min(x, p[0]), Math.min(y, p[1]), Math.max(x, p[0]), Math.max(y, p[1])]; const b = drag.box; Object.assign(drag.node.style, { left: `${b[0] / d.width * 100}%`, top: `${b[1] / d.height * 100}%`, width: `${(b[2] - b[0]) / d.width * 100}%`, height: `${(b[3] - b[1]) / d.height * 100}%` }); });
  stage.addEventListener('pointerup', () => { const b = drag?.box; drag?.node.remove(); drag = null; if (b && b[2] - b[0] > 4 && b[3] - b[1] > 4) add(b); });
  function add(b) {
    const boxes = {}, a = Math.max(1, +from.value || 1), z = Math.min(d.frames, +to.value || d.frames);
    for (let f = a - 1; f < z; f++) boxes[f] = [...b];
    const m = { id: `u${masks.length + 1}`, kind: 'Drawn by you', on: true, sure: true, why: 'Drawn by you', hint: '', boxes, seen: z - a + 1, inferred: [] };
    masks.push(m); touched(); pick(m);
  }
  const nudge = n => h('button', { type: 'button', onclick: () => go(frame + n) }, n < 0 ? 'Back one frame' : 'Forward one frame');
  box.append(h('h2', {}, 'Check and correct the masks'),
    h('p', {}, 'Yellow outlines came from a pattern or label. Red outlines are guesses to check. Drag on the picture to cover something that was missed.'),
    stage,
    d.still ? null : h('div', {}, h('label', { htmlFor: 'scrub' }, 'Move through the recording '), where, scrub, h('div', { className: 'row' }, nudge(-1), nudge(1))),
    h('div', { className: 'row' }, h('button', { type: 'button', onclick: () => { const w = d.width, t = d.height; add([w * .4, t * .45, w * .6, t * .55].map(Math.round)); stage.querySelector('[aria-pressed=true]')?.focus(); } }, 'Add a mask in the middle'),
      d.still ? null : [h('label', { htmlFor: 'from' }, 'New masks last from frame'), from, h('label', { htmlFor: 'to' }, 'to'), to]),
    h('h3', {}, 'All masks'), list, h('div', { className: 'row' }, save));
  addEventListener('beforeunload', e => { if (dirty) e.preventDefault(); });
  go(0);
}
