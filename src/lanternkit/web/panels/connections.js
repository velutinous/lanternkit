import { h, say, call } from '/static/app.js';

const LINKS = {
  openai: ['https://platform.openai.com/api-keys', 'OpenAI’s key page'], anthropic: ['https://platform.claude.com/settings/keys', 'Claude Console’s key page'], gemini: ['https://aistudio.google.com/apikey', 'Google AI Studio’s key page'],
  ollama: ['https://ollama.com/download', 'Get Ollama'], lmstudio: ['https://lmstudio.ai', 'Get LM Studio'],
};

export async function show(main) {
  document.title = 'AI connections – LanternKit';
  let info = await call('/api/connections'), chosen = info.saved?.provider || 'ollama', models = null, confirmed = false;
  const result = h('div', { role: 'status' }), body = h('div');
  const heard = {};  // what has been shown for each provider since this page opened

  const attempt = async (button, work, place = result) => {
    const label = button.textContent; button.disabled = true; button.textContent = 'Working…';
    try { await work(); } catch (error) { place.replaceChildren(h('p', { className: 'error' }, error.message)); }
    button.disabled = false; button.textContent = label;
  };

  function draw() {
    const p = info.providers.find(x => x.id === chosen), local = p.place === 'local', key = info.keys[chosen], saved = info.saved?.provider === chosen ? info.saved : null;
    const [url, text] = LINKS[chosen], got = heard[chosen] || {};
    const pick = h('select', { id: 'model' }, (models || []).map(m => h('option', { selected: m === saved?.model }, m)));
    const levels = [[local ? 'No key needed' : 'A key is set up on this computer', local || key.found !== 'not set'],
      [local ? `${p.name} is running and lists its models` : `${p.name} accepted the key`, !!got.reached || !!saved], ['A model really answered a test question', saved?.level === 'inference verified']];
    const steps = [h('h2', {}, `Connect ${p.name}`), h('ul', { className: 'steps' }, levels.map(([t, yes]) => h('li', { className: yes ? 'yes' : '' }, t, h('span', { className: 'sr' }, yes ? ' (done)' : ' (not yet)'))))];
    if (saved?.inference) steps.push(h('p', {}, `${saved.model} got ${saved.inference.passed} of ${saved.inference.total} test questions right.`));
    if (local) steps.push(h('p', {}, h('a', { href: url, target: '_blank', rel: 'noreferrer' }, text), ' and download a model that supports structured output. Nothing you analyse leaves this computer.'));
    else {
      const field = h('input', { type: 'password', id: 'key', autocomplete: 'off', spellcheck: false });
      steps.push(h('p', {}, `Hosted models use your own ${p.name} account and can cost money. When you ask for an explanation, up to 30 event lines are sent to ${p.name}. Images and recordings are never sent.`),
        h('p', {}, h('a', { href: url, target: '_blank', rel: 'noreferrer' }, text), `. Make a key with the fewest permissions you need. A key set as ${p.variable} works too.`),
        info.can_save_keys ? h('form', { className: 'row', onsubmit: e => { e.preventDefault(); const value = field.value; field.value = ''; attempt(e.submitter, async () => { info = await call('/api/connections/key', { provider: chosen, key: value }); draw(); say('Key saved'); }); } },
          h('label', { htmlFor: 'key' }, key.found === 'not set' ? 'Key' : 'Replace the key'), field, h('button', { type: 'submit' }, 'Save key'),
          key.found === 'system store' ? h('button', { type: 'button', onclick: e => attempt(e.target, async () => { info = await call('/api/connections/remove', { provider: chosen }); draw(); say('Key removed'); }) }, 'Remove key') : null)
          : h('p', {}, `This computer has no credential store LanternKit can use, so set ${p.variable} in your environment and restart LanternKit.`),
        key.found === 'not set' ? null : h('p', {}, `Key: •••••••• (${key.found === 'environment' ? 'from your environment' : 'in this computer’s credential store'})`));
    }
    steps.push(h('div', { className: 'row' }, h('button', { type: 'button', className: models ? '' : 'main', onclick: e => attempt(e.target, async () => {
      const found = await call('/api/connections/check', { provider: chosen }); models = found.models; heard[chosen] = { reached: true }; draw(); result.replaceChildren(h('p', {}, found.note)); }) }, local ? 'Look for models' : 'Check the key')));
    if (models?.length) {
      steps.push(h('div', { className: 'row' }, h('label', { htmlFor: 'model' }, 'Model'), pick, h('button', { type: 'button', className: 'main', onclick: e => attempt(e.target, async () => {
        await call('/api/connections/use', { provider: chosen, model: pick.value }); info = await call('/api/connections'); draw(); result.replaceChildren(h('p', {}, `Saved. LanternKit uses ${info.saved.model} until you change it.`)); }) }, 'Use this model')));
    }
    if (local && saved) {
      const tick = h('input', { type: 'checkbox', id: 'nocloud', checked: confirmed, onchange: () => { confirmed = tick.checked; } });
      steps.push(chosen === 'ollama' ? h('p', {}, tick, h('label', { htmlFor: 'nocloud' }, ' I’ve turned off Ollama’s cloud features (OLLAMA_NO_CLOUD=1) and restarted it')) : null,
        h('div', { className: 'row' }, h('button', { type: 'button', onclick: e => attempt(e.target, async () => {
          const r = await call('/api/connections/probe', { provider: chosen, model: saved.model, confirmed }); info = await call('/api/connections'); draw();
          result.replaceChildren(h('p', {}, r.note), h('ul', {}, r.cases.map(c => h('li', {}, `${c.case.replaceAll('_', ' ')}: ${c.outcome}, ${c.ms} ms`)))); }) }, 'Ask five test questions')));
    }
    if (!local) steps.push(h('p', {}, `Checking a key only lists models. It doesn’t run one, so it can’t show that billing works. Paid use stays off until you set a spending limit: lanternkit connections limit --help`));
    if (info.saved) steps.push(h('div', { className: 'row' }, h('button', { type: 'button', onclick: e => attempt(e.target, async () => { info = await call('/api/connections/forget', {}); models = null; draw(); say('Forgotten'); }) }, `Disconnect ${info.saved.model}`)));
    const off = Object.entries(p.why_not);
    steps.push(h('details', {}, h('summary', {}, 'What this connection can do'), h('ul', {}, Object.entries(p.can).filter(([, yes]) => yes).map(([n]) => h('li', {}, `${n}: yes`)), off.map(([n, why]) => h('li', {}, `${n}: no. ${why}.`)))));
    body.replaceChildren(...steps.filter(Boolean));
  }

  const choices = place => h('fieldset', {}, h('legend', {}, place === 'local' ? 'On this computer' : 'Hosted, with your own account'), info.providers.filter(p => p.place === place).map(p =>
    h('div', { className: 'choice' }, h('input', { type: 'radio', name: 'provider', id: `p-${p.id}`, checked: p.id === chosen, onchange: () => { chosen = p.id; models = null; result.replaceChildren(); draw(); } }), h('label', { htmlFor: `p-${p.id}` }, p.name))));
  const tested = h('div', { role: 'status' });
  const testClient = e => attempt(e.target, async () => {
    tested.replaceChildren(h('p', {}, 'Starting LanternKit the way a client would and running a made-up outage. This takes about 10 seconds.'));
    const r = await call('/api/connections/mcp', {});
    tested.replaceChildren(h('ul', { className: 'steps' }, r.steps.map(s => h('li', { className: s.ok ? 'yes' : '' }, `${s.step}: ${s.detail}${s.ok ? '' : ' (failed)'}`))), h('p', {}, r.note));
  }, tested);
  main.replaceChildren(h('h1', {}, 'AI connections'),
    h('p', {}, 'You don’t need this. Every tool works without a language model. Connect one if you want written explanations of an outage, or connect your own AI client so it can use these tools.'),
    h('section', { className: 'sheet' }, h('h2', {}, 'Choose a model'), choices('local'), choices('cloud')),
    h('section', { className: 'sheet' }, body, result),
    h('section', { className: 'sheet' }, h('h2', {}, 'Let your own AI client use LanternKit'),
      h('p', {}, 'This needs no key. LanternKit sends nothing out, but your client reads the results it asks for, and a hosted client passes them to its provider.'),
      h('div', { className: 'row' }, h('button', { type: 'button', onclick: testClient }, 'Test LanternKit’s side')), tested,
      h('p', {}, 'In Claude Code, run:'), h('pre', {}, 'claude mcp add --scope user lanternkit -- lanternkit mcp --workspace PATH_TO_YOUR_FOLDER'),
      h('p', {}, 'In other MCP clients, add:'), h('pre', {}, '{"mcpServers": {"lanternkit": {"command": "lanternkit", "args": ["mcp"]}}}')));
  draw();
}
