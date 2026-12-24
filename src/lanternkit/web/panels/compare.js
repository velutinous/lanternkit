import { h, say, call } from '/static/app.js';

export async function show(main) {
  document.title = 'Compare models – LanternKit';
  const out = h('div'), problem = h('p', { className: 'error', role: 'alert' });
  const text = v => v === null || v === undefined ? 'Not reported' : String(v);
  const table = (caption, heads, rows) => h('div', { className: 'scroll wide' }, h('table', {}, h('caption', {}, caption),
    h('thead', {}, h('tr', {}, heads.map(x => h('th', { scope: 'col' }, x)))), h('tbody', {}, rows.map(r => h('tr', {}, r.map(c => h('td', {}, text(c))))))));
  function draw(got) {
    const effect = c => c.is_right && !c.was_right ? 'Better' : c.was_right && !c.is_right ? 'Worse' : 'Same mark';
    out.replaceChildren(h('section', { className: 'sheet result', tabIndex: -1 }, h('h2', {}, 'Result'), h('p', { className: 'doubt' }, got.source),
      table('Every model and prompt version on the same cases', ['Model', 'Prompt', 'Right', 'Failed', 'Typical seconds', 'Slow seconds', 'Tokens in', 'Tokens out', 'Cost'],
        got.table.map(t => [t.model, t.prompt, `${t.right} of ${t.cases}`, `${t.failed} of ${t.cases}`, t.p50_seconds, t.p95_seconds, t.tokens_in, t.tokens_out, t.estimated_cost])),
      got.changes.length ? table(`${got.changes.length} answers changed between prompt versions. [-removed] [+added]`, ['Model', 'Versions', 'Input', 'What changed', 'Effect'],
        got.changes.slice(0, 100).map(c => [c.model, `${c.from} to ${c.to}`, c.input, c.difference, effect(c)])) : h('p', {}, 'No answer changed between prompt versions.'),
      h('p', {}, '“Right” means the expected answer appears in the reply. Typical is the middle run (p50) and slow is the 95th percentile. Cost uses only prices you enter. Nothing is guessed from a price list.'),
      h('h3', {}, 'Download'), h('div', { className: 'row' }, got.files.map(f => h('a', { className: 'button', href: `/compared/${got.id}/${f}?download` }, f)))));
    out.firstChild.focus();
    say(`${got.table.length} model and prompt pairs compared.`);
  }
  const guard = async work => { problem.textContent = ''; try { draw(await work()); } catch (error) { problem.textContent = error.message; } };
  const pick = h('input', { type: 'file', id: 'recorded', accept: '.csv', onchange: () => pick.files[0] && guard(() => call('/api/compare/recorded', pick.files[0], true)) });
  main.replaceChildren(h('h1', {}, 'Compare models and prompts'),
    h('p', {}, 'See how each model and prompt version did on the same cases: how many it got right, how long it took, how many tokens it used and which answers changed.'),
    h('section', { className: 'sheet' }, h('h2', {}, 'Score recorded answers'),
      h('div', { className: 'row' }, h('button', { type: 'button', className: 'main', onclick: () => guard(() => call('/api/compare/sample', {})) }, 'Try the made-up example')),
      h('div', { className: 'row' }, h('label', { htmlFor: 'recorded' }, 'or score your own recorded answers (CSV)'), pick),
      h('p', {}, 'The file needs these columns: model, prompt, input, expected, output, seconds. tokens_in, tokens_out and error are optional.'), problem),
    out,
    h('section', { className: 'sheet limits' }, h('h2', {}, 'Asking models live'),
      h('p', {}, 'This page never calls a model. To ask your own models the same cases, use the terminal, where the limits on requests, time and spend are checked before the first call:'),
      h('pre', { tabIndex: 0 }, 'lanternkit compare --cases cases.csv --prompts prompts/ --model ollama:your-model --out comparison'),
      h('p', {}, 'Spending on hosted models is off unless you set a limit and enter prices yourself.')));
}
