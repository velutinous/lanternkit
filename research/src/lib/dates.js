import { InputError } from './core.js';

export const DAY = 86400000;
const MONTHS = ['january', 'february', 'march', 'april', 'may', 'june', 'july', 'august', 'september', 'october', 'november', 'december'];
export const monthNumber = (s) => { const k = s.toLowerCase().replace(/\.$/, ''); return k.length < 3 ? 0 : MONTHS.findIndex((m) => m.startsWith(k === 'sept' ? 'sep' : k)) + 1; };
const p2 = (n) => String(n).padStart(2, '0');
const daysIn = (y, m) => new Date(Date.UTC(y, m, 0)).getUTCDate();

/**
 * Reads a date without guessing. Returns { ok:false, reason } for anything missing, impossible or ambiguous.
 * `wall` is the written clock time as if it were UTC; `utc` is set only when an offset was given.
 * [`from`, `to`] is the span of days the text can mean: "2026-03" covers the whole month.
 */
export function readDate(raw) {
  const s = String(raw ?? '').trim();
  if (!s || /^(n\/?a|none|unknown|undated|n\.?d\.?|tbc|-)$/i.test(s)) return { ok: false, missing: true, reason: 'no date given' };
  let m;
  if ((m = /^(\d{4})(\d{2})(\d{2})(\d{2})(\d{2})(\d{2})$/.exec(s))) return make(s, m, 'Z');
  if ((m = /^(\d{4})-(\d{1,2})-(\d{1,2})(?:[T ]+(\d{1,2}):(\d{2})(?::(\d{2})(?:\.\d+)?)?\s*(Z|UTC|GMT|[+\-−]\d{2}:?\d{2})?)?$/i.exec(s))) return make(s, m, m[7]);
  if ((m = /^(\d{4})[-/](\d{1,2})$/.exec(s))) return make(s, [0, m[1], m[2]]);
  if ((m = /^(\d{4})$/.exec(s))) return make(s, m);
  if ((m = /^(\d{1,2})(?:st|nd|rd|th)?\s+([a-z]+)\.?,?\s+(\d{4})$/i.exec(s)) && monthNumber(m[2])) return make(s, [0, m[3], monthNumber(m[2]), m[1]]);
  if ((m = /^([a-z]+)\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})$/i.exec(s)) && monthNumber(m[1])) return make(s, [0, m[3], monthNumber(m[1]), m[2]]);
  if ((m = /^([a-z]+)\.?\s+(\d{4})$/i.exec(s)) && monthNumber(m[1])) return make(s, [0, m[2], monthNumber(m[1])]);
  if ((m = /^(\d{1,2})[/.](\d{1,2})[/.](\d{4})$/.exec(s))) {
    const [a, b] = [+m[1], +m[2]];
    if (a === b || b > 12) return make(s, [0, m[3], a, b]);
    if (a > 12) return make(s, [0, m[3], b, a]);
    return { ok: false, ambiguous: true, reason: `“${s}” could be ${a} ${cap(MONTHS[b - 1])} or ${b} ${cap(MONTHS[a - 1])}. Write it as ${m[3]}-${p2(b)}-${p2(a)} or ${m[3]}-${p2(a)}-${p2(b)}` };
  }
  return { ok: false, reason: `“${s}” isn’t a date this tool can read. Use a form such as 2026-03-14` };
}
const cap = (x) => x[0].toUpperCase() + x.slice(1);

