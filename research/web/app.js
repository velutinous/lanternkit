import { findTool, groups, runTool, tools } from '../src/registry.js';
import { InputError } from '../src/lib/core.js';
import { connections, RULES } from '../src/connect.js';
import { tableCsv, toJson, toMarkdown } from '../src/lib/export.js';

// Text from inputs only ever reaches the page through textContent, attributes set by name, or .value.
function h(tag, props = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (v === null || v === undefined || v === false) continue;
    if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (k === 'value') el.value = v;
    else el.setAttribute(k, v === true ? '' : v);
  }
  for (const c of kids.flat(Infinity)) if (c !== null && c !== undefined && c !== false) el.append(c);
  return el;
}
const $ = (id) => document.getElementById(id);
const main = $('main');
const LEVEL = { flag: 'Check', unsure: 'Can’t tell', ok: 'Fine', info: 'Note' };
const kept = new Map(); // what was typed for each tool, for as long as the page stays open
let query = '';
let live = null; // local server details, when the page is served by `osint-desk serve`

function route() {
  let key = '';
  try { key = decodeURIComponent(location.hash.slice(1)); } catch { key = '?'; }
  if (key === 'main') { main.focus(); return; }
  const tool = key ? findTool(key) : null;
  window.scrollTo(0, 0);
  if (key === 'connect') { showConnect(); return; }
  if (tool) showTool(tool); else showHome(key);
}

const runs = []; // results produced since the page opened, newest first
const worst = (r) => ['flag', 'unsure', 'ok'].find((l) => r.findings.some((f) => f.level === l)) ?? 'info';
const lastRun = (id) => runs.find((r) => r.id === id);
let group = '';

function drawRail(active) {
  const link = (href, text, id) => { const run = id && lastRun(id); return h('a', { href, 'aria-current': active === (id ?? href) ? 'page' : null }, text, run ? h('span', { class: 'dot ' + run.level, title: 'Run this session' }) : null); };
  $('nav').replaceChildren(h('ul', {}, h('li', {}, link('#', 'Overview')), h('li', {}, link('#connect', 'Connect an AI agent'))),
    ...groups.map((g) => h('section', {}, h('h2', {}, g), h('ul', {}, tools.filter((t) => t.group === g).map((t) => h('li', {}, link('#' + t.id, t.name, t.id)))))));
  $('rail').classList.remove('shown');
  $('menu').setAttribute('aria-expanded', 'false');
}

