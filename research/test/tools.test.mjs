import assert from 'node:assert/strict';
import { test } from 'node:test';
import { InputError } from '../src/lib/core.js';
import { tableCsv, toJson, toMarkdown } from '../src/lib/export.js';
import { groups, runTool, tools } from '../src/registry.js';

const ex = (id, n = 0) => tools.find((t) => t.id === id).examples[n].values;
const run = (id, n = 0, change = {}) => runTool(id, { ...ex(id, n), ...change });
const strings = (x, out = []) => { if (typeof x === 'string') out.push(x); else if (x && typeof x === 'object') for (const v of Object.values(x)) strings(v, out); return out; };
const refsOf = (r) => { const out = []; const walk = (x) => { if (!x || typeof x !== 'object') return; if ('input' in x && 'start' in x && 'label' in x) out.push(x); else Object.values(x).forEach(walk); }; walk(r.findings); walk(r.blocks); return out; };

test('There are 30 tools, numbered 21 to 50, five in each of six groups, with unique links', () => {
  assert.deepEqual(tools.map((t) => t.n), Array.from({ length: 30 }, (_, i) => i + 21));
  assert.equal(new Set(tools.map((t) => t.id)).size, 30);
  assert.deepEqual(groups.map((g) => tools.filter((t) => t.group === g).length), [5, 5, 5, 5, 5, 5]);
});