function make(s, m, zone) {
  const [y, mo, d, h, mi, sec] = [1, 2, 3, 4, 5, 6].map((i) => (m[i] === undefined ? null : +m[i]));
  if (y < 1000 || (mo !== null && (mo < 1 || mo > 12)) || (d !== null && (d < 1 || d > daysIn(y, mo)))) return { ok: false, impossible: true, reason: `“${s}” isn’t a real calendar date` };
  if (h !== null && (h > 23 || mi > 59 || (sec ?? 0) > 59)) return { ok: false, impossible: true, reason: `“${s}” has an impossible time` };
  const precision = h !== null ? 'time' : d !== null ? 'day' : mo !== null ? 'month' : 'year';
  let offset = null;
  if (zone) {
    const z = /^([+\-−])(\d{2}):?(\d{2})$/.exec(zone);
    offset = z ? (z[1] === '+' ? 1 : -1) * (+z[2] * 60 + +z[3]) : 0;
    if (z && (+z[2] > 14 || +z[3] > 59)) return { ok: false, impossible: true, reason: `“${s}” has an impossible UTC offset` };
  }
  const wall = Date.UTC(y, (mo ?? 1) - 1, d ?? 1, h ?? 0, mi ?? 0, sec ?? 0);
  const from = Date.UTC(y, (mo ?? 1) - 1, d ?? 1);
  const to = precision === 'year' ? Date.UTC(y, 11, 31) : precision === 'month' ? Date.UTC(y, mo - 1, daysIn(y, mo)) : from;
  return { ok: true, text: s, precision, wall, offset, utc: offset === null ? null : wall - offset * 60000, from, to };
}

/** Reads a date cell. A blank or doubtful date comes back as a reason, for the tool to report. */
export function wholeDay(d) {
  if (!d.ok) return d;
  if (d.precision === 'year' || d.precision === 'month') return { ok: false, vague: true, reason: `“${d.text}” gives only a ${d.precision}` };
  return d;
}

export const iso = (ms) => new Date(ms).toISOString().slice(0, 10);
export const isoTime = (ms) => new Date(ms).toISOString().slice(0, 16).replace('T', ' ');
export const daysBetween = (a, b) => Math.round((b - a) / DAY);
export const weekday = (ms) => ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'][new Date(ms).getUTCDay()];

/** Signed count of Monday-to-Friday days moved. Holidays aren't known, so they aren't removed. */
export function weekdaysBetween(a, b) {
  if (b < a) return -weekdaysBetween(b, a) || 0;
  const n = daysBetween(a, b);
  let c = Math.floor(n / 7) * 5;
  for (let i = Math.floor(n / 7) * 7 + 1; i <= n; i++) { const w = new Date(a + i * DAY).getUTCDay(); if (w && w < 6) c++; }
  return c;
}

const formatters = new Map();
export function checkZone(zone, at) {
  if (/^(utc|gmt|z)$/i.test(zone)) return 'UTC';
  if (!zone.includes('/')) throw new InputError(`Line ${at.line ?? at.record}: “${zone}” isn’t a full time zone name. Short names such as IST or CST mean several zones, so use one like Europe/Dublin or Asia/Kolkata.`, { input: at.input, ...at });
  try { formatter(zone); } catch { throw new InputError(`Line ${at.line ?? at.record}: “${zone}” isn’t a known time zone. Use a name like Europe/Paris.`, { input: at.input, ...at }); }
  return zone;
}
function formatter(zone) {
  if (!formatters.has(zone)) formatters.set(zone, new Intl.DateTimeFormat('en-GB', { timeZone: zone, hourCycle: 'h23', year: 'numeric', month: 'numeric', day: 'numeric', hour: 'numeric', minute: 'numeric', second: 'numeric' }));
  return formatters.get(zone);
}
function offsetAt(utc, zone) {
  const p = Object.fromEntries(formatter(zone).formatToParts(utc).map((x) => [x.type, +x.value]));
  return Date.UTC(p.year, p.month - 1, p.day, p.hour, p.minute, p.second) - utc;
}
/** Every UTC moment that a wall-clock time can mean. Two when clocks go back, none when they go forward. */
export function zonedCandidates(wall, zone) {
  if (zone === 'UTC') return [wall];
  const offsets = new Set([offsetAt(wall - DAY, zone), offsetAt(wall, zone), offsetAt(wall + DAY, zone)]);
  return [...offsets].map((o) => wall - o).filter((u) => offsetAt(u, zone) === wall - u).sort((a, b) => a - b);
}