function showHome(unknown) {
  document.title = 'OSINT Desk: tools for checking public sources';
  $('where').textContent = '';
  drawRail('#');
  const box = h('input', { id: 'search', type: 'search', autocomplete: 'off', spellcheck: 'false', value: query, oninput: (e) => { query = e.target.value; fill(); } });
  const found = h('p', { class: 'found', role: 'status' });
  const index = h('div', {});
  const chips = h('div', { class: 'chips', role: 'group', 'aria-label': 'Show one group' });
  const fill = () => {
    const terms = query.toLowerCase().split(/\s+/).filter(Boolean);
    const hits = tools.filter((t) => { const all = `${t.n} ${t.name} ${t.question} ${t.explain} ${t.group}`.toLowerCase(); return (!group || t.group === group) && terms.every((x) => all.includes(x)); });
    chips.replaceChildren(...['', ...groups].map((g) => h('button', { class: 'chip', type: 'button', 'aria-pressed': String(group === g), onclick: () => { group = g; fill(); } }, g || 'All groups')));
    found.textContent = terms.length || group ? `${hits.length} of ${tools.length} tools` : '';
    index.className = hits.length ? 'index' : 'none';
    index.replaceChildren(...(hits.length ? groups.filter((g) => hits.some((t) => t.group === g)).map((g) => h('section', {}, h('h2', {}, g), h('ul', {}, hits.filter((t) => t.group === g).map((t) => {
      const run = lastRun(t.id);
      return h('li', {}, h('a', { href: '#' + t.id }, h('span', { class: 'no' }, `No. ${t.n}`), h('b', {}, t.name), h('span', { class: 'q' }, t.question), run ? h('span', { class: 'ran' }, h('span', { class: 'dot ' + run.level }), h('span', {}, run.headline)) : null));
    })))) : [h('p', {}, `No tool matches “${query}”${group ? ' in this group' : ''}. Try one word, such as date, licence or percent.`)]));
  };
  // The panel beside the heading is a real run of Quote context on its own example, not a picture of one.
  const demo = runTool('quote-context', findTool('quote-context').examples[0].values);
  const passage = demo.blocks.find((b) => b.type === 'passage');
  const mark = (x) => (x.mark === 'warn' ? h('mark', {}, x.text) : x.mark === 'quote' ? h('span', { class: 'q' }, x.text) : x.text);
  const tried = new Set(runs.map((r) => r.id)).size;
  const toCheck = [...new Map(runs.map((r) => [r.id, r]).reverse()).values()].reduce((n, r) => n + r.flags, 0);
  main.replaceChildren(h('div', { class: 'wrap' },
    h('div', { class: 'lead' }, h('div', {},
      h('h1', { tabindex: '-1' }, 'Tools for checking public sources'),
      h('p', { class: 'sub' }, 'Thirty small tools for reporting, public records and research files. Each opens with an example you can edit and run. Results point back to the lines they came from.'),
      unknown ? h('p', { role: 'alert', class: 'err' }, `There is no tool at “${unknown}”. All thirty are listed below.`) : null),
    h('a', { class: 'card live', href: '#quote-context' },
      h('span', { class: 'said' }, `“${demo.inputs.quote}”`),
      h('span', { class: 'passage' }, passage.segments.map(mark)),
      h('span', { class: 'verdict' }, h('span', { class: 'lv' }, LEVEL.flag), h('span', {}, demo.headline)),
      h('span', { class: 'try' }, 'Open Quote context with this example'))),
    h('div', { class: 'session' },
      h('section', { class: 'card' }, h('h2', {}, 'This session'), h('dl', { class: 'figures' },
        h('div', {}, h('dt', {}, 'Checks run'), h('dd', {}, String(runs.length))),
        h('div', {}, h('dt', {}, 'Tools tried, of 30'), h('dd', {}, String(tried))),
        h('div', {}, h('dt', {}, 'Findings to check'), h('dd', {}, String(toCheck))))),
      h('section', { class: 'card' }, h('h2', {}, 'Latest results'), runs.length
        ? h('ul', { class: 'recent' }, runs.slice(0, 4).map((r) => h('li', {}, h('a', { href: '#' + r.id }, h('span', { class: 'dot ' + r.level }), h('b', {}, r.name), h('span', {}, r.headline)))))
        : h('p', { class: 'quietnote' }, 'Nothing run yet. Results appear here as you work, and are cleared when you close the page.'))),
    h('div', { class: 'finder' }, h('label', { for: 'search' }, 'Find a tool'), h('div', { class: 'search' }, box), chips, found),
    index,
    h('p', { class: 'after' }, h('a', { href: '#connect' }, 'Connect an AI agent'), ' to let it run these checks for you.'), h('p', { class: 'help' }, 'Numbers here run from 21 to 50. Tools 1 to 20 are the LanternKit applications, which are built and shown separately.')));
  fill();
}

