import { h } from '/static/app.js';

export function mount(box, result, api) {
  const { title, steps } = result.data;
  const name = h('input', { type: 'text', id: 'guide-title', value: title, size: 28 });
  const rows = steps.map((s, i) => {
    const keep = h('input', { type: 'checkbox', id: `step-keep-${i}`, checked: s.keep }), text = h('textarea', { id: `step-text-${i}`, rows: 2, value: s.text });
    return { read: () => ({ keep: keep.checked, text: text.value }), row: h('div', { className: 'edit-step' }, h('div', {}, keep, h('label', { htmlFor: `step-keep-${i}` }, ` Keep step ${i + 1}`)),
      h('img', { src: api.file(s.picture), alt: `Picture for step ${i + 1}` }), h('label', { htmlFor: `step-text-${i}`, className: 'sr' }, `Words for step ${i + 1}`), text) };
  });
  box.append(h('h2', {}, 'Edit the guide'), h('p', {}, 'Change the words, or untick a step to leave it out. Look at every picture before you share it.'),
    h('div', { className: 'row' }, h('label', { htmlFor: 'guide-title' }, 'Title'), name), ...rows.map(r => r.row),
    h('div', { className: 'row' }, h('button', { type: 'button', className: 'main', onclick: () => api.act('edit', { title: name.value, steps: rows.map(r => r.read()) }) }, 'Rebuild the guide')));
}
