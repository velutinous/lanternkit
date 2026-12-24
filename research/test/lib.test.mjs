import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { test } from 'node:test';
import { InputError, fmt, round } from '../src/lib/core.js';
import { csvCell, readTable, toCsv } from '../src/lib/csv.js';
import { readDate, weekdaysBetween, zonedCandidates } from '../src/lib/dates.js';
import { headlineNumber, sum, toNumber } from '../src/lib/num.js';
import { sha256 } from '../src/lib/sha256.js';
import { diff, sentences, words } from '../src/lib/text.js';
import { convert, findUnit } from '../src/lib/units.js';

const T = (s, o = {}) => readTable(s, 'x', { name: 'Rows', ...o });

test('CSV: quotes, line breaks in cells, other separators, BOM, CRLF and row positions', () => {
  const s = '\uFEFFid,text\r\n1,"a, ""b""\nc"\r\n\r\n2,plain\r\n';
  const r = T(s);
  assert.deepEqual(r.map((x) => [x.id, x.text, x._at.line]), [['1', 'a, "b"\nc', 2], ['2', 'plain', 5]]);
  assert.equal(s.slice(r[1]._at.start, r[1]._at.end), '2,plain');
  assert.equal(T('id\ttext\n1\ta,b')[0].text, 'a,b');
  assert.equal(T('id;text\n1;a,b')[0].text, 'a,b');
  assert.equal(T('[{"ID":1,"Text":null}]')[0].id, '1');
  assert.equal(T('Award Id,x\n7,1')[0].award_id, '7');
});

test('CSV: malformed input names the line', () => {
  const bad = (s, re, line, o) => assert.throws(() => T(s, o), (e) => e instanceof InputError && re.test(e.message) && (line === undefined || e.line === line));
  bad('id,text\n1,"open', /never closed/, 2);
  bad('id,text\n1,a,b', /3 cells but the header has 2/, 2);
  bad('id,id\n1,2', /two columns named “id”/, 1);
  bad('a,b\n1,2', /needs a column named “id”.*It has “a”, “b”/s, 1, { required: ['id'] });
  bad('  \n', /is empty/);
  bad('id\n', /no rows/);
  bad('[{"a":{"b":1}}]', /nested value/);
  bad('[{"a":1},', /can’t be read/);
  bad('id\n' + '1\n'.repeat(5001), /5,000/);
  bad('x'.repeat(1_000_001), /longer than/);
});

test('CSV: column names from Object.prototype are ordinary text', () => {
  const r = T('id,__proto__,constructor\n1,a,b')[0];
  assert.equal(r.constructor, 'b');
  assert.equal({}.polluted, undefined);
  assert.throws(() => T('id\n1', { required: ['constructor'] }), InputError);
});

test('CSV export guards spreadsheet formulas but keeps numbers', () => {
  assert.equal(csvCell('=1+1'), "'=1+1");
  assert.equal(csvCell('@x'), "'@x");
  assert.equal(csvCell('-5.2%'), '-5.2%');
  assert.equal(toCsv(['a'], [['x,"y"\nz']]), 'a\r\n"x,""y""\nz"\r\n');
});

test('Numbers: strict reading, brackets, currency, grouping and exact sums', () => {
  const v = (s) => toNumber(s)?.value ?? null;
  assert.deepEqual(['1,234.5', '£1,250', 'GBP 9', '(1,500)', '-3', '−3', '0'].map(v), [1234.5, 1250, 9, -1500, -3, -3, 0]);
  assert.deepEqual(['1.234,56', '12,34', '1e5', '', 'abc', '(5', '5)', '1 000', '9999999999999999', '--5'].map(v), Array(10).fill(null));
  assert.equal(sum(['0.1', '0.2'].map(toNumber)), 0.3);
  assert.deepEqual(headlineNumber('£4.2 million'), { value: 4200000, half: 50000, scaled: true });
  assert.equal(headlineNumber('lots'), null);
  assert.equal(round(1.005, 2), 1.01);
  assert.equal(fmt(-1234567.891), '−1,234,567.89');
  assert.equal(fmt(-0.001), '0');
});

