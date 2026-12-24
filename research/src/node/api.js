// Local API and gallery. It listens on this computer only.
import { createServer } from 'node:http';
import { readFile } from 'node:fs/promises';
import { InputError } from '../lib/core.js';
import { VERSION } from '../lib/version.js';
import { describe, findTool, runTool, tools } from '../registry.js';
import { handle, VERSIONS } from './mcp.js';
import { compareMeaning, modelStatus } from './meaning.js';
import { runBatch } from './run.js';

const MAX_BODY = 8_000_000;
const PAGE = new URL('../../gallery/index.html', import.meta.url);

class Refused extends Error { constructor(status, message) { super(message); this.status = status; } }

async function body(req) {
  if (!/^application\/json\b/i.test(req.headers['content-type'] ?? '')) throw new Refused(415, 'Send JSON with the header content-type: application/json.');
  const parts = [];
  let size = 0;
  for await (const p of req) { size += p.length; if (size > MAX_BODY) throw new Refused(413, 'The request is over 8 MB.'); parts.push(p); }
  let v;
  try { v = JSON.parse(Buffer.concat(parts).toString('utf8')); } catch { throw new Refused(400, 'The request body isn’t valid JSON.'); }
  if (!v || typeof v !== 'object' || Array.isArray(v)) throw new Refused(400, 'The request body must be a JSON object.');
  return v;
}

async function answer(req, url) {
  const [, , what, id] = url.pathname.split('/');
  const get = req.method === 'GET';
  const tool = () => { const t = findTool(id ?? ''); if (!t) throw new Refused(404, `There is no tool called “${id ?? ''}”. GET /api/tools lists them.`); return t; };
  if (what === 'status' && get) return { app: 'osint-desk', version: VERSION, tools: tools.length, model: await modelStatus() };
  if (what === 'tools' && get) return id ? { ...describe(tool()), exampleInputs: tool().examples.map((e) => e.values) } : { tools: tools.map(describe) };
  if (what === 'run' && !get) return runTool(tool().id, (await body(req)).inputs);
  if (what === 'batch' && !get) return runBatch(tool().id, (await body(req)).items);
  if (what === 'meaning' && !id && !get) return compareMeaning({ passages: String((await body(req)).passages ?? '') });
  throw new Refused(['status', 'tools', 'run', 'batch', 'meaning'].includes(what) ? 405 : 404, 'There is nothing at this address for that method.');
}

export function serve({ port = 4750 } = {}) {
  const server = createServer(async (req, res) => {
    const send = (status, type, text) => { res.writeHead(status, { 'content-type': type, 'x-content-type-options': 'nosniff', 'cache-control': 'no-store', 'referrer-policy': 'no-referrer', 'x-frame-options': 'DENY' }); res.end(text); };
    const json = (status, v) => send(status, 'application/json; charset=utf-8', JSON.stringify(v));
    try {
      // Only this computer's own names are accepted, so another website can't reach the API through the browser.
      const local = [`127.0.0.1:${server.address().port}`, `localhost:${server.address().port}`];
      if (!local.includes(req.headers.host)) throw new Refused(403, 'Use the 127.0.0.1 address.');
      if (req.headers.origin && !local.some((l) => req.headers.origin === `http://${l}`)) throw new Refused(403, 'Requests from other websites are refused.');
      const url = new URL(req.url, 'http://127.0.0.1');
      if (req.method === 'GET' && (url.pathname === '/' || url.pathname === '/index.html')) return send(200, 'text/html; charset=utf-8', await readFile(PAGE));
      if (url.pathname === '/mcp') {
        // MCP over HTTP: one JSON answer for each request, no sessions and no event stream.
        if (req.method !== 'POST') { res.setHeader('allow', 'POST'); throw new Refused(405, 'Send MCP messages with POST.'); }
        const v = req.headers['mcp-protocol-version'];
        if (v !== undefined && !VERSIONS.includes(v)) throw new Refused(400, `This server speaks MCP ${VERSIONS.join(', ')}.`);
        const out = await handle(await body(req));
        if (!out) { res.writeHead(202, { 'cache-control': 'no-store' }); return res.end(); }
        return json(200, out);
      }
      if (!url.pathname.startsWith('/api/')) throw new Refused(404, 'Not found.');
      json(200, await answer(req, url));
    } catch (e) {
      if (e instanceof InputError) return json(422, { error: e.message, input: e.input, line: e.line });
      if (e instanceof Refused) return json(e.status, { error: e.message });
      console.error(e);
      json(500, { error: 'Something went wrong in the tool. The details are in the terminal.' });
    }
  });
  return new Promise((ok, no) => server.once('error', no).listen(port, '127.0.0.1', () => ok(server)));
}
