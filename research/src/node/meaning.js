// Optional: compares passages by meaning with a small language model that runs on this computer.
import { createHash } from 'node:crypto';
import { createReadStream } from 'node:fs';
import { mkdir, readFile, rename, rm, stat, writeFile } from 'node:fs/promises';
import { homedir } from 'node:os';
import { join } from 'node:path';
import { gunzipSync } from 'node:zlib';
import { InputError, col, fmt, plural, ref, table } from '../lib/core.js';
import { readTable } from '../lib/csv.js';
import { overlap, shingles, words } from '../lib/text.js';

export const MODEL = {
  name: 'all-MiniLM-L6-v2 (ONNX)',
  origin: 'https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2',
  download: 'https://chroma-onnx-models.s3.amazonaws.com/all-MiniLM-L6-v2/onnx.tar.gz',
  sha256: '913d7300ceae3b2dbc2c50d1de4baacab4be7b9380491c27fab7418616a16ec3',
  licence: 'Apache-2.0',
  megabytes: 83,
  language: 'Trained mostly on English',
};
const MAX_TOKENS = 256;
const dir = () => process.env.OSINT_DESK_HOME || join(homedir(), '.cache', 'osint-desk');
const need = ['model.onnx', 'vocab.txt'];

export async function modelStatus() {
  const found = await Promise.all(need.map((f) => stat(join(dir(), f)).then(() => true, () => false)));
  const runtime = await import('onnxruntime-node').then(() => true, () => false);
  return { ...MODEL, folder: dir(), downloaded: found.every(Boolean), runtime, ready: found.every(Boolean) && runtime };
}

const digest = (path) => new Promise((ok, no) => { const h = createHash('sha256'); createReadStream(path).on('data', (d) => h.update(d)).on('end', () => ok(h.digest('hex'))).on('error', no); });

/** Downloads the model once, checks it against the pinned checksum, then unpacks the two files it needs. */
export async function fetchModel(say = () => {}) {
  await mkdir(dir(), { recursive: true });
  const part = join(dir(), 'onnx.tar.gz.part');
  say(`Downloading ${MODEL.name}, about ${MODEL.megabytes} MB, licence ${MODEL.licence}`);
  const res = await fetch(MODEL.download);
  if (!res.ok) throw new Error(`The model download failed with status ${res.status}.`);
  await writeFile(part, Buffer.from(await res.arrayBuffer()));
  const got = await digest(part);
  if (got !== MODEL.sha256) { await rm(part, { force: true }); throw new Error('The downloaded model doesn’t match its pinned checksum, so it was deleted.'); }
  const tar = gunzipSync(await readFile(part));
  for (let o = 0; o + 512 <= tar.length && tar[o]; ) {
    const name = tar.toString('utf8', o, o + 100).replace(/\0.*$/s, '');
    const size = parseInt(tar.toString('ascii', o + 124, o + 136), 8);
    const base = need.find((f) => name.endsWith('/' + f) || name === f);
    if (base) { await writeFile(join(dir(), base + '.part'), tar.subarray(o + 512, o + 512 + size)); await rename(join(dir(), base + '.part'), join(dir(), base)); }
    o += 512 + Math.ceil(size / 512) * 512;
  }
  await rm(part, { force: true });
  say(`Checksum matched. Saved in ${dir()}`);
  return modelStatus();
}

let loaded = null;
async function load() {
  const s = await modelStatus();
  if (!s.runtime) throw new InputError('Comparing by meaning needs onnxruntime-node. Run “npm install” in the research folder.');
  if (!s.downloaded) throw new InputError('The language model isn’t downloaded yet. Run “node bin/osint-desk.mjs model fetch”.');
  loaded ??= (async () => {
    const ort = (await import('onnxruntime-node')).default;
    const vocab = new Map((await readFile(join(dir(), 'vocab.txt'), 'utf8')).split('\n').map((w, i) => [w.trim(), i]));
    return { ort, vocab, session: await ort.InferenceSession.create(join(dir(), 'model.onnx')) };
  })();
  loaded.catch(() => { loaded = null; });
  return loaded;
}