test('Dates: real, vague, ambiguous and impossible', () => {
  const p = (s) => { const d = readDate(s); return d.ok ? [d.precision, new Date(d.from).toISOString().slice(0, 10), new Date(d.to).toISOString().slice(0, 10)].join(' ') : d.missing ? 'missing' : d.ambiguous ? 'ambiguous' : d.impossible ? 'impossible' : 'unreadable'; };
  assert.equal(p('2028-02-29'), 'day 2028-02-29 2028-02-29');
  assert.equal(p('2026-02-29'), 'impossible');
  assert.equal(p('2026-13-01'), 'impossible');
  assert.equal(p('March 2024'), 'month 2024-03-01 2024-03-31');
  assert.equal(p('2024'), 'year 2024-01-01 2024-12-31');
  assert.equal(p('3rd Sept 2025'), 'day 2025-09-03 2025-09-03');
  assert.equal(p('May 4, 2025'), 'day 2025-05-04 2025-05-04');
  assert.equal(p('03/04/2026'), 'ambiguous');
  assert.equal(p('25/04/2026'), 'day 2026-04-25 2026-04-25');
  assert.equal(p('04/04/2026'), 'day 2026-04-04 2026-04-04');
  assert.equal(p(''), 'missing');
  assert.equal(p('soon'), 'unreadable');
  assert.equal(p('2026-01-01T24:00Z'), 'impossible');
  assert.equal(p('2026-01-01T10:00+19:00'), 'impossible');
  assert.equal(readDate('2026-01-01T12:30+01:00').utc, Date.UTC(2026, 0, 1, 11, 30));
  assert.equal(readDate('20260312101500').utc, Date.UTC(2026, 2, 12, 10, 15));
});

test('Time zones: clock changes give two moments or none', () => {
  assert.equal(zonedCandidates(Date.UTC(2025, 9, 26, 1, 30), 'Europe/London').length, 2);
  assert.equal(zonedCandidates(Date.UTC(2026, 2, 29, 1, 30), 'Europe/London').length, 0);
  assert.deepEqual(zonedCandidates(Date.UTC(2026, 0, 1, 5, 30), 'Asia/Kolkata'), [Date.UTC(2026, 0, 1)]);
});

test('Weekday counts agree with counting one day at a time', () => {
  const slow = (a, b) => { let n = 0; for (let t = a + 864e5; t <= b; t += 864e5) if (new Date(t).getUTCDay() % 6) n++; return n; };
  const base = Date.UTC(2026, 0, 1);
  for (let s = 0; s < 7; s++) for (let n = 0; n < 40; n++) { const [a, b] = [base + s * 864e5, base + (s + n) * 864e5]; assert.equal(weekdaysBetween(a, b), slow(a, b)); assert.equal(weekdaysBetween(b, a) + 0, -slow(a, b) + 0); }
});

test('SHA-256 agrees with Node for many lengths and scripts', () => {
  for (const s of ['', 'abc', 'é日本🌍', ...Array.from({ length: 140 }, (_, i) => 'x'.repeat(i))]) assert.equal(sha256(s), createHash('sha256').update(s).digest('hex'));
});

test('Units: conversions, vague units and case', () => {
  const c = (v, a, b) => convert(v, findUnit(a), findUnit(b));
  assert.equal(c(1, 'mi', 'km'), 1.609344);
  assert.equal(c(212, '°F', '°C'), 100);
  assert.equal(c(0, 'K', '°C'), -273.15);
  assert.equal(c(1, 'GiB', 'MB'), 1073.741824);
  assert.equal(c(5, 'mg/L', 'µg/L'), 5000);
  assert.equal(findUnit('Kilometres').dim, 'length');
  for (const u of ['ton', 'gallons', 'ppm', 'mw', '', 'furlong', 'constructor']) assert.ok(findUnit(u).error, u);
  assert.equal(findUnit('mW').factor * 1e9, findUnit('MW').factor);
});

test('Text: sentences keep abbreviations together, and diffs rebuild both sides', () => {
  assert.deepEqual(sentences('Dr. Lee spoke at 3.30 p.m. on Monday. It was no. 5! Was it?').map((s) => s.text), ['Dr. Lee spoke at 3.30 p.m. on Monday.', 'It was no. 5!', 'Was it?']);
  assert.deepEqual(words('Café’s 1,200 don’t 40%').map((w) => w.w), ["cafe's", '1,200', "don't", '40%']);
  let seed = 7;
  const rnd = (n) => (seed = (seed * 1103515245 + 12345) % 2147483648) % n;
  for (let k = 0; k < 200; k++) {
    const [a, b] = [0, 0].map(() => Array.from({ length: rnd(12) }, () => 'abc'[rnd(3)]));
    const ops = diff(a, b);
    assert.deepEqual(ops.filter((o) => o.op !== 'add').map((o) => a[o.a]), a);
    assert.deepEqual(ops.filter((o) => o.op !== 'del').map((o) => b[o.b]), b);
    assert.ok(ops.every((o) => o.op !== 'same' || a[o.a] === b[o.b]));
  }
});
