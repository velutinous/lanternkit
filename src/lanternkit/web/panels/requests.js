import { h, say, call } from '/static/app.js';

export async function show(main) {
  document.title = 'Requests – LanternKit';
  const box = h('div'), note = h('p', { role: 'status' });
  const text = v => v === null ? 'none' : String(v);
  function preview(p, kind) {
    if (kind === 'export') return [h('p', {}, 'Copy these files:'), h('ul', {}, p.copy.map(f => h('li', {}, f))), h('p', {}, 'Into: ', h('b', {}, p.to)),
      p.check_first ? h('div', { className: 'doubt' }, h('h3', {}, 'Check first'), h('ul', {}, p.check_first.map(c => h('li', {}, c)))) : null];
    const table = (caption, heads, rows) => rows.length ? h('div', { className: 'scroll' }, h('table', {}, h('caption', {}, caption), h('thead', {}, h('tr', {}, heads.map(x => h('th', { scope: 'col' }, x)))), h('tbody', {}, rows.map(r => h('tr', {}, r.map(c => h('td', {}, text(c)))))))) : null;
    return [table('Columns that would change', ['Column', 'Matched to now', 'Would become'], p.columns.map(c => [c.left, c.before, c.after])),
      table(p.rows_changed === 1 ? '1 row would change' : `${p.rows_changed} rows would change`, ['Row', 'Starts with', 'Now', 'Would become'], p.rows.slice(0, 30).map(r => [r.row, r.first_cells.join(', '), r.before, r.after])),
      p.why.length ? h('p', {}, 'Reason given: ', p.why.join(' ')) : null, h('p', {}, p.undo)];
  }
  async function draw() {
    const all = await call('/api/requests');
    const answer = async (a, yes) => { try { const done = await call(`/api/requests/${a.id}`, { yes }); note.textContent = done.error || (yes ? `Done. ${(done.done || []).join(', ')}` : 'Refused. Nothing was changed.'); note.className = done.error ? 'error' : ''; say(note.textContent); } catch (e) { note.textContent = e.message; note.className = 'error'; } await draw(); };
    box.replaceChildren(...(all.waiting.length ? all.waiting.map(a => h('section', { className: 'sheet' }, h('h2', {}, `${a.tool}: ${a.kind === 'export' ? 'save files to your folder' : 'change a result'}`),
      h('p', {}, `Asked for by ${a.asked_by}, ${new Date(a.asked).toLocaleString()}`), preview(a.preview, a.kind).flat().filter(Boolean),
      h('div', { className: 'row' }, h('button', { className: 'main', type: 'button', onclick: () => answer(a, true) }, a.kind === 'export' ? 'Save these files' : 'Make this change'), h('button', { type: 'button', onclick: () => answer(a, false) }, 'Refuse'))))
      : [h('p', {}, 'Nothing is waiting. When an AI client asks to save a file or change a result, it shows up here.')]),
      all.answered.length ? h('section', { className: 'sheet' }, h('h2', {}, 'Already answered'), h('ul', {}, all.answered.map(a => h('li', {}, `${a.tool}, ${a.kind === 'export' ? 'save files' : 'change a result'}: ${a.state}${a.error ? `. ${a.error}` : ''}`)))) : '');
  }
  main.replaceChildren(h('h1', {}, 'Requests'), h('p', {}, 'AI clients can ask, but only you can say yes. Answering here is what carries the request out.'), note, box);
  await draw();
}
