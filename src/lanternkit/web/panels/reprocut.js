import { h } from '/static/app.js';

export function mount(box, result, api) {
  const { steps, expected, seen } = result.data, does = { click: 'Choose', check: 'Tick', uncheck: 'Untick', fill: 'Type in' };
  const rows = steps.map((s, i) => {
    const keep = h('input', { type: 'checkbox', id: `keep-${i}`, checked: s.keep }), name = h('input', { type: 'text', id: `name-${i}`, value: s.name, size: 22 });
    const value = s.action === 'fill' ? h('input', { type: 'text', id: `value-${i}`, value: s.value, size: 16 }) : null, n = String(i + 1).padStart(2, '0');
    return { read: () => ({ keep: keep.checked, name: name.value, ...(value ? { value: value.value } : {}) }), row: h('tr', {},
      h('td', {}, keep, h('label', { htmlFor: `keep-${i}` }, ` ${i + 1}`)), h('td', {}, does[s.action]), h('td', {}, h('label', { htmlFor: `name-${i}`, className: 'sr' }, `Name for step ${i + 1}`), name),
      h('td', {}, value ? [h('label', { htmlFor: `value-${i}`, className: 'sr' }, `Text typed in step ${i + 1}`), value] : ''), h('td', {}, h('a', { href: api.file(`step-${n}.jpg`), target: '_blank' }, `${s.time} s`), s.note ? h('div', { className: 'muted' }, `${s.note}.`) : '')) };
  });
  const want = h('input', { type: 'text', id: 'want', value: expected, size: 28 });
  box.append(h('h2', {}, 'Check the steps'), h('p', {}, 'Untick a step to leave it out. Fix any name that was misread.'),
    h('div', { className: 'scroll' }, h('table', {}, h('thead', {}, h('tr', {}, ['Keep', 'Action', 'Item', 'Text typed', 'Seen at'].map(t => h('th', { scope: 'col' }, t)))), h('tbody', {}, rows.map(r => r.row)))),
    h('p', {}, 'What happened: ', h('b', {}, seen || 'not readable')), h('div', { className: 'row' }, h('label', { htmlFor: 'want' }, 'What should have appeared'), want),
    h('div', { className: 'row' }, h('button', { type: 'button', className: 'main', onclick: () => api.act('edit', { steps: rows.map(r => r.read()), expected: want.value }) }, 'Rebuild the report and test')));
}
