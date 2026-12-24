import { InputError, round } from './core.js';

const CLEAN = /^([+\-−(]?)\s*(?:[£$€¥]|[A-Z]{3}(?=[\s\d]))?\s*([+\-−]?)(\d+|\d{1,3}(?:,\d{3})+)(\.\d+)?\s*(\)?)$/;

/** Reads one number. Returns null when it isn’t one, so callers can report it with its row. */
export function toNumber(raw) {
  const s = String(raw ?? '').trim();
  const m = CLEAN.exec(s);
  if (!m || (m[1] === '(') !== (m[5] === ')') || (m[1] && m[2])) return null;
  const v = Number(m[3].replace(/,/g, '') + (m[4] ?? ''));
  if (!Number.isFinite(v) || v > 1e15) return null;
  const neg = /[-−(]/.test(m[1] + m[2]);
  return { value: neg && v ? -v : v, places: m[4] ? m[4].length - 1 : 0 };
}

/** Reads a numeric cell, or stops with an error that names the row. Blank gives null. */
export function numberIn(row, key, input) {
  if (row[key] === '' || row[key] === undefined) return null;
  const n = toNumber(row[key]);
  if (!n) {
    const hint = /^\d{1,3}(\.\d{3})+,\d+$/.test(row[key]) ? ' Use a full stop for decimals, as in 1234.56.' : ' Use digits, as in 1234.56.';
    throw new InputError(`Line ${row._at.line ?? row._at.record}: “${row[key]}” in “${key}” can’t be read as a number.${hint}`, { input, ...row._at });
  }
  return n;
}

export function setting(raw, input, name, { min = -Infinity, max = Infinity, integer = false, optional = false } = {}) {
  if (optional && String(raw ?? '').trim() === '') return null;
  const n = toNumber(raw);
  if (!n || n.value < min || n.value > max || (integer && !Number.isInteger(n.value))) {
    const range = Number.isFinite(max) ? ` from ${min} to ${max}` : Number.isFinite(min) ? ` of ${min} or more` : '';
    throw new InputError(`${name} must be a ${integer ? 'whole ' : ''}number${range}.`, { input });
  }
  return n.value;
}

/** Adds values without picking up binary rounding dust. */
export function sum(nums) {
  const places = Math.min(10, nums.reduce((a, n) => Math.max(a, n.places ?? 0), 0));
  return round(nums.reduce((a, n) => a + n.value, 0), places);
}

export function median(values) {
  const a = [...values].sort((x, y) => x - y);
  const m = a.length >> 1;
  return a.length % 2 ? a[m] : (a[m - 1] + a[m]) / 2;
}
export const mean = (v) => v.reduce((a, b) => a + b, 0) / v.length;

const SCALE = { thousand: 1e3, k: 1e3, million: 1e6, m: 1e6, mn: 1e6, billion: 1e9, bn: 1e9, b: 1e9 };
/** Reads “£4.2 million”. `half` is half of the last digit shown: the most that rounding can hide. */
export function headlineNumber(raw) {
  const m = /^(.*?\d[\d,]*(?:\.\d+)?\)?)\s*(thousand|million|billion|k|mn|m|bn|b)?$/i.exec(String(raw).trim());
  const n = m && toNumber(m[1]);
  if (!n) return null;
  const scale = m[2] ? SCALE[m[2].toLowerCase()] : 1;
  return { value: round(n.value * scale, 6), half: (scale * 10 ** -n.places) / 2, scaled: scale > 1 };
}