/** BERT uncased word pieces. */
export function tokenize(text, vocab) {
  const clean = text.normalize('NFD').replace(/\p{Mn}/gu, '').toLowerCase();
  const ids = [];
  for (const w of clean.match(/[\p{L}\p{N}]+|[^\s\p{L}\p{N}]/gu) ?? []) {
    const parts = [];
    let s = 0;
    while (s < w.length) {
      let e = w.length;
      while (e > s && !vocab.has((s ? '##' : '') + w.slice(s, e))) e--;
      if (e === s) { parts.length = 0; parts.push(vocab.get('[UNK]')); break; }
      parts.push(vocab.get((s ? '##' : '') + w.slice(s, e)));
      s = e;
    }
    ids.push(...parts);
  }
  return ids;
}

async function embed(texts) {
  const { ort, vocab, session } = await load();
  const out = [];
  let cut = 0;
  for (const t of texts) {
    let ids = tokenize(t, vocab);
    if (ids.length > MAX_TOKENS - 2) { ids = ids.slice(0, MAX_TOKENS - 2); cut++; }
    ids = [vocab.get('[CLS]'), ...ids, vocab.get('[SEP]')];
    const n = ids.length;
    const big = (a) => new ort.Tensor('int64', BigInt64Array.from(a, BigInt), [1, n]);
    const res = await session.run({ input_ids: big(ids), attention_mask: big(ids.map(() => 1)), token_type_ids: big(ids.map(() => 0)) });
    const { data, dims } = res[session.outputNames[0]];
    const d = dims[2];
    const v = new Float64Array(d);
    for (let i = 0; i < n; i++) for (let k = 0; k < d; k++) v[k] += data[i * d + k];
    const len = Math.hypot(...v);
    out.push(v.map((x) => x / len));
  }
  return { vectors: out, cut };
}

/** Ranks every pair of passages by meaning, beside how much wording they share, with links back to the rows. */
export async function compareMeaning({ passages, limit = 25 }) {
  const rows = readTable(passages, 'passages', { name: 'Passages', required: ['id', 'text'] });
  if (rows.length < 2) throw new InputError('Add at least two passages to compare.', { input: 'passages' });
  if (rows.length > 200) throw new InputError('Compare up to 200 passages at a time.', { input: 'passages' });
  const { vectors, cut } = await embed(rows.map((r) => r.text));
  const sh = rows.map((r) => shingles(words(r.text)));
  const pairs = [];
  for (let i = 0; i < rows.length; i++) for (let j = i + 1; j < rows.length; j++) pairs.push({ a: rows[i], b: rows[j], meaning: vectors[i].reduce((s, x, k) => s + x * vectors[j][k], 0), wording: overlap(sh[i], sh[j]).containment });
  pairs.sort((x, y) => y.meaning - x.meaning);
  const at = (r) => ref('passages', r._at, r.id);
  return {
    headline: `Closest in meaning: ${pairs[0].a.id} and ${pairs[0].b.id}, score ${fmt(pairs[0].meaning)}`,
    blocks: [table('Pairs by meaning', [col('a', 'Passage'), col('b', 'Compared with'), col('m', 'Meaning, −1 to 1', 'num'), col('w', 'Shared wording', 'num')], pairs.slice(0, limit).map((p) => ({ a: p.a.id, b: p.b.id, m: fmt(p.meaning), w: `${fmt(p.wording * 100, 0)}%`, _refs: [at(p.a), at(p.b)] })))],
    caveats: [`Scores come from ${MODEL.name}, run on this computer. They are the model’s estimate, not evidence that one text came from another.`, 'A statement and its opposite can score as close, because they are about the same thing. Read both passages.', `${MODEL.language}. There is no score that means “the same”.`, ...(cut ? [`${plural(cut, 'passage')} ran past ${MAX_TOKENS} word pieces. Only the start was compared.`] : [])],
    model: { name: MODEL.name, origin: MODEL.origin, sha256: MODEL.sha256, licence: MODEL.licence, ranOn: 'this computer' },
    data: { pairs: pairs.slice(0, limit).map((p) => ({ a: p.a.id, b: p.b.id, meaning: Number(p.meaning.toFixed(4)), sharedWording: Number(p.wording.toFixed(4)), lines: [p.a._at.line ?? null, p.b._at.line ?? null] })) },
  };
}
