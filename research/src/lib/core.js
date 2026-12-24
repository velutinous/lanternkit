// Shared result and error shapes. Every tool returns plain data; nothing here builds HTML.

export const LIMITS = { chars: 1_000_000, rows: 5000, cells: 16_000_000 };

/** A problem with something the person typed. `input` names the field, `line` is 1-based. */
export class InputError extends Error {
  constructor(message, { input = null, line = null, start = null, end = null } = {}) {
    super(message);
    this.name = 'InputError';
    Object.assign(this, { input, line, start, end });
  }
}

/** Points at the exact input behind a finding. */
export const ref = (input, at, label) => ({
  input,
  label: label ?? (at.line ? `line ${at.line}` : `record ${at.record}`),
  line: at.line ?? null,
  start: at.start ?? null,
  end: at.end ?? null,
});

/** A range inside a plain text input. */
export const span = (input, text, start, end, label) => {
  const line = text.slice(0, start).split('\n').length;
  return { input, label: label ?? `line ${line}`, line, start, end };
};

// flag: needs attention. unsure: the input can’t settle it. ok: checked and fine. info: context.
export const finding = (level, text, refs = []) => ({ level, text, refs: refs.slice(0, 12) });

export const col = (key, label, type = 'text') => ({ key, label, type });
export const table = (title, columns, rows, extra = {}) => ({ type: 'table', title, columns, rows, ...extra });
export const bars = (title, items, extra = {}) => ({ type: 'bars', title, items, ...extra });
export const passage = (title, segments, extra = {}) => ({ type: 'passage', title, segments, ...extra });
export const strip = (title, points, extra = {}) => ({ type: 'strip', title, points, ...extra });
export const documentBlock = (title, text) => ({ type: 'document', title, text });

export const plural = (n, one, many = one + 's') => `${fmt(n)} ${n === 1 ? one : many}`;
export const list = (a) => (a.length < 2 ? a.join('') : `${a.slice(0, -1).join(', ')} and ${a.at(-1)}`);
export const quoted = (s, max = 60) => `“${s.length > max ? s.slice(0, max - 1).trimEnd() + '…' : s}”`;
export const signed = (n, d) => (n > 0 ? '+' : n < 0 ? '−' : '') + fmt(Math.abs(n), d);

/** Fixed en-GB style formatting, so results are the same on every machine. */
export function fmt(n, max = 2) {
  if (n === null || n === undefined || Number.isNaN(n)) return '';
  const [i, f] = Math.abs(round(n, max)).toFixed(max).split('.');
  const frac = f ? f.replace(/0+$/, '') : '';
  const s = i.replace(/\B(?=(\d{3})+(?!\d))/g, ',') + (frac ? '.' + frac : '');
  return round(n, max) < 0 ? '−' + s : s;
}

export function round(n, places = 0) {
  if (!Number.isFinite(n)) return n;
  const f = 10 ** places;
  const v = (Math.sign(n) * Math.round(Math.abs(n) * f * (1 + Number.EPSILON))) / f;
  return v === 0 ? 0 : v;
}

export const pct = (x, d = 1) => fmt(x * 100, d) + '%';

/** Groups items by key, keeping first-seen order. */
export function groupBy(items, key) {
  const m = new Map();
  for (const x of items) {
    const k = key(x);
    if (!m.has(k)) m.set(k, []);
    m.get(k).push(x);
  }
  return m;
}

export class Union {
  constructor(n) { this.p = Array.from({ length: n }, (_, i) => i); }
  find(i) { while (this.p[i] !== i) i = this.p[i] = this.p[this.p[i]]; return i; }
  join(a, b) { a = this.find(a); b = this.find(b); if (a !== b) this.p[Math.max(a, b)] = Math.min(a, b); }
}