let folder = '';
function copyButton(text, say) {
  return h('button', { class: 'btn', type: 'button', onclick: async () => {
    try { await navigator.clipboard.writeText(text()); say.textContent = 'Copied.'; } catch { say.textContent = 'Copying was blocked. Select the text and copy it.'; }
  } }, 'Copy');
}
function showConnect() {
  document.title = 'Connect an AI agent | OSINT Desk';
  $('where').textContent = '';
  drawRail('#connect');
  const list = h('div', {});
  const fill = () => list.replaceChildren(...connections(folder.trim() || '/path/to/research').map((c) => {
    const say = h('span', { class: 'say', role: 'status' });
    return h('section', { class: 'block', id: 'connect-' + c.id }, h('h2', {}, c.name), h('p', {}, c.where), h('pre', { class: 'cmd', tabindex: '0' }, c.text), h('p', { class: 'row' }, copyButton(() => c.text, say), say));
  }));
  main.replaceChildren(h('div', { class: 'wrap connect' },
    h('div', { class: 'intro' }, h('a', { class: 'back', href: '#' }, 'All tools'), h('h1', { tabindex: '-1' }, 'Connect an AI agent'),
      h('p', { class: 'ask' }, 'Let your own AI agent run these checks while it researches.'),
      h('p', {}, 'The demos need none of this. To connect an agent, download the source folder, install Node 20 or later, and copy one of the settings below into your AI client. The agent then sees the 30 tools, plus a tool finder that tells it which one fits.')),
    h('div', { class: 'field' }, h('label', { for: 'folder' }, 'Where you saved the research folder'), h('p', { class: 'help', id: 'folder-help' }, 'The settings below update as you type. This stays on the page.'),
      h('input', { id: 'folder', type: 'text', autocomplete: 'off', spellcheck: 'false', placeholder: '/path/to/research', 'aria-describedby': 'folder-help', value: folder, oninput: (e) => { folder = e.target.value; fill(); } })),
    list,
    h('div', { class: 'limits' }, h('h2', {}, 'What a connected agent can and can’t do'), h('ul', {}, RULES.map((r) => h('li', {}, r)))),
    h('p', {}, 'To check the connection, ask your agent: “Use OSINT Desk to find a tool for checking a quotation, then run its example.”')));
  fill();
  main.querySelector('h1').focus({ preventScroll: true });
}

