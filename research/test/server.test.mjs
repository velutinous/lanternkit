// The local API, command line and MCP server, each run as a person or program would use them.
import assert from 'node:assert/strict';
import { execFile } from 'node:child_process';
import { mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { request } from 'node:http';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { after, before, test } from 'node:test';
import { fileURLToPath } from 'node:url';
import { Client } from '@modelcontextprotocol/sdk/client/index.js';
import { StdioClientTransport } from '@modelcontextprotocol/sdk/client/stdio.js';
import { StreamableHTTPClientTransport } from '@modelcontextprotocol/sdk/client/streamableHttp.js';
import { connections } from '../src/connect.js';
import { serve } from '../src/node/api.js';
import { modelStatus } from '../src/node/meaning.js';
import { runTool, tools } from '../src/registry.js';

const BIN = fileURLToPath(new URL('../bin/osint-desk.mjs', import.meta.url));
const plain = (x) => JSON.parse(JSON.stringify(x));
let server; let base; let dir;
before(async () => { server = await serve({ port: 0 }); base = `http://127.0.0.1:${server.address().port}`; dir = await mkdtemp(join(tmpdir(), 'osint-desk-')); });
after(async () => { server.close(); server.closeAllConnections(); await rm(dir, { recursive: true, force: true }); });
const post = async (path, body, headers = { 'content-type': 'application/json' }) => { const r = await fetch(base + path, { method: 'POST', headers, body: typeof body === 'string' ? body : JSON.stringify(body) }); return { status: r.status, body: await r.json() }; };
const cli = (args, input, env = {}) => new Promise((ok) => { const p = execFile(process.execPath, [BIN, ...args], { cwd: dir, env: { ...process.env, ...env } }, (e, out, err) => ok({ code: e ? e.code : 0, out, err })); p.stdin.end(input ?? ''); });

test('API: every tool answers with the same result as the engine, for both examples', async () => {
  for (const t of tools) for (const e of t.examples) { const r = await post(`/api/run/${t.id}`, { inputs: e.values }); assert.equal(r.status, 200); assert.deepEqual(r.body, plain(runTool(t.id, e.values))); }
});

test('API: lists tools, describes one, and serves the gallery', async () => {
  assert.equal((await (await fetch(base + '/api/status')).json()).tools, 30);
  assert.equal((await (await fetch(base + '/api/tools')).json()).tools.length, 30);
  assert.deepEqual((await (await fetch(base + '/api/tools/22')).json()).exampleInputs[0], tools[1].examples[0].values);
  assert.match(await (await fetch(base + '/')).text(), /OSINT Desk/);
});

test('API: bad requests get a useful message and the right status', async () => {
  const bad = async (want, ...a) => { const r = await post(...a); assert.equal(r.status, want, JSON.stringify(r.body)); assert.ok(r.body.error.length > 10); return r.body; };
  await bad(400, '/api/run/22', '{oops');
  await bad(400, '/api/run/22', '[]');
  await bad(415, '/api/run/22', '{}', { 'content-type': 'text/plain' });
  await bad(422, '/api/run/22', {});
  await bad(422, '/api/run/22', { inputs: 'text' });
  await bad(404, '/api/run/nothing', {});
  await bad(405, '/api/tools', {});
  await bad(422, '/api/batch/22', { items: [] });
  await bad(413, '/api/run/22', 'x'.repeat(8_100_000)).catch((e) => { if (!/fetch failed/.test(e.message)) throw e; });
  const e = await bad(422, '/api/run/total-check', { inputs: { ...tools.find((t) => t.id === 'total-check').examples[0].values, figures: 'a,b\n1,2' } });
  assert.ok(e.error);
});

test('API: other websites and other host names are refused, and it listens only on this computer', async () => {
  assert.equal(server.address().address, '127.0.0.1');
  assert.equal((await post('/api/run/22', {}, { 'content-type': 'application/json', origin: 'https://example.com' })).status, 403);
  const status = await new Promise((ok, no) => request({ port: server.address().port, host: '127.0.0.1', path: '/api/tools', headers: { host: 'example.com' } }, (r) => { r.resume(); ok(r.statusCode); }).on('error', no).end());
  assert.equal(status, 403);
  assert.equal((await fetch(base + '/../package.json')).status, 404);
});

test('API: a batch reports a bad item without stopping the rest', async () => {
  const [a, b] = tools[1].examples.map((e) => e.values);
  const { body } = await post('/api/batch/quote-context', { items: [a, { quote: '' }, b] });
  assert.deepEqual([body.total, body.failed, body.results.map((r) => r.ok)], [3, 1, [true, false, true]]);
  assert.deepEqual(body.results[2].result, plain(runTool(22, b)));
});

test('CLI: runs files, reads standard input, saves once and never overwrites', async () => {
  const v = tools[1].examples[0].values;
  await writeFile(join(dir, 'source.txt'), v.source);
  await writeFile(join(dir, 'quote.txt'), v.quote);
  const kinds = Object.fromEntries(tools[1].inputs.map((i) => [i.key, i.kind]));
  const args = ['run', '22', '--source', '-', '--quote', kinds.quote === 'prose' ? 'quote.txt' : v.quote, '--context', v.context, '--format', 'json', '--out', 'r.json'];
  const r = await cli(args, v.source);
  assert.equal(r.code, 0, r.err);
  assert.deepEqual(JSON.parse(await readFile(join(dir, 'r.json'), 'utf8')).data, plain(runTool(22, v).data));
  const again = await cli(args, v.source);
  assert.equal(again.code, 2);
  assert.match(again.err, /already exists/);
});

test('CLI: list, show, every format, batch and plain errors', async () => {
  const [list, show, md, csv, wrong, none, format, latin] = await Promise.all([cli(['list']), cli(['show', '39']), cli(['demo', '39', '--edge']), cli(['demo', '32', '--format', 'csv']), cli(['demo', '99']), cli(['run', '22', '--source', 'missing.txt']), cli(['demo', '22', '--format', 'pdf']), writeFile(join(dir, 'latin.txt'), Buffer.from([0x63, 0xe9])).then(() => cli(['run', '22', '--source', 'latin.txt']))]);
  assert.equal(list.out.match(/^ {2}\d\d {2}/gm).length, 30);
  assert.match(show.out, /--/);
  assert.match(md.out, /## Limits/);
  assert.ok(csv.out.split('\n').length > 3);
  for (const [r, re] of [[wrong, /no tool called “99”/], [none, /missing\.txt can’t be read/], [format, /--format must be/], [latin, /isn’t UTF-8/]]) { assert.equal(r.code, 2); assert.match(r.err, re); assert.doesNotMatch(r.err, /\n\s+at /); }
  const b = await cli(['batch', '22', '-'], tools[1].examples.map((e) => JSON.stringify(e.values)).join('\n') + '\n{"quote":""}\n');
  assert.equal(b.code, 1);
  assert.equal(b.out.trim().split('\n').length, 3);
  assert.match(b.err, /2 of 3 ran/);
});

test('MCP: the official client lists and calls all 30 tools', async () => {
  const client = new Client({ name: 'test', version: '1' });
  await client.connect(new StdioClientTransport({ command: process.execPath, args: [BIN, 'mcp'], stderr: 'pipe' }));
  try {
    const { tools: listed } = await client.listTools();
    assert.equal(listed.length, 32);
    assert.ok(listed.every((t) => t.annotations.readOnlyHint && !t.annotations.openWorldHint), 'every tool is read-only and closed');
    for (const t of tools) {
      const r = await client.callTool({ name: t.id.replace(/-/g, '_'), arguments: t.examples[1].values });
      assert.equal(r.structuredContent.headline, runTool(t.id, t.examples[1].values).headline);
      assert.ok(r.structuredContent.caveats.length);
    }
    const bad = await client.callTool({ name: 'quote_context', arguments: { quote: 'x' } });
    assert.equal(bad.isError, true);
    await assert.rejects(client.callTool({ name: 'nothing', arguments: {} }), /no tool called/);
  } finally { await client.close(); }
});

const finds = async (client) => {
  const quote = await client.callTool({ name: 'find_tool', arguments: { query: 'quotation left out' } });
  assert.equal(quote.structuredContent.matches[0].tool, 'quote_context');
  // An agent can go straight from the finder to a working call.
  const { tool, exampleInputs } = quote.structuredContent.matches[0];
  assert.equal((await client.callTool({ name: tool, arguments: exampleInputs })).structuredContent.headline, runTool(22, exampleInputs).headline);
  assert.equal((await client.callTool({ name: 'find_tool', arguments: { query: '' } })).structuredContent.matches.length, 8);
  assert.deepEqual((await client.callTool({ name: 'find_tool', arguments: { query: 'zzzz' } })).structuredContent.matches, []);
  assert.equal((await client.callTool({ name: 'find_tool', arguments: {} })).isError, true);
};

test('Connect: the printed settings for each client start a server the official client can use', async () => {
  const printed = await cli(['connect']);
  assert.equal(printed.code, 0);
  for (const id of ['claude-desktop', 'cursor', 'vscode']) {
    const { out } = await cli(['connect', id]);
    const entry = JSON.parse(out.slice(out.indexOf('{'), out.lastIndexOf('}') + 1)).mcpServers['osint-desk'];
    const client = new Client({ name: 'test', version: '1' });
    await client.connect(new StdioClientTransport({ command: entry.command === 'node' ? process.execPath : entry.command, args: entry.args, stderr: 'pipe' }));
    try { await finds(client); } finally { await client.close(); }
  }
  const code = (await cli(['connect', 'claude-code'])).out.split('\n')[3];
  assert.match(code, /^claude mcp add --transport stdio osint-desk -- node \S+osint-desk\.mjs mcp$/);
  assert.match((await cli(['connect', 'other'])).err, /no settings for “other”/);
  const spaced = connections('C:\\My Files\\research\\');
  assert.equal(JSON.parse(spaced[1].text).mcpServers['osint-desk'].args[0], 'C:\\My Files\\research\\bin\\osint-desk.mjs');
  assert.ok(spaced[0].text.includes('"C:\\\\My Files'));
});

test('MCP over HTTP: the official client lists, finds and calls tools at the local address', async () => {
  const client = new Client({ name: 'test', version: '1' });
  await client.connect(new StreamableHTTPClientTransport(new URL(base + '/mcp')));
  try {
    assert.equal((await client.listTools()).tools.length, 32);
    await finds(client);
    for (const t of tools) assert.equal((await client.callTool({ name: t.id.replace(/-/g, '_'), arguments: t.examples[0].values })).structuredContent.headline, runTool(t.id, t.examples[0].values).headline);
  } finally { await client.close(); }
});

test('MCP over HTTP: other websites, wrong versions and wrong methods are refused', async () => {
  const ping = { jsonrpc: '2.0', id: 1, method: 'ping' };
  const h = { 'content-type': 'application/json', accept: 'application/json, text/event-stream' };
  assert.deepEqual((await post('/mcp', ping, h)).body, { jsonrpc: '2.0', id: 1, result: {} });
  assert.equal((await post('/mcp', ping, { ...h, origin: 'https://example.com' })).status, 403);
  assert.equal((await post('/mcp', ping, { ...h, 'mcp-protocol-version': '1999-01-01' })).status, 400);
  assert.equal((await post('/mcp', [ping], h)).status, 400);
  const note = await fetch(base + '/mcp', { method: 'POST', headers: h, body: JSON.stringify({ jsonrpc: '2.0', method: 'notifications/initialized' }) });
  assert.deepEqual([note.status, await note.text()], [202, '']);
  const get = await fetch(base + '/mcp');
  assert.deepEqual([get.status, get.headers.get('allow')], [405, 'POST']);
});

test('MCP: a broken line gets an error and the server keeps going', async () => {
  const r = await cli(['mcp'], 'nonsense\n{"jsonrpc":"2.0","id":1,"method":"ping"}\n');
  const [a, b] = r.out.trim().split('\n').map((l) => JSON.parse(l));
  assert.equal(a.error.code, -32700);
  assert.deepEqual(b, { jsonrpc: '2.0', id: 1, result: {} });
});

test('Local model: without the download, the message says how to get it', async () => {
  await writeFile(join(dir, 'p.csv'), 'id,text\nA,one\nB,two');
  const r = await cli(['meaning', '--passages', 'p.csv'], '', { OSINT_DESK_HOME: join(dir, 'empty') });
  assert.equal(r.code, 2);
  assert.match(r.err, /model fetch|npm install/);
});

const { ready } = await modelStatus();
test('Local model: a paraphrase scores above unrelated text, and results name the model and the rows', { skip: ready ? false : 'the model isn’t downloaded' }, async () => {
  const { status, body } = await post('/api/meaning', { passages: 'id,text\nA,The council will shut the bridge for eleven weeks\nB,The crossing is to be closed by the local authority for nearly three months\nC,Bake the bread until golden' });
  assert.equal(status, 200);
  assert.deepEqual([body.data.pairs[0].a, body.data.pairs[0].b, body.data.pairs[0].lines], ['A', 'B', [2, 3]]);
  assert.match(body.model.sha256, /^[0-9a-f]{64}$/);
  assert.equal(body.model.licence, 'Apache-2.0');
});
