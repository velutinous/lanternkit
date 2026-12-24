#!/usr/bin/env node
import { readFile, writeFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import { InputError } from '../src/lib/core.js';
import { tableCsv, toJson, toMarkdown } from '../src/lib/export.js';
import { describe, findTool, groups, runTool, tools } from '../src/registry.js';

const HELP = `OSINT Desk: 30 local tools for checking public sources

  list                                  every tool
  show <tool>                           inputs and examples
  demo <tool> [--edge]                  run the built-in example
  run <tool> --<input> <file or value>  run on your own material
  batch <tool> <items.jsonl>            one set of inputs per line, up to 200
  serve [--port 4750]                   gallery and API, on this computer only
  mcp                                   MCP server for AI clients
  connect [client]                      settings to copy into your AI client
  model status | model fetch            optional language model, 83 MB
  meaning --passages <file.csv>         compare passages by meaning (needs the model)

  --format md|json|csv    output for demo, run and meaning. csv gives the first table
  --out <file>            write to a file that doesn't exist yet

A tool can be named by id or number, such as quote-context or 22.
Tables and long texts are read from files. Use - to read one of them from standard input.`;

function parse(argv) {
  const pos = [];
  const opt = {};
  for (let i = 0; i < argv.length; i++) {
    if (!argv[i].startsWith('--')) { pos.push(argv[i]); continue; }
    const [k, v] = argv[i].slice(2).split(/=(.*)/s);
    if (k === 'edge' || k === 'help') opt[k] = true;
    else { opt[k] = v ?? argv[++i]; if (opt[k] === undefined) throw new InputError(`--${k} needs a value.`); }
  }
  return { pos, opt };
}
const need = (id) => { const t = findTool(id ?? ''); if (!t) throw new InputError(`There is no tool called “${id ?? ''}”. Run “list” to see them.`); return t; };
async function readUtf8(path) {
  let bytes;
  try { bytes = path === '-' ? Buffer.concat(await Array.fromAsync(process.stdin)) : await readFile(path); } catch (e) { throw new InputError(`${path} can’t be read (${e.code}).`); }
  try { return new TextDecoder('utf-8', { fatal: true }).decode(bytes); } catch { throw new InputError(`${path} isn’t UTF-8 text.`); }
}
async function output(r, opt) {
  const f = opt.format ?? 'md';
  let text;
  if (f === 'json') text = r.tool ? toJson(r) : JSON.stringify(r, null, 2) + '\n';
  else if (f === 'csv') { const t = r.blocks.find((b) => b.type === 'table' && b.rows.length); if (!t) throw new InputError('This result has no table to save as CSV.'); text = tableCsv(t); } else if (f === 'md') text = r.tool ? toMarkdown(r) : toMarkdown({ name: 'Compare by meaning', findings: [], ...r });
  else throw new InputError('--format must be md, json or csv.');
  await write(text, opt.out);
}
async function write(text, out) {
  if (!out) { process.stdout.write(text); return; }
  try { await writeFile(out, text, { flag: 'wx' }); } catch (e) { throw new InputError(e.code === 'EEXIST' ? `${out} already exists. Choose another name.` : `${out} can’t be written (${e.code}).`); }
  console.error(`Saved ${out}`);
}

async function main() {
  const { pos, opt } = parse(process.argv.slice(2));
  const [cmd, a, b] = pos;
  if (!cmd || opt.help || cmd === 'help') return console.log(HELP);
  if (cmd === 'list') { for (const g of groups) { console.log(`\n${g}`); for (const t of tools.filter((x) => x.group === g)) console.log(`  ${t.n}  ${t.id.padEnd(24)}${t.question}`); } return; }
  if (cmd === 'show') { const t = need(a); const d = describe(t); console.log(`${d.number} ${d.name}\n${d.about}\n\nInputs`); for (const i of d.inputs) console.log(`  --${i.key}${i.optional ? ' (optional)' : ''}  ${i.label}${i.options ? `: ${i.options.map((o) => o.value).join(' | ')}` : ''}${i.help ? `\n      ${i.help}` : ''}`); console.log(`\nExamples\n  ${d.examples.join('\n  ')}`); return; }
  if (cmd === 'demo') return output(runTool(need(a).id, need(a).examples[opt.edge ? 1 : 0].values), opt);
  if (cmd === 'run') {
    const t = need(a);
    const inputs = {};
    const known = new Set([...t.inputs.map((i) => i.key), 'format', 'out']);
    for (const k of Object.keys(opt)) if (!known.has(k)) throw new InputError(`${t.name} has no option --${k}. Run “show ${t.id}”.`);
    for (const i of t.inputs) if (opt[i.key] !== undefined) inputs[i.key] = ['table', 'lines', 'prose'].includes(i.kind) ? await readUtf8(opt[i.key]) : opt[i.key];
    return output(runTool(t.id, inputs), opt);
  }
  if (cmd === 'batch') {
    const { runBatch } = await import('../src/node/run.js');
    const items = (await readUtf8(b ?? '-')).split('\n').filter((l) => l.trim()).map((l, n) => { try { return JSON.parse(l); } catch { throw new InputError(`Item ${n + 1} isn’t valid JSON. Put one JSON object on each line.`); } });
    const r = runBatch(need(a).id, items);
    await write(r.results.map((x) => JSON.stringify(x)).join('\n') + '\n', opt.out);
    console.error(`${r.total - r.failed} of ${r.total} ran`);
    if (r.failed) process.exitCode = 1;
    return;
  }
  if (cmd === 'serve') {
    const { serve } = await import('../src/node/api.js');
    const port = Number(opt.port ?? 4750);
    if (!Number.isInteger(port) || port < 0 || port > 65535) throw new InputError('--port must be a whole number up to 65535.');
    let s;
    try { s = await serve({ port }); } catch (e) { throw new InputError(e.code === 'EADDRINUSE' ? `Port ${port} is in use. Try --port ${port + 1}.` : e.message); }
    return console.log(`Open http://127.0.0.1:${s.address().port}/  Press Ctrl+C to stop.`);
  }
  if (cmd === 'connect') {
    const { connections, RULES } = await import('../src/connect.js');
    const all = connections(fileURLToPath(new URL('..', import.meta.url)));
    const some = a ? all.filter((c) => c.id === a) : all;
    if (!some.length) throw new InputError(`There are no settings for “${a}”. Choose from ${all.map((c) => c.id).join(', ')}.`);
    for (const c of some) console.log(`${c.name}\n${c.where}\n\n${c.text}\n`);
    console.log(`What a connected agent can do\n${RULES.map((r) => `- ${r}`).join('\n')}`);
    return;
  }
  if (cmd === 'mcp') return (await import('../src/node/mcp.js')).serveMcp();
  if (cmd === 'model') { const m = await import('../src/node/meaning.js'); console.log(JSON.stringify(a === 'fetch' ? await m.fetchModel((x) => console.error(x)) : await m.modelStatus(), null, 2)); return; }
  if (cmd === 'meaning') { if (!opt.passages) throw new InputError('Give a CSV with --passages.'); return output(await (await import('../src/node/meaning.js')).compareMeaning({ passages: await readUtf8(opt.passages) }), opt); }
  throw new InputError(`There is no command “${cmd}”. Run it with no command for help.`);
}
main().catch((e) => { console.error(e instanceof InputError ? `${e.message}${e.input && e.line ? ` (${e.input}, line ${e.line})` : ''}` : e); process.exitCode = 2; });
