import { InputError } from '../lib/core.js';
import { runTool } from '../registry.js';

export const MAX_BATCH = 200;

/** Runs one tool over many inputs. One bad item is reported and doesn't stop the others. */
export function runBatch(tool, items) {
  if (!Array.isArray(items) || !items.length) throw new InputError('A batch needs a list of at least one set of inputs.');
  if (items.length > MAX_BATCH) throw new InputError(`A batch can hold up to ${MAX_BATCH} items.`);
  const results = items.map((inputs, index) => {
    try { return { index, ok: true, result: runTool(tool, inputs) }; } catch (e) {
      if (!(e instanceof InputError)) throw e;
      return { index, ok: false, error: e.message, input: e.input, line: e.line };
    }
  });
  return { tool, total: results.length, failed: results.filter((r) => !r.ok).length, results };
}
