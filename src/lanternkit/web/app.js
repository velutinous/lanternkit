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

async function toolPage(tool) {
  document.title = `${tool.name} – LanternKit`;
  const live = h('div'), form = h('form', { className: 'sheet' }), chosen = {};
  const recorded = tool.recorded && resultView(tool.recorded, `/samples/${tool.slug}`, 'Recorded sample result');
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
    if (recorded) recorded.hidden = true;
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
  const runSample = h('button', { type: 'button', onclick: () => work(async () => {
    const job = (await call(`/api/new/${tool.slug}`, {})).id; await call(`/api/job/${job}/sample`, {}); return job;
  }) }, tool.panel ? 'Run the sample and edit it' : 'Run the sample now');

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
  const fields = {};
  for (const option of tool.options) {
    const id = `opt-${option.key}`;
    const field = option.kind === 'bool' ? h('input', { type: 'checkbox', id, checked: option.default })
      : option.kind === 'select' ? h('select', { id }, option.choices.map(c => h('option', { selected: c === option.default }, c)))
      : h('input', { type: option.kind === 'number' ? 'number' : 'text', step: 'any', id, value: option.default });
    fields[option.key] = () => option.kind === 'bool' ? field.checked : field.value;
    form.append(h('div', { className: 'row' }, option.kind === 'bool' ? [field, h('label', { htmlFor: id }, option.label)] : [h('label', { htmlFor: id }, option.label), field], option.help ? h('span', {}, option.help) : null));
  }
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
      await call(`/api/job/${job}/start`, { options: Object.fromEntries(Object.entries(fields).map(([k, f]) => [k, f()])) });
      return job;
    });
  });
  fill(main, h('h1', {}, tool.name), h('p', {}, tool.tagline),
    missing.length ? h('div', { className: 'sheet doubt' }, h('h2', {}, 'A model needs downloading first'), h('p', {}, `Run this in a terminal, then reload: lanternkit models fetch ${missing.map(m => m.key).join(' ')}`)) : null,
    live,
    recorded,
    h('section', { className: 'sheet' }, h('h2', {}, 'Try the sample'), h('p', {}, tool.sample), h('div', { className: 'row' }, runSample)),
    form,
    h('section', { className: 'sheet limits' }, h('h2', {}, 'Limits'), h('ul', {}, tool.limits.map(l => h('li', {}, l))),
      h('h3', {}, 'Models used'), tool.models.length ? h('ul', {}, tool.models.map(m => h('li', {}, `${m.name}, ${m.licence}`))) : h('p', {}, 'None.')));
}

function home(tools) {
  main.replaceChildren(h('h1', {}, 'Tools that show you why.'),
    h('p', {}, 'Each one runs on your computer, points at the evidence behind its answer, and tells you when it isn’t sure. Open one to see a finished sample first.'),
    h('ul', { className: 'tools' }, tools.map(t => h('li', {}, h('a', { href: `/t/${t.slug}` }, h('b', {}, t.name), h('span', {}, t.tagline))))));
}

// Not awaited: pages import this file, so it has to finish loading first.
(async () => {
try {
  const tools = await call('/api/tools'), slug = location.pathname.split('/')[2];
  const tool = tools.find(t => t.slug === slug), page = location.pathname.slice(1);
  for (const link of document.querySelectorAll('.top nav a')) if (link.pathname === location.pathname) link.setAttribute('aria-current', 'page');
  if (page === 'connections' || page === 'requests') await (await import(`/static/panels/${page}.js`)).show(main);
  else if (tool) await toolPage(tool); else home(tools);
} catch (error) { main.replaceChildren(h('h1', {}, 'LanternKit can’t load'), h('p', { className: 'error', role: 'alert' }, error.message)); }
})();
