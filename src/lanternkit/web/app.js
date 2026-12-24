const main = document.querySelector('#main'), live = document.querySelector('#live');

export function h(tag, props = {}, ...kids) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value === null || value === undefined || value === false) continue;
    if (key.startsWith('on')) node.addEventListener(key.slice(2), value);
    else if (key in node && key !== 'list') node[key] = value;
    else node.setAttribute(key, value === true ? '' : value);
  }
  node.append(...kids.flat().filter(k => k !== null && k !== undefined && k !== false));
  return node;
}
export { call };
export const say = text => { live.textContent = ''; setTimeout(() => { live.textContent = text; }, 30); };

async function call(path, body, raw) {
  let reply;
  try {
    reply = await fetch(path, body === undefined ? {} : { method: 'POST', body: raw ? body : JSON.stringify(body) });
  } catch { throw new Error("The app has stopped. Start it again with: lanternkit serve"); }
  const data = await reply.json();
  if (!reply.ok) throw new Error(data.error);
  return data;
}
const fill = (node, ...kids) => node.replaceChildren(...kids.filter(Boolean));
const pause = ms => new Promise(done => setTimeout(done, ms));

async function follow(job, box) {
  const bar = h('progress', { max: 1, value: 0, 'aria-label': 'Progress' }), note = h('p', {}, 'Starting');
  const stop = h('button', { type: 'button', onclick: async () => { stop.disabled = true; note.textContent = 'Stopping'; await call(`/api/job/${job}/cancel`, {}); } }, 'Cancel');
  box.replaceChildren(h('div', { className: 'sheet' }, note, bar, h('div', { className: 'row' }, stop)));
  stop.focus();
  for (;;) {
    const now = await call(`/api/job/${job}`);
    if (now.state === 'done') return now;
    if (now.state === 'failed') throw new Error(now.error);
    if (now.state === 'cancelled') throw new Error('Cancelled. Your original files were not changed.');
    bar.value = now.fraction;
    if (!stop.disabled) note.textContent = now.message;
    await pause(350);
  }
}

function downloads(result, base) {
  const links = h('div', { className: 'row' }, result.files.map(f => h('a', { className: 'button', href: `${base}/${f}?download` }, f)));
  if (!result.warning) return [h('h3', {}, 'Download'), links];
  links.hidden = true;
  const tick = h('input', { type: 'checkbox', id: `ok-${base}`, onchange: () => { links.hidden = !tick.checked; say(tick.checked ? 'Downloads shown' : 'Downloads hidden'); } });
  return [h('h3', {}, 'Check before you download'), h('div', { className: 'doubt' }, h('p', {}, result.warning),
    h('p', {}, tick, h('label', { htmlFor: tick.id }, ' I’ve checked the finished file myself'))), links];
}

function resultView(result, base, label) {
  return h('section', { className: 'sheet result', 'aria-label': label }, h('h2', {}, label),
    h('p', { className: 'headline' }, result.headline),
    h('dl', {}, result.facts.map(([k, v]) => h('div', {}, h('dt', {}, k), h('dd', {}, v)))),
    result.uncertain.length ? h('div', { className: 'doubt' }, h('h3', {}, 'Needs a person to check'),
      h('ul', {}, result.uncertain.slice(0, 8).map(u => h('li', {}, u)),
        result.uncertain.length > 8 ? h('li', {}, `${result.uncertain.length - 8} more in the report`) : null)) : null,
    h('iframe', { src: `${base}/${result.view}`, title: `${label}: full report` }),
    downloads(result, base));
}

function optionFields(tool, prefix, given) {
  const fields = {}, rows = [];
  for (const option of tool.options) {
    const id = `${prefix}-${option.key}`, value = given[option.key] ?? option.default;
    const field = option.kind === 'bool' ? h('input', { type: 'checkbox', id, checked: value })
      : option.kind === 'select' ? h('select', { id }, option.choices.map(c => h('option', { selected: c === value }, c)))
      : h('input', { type: option.kind === 'number' ? 'number' : 'text', step: 'any', id, value });
    fields[option.key] = () => option.kind === 'bool' ? field.checked : field.value;
    rows.push(h('div', { className: 'row' }, option.kind === 'bool' ? [field, h('label', { htmlFor: id }, option.label)] : [h('label', { htmlFor: id }, option.label), field], option.help ? h('span', {}, option.help) : null));
  }
  return { rows, read: () => Object.fromEntries(Object.entries(fields).map(([k, f]) => [k, f()])) };
}

