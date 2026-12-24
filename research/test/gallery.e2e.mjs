// Opens the built gallery from disk in a real browser and uses every demo as a person would,
// on a desktop and on a touch phone. What the page shows is compared with the engine run separately in Node.
// Needs Playwright with Chromium, which isn't a dependency of this project. See README.md.
import assert from 'node:assert/strict';
import { readFile, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';
import { connections } from '../src/connect.js';
import { toJson } from '../src/lib/export.js';
import { serve } from '../src/node/api.js';
import { modelStatus } from '../src/node/meaning.js';
import { runTool, tools } from '../src/registry.js';

const require = createRequire(import.meta.url);
const { chromium } = require('playwright');
const AXE = await readFile(require.resolve('axe-core/axe.min.js'), 'utf8');
const PAGE = new URL('../gallery/index.html', import.meta.url).href;
const SIZES = {
  desktop: { viewport: { width: 1360, height: 900 } },
  phone: { viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true, deviceScaleFactor: 2 },
};
const long = (i) => ['table', 'lines', 'prose'].includes(i.kind);
const flat = (s) => s.replace(/\s+/g, ' ').trim();

/** A small edit that still runs and changes the result: drop a line, or a word, from one input. */
function edit(t) {
  const base = t.examples[0].values;
  const was = JSON.stringify(runTool(t.id, base).data);
  for (const i of t.inputs.filter(long)) {
    const v = base[i.key];
    const sep = v.includes('\n') ? '\n' : ' ';
    const parts = v.split(sep);
    for (let k = parts.length - 1; k > 0; k--) {
      const next = parts.filter((_, n) => n !== k).join(sep);
      try { if (JSON.stringify(runTool(t.id, { ...base, [i.key]: next }).data) !== was) return { key: i.key, value: next }; } catch { /* try the next one */ }
    }
  }
  throw new Error(`No edit found for ${t.id}`);
}
/** Input that the engine refuses, and the message it gives. */
function malformed(t) {
  const base = t.examples[0].values;
  for (const i of t.inputs.filter(long)) for (const value of i.kind === 'table' ? [`${base[i.key].split('\n')[0]}\n"never closed`] : ['', '   ']) {
    try { runTool(t.id, { ...base, [i.key]: value }); } catch (e) { return { key: i.key, value, message: e.message }; }
  }
  const all = Object.fromEntries(t.inputs.map((i) => [i.key, long(i) ? '' : base[i.key]]));
  try { runTool(t.id, all); } catch (e) { return { all, message: e.message }; }
  throw new Error(`No malformed input found for ${t.id}`);
}

const act = (page, touch, sel) => (touch ? page.locator(sel).tap() : page.locator(sel).click());
async function matches(page, r, what) {
  const text = flat(await page.locator('.result').evaluate((el) => el.textContent));
  assert.equal(flat(await page.locator('.result h2').textContent()), flat(r.headline), what);
  for (const f of r.findings.slice(0, 60)) assert.ok(text.includes(flat(f.text)), `${what}: missing finding “${f.text}”`);
  for (const c of r.caveats) assert.ok(text.includes(flat(c)), `${what}: missing limit “${c}”`);
  for (const b of r.blocks.filter((x) => x.type === 'table')) {
    const cells = b.rows.slice(0, 100).flatMap((row) => b.columns.map((c) => { const v = row[c.key]; return v && typeof v === 'object' ? v.v : v; })).filter((v) => v !== '' && v !== null && v !== undefined);
    for (const v of cells) assert.ok(text.includes(flat(String(v))), `${what}: missing cell “${v}”`);
  }
}
const noOverflow = async (page, what) => { const o = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth); assert.ok(o <= 0, `${what}: page is ${o}px too wide`); };
const fits = async (page, t, size) => { await noOverflow(page, `${t.id} ${size}`); };
async function axe(page, what) {
  await page.evaluate(AXE);
  const v = await page.evaluate(async () => (await window.axe.run(document, { runOnly: ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'] })).violations.map((x) => `${x.id}: ${x.nodes.slice(0, 3).map((n) => n.target.join(' ')).join(', ')}`));
  assert.equal(v.length, 0, `${what}: ${v.join(' | ')}`);
}

async function tryTool(page, t, size, checks) {
  const touch = size === 'phone';
  const step = async (name, f) => { try { await f(); checks[name] = 'pass'; } catch (e) { checks[name] = `FAIL ${e.message.split('\n').slice(0, 3).join(' ')}`; } };
  const [normal, edge] = t.examples.map((e) => e.values);
  const field = (k) => `#in-${k}`;
  await step('link', async () => { await page.goto('about:blank'); await page.goto(`${PAGE}#${t.id}`); assert.equal(await page.locator('h1').textContent(), t.name); });
  await step('run', async () => { await act(page, touch, '#run'); await matches(page, runTool(t.id, normal), 'normal'); await fits(page, t, size); });
  await step('source reference', async () => {
    const b = page.locator('.result .refs button[data-input]').first();
    const label = await b.textContent();
    await (touch ? b.tap() : b.click());
    const m = page.locator('.under mark').first();
    assert.ok((await m.textContent()).trim().length, label);
    const line = /line (\d+)/.exec(label)?.[1];
    const input = await b.getAttribute('data-input');
    if (line) assert.equal(await page.locator(field(input)).evaluate((el) => el.closest('.paper').querySelector('.under').firstChild.textContent.split('\n').length), +line);
  });
  await step('export', async () => {
    await page.locator('#export-format').selectOption({ label: 'Everything, with inputs (JSON)' });
    const [d] = await Promise.all([page.waitForEvent('download', { timeout: 5000 }), act(page, touch, '#download')]);
    assert.equal(await readFile(await d.path(), 'utf8'), toJson(runTool(t.id, normal)));
    await act(page, touch, '#copy');
    await page.locator('.say', { hasText: /Copied|Copying was blocked/ }).waitFor({ timeout: 3000 });
  });
  await step('edit and rerun', async () => {
    const e = edit(t);
    await page.locator(field(e.key)).fill(e.value);
    assert.ok(await page.locator('.stale').isVisible(), 'the old result should be marked out of date');
    await act(page, touch, '#run');
    await matches(page, runTool(t.id, { ...normal, [e.key]: e.value }), 'edited');
  });
  await step('malformed input', async () => {
    const m = malformed(t);
    for (const [k, v] of Object.entries(m.all ?? { [m.key]: m.value })) if (long(t.inputs.find((i) => i.key === k))) await page.locator(field(k)).fill(v);
    await act(page, touch, '#run');
    assert.equal(flat(await page.locator('.result .err').textContent()), flat(m.message));
    assert.equal(await page.locator('.result h2').count(), 0, 'no old result should stay on show');
    if (m.key) assert.ok(await page.locator(`${field(m.key)}[aria-invalid=true]`).count());
    await fits(page, t, size);
  });
  await step('reset', async () => {
    await act(page, touch, '#reset');
    for (const i of t.inputs) assert.equal(await page.locator(field(i.key)).inputValue(), normal[i.key] ?? '');
    assert.equal(await page.locator('.err:visible').count(), 0);
  });
  await step('edge case', async () => { await act(page, touch, 'label[for=ex-1]'); await act(page, touch, '#run'); await matches(page, runTool(t.id, edge), 'edge'); await fits(page, t, size); });
  await step(touch ? 'accessible, dark' : 'accessible, light', async () => { await axe(page, t.id); });
  if (touch) await step('fits 320px', async () => { await page.setViewportSize({ width: 320, height: 640 }); await noOverflow(page, '320px'); await page.setViewportSize(SIZES.phone.viewport); });
}

const browser = await chromium.launch();
const results = Object.fromEntries(tools.map((t) => [t.id, { number: t.n, name: t.name, desktop: {}, phone: {} }]));
const general = {};
const outside = [];
const problems = [];
async function open(size, extra = {}) {
  const ctx = await browser.newContext({ ...SIZES[size], colorScheme: size === 'phone' ? 'dark' : 'light', acceptDownloads: true, bypassCSP: false, ...extra });
  const page = await ctx.newPage();
  page.on('pageerror', (e) => problems.push(e.message));
  page.on('console', (m) => { if (m.type() === 'error') problems.push(m.text()); });
  page.on('request', (r) => { if (!/^(file|blob|data|about):/.test(r.url())) outside.push(r.url()); });
  page.setDefaultTimeout(8000);
  return page;
}
const check = async (name, f) => { try { await f(); general[name] = 'pass'; } catch (e) { general[name] = `FAIL ${e.message.split('\n').slice(0, 4).join(' ')}`; } };

// Two pages for each size, sharing out the tools.
await Promise.all(Object.keys(SIZES).flatMap((size) => [0, 1].map(async (half) => {
  const page = await open(size);
  for (const t of tools.filter((_, k) => k % 2 === half)) await tryTool(page, t, size, results[t.id][size]);
  await page.context().close();
})));

for (const size of Object.keys(SIZES)) {
  const page = await open(size);
  await check(`${size}: home lists all 30 demos and passes accessibility checks`, async () => { await page.goto(PAGE); for (const t of tools) assert.ok(await page.locator(`main a[href="#${t.id}"]`).count(), t.id); await noOverflow(page, 'home'); await axe(page, 'home'); });
  await check(`${size}: search narrows the list, opens a result and says when nothing fits`, async () => {
    const links = page.locator('.index a');
    await page.locator('#search').fill('rounding');
    const n = await links.count();
    assert.ok(n > 0 && n < 15, `${n} links`);
    await page.locator('#search').fill('zzzz');
    assert.equal(await links.count(), 0);
    await page.locator('#search').fill('47');
    await links.first().click();
    await page.locator('h1', { hasText: 'Reference coverage' }).waitFor();
  });
  await check(`${size}: back returns to the list, and tool numbers work as links`, async () => { await page.goBack(); await page.locator('#search').waitFor(); await page.goto(`${PAGE}#tool-50`); await page.locator('h1', { hasText: 'Research handover' }).waitFor(); });
  await check(`${size}: the connect page gives settings that follow the folder typed, and they are valid`, async () => {
    await page.goto(PAGE);
    await page.locator('main a[href="#connect"]').first().click();
    await page.locator('h1', { hasText: 'Connect an AI agent' }).waitFor();
    await page.locator('#folder').fill('/home/sam/My "tools"/research/');
    const want = connections('/home/sam/My "tools"/research/');
    for (const c of want) assert.equal(await page.locator(`#connect-${c.id} pre`).textContent(), c.text);
    assert.equal(JSON.parse(want[1].text).mcpServers['osint-desk'].args[0], '/home/sam/My "tools"/research/bin/osint-desk.mjs');
    await page.locator('#connect-cursor button').click();
    await page.locator('#connect-cursor .say', { hasText: /Copied|blocked/ }).waitFor();
    await noOverflow(page, 'connect');
    await axe(page, 'connect');
    await page.setViewportSize({ width: 320, height: 640 }); await noOverflow(page, 'connect 320'); await page.setViewportSize(SIZES[size].viewport);
  });
  await check(`${size}: the overview counts what was run, and the side list marks and opens tools`, async () => {
    await page.goto('about:blank'); await page.goto(PAGE);
    const figures = async () => { await page.locator('.figures dd').first().waitFor(); return page.locator('.figures dd').allTextContents(); };
    assert.deepEqual(await figures(), ['0', '0', '0']);
    assert.equal(flat(await page.locator('.live .verdict').textContent()), flat('Check' + runTool(22, tools[1].examples[0].values).headline), 'the opening panel is a real run');
    const menu = async () => { if (size === 'phone') { await page.locator('#menu').tap(); assert.equal(await page.locator('#menu').getAttribute('aria-expanded'), 'true'); } };
    await menu();
    await page.locator('#nav a', { hasText: 'Total check' }).click();
    await page.locator('h1', { hasText: 'Total check' }).waitFor();
    if (size === 'phone') assert.equal(await page.locator('#rail').isVisible(), false, 'the menu closes after a choice');
    await page.locator('#run').click();
    const r = runTool('total-check', tools.find((t) => t.id === 'total-check').examples[0].values);
    const counts = Object.fromEntries(['flag', 'unsure', 'ok', 'info'].map((l) => [l, r.findings.filter((f) => f.level === l).length]).filter(([, n]) => n));
    if (Object.keys(counts).length > 1) {
      const [level, n] = Object.entries(counts)[0];
      await page.locator(`.tally .${level}`).click();
      assert.equal(await page.locator('.finds li:visible').count(), n);
      await page.locator(`.tally .${level}`).click();
      assert.equal(await page.locator('.finds li:visible').count(), r.findings.length);
    }
    await page.locator('#run').click();
    await menu();
    assert.equal(await page.locator('#nav a[aria-current]').textContent(), 'Total check');
    assert.equal(await page.locator('#nav a .dot').count(), 1);
    await page.locator('#nav a', { hasText: 'Overview' }).click();
    assert.deepEqual(await figures(), ['2', '1', String(counts.flag ?? 0)]);
    assert.equal(flat(await page.locator('.recent a').first().textContent()), flat('Total check' + r.headline));
    assert.ok((await page.locator('.index a[href="#total-check"] .ran').textContent()).includes(r.headline));
  });
  await check(`${size}: group buttons narrow the list, alone and with a search`, async () => {
    await page.goto('about:blank'); await page.goto(PAGE);
    await page.locator('.chip', { hasText: 'Data verification' }).click();
    assert.deepEqual(await page.locator('.index b').allTextContents(), tools.filter((t) => t.group === 'Data verification').map((t) => t.name));
    await page.locator('#search').fill('rounding');
    assert.ok((await page.locator('.index a').count()) < 5);
    await page.locator('.chip', { hasText: 'All groups' }).click();
    await page.locator('#search').fill('');
    assert.equal(await page.locator('.index a').count(), 30);
  });
  await check(`${size}: the theme button switches light and dark, and both pass accessibility checks`, async () => {
    await page.goto(`${PAGE}#award-shares`); await page.locator('#run').click();
    const bg = () => page.evaluate(() => getComputedStyle(document.body).backgroundColor);
    const seen = new Set([await bg()]);
    for (const name of ['light', 'dark']) { await page.locator('#theme').click(); assert.equal(await page.locator('#theme').textContent(), `Theme: ${name}`); seen.add(await bg()); await axe(page, `theme ${name}`); }
    assert.equal(seen.size, 2);
    await page.locator('#theme').click();
    if (size === 'phone') { await page.locator('#menu').tap(); await axe(page, 'menu open'); await noOverflow(page, 'menu open'); await page.keyboard.press('Escape'); assert.equal(await page.locator('#rail').isVisible(), false); }
  });
  await check(`${size}: an unknown link explains itself`, async () => { await page.goto(`${PAGE}#nothing-here`); await page.locator('[role=alert]', { hasText: 'nothing-here' }).waitFor(); });
  await page.context().close();
}
await check('markup in an input stays text', async () => {
  const page = await open('desktop');
  await page.goto(`${PAGE}#quote-context`);
  await page.locator('#in-quote').fill('<img src=x onerror=alert(1)>');
  await page.locator('#in-source').fill('He said <img src=x onerror=alert(1)> but not today.');
  await page.locator('#run').click();
  await page.locator('.result h2').waitFor();
  assert.equal(await page.locator('main img, main script').count(), 0);
  await page.context().close();
});
await check('keyboard alone can open, run and follow a source reference', async () => {
  const page = await open('desktop');
  await page.goto(`${PAGE}#award-shares`);
  await page.locator('#run').focus();
  await page.keyboard.press('Enter');
  await page.locator('.result h2').waitFor();
  for (let k = 0; k < 20 && !(await page.evaluate(() => document.activeElement.matches('.refs button'))); k++) await page.keyboard.press('Tab');
  await page.keyboard.press('Enter');
  assert.ok(await page.locator('.under mark').count());
  await page.context().close();
});
general['nothing is requested from the network'] = outside.length ? `FAIL ${[...new Set(outside)].slice(0, 3)}` : 'pass';
general['no script errors'] = problems.length ? `FAIL ${[...new Set(problems)].slice(0, 5).join(' | ')}` : 'pass';

if ((await modelStatus()).ready) await check('served locally: Compare by meaning shows model results and links to rows', async () => {
  const server = await serve({ port: 0 });
  try {
    const page = await open('desktop');
    await page.goto(`http://127.0.0.1:${server.address().port}/#source-families`);
    await page.locator('details summary').click();
    await page.locator('#meaning').click();
    await page.locator('details table').waitFor({ timeout: 15000 });
    await page.locator('details .refs button').first().click();
    assert.ok(await page.locator('.under mark').count());
    await page.context().close();
  } finally { server.close(); server.closeAllConnections(); }
}); else general['served locally: Compare by meaning'] = 'not run, the model isn’t downloaded';

const version = browser.version();
await browser.close();
const failures = [...Object.entries(general), ...Object.values(results).flatMap((r) => ['desktop', 'phone'].flatMap((s) => Object.entries(r[s]).map(([k, v]) => [`${r.number} ${s} ${k}`, v])))].filter(([, v]) => v.startsWith('FAIL'));
await writeFile(fileURLToPath(new URL('../results/gallery.json', import.meta.url)), JSON.stringify({ checkedOn: new Date().toISOString().slice(0, 10), browser: `Chromium ${version}`, sizes: { desktop: '1360 × 900, light', phone: '390 × 844, touch, dark; also 320 px wide' }, failures: failures.length, general, tools: results }, null, 1) + '\n');
for (const [k, v] of failures) console.log(k, v);
const total = Object.keys(general).length + Object.values(results).reduce((n, r) => n + Object.keys(r.desktop).length + Object.keys(r.phone).length, 0);
console.log(`${total - failures.length} of ${total} checks passed`);
process.exitCode = failures.length ? 1 : 0;
