import { InputError } from './lib/core.js';
import reporting from './tools/reporting.js';
import time from './tools/time.js';
import contracts from './tools/contracts.js';
import figures from './tools/figures.js';
import media from './tools/media.js';
import files from './tools/files.js';

export const tools = [...reporting, ...time, ...contracts, ...figures, ...media, ...files];
export const groups = [...new Set(tools.map((t) => t.group))];

export function findTool(key) {
  const k = String(key).toLowerCase().replace(/^tool-(?=\d+$)/, '');
  return tools.find((t) => t.id === k || String(t.n) === k) ?? null;
}

/** Runs a tool on text inputs. Anything the caller left out is an error, not a silent default. */
export function runTool(key, inputs = {}) {
  const tool = findTool(key);
  if (!tool) throw new InputError(`There is no tool called “${key}”.`);
  if (!inputs || typeof inputs !== 'object' || Array.isArray(inputs)) throw new InputError('Inputs must be an object of named fields.');
  const known = new Set(tool.inputs.map((i) => i.key));
  for (const k of Object.keys(inputs)) if (!known.has(k)) throw new InputError(`${tool.name} has no input called “${k}”. It takes ${[...known].join(', ')}.`);
  const values = {};
  for (const i of tool.inputs) {
    const v = inputs[i.key];
    if (v === undefined || v === null) {
      if (i.optional) { values[i.key] = ''; continue; }
      throw new InputError(`${tool.name} needs “${i.key}” (${i.label}).`, { input: i.key });
    }
    values[i.key] = Array.isArray(v) ? JSON.stringify(v) : String(v);
    if (i.kind === 'choice' && !i.options.some((o) => o.value === values[i.key])) throw new InputError(`“${i.key}” must be ${i.options.map((o) => `“${o.value}”`).join(' or ')}.`, { input: i.key });
  }
  const r = tool.run(values);
  return { tool: tool.id, number: tool.n, name: tool.name, ...r, inputs: values };
}

export const describe = (t) => ({
  id: t.id, number: t.n, name: t.name, group: t.group, question: t.question, about: t.explain,
  inputs: t.inputs.map(({ key, label, kind, help, columns, extra, options, optional, min, max }) => ({ key, label, kind, help, columns, optionalColumns: extra, options, optional: !!optional, min, max })),
  examples: t.examples.map((e) => e.name),
});

/** Tools whose name, question or description holds every search word. If none does, those holding the most. */
export function searchTools(query) {
  const terms = String(query ?? '').toLowerCase().split(/[^\p{L}\p{N}]+/u).filter(Boolean);
  if (!terms.length) return tools;
  const scored = tools.map((t) => { const all = `${t.n} ${t.id} ${t.name} ${t.question} ${t.explain} ${t.group}`.toLowerCase(); return { t, n: terms.filter((x) => all.includes(x)).length }; });
  const best = Math.max(...scored.map((x) => x.n));
  return best ? scored.filter((x) => x.n === best).map((x) => x.t) : [];
}
