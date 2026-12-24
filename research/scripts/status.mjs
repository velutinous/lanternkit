// Writes STATUS.md from test runs. It runs the engine tests now and reads results/gallery.json,
// so a row can't say "working" unless the checks behind it passed.
import { spawnSync } from 'node:child_process';
import { readdir, readFile, writeFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import { groups, tools } from '../src/registry.js';

const root = fileURLToPath(new URL('../', import.meta.url));
const UNTRIED = {
  21: 'Real press releases and news text; languages without spaces between words', 22: 'Long scanned or machine-transcribed sources', 23: 'Large claim sets from several researchers', 24: 'Citation lists exported from reference managers', 25: 'Large real document sets',
  26: 'Historic time-zone changes against an outside reference', 27: 'Real exports from web archives', 28: 'Notices copied from PDFs with broken lines', 29: 'Public holidays, which aren’t counted', 30: 'Real document registers',
  31: 'Accuracy on real company registers; names outside Latin script', 32: 'Real spending data; mixed currencies', 33: 'Real procurement exports', 34: 'Legal minimum periods in any country', 35: 'Real budget publications',
  36: 'Published statistics', 37: 'Published statistics', 38: 'Units outside the built-in list', 39: 'Real published tables', 40: 'Real skewed or seasonal data',
  41: 'Whether a cleaned link still opens, since nothing is fetched', 42: 'Real page copies with menus and adverts', 43: 'Real agency captions; languages other than English', 44: 'Whether a stated licence is true', 45: 'Real camera metadata exports',
  46: 'Real evidence logs', 47: 'Citation styles beyond the ones shown', 48: 'Real registers with inconsistent ids', 49: 'Repeating the draw in software other than this', 50: 'Handover between two real people',
};
const files = (await readdir(root + 'test')).filter((f) => f.endsWith('.test.mjs')).map((f) => 'test/' + f);
const t = spawnSync(process.execPath, ['--test', '--test-reporter=tap', ...files], { cwd: root, encoding: 'utf8' });
const count = (k) => Number(new RegExp(`^# ${k} (\\d+)$`, 'm').exec(t.stdout)?.[1] ?? NaN);
const failed = t.stdout.split('\n').filter((l) => /^\s*not ok/.test(l));
const g = JSON.parse(await readFile(root + 'results/gallery.json', 'utf8'));
const working = (id) => ['desktop', 'phone'].every((s) => Object.keys(g.tools[id][s]).length >= 9 && Object.values(g.tools[id][s]).every((v) => v === 'pass'));
// A failure that names a tool counts against it. Any other failure counts against all of them.
const finished = (x) => t.status === 0 || (failed.length > 0 && failed.every((l) => / - (\d\d) /.test(l) && !l.includes(` - ${x.n} `)));
const checks = Object.values(g.tools).flatMap((x) => [...Object.values(x.desktop), ...Object.values(x.phone)]).concat(Object.values(g.general));
const rows = tools.map((x) => `| ${x.n} | ${x.name} | [${working(x.id) ? 'Working' : 'Failing'}](gallery/index.html#${x.id}) | ${finished(x) ? 'Yes' : 'Failing tests'} | ${UNTRIED[x.n]} | None |`);
await writeFile(root + 'STATUS.md', `# Status of tools 21 to 50

Checked on ${g.checkedOn} (gallery) and ${new Date().toISOString().slice(0, 10)} (engines).

- Engine, API, command line and MCP tests: ${count('pass')} passed, ${count('fail')} failed, ${count('skipped')} skipped.
- Gallery checks in ${g.browser}: ${checks.filter((c) => c === 'pass').length} of ${checks.length} passed. Desktop is ${g.sizes.desktop}. Phone is ${g.sizes.phone}.

What the columns mean:

- **Browser demo.** “Working” means the demo passed on both sizes: link, run, source references, export, edit and rerun, malformed input, reset, edge case and accessibility. Phone also checks the 320 px layout.
- **Finished tool.** “Yes” means the tool also runs on your own files in the page, the command line, the local API and MCP, and its tests pass. The capabilities around the tools (command line, API, MCP and agent connection, batch, exports, local model) aren’t counted as tools.
- **Not verified.** Nobody has tried this yet. Every example and test uses invented material, so accuracy on real public data is unmeasured for all 30.
- **Released link.** Nothing has been published or deployed. The demo links here open the file in this folder.

| No. | Tool | Browser demo | Finished tool | Not verified | Released link |
| --- | --- | --- | --- | --- | --- |
${rows.join('\n')}

Tools 1 to 20 are the LanternKit applications in pull request 1 and aren’t covered here.
`);
console.log(`STATUS.md: ${rows.filter((r) => r.includes('[Working]')).length} working demos, ${rows.filter((r) => r.includes('| Yes |')).length} finished tools, ${groups.length} groups`);
process.exitCode = t.status || (checks.every((c) => c === 'pass') ? 0 : 1);