for (const t of tools) {
  test(`${t.n} ${t.name}: both examples give sound results`, () => {
    t.examples.forEach((e, n) => {
      const r = runTool(t.id, e.values);
      const shown = strings({ h: r.headline, f: r.findings, b: r.blocks, c: r.caveats });
      for (const s of shown) {
        assert.doesNotMatch(s, /\b(undefined|NaN|Infinity)\b|\[object/, s);
        assert.doesNotMatch(s, /(^|[^\d.,/:-])1 (reports|words|loops|gaps|days|items|awards|sources|claims|tenders|links|copies|lines|groups|records|notes|findings|values|rows|checks|families|captures|observations|assets|positions|passages|conflicts|measurements|publications|suppliers|sequences|documents|ids|references)\b/, s);
      }
      assert.ok(r.findings.length && r.blocks.length && r.caveats.length >= 2);
      const refs = refsOf(r);
      assert.ok(refs.length, 'results point back to the input');
      for (const x of refs) { assert.ok(x.end > x.start && x.end <= e.values[x.input].length, `${x.input} ${x.start}-${x.end}`); if (x.line) assert.equal(e.values[x.input].slice(0, x.start).split('\n').length, x.line); }
      assert.equal(toJson(runTool(t.id, e.values)), toJson(r), 'the same input gives the same result');
      assert.deepEqual(JSON.parse(toJson(r)).inputs, r.inputs);
      assert.ok(toMarkdown(r).includes('## Limits'));
      for (const b of r.blocks) if (b.type === 'table') assert.ok(tableCsv(b).includes('Input lines'));
      assert.notEqual(r.headline + JSON.stringify(r.data), n ? toJson(runTool(t.id, t.examples[0].values)) : '');
    });
  });
  test(`${t.n} ${t.name}: empty, oversized and hostile input is handled`, () => {
    const base = t.examples[0].values;
    for (const i of t.inputs) {
      const bad = (v) => assert.throws(() => runTool(t.id, { ...base, [i.key]: v }), InputError, `${i.key}: ${v.slice(0, 20)}`);
      if (!i.optional && t.id !== 'revision-tracker' && i.key !== 'positions' && !(t.id === 'research-handover' && i.key === 'sources') && !(t.id === 'citation-loops' && i.key === 'citations')) bad('   ');
      if (['table', 'lines', 'prose'].includes(i.kind)) bad('x'.repeat(1_000_001));
      if (i.kind === 'table') { bad('nothing,useful\n1,2'); bad(`${base[i.key].split('\n')[0]}\n"never closed`); }
      if (i.kind === 'number') { bad('lots'); bad('-1'); }
      if (i.kind === 'choice') bad('other');
      if (i.kind === 'table') {
        // Markup in every cell must come back as the same plain text or as a clear error, never as a crash.
        const [head, ...rest] = base[i.key].split('\n');
        const evil = [head, rest[0].split(',').map(() => '"<img src=x onerror=alert(1)>"').join(',')].join('\n');
        try { runTool(t.id, { ...base, [i.key]: evil }); } catch (e) { assert.ok(e instanceof InputError, e.stack); }
      }
    }
    assert.throws(() => runTool(t.id, {}), /needs “/);
    assert.throws(() => runTool(t.id, { ...base, extra: 'x' }), /no input called “extra”/);
  });
}

const flags = (r) => r.findings.filter((f) => f.level === 'flag').length;

test('21 groups shared wording, and changing a report changes the group', () => {
  assert.deepEqual(run('source-families').data.families, [['R1', 'R2', 'R3']]);
  assert.deepEqual(run('source-families', 0, { threshold: '60' }).data.families, [['R1', 'R2', 'R3']]);
  assert.match(run('source-families', 0, { threshold: '60' }).findings[1].text, /chain: 2 of its 3 pairs/);
  assert.deepEqual(run('source-families', 0, { threshold: '100' }).data.families, []);
  const changed = ex('source-families').reports.replace('The Millrace Bridge will close for eleven weeks from 4 May while engineers replace worn bearings. Shops', 'Shops');
  assert.deepEqual(run('source-families', 0, { reports: changed }).data.families, [['R1', 'R3']]);
});

test('22 finds omitted qualifiers, hidden negation, changed words and absent quotes', () => {
  const near = (r) => r.data.omitted.filter((o) => o.where !== 'in a nearby sentence').map((o) => o.word);
  assert.deepEqual(near(run('quote-context')), ['but', 'only']);
  assert.deepEqual(near(run('quote-context', 1)), ['not']);
  const q = (quote, source) => runTool('quote-context', { quote, source, context: '0' });
  const dropped = q('The board did approve the plan', 'The board did not approve the plan.');
  assert.equal(dropped.data.exact, false);
  assert.deepEqual(dropped.data.omitted.map((o) => [o.word, o.where]), [['not', 'dropped from inside the quotation']]);
  assert.equal(q('funding is confirmed', 'The board said funding remains under review.').data.found, false);
  assert.equal(q('“It’s READY,” she said', 'It\'s ready, she said.').data.exact, true);
  assert.match(q('open now', 'We are open now. They are open now.').findings.map((f) => f.text).join(), /appear 2 times/);
});

test('23 separates conflict, silence and self-contradiction without a verdict', () => {
  const c = run('claim-matrix').data.claims;
  assert.deepEqual([c[0].conflict, c[0].silent, c[1].conflict, c[1].mentions], [true, ['Shift worker account'], false, ['Fire service log']]);
  assert.match(run('claim-matrix', 1).findings[0].text, /both supports and disputes/);
  assert.doesNotMatch(strings(run('claim-matrix').findings).join(), /true|false|most sources|majority/i);
  assert.throws(() => run('claim-matrix', 0, { positions: 'claim,source,position\nC9,A,supports' }), (e) => /C9/.test(e.message) && e.line === 2 && e.input === 'positions');
  assert.throws(() => run('claim-matrix', 0, { positions: 'claim,source,position\nC1,A,constructor' }), /isn’t one of/);
});

test('24 finds loops of any length, and routes out to original evidence', () => {
  assert.deepEqual(run('citation-loops').data.loops, [{ members: ['P1', 'P2', 'P3'], chain: 'P1 cites P2 cites P3 cites P1', originals: [] }]);
  assert.deepEqual(run('citation-loops', 0, { citations: 'from,to\nP1,P2\nP2,P3\nP3,P1\nP3,P4' }).data.loops[0].originals, ['P4']);
  assert.equal(run('citation-loops', 0, { citations: 'from,to\nP1,P2\nP2,P3' }).data.loops.length, 0);
  assert.equal(run('citation-loops', 0, { citations: '' }).data.loops.length, 0);
});

test('25 gives the earliest supplied date, and keeps vague and missing dates apart', () => {
  const r = run('first-mention');
  assert.deepEqual([r.data.earliest, r.data.certain], [['D2'], false]);
  assert.deepEqual(run('first-mention', 1).data.earliest.sort(), ['A', 'B']);
  assert.match(strings(r.caveats).join(), /isn’t evidence that the phrase was first published/);
  assert.equal(run('first-mention', 0, { phrase: 'corridor quiet' }).data.matches.length, 0);
  assert.deepEqual(runTool('first-mention', { phrase: 'x', documents: 'id,date,text\nA,2026-01-01T23:00-05:00,x\nB,2026-01-02T03:00Z,x' }).data.earliest, ['B']);
});

test('26 orders by UTC and never guesses an ambiguous time', () => {
  assert.deepEqual(run('timeline').data.placed.map((p) => p.utc.slice(11, 16)), ['11:05', '11:10', '11:20', '11:50']);
  const e = run('timeline', 1).data;
  assert.equal(e.placed.length, 1);
  assert.match(e.unplaced[0].reason, /happened twice/);
  assert.match(e.unplaced[1].reason, /never happened/);
  assert.throws(() => run('timeline', 0, { events: 'time,zone,event\n2026-01-01 10:00,IST,x' }), /isn’t a full time zone name/);
});

test('27 measures gaps per page and never says deleted', () => {
  assert.deepEqual(run('archive-gaps').data.gaps, [{ page: 'https://register.example/fees', from: '2025-01-31', to: '2025-06-27', days: 147 }]);
  assert.equal(run('archive-gaps', 0, { days: '147' }).data.gaps.length, 0);
  assert.equal(run('archive-gaps', 0, { days: '146' }).data.gaps.length, 1);
  assert.equal(run('archive-gaps', 1).data.skipped, 1);
});

test('28 ignores spacing, and tells changed, removed, added and moved lines apart', () => {
  const d = run('revision-tracker').data;
  assert.deepEqual([d.changed.length, d.removed.map((x) => x.line), d.added.map((x) => x.line), d.spacingOnly], [2, [4], [5], 1]);
  const e = run('revision-tracker', 1).data;
  assert.deepEqual([e.changed.length, e.removed.length, e.added.length, e.moved.length], [0, 0, 0, 1]);
  const c = { before: 'Open daily', after: 'OPEN daily' };
  assert.equal(run('revision-tracker', 0, { ...c, case: 'keep' }).data.changed.length + run('revision-tracker', 0, { ...c, case: 'keep' }).data.removed.length, 1);
  assert.equal(run('revision-tracker', 0, { ...c, case: 'ignore' }).data.changed.length, 0);
  assert.throws(() => run('revision-tracker', 0, { before: '', after: ' ' }), /Both versions are empty/);
  assert.equal(run('revision-tracker', 0, { before: '', after: 'New' }).data.added.length, 1);
});

test('29 gives signed days across leap days and weekends', () => {
  assert.deepEqual(run('deadline-shifts').data.deadlines.map((d) => [d.daysMoved, d.weekdaysMoved]), [[28, 20], [-14, -10], [0, 0], [2, 0]]);
  assert.deepEqual(run('deadline-shifts', 1).data.deadlines.map((d) => d.daysMoved), [null, null, null, 2]);
});

test('30 flags only orders that are impossible, and says when it can’t tell', () => {
  const s = (n) => run('chronology-check', n).data.checks.map((c) => c.state);
  assert.deepEqual(s(0), ['consistent', 'impossible', 'consistent', 'consistent', 'consistent']);
  assert.deepEqual(s(1), ['impossible', 'uncertain', 'sameday', 'sameday', 'impossible']);
});

test('31 never merges different registration numbers', () => {
  const g = (n, c) => run('supplier-aliases', n, c).data.groups.map((x) => x.ids);
  assert.deepEqual(g(0), [['S1', 'S3', 'S2'], ['S4'], ['S6', 'S5']]);
  const e = run('supplier-aliases', 1).data;
  assert.deepEqual([e.groups.map((x) => x.ids), e.undecided], [[['A', 'F'], ['B'], ['D'], ['E']], ['C']]);
  // A blank record that resembles two registered firms must not become a bridge between them.
  for (const t of ['50', '70', '100']) for (const n of [0, 1]) for (const x of run('supplier-aliases', n, { threshold: t }).data.groups) {
    const rows = ex('supplier-aliases', n).suppliers.split('\n').slice(1).map((l) => l.split(','));
    assert.ok(new Set(x.ids.map((id) => rows.find((r) => r[0] === id)[2].replace(/\s/g, '')).filter(Boolean)).size <= 1);
  }
  assert.equal(runTool('supplier-aliases', { threshold: '80', suppliers: 'id,name,registration,country\nA,Oak Ltd,123,GB\nB,Oak Ltd,123,NO' }).data.groups.length, 2);
});

test('32 recalculates shares without the excluded award', () => {
  const d = run('award-shares').data;
  assert.equal(d.all.total, 1920000);
  assert.deepEqual(d.after.suppliers.map((s) => s.total), [208000, 198000, 64000]);
  assert.ok(Math.abs(d.after.suppliers.reduce((a, s) => a + s.share, 0) - 1) < 1e-5);
  assert.equal(d.after.hhi, Math.round([208, 198, 64].reduce((a, x) => a + (x / 4.7) ** 2, 0)));
  assert.equal(run('award-shares', 1).data.all.suppliers.find((s) => s.supplier === 'Birch Print').share, null);
  assert.throws(() => run('award-shares', 0, { exclude: 'W99' }), /no award with id “W99”/);
  assert.throws(() => run('award-shares', 0, { awards: 'id,supplier,amount,currency\n1,A,5,GBP\n2,B,5,EUR' }), /mix currencies/);
});

test('33 separates exact repeats from conflicts, and shows the effect on the total', () => {
  const d = run('duplicate-awards').data;
  assert.deepEqual(d.repeated.map((r) => [r.reference, r.type]), [['CN-2041', 'repeat'], ['CN-2042', 'conflict']]);
  assert.deepEqual(d.totals, { everyRow: 229000, repeatsOnce: 210500, conflictsLow: 131500, conflictsHigh: 138500 });
  const e = run('duplicate-awards', 1).data;
  assert.deepEqual(e.repeated.map((r) => r.type), ['repeat', 'differs']);
  assert.equal(e.withoutReference, 1);
});

test('34 uses the person’s limit and flags negative windows', () => {
  assert.deepEqual(run('tender-windows').data.tenders.map((t) => t.days), [30, 4, 21, 40, -31]);
  assert.equal(flags(run('tender-windows', 0, { days: '22' })), 3);
  assert.equal(run('tender-windows', 1).data.tenders[0].days, 0.33);
  assert.match(strings(run('tender-windows').caveats).join(), /doesn’t apply any/);
});

test('35 handles zero, negative and missing figures', () => {
  assert.deepEqual(run('budget-variance').data.lines.map((l) => [l.difference, l.percent]), [[175000, 36.4583], [-18500, -20.5556], [8000, 2.5806], [42000, null], [null, null]]);
  assert.deepEqual(run('budget-variance', 1).data.lines.map((l) => l.percent), [null, null, -112.5, -100]);
  assert.throws(() => run('budget-variance', 0, { budget: 'item,estimate,actual\nx,1.234,56,7' }), InputError);
});

test('36 tells points from percent and checks direction', () => {
  assert.deepEqual(run('percentage-audit').data.rates.map((r) => [r.points, r.relativePercent, r.result]), [[5, 25, 'Units mixed up'], [-6, -12.5, 'Matches'], [2, 25, 'Matches'], [-0.8, -20, 'Units mixed up']]);
  assert.deepEqual(run('percentage-audit', 1).data.rates.map((r) => r.result), ['Units mixed up', 'No claim to check', 'Wrong direction', 'Matches']);
  const one = (b, a, c) => runTool('percentage-audit', { rates: `id,before,after,claim\nx,${b},${a},${c}` }).data.rates[0].result;
  assert.equal(one(30, 40, 'up a third or 33%'), 'Matches');
  assert.equal(one(30, 40, 'up 34%'), 'Doesn’t match');
  assert.equal(one('20%', '25%', 'up 25 per cent'), 'Matches');
  assert.equal(one(20, 25, 'soared'), 'No figure found');
});

test('37 refuses bad totals and mixed bases', () => {
  const d = run('denominator-check').data.groups;
  assert.deepEqual(d.map((g) => g.rate), [2, 5, null, 1.6]);
  assert.ok(d[0].low < 2 && d[0].high > 2);
  assert.deepEqual(run('denominator-check', 1).data.groups.map((g) => g.rate), [null, null, 40, 7.5]);
  assert.match(strings(run('denominator-check', 1).findings).join(), /count different things/);
});

test('38 converts, allows for written precision and refuses other quantities', () => {
  assert.deepEqual(run('unit-comparison').data.converted.map((c) => c.agreesWithFirst), [null, true, false, true]);
  const e = run('unit-comparison', 1).data;
  assert.deepEqual(e.converted.map((c) => c.converted), [31.5, 31.5, 31.5]);
  assert.equal(e.refused.length, 2);
  assert.throws(() => run('unit-comparison', 0, { target: 'ton' }), /can’t be shown/);
});

test('39 keeps the difference in view and judges rounding by the digits shown', () => {
  const d = run('total-check').data;
  assert.deepEqual([d.difference, d.roundingAllowance, d.withinRounding], [12350, 50000, true]);
  const t = (headline, amounts, rounding = 'exact') => runTool('total-check', { headline, rounding, parts: 'label,amount\n' + amounts.map((a, i) => `r${i},${a}`).join('\n') }).data;
  assert.equal(t('100', [40, 59]).withinRounding, false);
  assert.equal(t('0.3', ['0.1', '0.2']).difference, 0);
  assert.equal(t('4.20 million', [4187650]).withinRounding, false);
  assert.deepEqual(run('total-check', 1).data.leftOut, ['Subtotal under 40']);
});

test('40 uses a robust baseline, and says when it can’t', () => {
  const d = run('outlier-review').data;
  assert.deepEqual([d.median, d.medianAbsoluteDeviation, d.marked.map((m) => m.id)], [7.4, 0.5, ['Garrick']]);
  assert.ok(Math.abs(d.marked[0].score - (0.6745 * 33.6) / 0.5) < 1e-3);
  assert.equal(run('outlier-review', 0, { cutoff: '20' }).data.marked.length, 1);
  assert.equal(run('outlier-review', 0, { values: 'id,value\na,3\nb,3\nc,3\nd,3\ne,3' }).data.marked.length, 0);
  assert.throws(() => run('outlier-review', 0, { values: 'id,value\na,1\nb,2' }), /at least 5/);
});

test('41 removes only tracking, byte for byte, and leaves signed links alone', () => {
  const c = (l) => runTool('link-cleaner', { links: l }).data.links[0].after;
  assert.equal(c('https://a.example/p?b=%7E1&utm_source=x&a=+&&c#f?utm_source=y'), 'https://a.example/p?b=%7E1&a=+&&c#f?utm_source=y');
  assert.equal(c('https://a.example?fbclid=1'), 'https://a.example');
  assert.equal(c('HTTPS://A.example/?UTM_Source=1&q=design'), 'HTTPS://A.example/?q=design');
  for (const l of ['https://a.example/f?sig=1&utm_source=x', 'https://a.example/f?X-Goog-Signature=1&gclid=x', 'https://a.example/f?auth_token=1&gclid=x', 'https://a.example/f?api_key=1&gclid=x', 'javascript:alert(1)?utm_source=1', 'https://a.example/f?Key-Pair-Id=1&utm_source=x']) assert.equal(c(l), l);
});

test('42 finds missing and added passages, and tells moved text from changed text', () => {
  assert.deepEqual(run('mirror-check').data.copies.map((c) => c.differences.map((d) => [d.kind, d.n])), [[['missing', 3]], [['added', 8]]]);
  const r = runTool('mirror-check', { reference: '', copies: 'id,text\na,First statement here. Second statement here.\nb,Second statement here. First statement here.' });
  assert.ok(r.data.copies[0].differences.every((d) => d.kind === 'moved'));
  assert.deepEqual(run('mirror-check', 0, { reference: 'M2' }).data.copies.map((c) => c.id), ['M1', 'M3']);
});

test('43 pairs numbers and dates, including words and less precise dates', () => {
  assert.deepEqual(run('caption-comparison').data.compared.map((c) => c.result), ['Different', 'Same', 'Different']);
  const c = (a, b) => runTool('caption-comparison', { a, b, asset: '' }).data.compared.map((x) => x.result);
  assert.deepEqual(c('Shot on 4 May', 'Shot on 4 May 2025'), ['Agrees, one is less precise']);
  assert.deepEqual(c('It cost 1.2 million', 'It cost 1,200,000'), ['Same']);
  assert.deepEqual(c('A calm sea', 'A quiet sea'), []);
});

test('44 finds missing, placeholder and vague licence details without clearing anything', () => {
  const d = run('licence-review').data.assets;
  assert.deepEqual(d.map((a) => a.missing), [[], ['credit'], ['licence'], ['source']]);
  assert.deepEqual(d[3].placeholders, ['title']);
  assert.match(strings(run('licence-review').caveats).join(), /aren’t a clearance/);
  assert.equal(runTool('licence-review', { assets: 'asset,title,credit,license,source\na,b,c,CC BY 4.0,https://x.example/1' }).data.assets[0].complete, true);
});

test('45 only calls an order impossible when no missing offset could rescue it', () => {
  const s = (c, p) => runTool('timestamp-consistency', { gap: '30', items: `id,captured,published\nx,${c},${p}` }).data.items[0].result;
  assert.equal(s('2026-01-02T10:00Z', '2026-01-02T09:59Z'), 'Published before capture');
  assert.equal(s('2026-01-02 10:00', '2026-01-01 09:00'), 'Offset missing');
  assert.equal(s('2026-01-02 10:00', '2026-01-01 07:00'), 'Published before capture');
  assert.equal(s('2026-01-01T10:00+02:00', '2026-01-01T08:30Z'), 'Consistent');
});

test('46 audits ids, fields, dates and checksums', () => {
  assert.deepEqual(run('evidence-inventory').data.items.map((i) => i.issues), [['Repeated id'], ['Source isn’t a link'], ['No title'], ['No retrieval date'], ['Repeated id']]);
  assert.throws(() => run('evidence-inventory', 0, { asof: '01/02/2026' }), (e) => e.input === 'asof');
});

test('47 finds unsourced notes, unknown references and unused sources', () => {
  const d = run('reference-coverage').data;
  assert.deepEqual([d.missing, d.unused, d.notes.map((n) => n.result)], [['S5'], ['S2', 'S4'], ['Sourced', 'Sourced', 'Unsourced', 'Source not listed']]);
});

test('48 separates shared from one-sided records and points out near matches', () => {
  assert.deepEqual(run('dataset-overlap').data, { shared: ['PRM-1002', 'PRM-1003', 'PRM-1008'], onlyFirst: ['PRM-1001', 'PRM-1005'], onlySecond: ['PRM-1004', 'PRM-1009'], nearMatches: [] });
  assert.equal(run('dataset-overlap', 1).data.nearMatches.length, 2);
});

test('49 is repeatable, independent of order, and even over many seeds', () => {
  const ids = Array.from({ length: 12 }, (_, i) => `D${i}`);
  const draw = (list, seed, size = '4') => runTool('reproducible-sample', { ids: list.join('\n'), seed, size }).data.selected;
  assert.deepEqual(draw(ids, 's'), draw([...ids].reverse(), 's'));
  assert.deepEqual(draw([...ids, 'D1', 'D1'], 's'), draw(ids, 's'));
  assert.deepEqual(draw(ids, 's', '6').slice(0, 4), draw(ids, 's'));
  const n = 6000;
  const seen = Object.fromEntries(ids.map((i) => [i, 0]));
  for (let k = 0; k < n; k++) for (const i of draw(ids, `seed ${k}`)) seen[i]++;
  const want = (n * 4) / 12;
  const chi = Object.values(seen).reduce((a, x) => a + (x - want) ** 2 / (want * (1 - 4 / 12)), 0) * (11 / 12);
  assert.ok(chi < 31.3, `chi-squared ${chi} on 11 degrees of freedom, beyond the 0.1% point`);
  assert.throws(() => draw(ids, 's', '13'), /only 12 unique/);
});

test('50 links findings to sources, separates unsourced ones and keeps markup inert', () => {
  const r = run('research-handover');
  const text = r.blocks[0].text;
  assert.match(text, /\[S1\]\(<https:\/\/council\.example\/r\/118>\)/);
  assert.match(text, /still need a source\n\n- The contractor/);
  const e = run('research-handover', 1).blocks[0].text;
  assert.ok(!e.includes('<script>') && !/\]\(<?javascript/.test(e));
  assert.match(e, /Z9, not in source list/);
});

test('JSON input works, and points to records', () => {
  const r = runTool('budget-variance', { percent: 10, budget: [{ item: 'Roof', estimate: 100, actual: 150 }] });
  assert.equal(r.data.lines[0].difference, 50);
  assert.equal(r.findings[0].refs[0].label, 'record 1');
});
