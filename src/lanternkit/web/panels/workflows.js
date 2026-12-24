import { h, say, call } from '/static/app.js';

const pause = ms => new Promise(done => setTimeout(done, ms));
const STATE = { done: 'Done', waiting: 'Not started', asking: 'Waiting for you', failed: 'Failed', skipped: 'Skipped' };

export async function show(main) {
  document.title = 'Workflows – LanternKit';
  const recipes = await call('/api/workflows'), box = h('div'), problem = h('p', { className: 'error', role: 'alert' });
  let watching = 0;

  function draw(run) {
    const asking = run.state === 'waiting for a person' && !run.busy, review = run.steps.filter(s => s.files?.length);
    const files = s => s.files.map(f => h('details', {}, h('summary', {}, f.name),
      f.text === null ? h('p', {}, 'Too large or not text. Download it to look.') : h('pre', { tabIndex: 0 }, f.text),
      h('p', {}, h('a', { href: `/flowfiles/${run.id}/${f.link}` }, `Download ${f.name}`))));
    box.replaceChildren(h('section', { className: 'sheet', 'aria-label': 'This run' }, h('h2', {}, run.workflow),
      run.busy ? h('div', {}, h('p', { role: 'status' }, run.message), h('progress', { max: 1, value: run.fraction, 'aria-label': 'Progress' })) : null,
      run.error ? h('p', { className: 'error', role: 'alert' }, run.error) : null,
      h('ol', { className: 'steps' }, run.steps.map(s => h('li', { className: s.state === 'done' ? 'yes' : '' }, h('b', {}, s.step), ` · ${STATE[s.state] || s.state}`,
        s.headline ? h('p', {}, s.headline) : null, s.error ? h('p', { className: 'error' }, s.error) : null, s.note ? h('p', {}, s.note) : null,
        s.by ? h('p', {}, `Approved by ${s.by}.`) : null,
        s.doubts?.length ? h('div', { className: 'doubt' }, h('h3', {}, 'Needs a person to check'), h('ul', {}, s.doubts.map(d => h('li', {}, d)))) : null))),
      asking ? h('div', { className: 'sheet', id: 'review' }, h('h3', {}, 'Read these before you approve'),
        h('p', {}, 'Approving copies the finished files into this run’s export folder. Nothing is sent anywhere.'), review.flatMap(files),
        h('div', { className: 'row' }, h('button', { type: 'button', className: 'main', onclick: () => act(run, 'approve', 'Approved. Exporting.') }, 'Approve and export'),
          h('button', { type: 'button', onclick: () => { box.replaceChildren(); say('Left unapproved. Nothing was exported.'); } }, 'Don’t export'))) : null,
      run.state === 'failed' && !run.busy ? h('div', { className: 'row' }, h('button', { type: 'button', className: 'main', onclick: () => act(run, 'retry', 'Trying again from the last finished step.') }, 'Try again from the last finished step')) : null,
      run.state === 'finished' ? h('div', {}, h('h3', {}, 'Exported'), h('p', {}, 'These were written once. Running the last step again would not write them twice.'),
        h('div', { className: 'row' }, run.exported.map(f => h('a', { className: 'button', href: `/flowfiles/${run.id}/export/${f}` }, f)))) : null));
  }
  async function watch(id) {
    const mine = ++watching;
    for (;;) {
      const run = await call(`/api/workflows/${id}`);
      if (mine !== watching) return;
      draw(run);
      if (!run.busy) {
        say(run.error || (run.state === 'waiting for a person' ? 'Ready for you to read and approve.' : run.state === 'finished' ? 'Finished. The export is ready.' : `Stopped: ${run.state}`));
        if (run.state === 'waiting for a person') { const first = box.querySelector('#review'); first.tabIndex = -1; first.focus(); }
        return;
      }
      await pause(400);
    }
  }
  async function act(run, verb, said) {
    try { await call(`/api/workflows/${run.id}/${verb}`, {}); say(said); await watch(run.id); } catch (error) { problem.textContent = error.message; }
  }
  async function begin(recipe, chosen) {
    problem.textContent = '';
    try {
      const run = await call('/api/workflows/new', { recipe: recipe.key });
      if (chosen) for (const [key, list] of Object.entries(chosen)) for (const file of list) await call(`/api/workflows/${run.id}/upload?key=${key}&name=${encodeURIComponent(file.name)}`, file, true);
      await call(`/api/workflows/${run.id}/start`, { sample: !chosen });
      await watch(run.id);
    } catch (error) { problem.textContent = error.message; }
  }
  const cards = recipes.map(r => {
    const chosen = {}, complaint = h('p', { className: 'error', role: 'alert' });
    const pickers = Object.entries(r.inputs).map(([key, kind]) => {
      const id = `in-${r.key}-${key}`, pick = h('input', { type: 'file', id, multiple: true, onchange: () => { chosen[key] = [...pick.files]; } });
      return h('div', { className: 'row' }, h('label', { htmlFor: id }, `${key} (${kind})`), pick);
    });
    return h('section', { className: 'sheet' }, h('h2', {}, r.title), h('p', {}, r.about),
      h('ol', {}, r.steps.map(s => h('li', {}, s.title, s.kind === 'approve' ? ' (stops here until you say yes)' : ''))),
      h('div', { className: 'row' }, h('button', { type: 'button', className: 'main', onclick: () => begin(r) }, 'Run with made-up files')),
      h('details', {}, h('summary', {}, 'Use your own files'), h('p', {}, 'Copies are made. Your originals are not changed.'), pickers, complaint,
        h('div', { className: 'row' }, h('button', { type: 'button', onclick: () => {
          const absent = Object.keys(r.inputs).find(k => !(chosen[k] || []).length);
          complaint.textContent = absent ? `Add a file for “${absent}” first.` : '';
          if (absent) document.querySelector(`#in-${r.key}-${absent}`).focus(); else begin(r, chosen);
        } }, 'Run with these files'))));
  });
  main.replaceChildren(h('h1', {}, 'Workflows'),
    h('p', {}, 'A workflow runs several tools in order, saves its place after each step, and stops for you before anything is exported. Only the button on this page can approve.'),
    problem, box, ...cards);
}