// The demo runs the real tool on made-up files. Text files can be edited; pictures and recordings can be swapped.
function demoView(tool, work, clear) {
  const files = h('div', { className: 'files' }), about = h('p', {}), extra = h('div'), problem = h('p', { className: 'error', role: 'alert' });
  let current = tool.cases[0], loaded = null, editors = [], settings = null;
  const prepare = async () => { const job = (await call(`/api/new/${tool.slug}`, {})).id; return { job, files: (await call(`/api/job/${job}/case`, { case: current.key })).files }; };
  const load = async () => {
    problem.textContent = ''; about.textContent = current.about; run.disabled = true;
    try {
      loaded = await prepare(); editors = [];
      const names = Object.fromEntries(tool.inputs.map(i => [i.key, i.label]));
      files.replaceChildren(...loaded.files.map((f, i) => {
        const url = `/inputs/${loaded.job}/${f.key}/${f.number}`, id = `demo-file-${i}`, title = `${names[f.key]}: ${f.name}`;
        if (f.text !== null) {
          const area = h('textarea', { id, spellcheck: false, rows: Math.min(12, Math.max(3, f.text.split('\n').length)), value: f.text });
          editors.push({ file: f, area });
          return h('div', {}, h('label', { htmlFor: id }, title), area);
        }
        return h('figure', {}, h('figcaption', {}, title), f.kind === 'image' ? h('img', { src: url, alt: `Example input: ${f.name}` }) : f.kind === 'video' ? h('video', { src: url, controls: true, muted: true, preload: 'metadata' })
          : f.kind === 'audio' ? h('audio', { src: url, controls: true }) : h('p', {}, 'This file type can’t be shown or edited here.'));
      }));
      settings = optionFields(tool, 'demo', { ...(current === tool.cases[0] ? tool.sample_options : {}), ...current.options });
      extra.replaceChildren(...settings.rows);
      hint.hidden = !tool.edit || current !== tool.cases[0];
    } catch (error) { problem.textContent = error.message; }
    run.disabled = false;
  };
  const run = h('button', { type: 'button', className: 'main', onclick: () => work(async () => {
    const { job } = await prepare();
    for (const { file, area } of editors) if (area.value !== file.text.replaceAll('\r\n', '\n')) await call(`/api/job/${job}/text`, { key: file.key, number: file.number, text: area.value });
    await call(`/api/job/${job}/start`, { options: settings.read() });
    return job;
  }) }, 'Run');
  const reset = h('button', { type: 'button', onclick: async () => { clear(); await load(); say('Example reset'); } }, 'Reset');
  const change = tool.edit;
  const hint = h('p', {}, change ? [`Try this: ${change.about} `, h('button', { type: 'button', className: 'small', onclick: () => {
    const target = editors.find(e => e.file.key === change.input && e.file.number === change.number);
    if (!target.area.value.includes(change.find)) { say('That text is already changed'); return; }
    target.area.value = target.area.value.replace(change.find, () => change.replace); target.area.focus(); say('Changed. Now choose Run.');
  } }, 'Make this change')] : null);
  const pick = h('fieldset', {}, h('legend', {}, 'Example'), tool.cases.map((c, i) => h('div', { className: 'choice' },
    h('input', { type: 'radio', name: 'case', id: `case-${c.key}`, checked: i === 0, onchange: () => { current = c; clear(); load(); } }), h('label', { htmlFor: `case-${c.key}` }, c.title))));
  load();
  return h('section', { className: 'sheet demo', id: 'demo' }, h('h2', {}, 'Try it'), h('p', {}, 'Everything here is made up. Run uses the real tool on this computer.'), pick, about, files, hint, extra, problem, h('div', { className: 'row' }, run, reset));
}

