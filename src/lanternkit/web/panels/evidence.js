import { h, say, call } from '/static/app.js';

export async function show(main) {
  document.title = 'Evidence search – LanternKit';
  const list = h('div'), found = h('div', { 'aria-live': 'polite' }), problem = h('p', { className: 'error', role: 'alert' }), ideas = h('p', {});
  const ask = h('input', { type: 'search', id: 'question', autocomplete: 'off' });
  const guard = async work => { problem.textContent = ''; try { await work(); } catch (error) { problem.textContent = error.message; } };

  function files(state) {
    const n = state.files.length, c = state.last;
    list.replaceChildren(n ? h('ul', {}, state.files.map(name => h('li', {}, name, ' ', h('button', { type: 'button', className: 'small', 'aria-label': `Remove ${name}`, onclick: () => guard(async () => {
      files(await call('/api/evidence/remove', { name })); say(`${name} removed. It can no longer be found.`); if (ask.value.trim()) await search();
    }) }, 'Remove')))) : h('p', {}, 'No files yet. Load the made-up handbook or add your own.'),
      n ? h('p', {}, `${n} ${n === 1 ? 'file' : 'files'}, ${state.pieces} passages. Last update: ${c.added} added, ${c.changed} changed, ${c.removed} removed, ${c.unchanged} unchanged.`) : null);
    if (state.try) ideas.replaceChildren('Try: ', ...state.try.flatMap(q => [h('button', { type: 'button', className: 'small', onclick: () => { ask.value = q; search(); } }, q), ' ']));
  }
  async function search() {
    await guard(async () => {
      const got = await call('/api/evidence/search', { question: ask.value });
      found.replaceChildren(h('h2', {}, got.answered ? 'Best matches' : 'No answer found'), got.why ? h('p', { className: 'doubt' }, got.why) : null,
        h('ol', {}, got.results.map(r => h('li', {}, h('p', {}, `“${r.quote}”`), h('p', {}, h('b', {}, r.citation), ` · closeness ${r.closeness}`)))));
      say(got.answered ? `${got.results.length} matches. Best: ${got.results[0].citation}` : 'Nothing close enough to count as an answer.');
    });
  }
  const pick = h('input', { type: 'file', id: 'add', multiple: true, accept: '.md,.txt,.log,.rst,.csv,.pdf', onchange: () => guard(async () => {
    let state; for (const file of pick.files) state = await call(`/api/evidence/add?name=${encodeURIComponent(file.name)}`, file, true);
    if (state) { files(state); say('Added and indexed.'); } pick.value = '';
  }) });
  main.replaceChildren(h('h1', {}, 'Evidence search'),
    h('p', {}, 'Ask a question and get the exact sentences that answer it, each with its file and line, row or page. It declines when nothing is close enough. A file you remove stops being found straight away.'),
    h('section', { className: 'sheet' }, h('h2', {}, 'Files to search'),
      h('div', { className: 'row' }, h('button', { type: 'button', className: 'main', onclick: () => guard(async () => { files(await call('/api/evidence/sample', {})); say('Made-up handbook loaded.'); ask.focus(); }) }, 'Load the made-up handbook'),
        h('label', { htmlFor: 'add' }, 'or add your own'), pick),
      h('p', {}, 'Copies are kept only while the app runs. The search uses a small model on this computer and sends nothing anywhere.'), list),
    h('section', { className: 'sheet' }, h('h2', {}, 'Ask'),
      h('form', { onsubmit: e => { e.preventDefault(); search(); } }, h('div', { className: 'row' }, h('label', { htmlFor: 'question' }, 'Your question'), ask, h('button', { type: 'submit', className: 'main' }, 'Search'))),
      ideas, problem, found));
  await guard(async () => files(await call('/api/evidence')));
}