function showTool(tool) {
  document.title = `${tool.name} | OSINT Desk`;
  $('where').textContent = tool.group;
  drawRail(tool.id);
  const st = kept.get(tool.id) ?? { ex: 0, values: { ...tool.examples[0].values }, result: null };
  kept.set(tool.id, st);
  const fields = {};
  const result = h('section', { class: 'result', 'aria-label': 'Result' });
  const i = tools.indexOf(tool);

  const load = (n) => { st.ex = n; st.values = { ...tool.examples[n].values }; st.result = null; for (const f of Object.values(fields)) f.set(st.values[f.key] ?? ''); radios.forEach((r, k) => { r.checked = k === n; }); clearErrors(); renderResult(); };
  const radios = tool.examples.map((e, n) => h('input', { type: 'radio', name: 'example', id: `ex-${n}`, checked: st.ex === n, onchange: () => load(n) }));
  const clearErrors = () => { for (const f of Object.values(fields)) f.error(null); };
  const changed = (key) => {
    fields[key].error(null);
    if (!st.result) return;
    result.querySelector('.stale').hidden = tool.inputs.every((x) => st.values[x.key] === st.result.inputs[x.key]);
    for (const b of result.querySelectorAll('.refs button')) b.disabled = st.values[b.dataset.input] !== st.result.inputs[b.dataset.input];
  };
  for (const def of tool.inputs) fields[def.key] = makeField(def, st, changed);

  const run = () => {
    clearErrors();
    try { st.result = runTool(tool.id, st.values); } catch (e) {
      if (!(e instanceof InputError)) throw e;
      st.result = null;
      renderResult(e);
      const f = fields[e.input];
      if (f) { f.error(e.message); if (e.start !== null) f.mark(e.start, e.end); f.box.scrollIntoView({ block: 'center' }); f.input.focus({ preventScroll: true }); }
      return;
    }
    const level = worst(st.result);
    runs.unshift({ id: tool.id, name: tool.name, headline: st.result.headline, level, flags: st.result.findings.filter((f) => f.level === 'flag').length });
    drawRail(tool.id);
    renderResult();
    const head = result.querySelector('h2');
    head.focus({ preventScroll: true });
    const top = result.getBoundingClientRect().top;
    if (top > innerHeight * 0.4 || top < 0) result.scrollIntoView({ block: 'start' });
  };
  const goTo = (r) => { const f = fields[r.input]; f.mark(r.start, r.end); };

  function renderResult(err) {
    if (err) { result.replaceChildren(h('div', { class: 'empty', role: 'alert' }, h('p', { class: 'err' }, err.message), h('p', {}, 'Correct this and run it again.'))); return; }
    if (!st.result) { result.replaceChildren(h('div', { class: 'empty' }, h('p', {}, 'Press Run to see the result here. Change anything in the example first, or replace it with your own material.'))); return; }
    const r = st.result;
    const refs = (list, max = 4) => { if (!list?.length) return null; const box = h('span', { class: 'refs' }); const add = (xs) => xs.map((x) => (x.start === null ? h('span', {}, x.label + ' ') : h('button', { type: 'button', 'data-input': x.input, 'aria-label': `Show ${x.label} in ${tool.inputs.find((d) => d.key === x.input).label}`, onclick: () => goTo(x) }, x.label))); box.append(...add(list.slice(0, max))); if (list.length > max) box.append(h('button', { type: 'button', 'data-input': list[0].input, onclick: (e) => e.target.replaceWith(...add(list.slice(max))) }, `${list.length - max} more`)); return box; };
    const finds = h('ul', { class: 'finds' }, paged(r.findings, 60, (f) => h('li', { class: f.level }, h('span', { class: 'lv' }, LEVEL[f.level]), h('div', {}, h('p', {}, f.text), refs(f.refs))), 'li'));
    const levels = Object.keys(LEVEL).filter((l) => r.findings.some((f) => f.level === l));
    const tally = levels.length > 1 ? h('div', { class: 'tally', role: 'group', 'aria-label': 'Show one kind of finding' }, levels.map((l) => h('button', { type: 'button', class: l, 'aria-pressed': 'false', onclick: (e) => {
      const b = e.currentTarget;
      const on = b.getAttribute('aria-pressed') !== 'true';
      for (const x of tally.children) x.setAttribute('aria-pressed', String(on && x === b));
      if (on) finds.dataset.only = l; else delete finds.dataset.only;
    } }, h('b', {}, String(r.findings.filter((f) => f.level === l).length)), h('span', {}, LEVEL[l])))) : null;
    result.replaceChildren(
      h('p', { class: 'stale', hidden: true, role: 'status' }, 'You’ve changed the input since this result. Run it again to update.'),
      h('h2', { class: 'head', tabindex: '-1' }, r.headline),
      tally,
      finds,
      ...r.blocks.map((b) => renderBlock(b, refs, st)),
      h('div', { class: 'limits' }, h('h3', {}, 'What this can’t tell you'), h('ul', {}, r.caveats.map((c) => h('li', {}, c)))),
      exportBox(tool, st));
  }

  main.replaceChildren(h('div', { class: 'wrap' },
    h('div', { class: 'intro' }, h('a', { class: 'back', href: '#' }, 'All tools'), h('h1', { tabindex: '-1' }, tool.name), h('p', { class: 'ask' }, tool.question), h('p', {}, tool.explain)),
    h('div', { class: 'desk' },
      h('form', { class: 'inputs', novalidate: true, 'aria-label': 'Input', onsubmit: (e) => { e.preventDefault(); run(); } },
        h('fieldset', { class: 'examples' }, h('legend', {}, 'Start from an example'), tool.examples.map((e, n) => h('label', { for: `ex-${n}` }, radios[n], h('span', {}, e.name)))),
        Object.values(fields).map((f) => f.box),
        h('div', { class: 'go' }, h('button', { class: 'btn main', type: 'submit', id: 'run' }, 'Run'), h('button', { class: 'btn', type: 'button', id: 'reset', onclick: () => load(st.ex) }, 'Reset example'))),
      result),
    advanced(tool, st, () => fields),
    h('nav', { class: 'more', 'aria-label': 'Other tools' }, i > 0 ? h('a', { href: '#' + tools[i - 1].id }, `Previous: ${tools[i - 1].name}`) : h('span'), i < tools.length - 1 ? h('a', { href: '#' + tools[i + 1].id }, `Next: ${tools[i + 1].name}`) : h('span'))));
  renderResult();
  main.querySelector('h1').focus({ preventScroll: true });
}

