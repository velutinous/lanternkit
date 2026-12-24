// Full-size inputs, and checks against slower but simpler methods.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { runTool } from '../src/registry.js';

const rows = (n, f) => Array.from({ length: n }, (_, i) => f(i)).join('\n');
const timed = (f) => { const s = performance.now(); const r = f(); const ms = performance.now() - s; assert.ok(ms < 5000, `took ${Math.round(ms)} ms`); return r; };

test('Citation loops: 300 random citation maps agree with a plain reachability search', () => {
  let seed = 7;
  const rnd = (n) => { seed = (seed * 48271) % 2147483647; return seed % n; };
  for (let k = 0; k < 300; k++) {
    const n = 2 + rnd(9);
    const original = Array.from({ length: n }, () => rnd(4) === 0);
    const links = Array.from({ length: rnd(16) + 1 }, () => [rnd(n), rnd(n)]);
    const { data } = runTool('citation-loops', { publications: 'id,title,original\n' + rows(n, (i) => `P${i},t,${original[i] ? 'yes' : 'no'}`), citations: 'from,to\n' + links.map(([a, b]) => `P${a},P${b}`).join('\n') });
    const reach = (s) => { const seen = new Set(); const q = [s]; while (q.length) { const x = q.pop(); for (const [a, b] of links) if (a === x && !seen.has(b)) { seen.add(b); q.push(b); } } return seen; };
    const all = Array.from({ length: n }, (_, i) => reach(i));
    const want = [];
    const used = new Set();
    for (let i = 0; i < n; i++) if (all[i].has(i) && !used.has(i)) { const g = [...Array(n).keys()].filter((j) => all[i].has(j) && all[j].has(i)); g.forEach((j) => used.add(j)); want.push({ members: g.map((j) => `P${j}`), originals: [...Array(n).keys()].filter((j) => original[j] && all[i].has(j)).map((j) => `P${j}`) }); }
    assert.deepEqual(data.loops.map(({ members, originals }) => ({ members, originals })), want);
  }
});

test('Citation loops: 5,000 publications in one loop', () => {
  const r = timed(() => runTool('citation-loops', { publications: 'id,title\n' + rows(5000, (i) => `${i},t`), citations: 'from,to\n' + rows(5000, (i) => `${i},${(i + 1) % 5000}`) }));
  assert.equal(r.data.loops[0].members.length, 5000);
});

test('Revision tracker: 3,500 lines where every line changed', () => {
  const r = timed(() => runTool('revision-tracker', { case: 'keep', before: rows(3500, (i) => `item ${i} costs ${i + 1} euros`), after: rows(3500, (i) => `item ${i} costs ${i + 2} euros now`) }));
  assert.equal(r.data.changed.length + r.data.added.length, 3500);
});

test('Revision tracker: repeated lines are each accounted for once', () => {
  const { data } = runTool('revision-tracker', { case: 'keep', before: 'x one\nx one\nmiddle\nend', after: 'end\nx one\nmiddle\nx one\nx one' });
  assert.ok(data.moved.length > 0);
  assert.equal(data.added.length - data.removed.length, 1);
});
