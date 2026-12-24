import { round } from './core.js';

// Each unit: dimension and factor to that dimension's base unit. Case matters where it changes the meaning.
const table = {
  length: ['m', { m: 1, metre: 1, metres: 1, meter: 1, meters: 1, km: 1000, kilometre: 1000, kilometres: 1000, kilometer: 1000, kilometers: 1000, cm: 0.01, mm: 0.001, 'µm': 1e-6, um: 1e-6, nm: 1e-9, in: 0.0254, inch: 0.0254, inches: 0.0254, ft: 0.3048, foot: 0.3048, feet: 0.3048, yd: 0.9144, yard: 0.9144, yards: 0.9144, mi: 1609.344, mile: 1609.344, miles: 1609.344, nmi: 1852, 'nautical mile': 1852, 'nautical miles': 1852 }],
  mass: ['kg', { kg: 1, kilogram: 1, kilograms: 1, g: 0.001, gram: 0.001, grams: 0.001, mg: 1e-6, 'µg': 1e-9, ug: 1e-9, t: 1000, tonne: 1000, tonnes: 1000, kt: 1e6, Mt: 1e9, lb: 0.45359237, lbs: 0.45359237, pound: 0.45359237, pounds: 0.45359237, oz: 0.028349523125, ounce: 0.028349523125, ounces: 0.028349523125, st: 6.35029318, stone: 6.35029318, 'long ton': 1016.0469088, 'long tons': 1016.0469088, 'short ton': 907.18474, 'short tons': 907.18474 }],
  area: ['m²', { m2: 1, 'm²': 1, sqm: 1, 'square metres': 1, 'square meters': 1, km2: 1e6, 'km²': 1e6, 'square kilometres': 1e6, cm2: 1e-4, 'cm²': 1e-4, ha: 1e4, hectare: 1e4, hectares: 1e4, acre: 4046.8564224, acres: 4046.8564224, 'sq ft': 0.09290304, ft2: 0.09290304, 'ft²': 0.09290304, 'square feet': 0.09290304, 'sq mi': 2589988.110336, 'square miles': 2589988.110336 }],
  volume: ['L', { L: 1, l: 1, litre: 1, litres: 1, liter: 1, liters: 1, mL: 0.001, ml: 0.001, cL: 0.01, cl: 0.01, ML: 1e6, megalitres: 1e6, m3: 1000, 'm³': 1000, 'cubic metres': 1000, cm3: 0.001, 'cm³': 0.001, 'us gallon': 3.785411784, 'us gallons': 3.785411784, 'imperial gallon': 4.54609, 'imperial gallons': 4.54609, ft3: 28.316846592, 'ft³': 28.316846592, 'acre-feet': 1233481.83754752 }],
  time: ['s', { s: 1, sec: 1, second: 1, seconds: 1, ms: 0.001, min: 60, minute: 60, minutes: 60, h: 3600, hr: 3600, hour: 3600, hours: 3600, d: 86400, day: 86400, days: 86400, week: 604800, weeks: 604800 }],
  speed: ['m/s', { 'm/s': 1, 'km/h': 1 / 3.6, kph: 1 / 3.6, mph: 0.44704, kn: 1852 / 3600, knot: 1852 / 3600, knots: 1852 / 3600 }],
  energy: ['kWh', { J: 1 / 3.6e6, kJ: 1 / 3600, MJ: 1 / 3.6, GJ: 1000 / 3.6, Wh: 0.001, kWh: 1, MWh: 1000, GWh: 1e6, TWh: 1e9, kcal: 4184 / 3.6e6 }],
  power: ['kW', { W: 0.001, kW: 1, MW: 1000, GW: 1e6, mW: 1e-6 }],
  data: ['MB', { B: 1e-6, bytes: 1e-6, kB: 0.001, KB: 0.001, MB: 1, GB: 1000, TB: 1e6, KiB: 1024e-6, MiB: 1.048576, GiB: 1073.741824, TiB: 1099511.627776, Mb: 0.125, Gb: 125 }],
  pressure: ['kPa', { Pa: 0.001, hPa: 0.1, kPa: 1, MPa: 1000, mbar: 0.1, bar: 100, psi: 6.894757293168, atm: 101.325 }],
  'mass concentration': ['µg/m³', { 'µg/m³': 1, 'µg/m3': 1, 'ug/m3': 1, 'mg/m³': 1000, 'mg/m3': 1000, 'µg/L': 1000, 'ug/L': 1000, 'µg/l': 1000, 'ug/l': 1000, 'mg/L': 1e6, 'mg/l': 1e6, 'g/L': 1e9, 'g/l': 1e9 }],
  temperature: ['°C', { '°C': 1, C: 1, celsius: 1, '°F': 1, F: 1, fahrenheit: 1, K: 1, kelvin: 1 }],
};
const VAGUE = {
  ton: 'could be a metric tonne, a US short ton or a UK long ton. Write “tonne”, “short ton” or “long ton”',
  tons: 'could be metric tonnes, US short tons or UK long tons. Write “tonnes”, “short tons” or “long tons”',
  gallon: 'could be US or imperial. Write “US gallon” or “imperial gallon”',
  gallons: 'could be US or imperial. Write “US gallons” or “imperial gallons”',
  month: 'has no fixed length. Use days', months: 'has no fixed length. Use days', year: 'has no fixed length. Use days', years: 'has no fixed length. Use days',
  ppm: 'can be by mass or by volume, and converting it needs the substance and conditions', ppb: 'can be by mass or by volume, and converting it needs the substance and conditions',
};

const exact = new Map();
const lower = new Map();
for (const [dim, [base, units]] of Object.entries(table)) for (const [u, factor] of Object.entries(units)) {
  const e = { dim, base, factor, unit: u };
  exact.set(u, e);
  lower.set(u.toLowerCase(), lower.has(u.toLowerCase()) && (lower.get(u.toLowerCase())?.dim !== dim || lower.get(u.toLowerCase())?.factor !== factor) ? null : e);
}

export function findUnit(raw) {
  const u = String(raw).trim().replace(/μ/g, 'µ').replace(/\s+/g, ' ');
  if (!u) return { error: 'has no unit' };
  if (Object.hasOwn(VAGUE, u.toLowerCase())) return { error: `“${u}” ${VAGUE[u.toLowerCase()]}` };
  if (exact.has(u)) return exact.get(u);
  const l = lower.get(u.toLowerCase());
  if (l) return l;
  if (l === null) return { error: `“${u}” depends on capital letters, such as mW and MW. Write it in its standard form` };
  return { error: `“${u}” isn’t a unit this tool knows` };
}

const toC = { '°F': (v) => ((v - 32) * 5) / 9, F: (v) => ((v - 32) * 5) / 9, fahrenheit: (v) => ((v - 32) * 5) / 9, K: (v) => v - 273.15, kelvin: (v) => v - 273.15 };
const fromC = { '°F': (v) => (v * 9) / 5 + 32, F: (v) => (v * 9) / 5 + 32, fahrenheit: (v) => (v * 9) / 5 + 32, K: (v) => v + 273.15, kelvin: (v) => v + 273.15 };
/** Converts between two units of the same dimension. */
export function convert(value, from, to) {
  if (from.dim !== to.dim) throw new Error('Different dimensions');
  if (from.dim === 'temperature') { const c = toC[from.unit] ? toC[from.unit](value) : value; return round(fromC[to.unit] ? fromC[to.unit](c) : c, 9); }
  const r = (value * from.factor) / to.factor;
  return Number(r.toPrecision(12));
}
export const unitList = Object.fromEntries(Object.entries(table).map(([d, [, u]]) => [d, Object.keys(u)]));