/** Shows long lists a page at a time, so a big file doesn't freeze a phone. */
function paged(items, size, draw, wrap) {
  if (items.length <= size) return items.map(draw);
  const cols = 20;
  const btn = h('button', { class: 'btn', type: 'button' }, `Show ${items.length - size} more`);
  const holder = wrap === 'tr' ? h('tr', {}, h('td', { colspan: cols }, btn)) : h('li', {}, btn);
  btn.addEventListener('click', () => holder.replaceWith(...items.slice(size).map(draw)));
  return [...items.slice(0, size).map(draw), holder];
}

function makeField(def, st, changed) {
  const id = 'in-' + def.key;
  const help = def.help ? h('p', { class: 'help', id: id + '-help' }, def.columns && /^[a-z]+( \([^)]*\))?,/.test(def.help) ? `Columns: ${def.help}` : def.help) : null;
  const err = h('p', { class: 'err', id: id + '-err', hidden: true });
  const described = [help && help.id, err.id].filter(Boolean).join(' ');
  const value = st.values[def.key] ?? '';
  const long = ['table', 'lines', 'prose'].includes(def.kind);
  const update = (v) => { st.values[def.key] = v; changed(def.key); };
  let input;
  let paint = () => {};
  let mark = () => {};
  let body;
  const label = h('label', { for: id }, def.label, def.optional ? ' (optional)' : '');
  if (def.kind === 'choice') {
    input = h('select', { id, 'aria-describedby': described, onchange: (e) => update(e.target.value) }, def.options.map((o) => h('option', { value: o.value }, o.label)));
    input.value = value;
    body = [label, help, input];
  } else if (!long) {
    input = h('input', { id, type: 'text', class: def.kind === 'number' ? 'num' : null, inputmode: def.kind === 'number' ? 'decimal' : null, autocomplete: 'off', 'aria-describedby': described, value, oninput: (e) => update(e.target.value) });
    body = [label, help, input];
  } else {
    const rows = def.kind !== 'prose';
    const under = h('div', { class: 'under', 'aria-hidden': 'true' });
    const nums = h('pre');
    input = h('textarea', { id, spellcheck: rows ? 'false' : null, wrap: rows ? 'off' : null, autocapitalize: 'off', autocomplete: 'off', 'aria-describedby': described, rows: rows ? Math.min(12, Math.max(4, value.split('\n').length + 1)) : def.rows ?? 5, value });
    const paper = h('div', { class: 'paper' + (rows ? ' rows' : '') }, under, rows ? h('div', { class: 'lines', 'aria-hidden': 'true' }, nums) : null, input);
    const sync = () => { under.scrollTop = input.scrollTop; under.scrollLeft = input.scrollLeft; nums.style.transform = `translateY(${-input.scrollTop}px)`; };
    paint = () => { if (rows) nums.textContent = Array.from({ length: input.value.split('\n').length }, (_, k) => k + 1).join('\n'); under.replaceChildren(); sync(); };
    mark = (s, e) => {
      const m = h('mark', {}, input.value.slice(s, e) || ' ');
      under.replaceChildren(input.value.slice(0, s), m, input.value.slice(e) + '\n');
      input.scrollTop = Math.max(0, m.offsetTop - input.clientHeight / 2 + 12);
      input.scrollLeft = Math.max(0, m.offsetLeft - 80);
      sync();
      const box = paper.getBoundingClientRect();
      if (box.top < 0 || box.bottom > innerHeight) paper.scrollIntoView({ block: 'center' });
    };
    input.addEventListener('scroll', sync);
    input.addEventListener('input', () => { paint(); update(input.value); });
    const file = h('input', { type: 'file', class: 'sr', accept: '.csv,.tsv,.txt,.json,.md,text/*', 'aria-label': `Open a file for ${def.label}`, onchange: async (e) => {
      const f = e.target.files[0];
      e.target.value = '';
      if (!f) return;
      if (f.size > 4_000_000) { error('That file is over 4 MB. Split it into smaller files.'); return; }
      let text;
      try { text = new TextDecoder('utf-8', { fatal: true }).decode(await f.arrayBuffer()); } catch { error('That file isn’t UTF-8 text. Save it as CSV (UTF-8) or plain text and open it again.'); return; }
      input.value = text; paint(); update(input.value);
    } });
    body = [h('div', { class: 'labelrow' }, label, h('label', { class: 'open' }, 'Open a file', file)), help, paper];
    paint();
  }
  const box = h('div', { class: 'field' }, body, err);
  function error(m) { err.textContent = m ?? ''; err.hidden = !m; box.classList.toggle('bad', !!m); if (m) input.setAttribute('aria-invalid', 'true'); else input.removeAttribute('aria-invalid'); }
  return { key: def.key, box, input, error, mark: (s, e) => mark(s, e), set: (v) => { input.value = v; paint(); } };
}