async function toolPage(tool) {
  document.title = `${tool.name} – LanternKit`;
  const live = h('div'), form = h('form', { className: 'sheet' }), chosen = {};
  const recorded = tool.recorded && h('details', {}, h('summary', {}, 'See a recorded preview without running anything'),
    h('p', {}, 'This was saved earlier by running the first example. It isn’t live and doesn’t follow your edits.'), resultView(tool.recorded, `/samples/${tool.slug}`, 'Recorded preview'));
  const missing = tool.models.filter(m => !m.ready);
  const work = async begin => {
    try {
      const job = await begin(), done = await follow(job, live);
      await finish(job, done.result);
    } catch (error) {
      live.replaceChildren(h('div', { className: 'sheet', role: 'alert' }, h('p', { className: 'error' }, error.message)));
    }
  };
  const finish = async (job, result) => {
    live.replaceChildren();
    if (tool.panel) {
      const panel = await import(`/static/panels/${tool.slug}.js`);
      const box = h('section', { className: 'sheet' });
      live.append(box);
      panel.mount(box, result, {
        file: name => `/files/${job}/${name}`,
        act: (action, payload) => work(async () => { await call(`/api/job/${job}/act`, { action, payload }); return job; }),
      });
    }
    live.append(resultView(result, `/files/${job}`, 'Your result'));
    live.firstChild.tabIndex = -1; live.firstChild.focus();
    say(result.headline);
  };
  const demo = demoView(tool, work, () => live.replaceChildren());
  for (const input of tool.inputs) {
    const list = h('p', {}, 'Nothing added yet.');
    const pick = h('input', { type: 'file', id: `in-${input.key}`, accept: input.accept, multiple: input.multiple, onchange: () => take(pick.files) });
    const take = files => {
      chosen[input.key] = input.multiple ? [...files] : [...files].slice(0, 1);
      list.textContent = chosen[input.key].map(f => f.name).join(', ') || 'Nothing added yet.';
    };
    form.append(h('div', { className: 'drop',
      ondragover: e => { e.preventDefault(); e.currentTarget.classList.add('over'); },
      ondragleave: e => e.currentTarget.classList.remove('over'),
      ondrop: e => { e.preventDefault(); e.currentTarget.classList.remove('over'); take(e.dataTransfer.files); } },
      h('label', { htmlFor: pick.id }, h('b', {}, input.label + (input.required ? '' : ' (optional)'))), h('div', { className: 'row' }, pick),
      h('p', {}, `${input.help} Drop a file here or choose one: ${input.accept.replaceAll(',', ', ')}.`.trim()), list));
  }
  const settings = optionFields(tool, 'own', {});
  form.append(...settings.rows);
  const complaint = h('p', { className: 'error', role: 'alert' });
  form.prepend(h('h2', {}, 'Use your own files'));
  form.append(complaint, h('button', { className: 'main', type: 'submit' }, `Run ${tool.name}`));
  form.addEventListener('submit', event => {
    event.preventDefault();
    const absent = tool.inputs.find(i => i.required && !(chosen[i.key] || []).length);
    complaint.textContent = absent ? `Add a file for “${absent.label}” first.` : '';
    if (absent) { form.querySelector(`#in-${absent.key}`).focus(); return; }
    work(async () => {
      const job = (await call(`/api/new/${tool.slug}`, {})).id;
      for (const [key, files] of Object.entries(chosen)) for (const file of files) await call(`/api/job/${job}/upload?key=${key}&name=${encodeURIComponent(file.name)}`, file, true);
      await call(`/api/job/${job}/start`, { options: settings.read() });
      return job;
    });
  });
  fill(main, h('h1', {}, tool.name), h('p', {}, tool.tagline),
    missing.length ? h('div', { className: 'sheet doubt' }, h('h2', {}, 'A model needs downloading first'), h('p', {}, `Run this in a terminal, then reload: lanternkit models fetch ${missing.map(m => m.key).join(' ')}`)) : null,
    demo, live, recorded,
    form,
    h('section', { className: 'sheet limits' }, h('h2', {}, 'Limits'), h('ul', {}, tool.limits.map(l => h('li', {}, l))),
      h('h3', {}, 'Models used'), tool.models.length ? h('ul', {}, tool.models.map(m => h('li', {}, `${m.name}, ${m.licence}`))) : h('p', {}, 'None.')));
}

function home(tools, plan) {
  const ready = Object.fromEntries(tools.map(t => [t.slug, t]));
  const count = h('p', { role: 'status' }), items = plan.map(t => {
    const words = `${t.name} ${t.tagline} ${ready[t.slug]?.sample || ''}`.toLowerCase();
    const inside = [h('b', {}, t.name), h('span', {}, t.tagline, t.built ? null : h('em', {}, 'Planned, not built yet'))];
    return { words, built: t.built, node: h('li', { id: t.slug }, t.built ? h('a', { href: `/t/${t.slug}` }, inside) : h('div', { className: 'planned' }, inside)) };
  });
  const search = h('input', { type: 'search', id: 'search', autocomplete: 'off', oninput: () => {
    const wanted = search.value.toLowerCase().split(/\s+/).filter(Boolean);
    for (const i of items) i.node.hidden = !wanted.every(w => i.words.includes(w));
    const left = items.filter(i => !i.node.hidden);
    count.textContent = left.length ? `${left.filter(i => i.built).length} demos you can run${left.some(i => !i.built) ? `, ${left.filter(i => !i.built).length} planned` : ''}` : 'No tool matches. Try another word, such as “table” or “recording”.';
  } });
  main.replaceChildren(h('h1', {}, 'Tools that show you why.'),
    h('p', {}, 'Each one runs on your computer, points at the evidence behind its answer, and tells you when it isn’t sure. Open one to run its demo.'),
    h('div', { className: 'row' }, h('label', { htmlFor: 'search' }, 'Search the tools'), search), count,
    h('ul', { className: 'tools' }, items.map(i => i.node)));
  search.dispatchEvent(new Event('input'));
}

// Not awaited: pages import this file, so it has to finish loading first.
(async () => {
try {
  const [tools, plan] = await Promise.all([call('/api/tools'), call('/api/planned')]), slug = location.pathname.split('/')[2];
  const tool = tools.find(t => t.slug === slug), page = location.pathname.slice(1);
  for (const link of document.querySelectorAll('.top nav a')) if (link.pathname === location.pathname) link.setAttribute('aria-current', 'page');
  if (['connections', 'requests', 'workflows', 'evidence', 'compare'].includes(page)) await (await import(`/static/panels/${page}.js`)).show(main);
  else if (tool) await toolPage(tool);
  else if (plan.some(t => t.slug === slug)) main.replaceChildren(h('h1', {}, plan.find(t => t.slug === slug).name), h('p', {}, 'This tool is planned. There’s nothing to run yet.'), h('p', {}, h('a', { href: '/' }, 'See the tools that work')));
  else home(tools, plan);
} catch (error) { main.replaceChildren(h('h1', {}, 'LanternKit can’t load'), h('p', { className: 'error', role: 'alert' }, error.message)); }
})();
