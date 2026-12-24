import { h } from '/static/app.js';

export function mount(box, result, api) {
  const { left, right, columns, pairs } = result.data, pending = pairs.filter(p => p.status === 'review'), choices = {};
  const by = Object.fromEntries(columns.map(c => [c.left, c.right]));
  const save = h('button', { className: 'main', type: 'button', disabled: true, onclick: () => api.act('decide', { choices }) }, 'Save decisions and rebuild the file');
  const set = (id, value) => { choices[id] = value; const n = Object.keys(choices).length; save.disabled = false; save.textContent = `Save ${n} decision${n > 1 ? 's' : ''} and rebuild the file`; };
  box.append(h('h2', {}, pending.length ? 'Are these the same thing?' : 'No doubtful rows are waiting'));
  if (!pending.length) box.append(h('p', {}, 'Every row was either joined on strong evidence, decided by you, or had no candidate.'));
  for (const p of pending) {
    const rows = columns.map((c, n) => h('tr', {}, h('th', { scope: 'row' }, `${left.header[c.left]} / ${right.header[c.right]}`),
      h('td', {}, p.evidence[n] === 'same' ? p.a[c.left] : h('mark', {}, p.a[c.left] || '(blank)')), h('td', {}, p.evidence[n] === 'same' ? p.b[c.right] : h('mark', {}, p.b[c.right] || '(blank)'))));
    const rest = (cells, header, used) => header.map((name, i) => used.has(i) || !cells[i] ? null : `${name}: ${cells[i]}`).filter(Boolean).join('; ');
    const radio = (value, label) => h('label', {}, h('input', { type: 'radio', name: p.id, value, onchange: () => set(p.id, value) }), ` ${label}`);
    box.append(h('fieldset', { className: 'pick' }, h('legend', {}, h('b', {}, p.why.join('; '))),
      h('div', { className: 'scroll' }, h('table', {}, h('thead', {}, h('tr', {}, h('th', {}, 'Column'), h('th', {}, left.name), h('th', {}, right.name))), h('tbody', {}, rows,
        h('tr', {}, h('th', { scope: 'row' }, 'Everything else'), h('td', {}, rest(p.a, left.header, new Set(columns.map(c => c.left)))), h('td', {}, rest(p.b, right.header, new Set(columns.map(c => c.right)))))))),
      h('div', { className: 'row' }, radio('confirmed', 'Same, join them'), radio('rejected', 'Different'))));
  }
  if (pending.length) box.append(h('div', { className: 'row' }, save));
  const selects = left.header.map((name, i) => {
    const s = h('select', { id: `col-${i}` }, h('option', { value: '' }, 'No match'), right.header.map((r, j) => h('option', { value: j, selected: by[i] === j }, r)));
    return [i, s, h('tr', {}, h('td', {}, h('label', { htmlFor: `col-${i}` }, name)), h('td', {}, s))];
  });
  if (result.data.can_revert) box.append(h('div', { className: 'row' }, h('button', { type: 'button', onclick: () => api.act('revert', {}) }, 'Undo the last change')));
  box.append(h('details', {}, h('summary', {}, 'Change how the columns are matched'),
    h('div', { className: 'scroll' }, h('table', {}, h('thead', {}, h('tr', {}, h('th', {}, left.name), h('th', {}, right.name))), h('tbody', {}, selects.map(x => x[2])))),
    h('div', { className: 'row' }, h('button', { type: 'button', onclick: () => api.act('columns', { columns: Object.fromEntries(selects.map(([i, s]) => [i, s.value])) }) }, 'Match rows again with these columns'))));
}