function renderBlock(b, refs, st) {
  const box = h('div', { class: 'block' }, h('h3', {}, b.title));
  if (b.type === 'table') {
    if (!b.rows.length) { box.append(h('p', {}, b.empty ?? 'None.')); return box; }
    const hasRefs = b.rows.some((r) => r._refs?.length);
    const draw = (r) => h('tr', { class: r._total ? 'total' : null }, b.columns.map((c, k) => {
      const v = r[c.key];
      const o = v && typeof v === 'object' ? v : { v };
      return h('td', { 'data-l': c.label, class: [c.type === 'num' ? 'n' : c.type === 'code' ? 'code' : '', k === b.columns.length - 1 && r._level ? 'l-' + r._level : ''].join(' ').trim() || null }, o.v === '' || o.v === null || o.v === undefined ? null : [h('span', { class: o.mark ?? null }, String(o.v)), refs(o.refs, 3)]);
    }), hasRefs ? h('td', { 'data-l': 'Input' }, refs(r._refs, 3)) : null);
    box.append(h('div', { class: 'scroll' }, h('table', { class: 'stack' }, h('thead', {}, h('tr', {}, b.columns.map((c) => h('th', { scope: 'col', class: c.type === 'num' ? 'n' : null }, c.label)), hasRefs ? h('th', { scope: 'col' }, 'Input') : null)), h('tbody', {}, paged(b.rows, 100, draw, 'tr')))));
  } else if (b.type === 'bars') {
    const max = Math.max(b.mark ?? 0, ...b.items.map((x) => x.value), 1e-12);
    box.append(h('div', { class: 'bars' }, b.items.map((x) => {
      const fill = h('span', { class: 'fill' });
      fill.style.width = `${(x.value / max) * 100}%`;
      const limit = b.mark ? h('span', { class: 'limit' }) : null;
      if (limit) limit.style.left = `${(b.mark / max) * 100}%`;
      return h('div', { class: 'bar' + (x.level ? ' l-' + x.level : '') }, h('span', { class: 't' }, x.label), h('span', { class: 'rail' }, fill, limit), h('span', { class: 'v' }, x.text));
    })));
    if (b.markLabel) box.append(h('p', { class: 'key' }, `Dashed line: ${b.markLabel.toLowerCase()}.`));
  } else if (b.type === 'strip') {
    const xs = b.points.map((p) => p.value);
    const [lo, hi] = [Math.min(...xs), Math.max(...xs)];
    const at = (el, v) => { const p = hi === lo ? 50 : ((v - lo) / (hi - lo)) * 100; if (p > 60 && el.className) { el.classList.add('flip'); el.style.right = `${100 - p}%`; } else el.style.left = `${p}%`; return el; };
    const dot = (p) => { const i = h('i', { title: `${p.label}: ${p.text}` }); if (p.odd) i.classList.add('odd'); i.style.left = `${hi === lo ? 50 : ((p.value - lo) / (hi - lo)) * 100}%`; return i; };
    box.append(h('div', { class: 'strip', role: 'img', 'aria-label': `${b.points.length} values from ${lo} to ${hi}. ${b.lines.map((l) => `${l.label} ${l.text}`).join(', ')}. Marked: ${b.points.filter((p) => p.odd).map((p) => `${p.label} ${p.text}`).join(', ') || 'none'}.` },
      h('span', { class: 'axis' }), b.lines.map((l, k) => at(h('span', { class: k ? 'down' : 'up' }, `${l.label} ${l.text}`), l.value)), b.points.slice(0, 1000).map(dot)),
      h('p', { class: 'key' }, 'Each dot is one value. Larger red dots are the marked ones.'));
  } else if (b.type === 'passage') {
    const tag = (mark, text) => (mark === 'add' ? h('ins', {}, text) : mark === 'del' ? h('del', {}, text) : mark === 'warn' ? h('mark', {}, text) : mark === 'quote' ? h('span', { class: 'q' }, text) : mark === 'moved' ? h('span', { class: 'mv' }, text) : text);
    box.append(h('p', { class: 'passage' }, b.segments.map((s) => tag(s.mark, s.text))));
    if (b.legend) box.append(h('p', { class: 'key' }, Object.entries(b.legend).map(([k, v]) => h('span', {}, tag(k, v)))));
  } else if (b.type === 'document') {
    const area = h('textarea', { class: 'docedit', id: 'document', 'aria-label': 'Report text, editable', value: st.document ?? b.text, oninput: (e) => { st.document = e.target.value; } });
    if (st.documentFor !== st.result) { st.document = b.text; st.documentFor = st.result; area.value = b.text; }
    box.append(h('p', { class: 'help' }, 'This is Markdown. Your edits here are kept in the export. Running the tool again starts a new draft.'), area);
  }
  return box;
}

