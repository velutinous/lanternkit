import { InputError, LIMITS } from './core.js';

/** Words with their place in the text. Case, accents and curly quotes are folded for comparison only. */
export function words(text) {
  const out = [];
  const re = /[\p{L}\p{N}]+(?:['’][\p{L}]+)*(?:[.,]\d+)*%?/gu;
  for (let m; (m = re.exec(text)); ) out.push({ w: fold(m[0]), raw: m[0], start: m.index, end: m.index + m[0].length });
  return out;
}
export const fold = (s) => s.normalize('NFKD').replace(/\p{M}/gu, '').replace(/[’‘]/g, "'").replace(/[“”]/g, '"').toLowerCase();

const ABBR = /(?:\b(?:mr|mrs|ms|dr|prof|st|no|vs|etc|e\.g|i\.e|approx|inc|ltd|co|fig|dept|jan|feb|mar|apr|jun|jul|aug|sept?|oct|nov|dec)|\b\p{L})\.$/iu;
/** Splits prose into sentences, keeping offsets. Line breaks with a blank line always end one. */
export function sentences(text) {
  const out = [];
  let start = 0;
  const push = (end) => {
    const raw = text.slice(start, end);
    const lead = raw.length - raw.trimStart().length;
    if (raw.trim()) out.push({ text: raw.trim(), start: start + lead, end: start + raw.trimEnd().length });
    start = end;
  };
  const re = /[.!?…]+["”’')\]]*(?=\s|$)|\n\s*\n/g;
  for (let m; (m = re.exec(text)); ) {
    const end = m.index + m[0].length;
    const next = text.slice(end).trimStart()[0] ?? '';
    if (m[0][0] === '.' && (ABBR.test(text.slice(Math.max(0, m.index - 12), m.index + 1)) || /\p{Ll}/u.test(next))) continue;
    push(end);
  }
  push(text.length);
  return out;
}

export function shingles(ws, n = 3) {
  const s = new Set();
  for (let i = 0; i + n <= ws.length; i++) s.add(ws.slice(i, i + n).map((x) => x.w).join(' '));
  return s;
}
export function overlap(a, b) {
  let shared = 0;
  for (const x of a) if (b.has(x)) shared++;
  return { shared, jaccard: shared / (a.size + b.size - shared || 1), containment: shared / (Math.min(a.size, b.size) || 1) };
}

/** Longest common subsequence as edit steps: same, del (only in a), add (only in b). */
export function diff(a, b, eq = (x, y) => x === y) {
  let s = 0;
  while (s < a.length && s < b.length && eq(a[s], b[s])) s++;
  let ea = a.length;
  let eb = b.length;
  while (ea > s && eb > s && eq(a[ea - 1], b[eb - 1])) { ea--; eb--; }
  const n = ea - s;
  const m = eb - s;
  if ((n + 1) * (m + 1) > LIMITS.cells) throw new InputError('These texts differ in too many places to compare exactly. Compare a shorter section.');
  const w = m + 1;
  const t = new Uint16Array((n + 1) * w);
  for (let i = n - 1; i >= 0; i--) for (let j = m - 1; j >= 0; j--) t[i * w + j] = eq(a[s + i], b[s + j]) ? t[(i + 1) * w + j + 1] + 1 : Math.max(t[(i + 1) * w + j], t[i * w + j + 1]);
  const ops = [];
  for (let i = 0; i < s; i++) ops.push({ op: 'same', a: i, b: i });
  let i = 0;
  let j = 0;
  while (i < n || j < m) {
    if (i < n && j < m && eq(a[s + i], b[s + j])) ops.push({ op: 'same', a: s + i++, b: s + j++ });
    else if (i < n && (j >= m || t[(i + 1) * w + j] >= t[i * w + j + 1])) ops.push({ op: 'del', a: s + i++ });
    else ops.push({ op: 'add', b: s + j++ });
  }
  for (let k = 0; k < a.length - ea; k++) ops.push({ op: 'same', a: ea + k, b: eb + k });
  return ops;
}

/** Runs of consecutive matching words, longest first. */
export function sharedRuns(a, b, min = 5) {
  const at = new Map();
  b.forEach((x, j) => { if (!at.has(x.w)) at.set(x.w, []); at.get(x.w).push(j); });
  let prev = new Map();
  const runs = [];
  a.forEach((x, i) => {
    const cur = new Map();
    for (const j of at.get(x.w) ?? []) {
      const len = (prev.get(j - 1) ?? 0) + 1;
      cur.set(j, len);
      if (len >= min && a[i + 1]?.w !== undefined ? a[i + 1].w !== b[j + 1]?.w : len >= min) runs.push({ len, a: i - len + 1, b: j - len + 1 });
    }
    prev = cur;
  });
  const usedA = new Set();
  return runs.sort((x, y) => y.len - x.len || x.a - y.a).filter((r) => {
    for (let k = 0; k < r.len; k++) if (usedA.has(r.a + k)) return false;
    for (let k = 0; k < r.len; k++) usedA.add(r.a + k);
    return true;
  });
}

/** Turns word-level edit steps into readable marked segments, using each side's own spelling and spacing. */
export function diffSegments(textA, wa, textB, wb) {
  const ops = diff(wa, wb, (x, y) => x.w === y.w);
  const out = [];
  const add = (mark, text) => { if (!text) return; const l = out.at(-1); if (l && l.mark === mark) l.text += text; else out.push({ mark, text }); };
  const tail = (t, ws, i) => t.slice(ws[i].end, i + 1 < ws.length ? ws[i + 1].start : t.length);
  if (wb.length) add('', textB.slice(0, wb[0].start));
  for (const o of ops) {
    if (o.op === 'same') add('', textB.slice(wb[o.b].start, wb[o.b].end) + tail(textB, wb, o.b));
    else if (o.op === 'add') add('add', textB.slice(wb[o.b].start, wb[o.b].end) + tail(textB, wb, o.b));
    else add('del', textA.slice(wa[o.a].start, wa[o.a].end) + (tail(textA, wa, o.a) || ' '));
  }
  return { ops, segments: out };
}
