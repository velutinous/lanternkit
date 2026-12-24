import { InputError, LIMITS } from './core.js';

const key = (h) => h.trim().toLowerCase().replace(/[\s-]+/g, '_');

/**
 * Reads CSV, TSV, semicolon-separated text or a JSON array of objects.
 * Each row keeps its place in the input (`_at`), so a finding can point back to it.
 */
export function readTable(text, input, { required = [], optional = [], name = input, allowEmpty = false } = {}) {
  text = String(text ?? '');
  if (text.length > LIMITS.chars) throw new InputError(`${name} is longer than ${LIMITS.chars.toLocaleString('en-GB')} characters. Split it into smaller files.`, { input });
  if (!text.trim()) {
    if (allowEmpty) return [];
    throw new InputError(`${name} is empty. Add a header row with ${need(required)}, then one row per line.`, { input });
  }
  const rows = /^\uFEFF?\s*\[\s*[{\]]/.test(text) ? fromJson(text, input, name) : fromCsv(text, input, name);
  const have = rows.headers;
  const missing = required.filter((c) => !have.includes(c));
  if (missing.length) {
    throw new InputError(`${name} needs ${missing.length > 1 ? 'columns' : 'a column'} named ${need(missing)}. It has ${need(have)}.`, { input, line: 1, start: 0, end: rows.headerEnd ?? 0 });
  }
  if (!rows.items.length && !allowEmpty) throw new InputError(`${name} has a header but no rows.`, { input, line: 1 });
  if (rows.items.length > LIMITS.rows) throw new InputError(`${name} has ${rows.items.length.toLocaleString('en-GB')} rows. The limit is ${LIMITS.rows.toLocaleString('en-GB')}.`, { input });
  for (const r of rows.items) for (const c of [...required, ...optional]) r[c] ??= '';
  rows.items.columns = have;
  return rows.items;
}

const need = (cols) => cols.map((c) => `“${c}”`).join(', ');

function fromJson(text, input, name) {
  let data;
  try { data = JSON.parse(text.replace(/^\uFEFF/, '')); } catch (e) {
    throw new InputError(`${name} looks like JSON but can’t be read: ${e.message}`, { input });
  }
  const headers = [];
  const items = data.map((o, i) => {
    if (!o || typeof o !== 'object' || Array.isArray(o)) throw new InputError(`${name}: record ${i + 1} isn’t an object with named fields.`, { input });
    const row = Object.create(null);
    for (const [k, v] of Object.entries(o)) {
      const h = key(k);
      if (v !== null && typeof v === 'object') throw new InputError(`${name}: record ${i + 1} has a nested value in “${k}”. Use plain text or numbers.`, { input });
      if (!headers.includes(h)) headers.push(h);
      row[h] = v === null ? '' : String(v).trim();
    }
    row._at = { record: i + 1 };
    return row;
  });
  return { headers, items };
}

function fromCsv(text, input, name) {
  let i = text.charCodeAt(0) === 0xfeff ? 1 : 0;
  const delim = delimiter(text.slice(i));
  const records = [];
  let line = 1;
  while (i < text.length) {
    const rec = { cells: [], line, start: i, end: i };
    for (;;) {
      let cell = '';
      let j = i;
      while (text[j] === ' ') j++;
      if (text[j] === '"') {
        const open = line;
        i = j + 1;
        for (;;) {
          if (i >= text.length) throw new InputError(`${name}: a quotation mark opened on line ${open} is never closed.`, { input, line: open, start: rec.start, end: Math.min(text.length, rec.start + 200) });
          if (text[i] === '"') { if (text[i + 1] === '"') { cell += '"'; i += 2; continue; } i++; break; }
          if (text[i] === '\n') line++;
          cell += text[i++];
        }
        while (text[i] === ' ' || text[i] === '\r') i++;
        if (i < text.length && text[i] !== delim && text[i] !== '\n') throw new InputError(`${name}, line ${line}: text follows a closing quotation mark. Double any quotation marks inside a quoted cell.`, { input, line, start: rec.start, end: i });
      } else {
        while (i < text.length && text[i] !== delim && text[i] !== '\n') cell += text[i++];
      }
      rec.cells.push(cell.trim());
      if (text[i] === delim) { i++; continue; }
      break;
    }
    rec.end = text[i - 1] === '\r' ? i - 1 : i;
    if (text[i] === '\n') { i++; line++; }
    if (rec.cells.some((c) => c !== '')) records.push(rec);
  }
  const head = records.shift();
  const headers = head.cells.map(key);
  while (headers.at(-1) === '') headers.pop();
  const seen = new Set();
  for (const h of headers) {
    if (seen.has(h)) throw new InputError(h ? `${name} has two columns named “${h}”.` : `${name} has more than one column with no name.`, { input, line: head.line, start: head.start, end: head.end });
    seen.add(h);
  }
  const items = records.map((r) => {
    if (r.cells.slice(headers.length).some((c) => c !== '')) {
      throw new InputError(`${name}, line ${r.line} has ${r.cells.length} cells but the header has ${headers.length}. If a cell contains “${delim === '\t' ? 'tab' : delim}”, put the cell in quotation marks.`, { input, line: r.line, start: r.start, end: r.end });
    }
    const row = Object.create(null);
    headers.forEach((h, n) => { row[h] = r.cells[n] ?? ''; });
    row._at = { line: r.line, start: r.start, end: r.end };
    return row;
  });
  return { headers, items, headerEnd: head.end };
}

function delimiter(text) {
  const first = text.split('\n').find((l) => l.trim()) ?? '';
  const bare = first.replace(/"[^"]*"/g, '');
  const n = (d) => bare.split(d).length - 1;
  return [',', '\t', ';'].reduce((a, b) => (n(b) > n(a) ? b : a));
}

/** Splits a plain list into non-empty lines, each with its place in the text. */
export function readLines(text, input, { name = input, allowEmpty = false } = {}) {
  text = String(text ?? '');
  if (text.length > LIMITS.chars) throw new InputError(`${name} is longer than ${LIMITS.chars.toLocaleString('en-GB')} characters.`, { input });
  const out = [];
  let start = 0;
  text.split('\n').forEach((raw, n) => {
    const t = raw.replace(/^\uFEFF/, '').trim();
    if (t) out.push({ text: t, _at: { line: n + 1, start, end: start + raw.replace(/\r$/, '').length } });
    start += raw.length + 1;
  });
  if (!out.length && !allowEmpty) throw new InputError(`${name} is empty. Put one entry on each line.`, { input });
  if (out.length > LIMITS.rows) throw new InputError(`${name} has more than ${LIMITS.rows.toLocaleString('en-GB')} lines.`, { input });
  return out;
}

export function readText(text, input, { name = input, allowEmpty = false } = {}) {
  text = String(text ?? '');
  if (text.length > LIMITS.chars) throw new InputError(`${name} is longer than ${LIMITS.chars.toLocaleString('en-GB')} characters.`, { input });
  if (!text.trim() && !allowEmpty) throw new InputError(`${name} is empty.`, { input });
  return text;
}

/** Spreadsheet programs run cells that start with these characters as formulas, so they get a leading apostrophe. */
export function csvCell(v) {
  let s = v === null || v === undefined ? '' : String(v);
  if (/^[=+\-@\t\r]/.test(s) && !/^[+-]?\d[\d.,]*%?$/.test(s)) s = "'" + s;
  return /[",\n\r]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
}
export const toCsv = (headers, rows) => [headers, ...rows].map((r) => r.map(csvCell).join(',')).join('\r\n') + '\r\n';