function exportBox(tool, st) {
  const r = st.result;
  const doc = r.blocks.find((b) => b.type === 'document');
  const options = [
    ...(doc ? [{ label: 'The report you edited (Markdown)', name: 'report.md', type: 'text/markdown', make: () => st.document }] : []),
    { label: 'Everything, with inputs (JSON)', name: 'result.json', type: 'application/json', make: () => toJson(r) },
    { label: 'Readable summary (Markdown)', name: 'summary.md', type: 'text/markdown', make: () => toMarkdown(r) },
    ...r.blocks.filter((b) => b.type === 'table' && b.rows.length).map((b) => ({ label: `Table: ${b.title} (CSV)`, name: b.title.toLowerCase().replace(/[^a-z0-9]+/g, '-').slice(0, 40).replace(/^-|-$/g, '') + '.csv', type: 'text/csv', make: () => '\uFEFF' + tableCsv(b) })),
  ];
  const pick = h('select', { id: 'export-format' }, options.map((o, k) => h('option', { value: String(k) }, o.label)));
  const say = h('p', { class: 'say', role: 'status' });
  const file = () => { const o = options[+pick.value]; return { ...o, text: o.make(), name: `${tool.id}-${o.name}` }; };
  return h('div', { class: 'export' }, h('label', { for: 'export-format' }, 'Export this result'), h('div', { class: 'row' }, pick,
    h('button', { class: 'btn', type: 'button', id: 'download', onclick: () => {
      const f = file();
      const url = URL.createObjectURL(new Blob([f.text], { type: f.type + ';charset=utf-8' }));
      const a = h('a', { href: url, download: f.name });
      document.body.append(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 10000);
      say.textContent = `Saving ${f.name}. If nothing appears, use Copy.`;
    } }, 'Download'),
    h('button', { class: 'btn', type: 'button', id: 'copy', onclick: async () => {
      const text = file().text.replace(/^\uFEFF/, '');
      try { await navigator.clipboard.writeText(text); say.textContent = 'Copied.'; } catch { const t = h('textarea', { class: 'copybox', readonly: true, 'aria-label': 'Export text', value: text }); say.replaceChildren('Copying was blocked. Select the text below and copy it.', t); t.select(); }
    } }, 'Copy')), say);
}

/** Command line, API and local model use. Kept apart from the demo, which needs none of it. */
function advanced(tool, st, fields) {
  const long = tool.inputs.filter((i) => ['table', 'lines', 'prose'].includes(i.kind));
  const flags = tool.inputs.map((i) => (long.includes(i) ? `--${i.key} ${i.key}.${i.kind === 'table' ? 'csv' : 'txt'}` : `--${i.key} "${(st.values[i.key] ?? '').replace(/["\\$`]/g, '')}"`)).join(' ');
  const box = h('details', {}, h('summary', {}, 'Command line, API and local AI (optional)'),
    h('p', {}, 'The demo above needs none of this. With the source folder and Node 20 or later, the same tool runs from a terminal:'),
    h('pre', { class: 'cmd' }, `node bin/osint-desk.mjs demo ${tool.id}\nnode bin/osint-desk.mjs run ${tool.id} ${flags}`),
    h('p', {}, `The local API answers at POST /api/run/${tool.id}, and AI agents can call the tool over MCP. `, h('a', { href: '#connect' }, 'Connect an AI agent')));
  if (tool.semantic) {
    const area = h('div');
    box.append(h('p', {}, 'This tool compares wording. A small language model on your own computer can also compare meaning, which catches paraphrases. It is a separate download and never runs in this page.'), h('pre', { class: 'cmd' }, `node bin/osint-desk.mjs model fetch\nnode bin/osint-desk.mjs meaning --passages ${tool.semantic.input}.csv`), area);
    if (live?.model?.ready) {
      const btn = h('button', { class: 'btn', type: 'button', id: 'meaning', onclick: async () => {
        btn.disabled = true; out.textContent = 'Comparing on this computer…';
        try {
          const res = await fetch('/api/meaning', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ passages: st.values[tool.semantic.input] }) });
          const r = await res.json();
          if (!res.ok) throw new Error(r.error);
          const show = (list) => list?.length && h('span', { class: 'refs' }, list.map((x) => h('button', { type: 'button', onclick: () => fields()[tool.semantic.input].mark(x.start, x.end) }, x.label)));
          out.replaceChildren(h('p', { class: 'ask' }, r.headline), ...r.blocks.map((b) => renderBlock(b, show, st)), h('ul', { class: 'limits' }, r.caveats.map((c) => h('li', {}, c))));
        } catch (e) { out.replaceChildren(h('p', { class: 'err' }, e.message)); }
        btn.disabled = false;
      } }, 'Compare by meaning');
      const out = h('div', { role: 'status' });
      area.append(btn, out);
    }
  }
  return box;
}

addEventListener('hashchange', route);
$('home-link').addEventListener('click', () => { query = ''; group = ''; if (!location.hash) route(); });
$('menu').addEventListener('click', () => { const open = $('rail').classList.toggle('shown'); $('menu').setAttribute('aria-expanded', String(open)); if (open) $('nav').querySelector('a').focus(); });
addEventListener('keydown', (e) => { if (e.key === 'Escape' && $('rail').classList.contains('shown')) { $('rail').classList.remove('shown'); $('menu').setAttribute('aria-expanded', 'false'); $('menu').focus(); } });
const THEMES = ['auto', 'light', 'dark'];
$('theme').addEventListener('click', (e) => { const next = THEMES[(THEMES.indexOf(document.documentElement.dataset.theme ?? 'auto') + 1) % 3]; if (next === 'auto') delete document.documentElement.dataset.theme; else document.documentElement.dataset.theme = next; e.currentTarget.textContent = `Theme: ${next}`; });
route();
if (/^(127\.0\.0\.1|localhost)$/.test(location.hostname)) fetch('/api/status').then((r) => (r.ok ? r.json() : null)).then((s) => { if (s?.app === 'osint-desk') { live = s; if (findTool(location.hash.slice(1))?.semantic) route(); } }).catch(() => {});
