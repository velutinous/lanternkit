import { InputError, bars, col, finding, fmt, groupBy, list, plural, quoted, ref, round, signed, strip, table } from '../lib/core.js';
import { readTable } from '../lib/csv.js';
import { headlineNumber, mean, median, numberIn, setting, sum, toNumber } from '../lib/num.js';
import { convert, findUnit } from '../lib/units.js';

const GROUP = 'Data verification';
const lineOf = (r) => r._at.line ?? r._at.record;
const sig = (n) => (n === 0 ? '0' : Math.abs(n) >= 1 ? fmt(n, 2) : fmt(n, Math.min(9, 2 - Math.floor(Math.log10(Math.abs(n))))));

const percentageAudit = {
  n: 36, id: 'percentage-audit', name: 'Percentage audit', group: GROUP,
  question: 'Is that change in percent, or in percentage points?',
  explain: 'Works out both the percentage-point shift and the relative change between two rates, then checks the published wording against them. A rise from 20% to 25% is 5 points, and it is also 25%.',
  inputs: [{ key: 'rates', label: 'Rates', kind: 'table', columns: ['id', 'before', 'after'], extra: ['claim'], help: 'id, before, after (both in percent), claim. The claim is the wording to check, such as “rose 5%”.' }],
  examples: [
    { name: 'Four published claims', values: { rates: `id,before,after,claim
Cycling to work,20,25,rose 5%
School meals uptake,48,42,fell by 6 percentage points
Late trains,8,10,up 25%
Vacancy rate,4.0,3.2,down 20 percentage points` } },
    { name: 'Edge case: from zero, no claim and the wrong direction', values: { rates: `id,before,after,claim
New scheme uptake,0,12,rose 12%
Recycling,31.5,31.5,
Turnout,61,58,rose 3 points
Capacity used,95,104,up 9.5%` } },
  ],
  run(v) {
    const rows = readTable(v.rates, 'rates', { name: 'Rates', required: ['id', 'before', 'after'], optional: ['claim'] });
    const findings = [];
    const out = rows.map((r) => {
      const at = ref('rates', r._at);
      const read = (k) => { const n = numberIn({ ...r, [k]: r[k].replace(/\s*%$/, '') }, k, 'rates'); if (!n) throw new InputError(`Line ${lineOf(r)} needs both “before” and “after”.`, { input: 'rates', ...r._at }); return n; };
      const [b, a] = [read('before'), read('after')];
      const points = sum([a, { value: -b.value, places: b.places }]);
      const rel = b.value > 0 ? (points / b.value) * 100 : null;
      for (const [k, n] of [['before', b], ['after', a]]) if (n.value < 0 || n.value > 100) findings.push(finding('info', `${r.id}: ${k} is ${fmt(n.value)}%, outside 0 to 100. That can’t be a share of a whole.`, [at]));
      let verdict = 'No claim to check';
      let level = null;
      if (r.claim) {
        const m = /(\d[\d,]*(?:\.\d+)?)\s*(percentage[- ]points?|percent points?|points?|pp|ppts?|%|per ?cent)/i.exec(r.claim);
        if (!m) { verdict = 'No figure found'; level = 'unsure'; findings.push(finding('unsure', `${r.id}: no percentage or point figure was found in ${quoted(r.claim)}.`, [at])); } else {
          const n = toNumber(m[1]);
          const isPoints = /p(oin)?t|pp/i.test(m[2]) && !/^per ?cent$/i.test(m[2]);
          const tol = 0.5 * 10 ** -n.places + 1e-9;
          const fits = (x) => x !== null && Math.abs(Math.abs(x) - n.value) <= tol;
          const up = /\b(rose|rises?|rising|up|increased?|increases|grew|grown|growth|higher|gain(ed)?|climbed|jumped)\b/i.test(r.claim);
          const down = /\b(fell|falls?|fallen|down|decreased?|decreases|dropped|drops?|lower|declined?|shrank|cut|reduced)\b/i.test(r.claim);
          const wrongWay = (up && !down && points < 0) || (down && !up && points > 0) || (up !== down && points === 0 && n.value > 0);
          const right = isPoints ? points : rel;
          const other = isPoints ? rel : points;
          if (wrongWay) { verdict = 'Wrong direction'; level = 'flag'; findings.push(finding('flag', `${r.id}: ${quoted(r.claim)} points the wrong way. The rate went from ${fmt(b.value)}% to ${fmt(a.value)}%.`, [at])); } else if (fits(right)) { verdict = 'Matches'; findings.push(finding('ok', `${r.id}: ${quoted(r.claim)} matches ${isPoints ? 'the point change' : 'the relative change'}.${!isPoints && points ? ` In points it is ${signed(points)}.` : ''}`, [at])); } else if (fits(other)) {
            verdict = 'Units mixed up'; level = 'flag';
            findings.push(finding('flag', isPoints ? `${r.id}: ${quoted(r.claim)} gives the relative change as points. The shift is ${signed(points)} points.` : `${r.id}: ${quoted(r.claim)} gives the point change as a percent. It is ${signed(points)} points, ${rel === null ? 'and a relative change can’t be given from zero' : `or ${signed(rel, 1)}% in relative terms`}.`, [at]));
          } else { verdict = 'Doesn’t match'; level = 'flag'; findings.push(finding('flag', `${r.id}: ${quoted(r.claim)} matches neither measure. The change is ${signed(points)} points${rel === null ? '' : `, or ${signed(rel, 1)}%`}.`, [at])); }
        }
      }
      return { id: r.id, before: fmt(b.value) + '%', after: fmt(a.value) + '%', points: signed(points, 3), rel: rel === null ? 'Undefined' : signed(rel, 1) + '%', claim: r.claim || 'None', verdict, _refs: [at], _level: level, d: { id: r.id, before: b.value, after: a.value, points, relativePercent: rel === null ? null : round(rel, 4), claim: r.claim || null, result: verdict } };
    });
    const bad = out.filter((o) => o._level === 'flag').length;
    const checked = rows.filter((r) => r.claim).length;
    return {
      headline: checked ? `${fmt(bad)} of ${plural(checked, 'claim')} ${bad === 1 ? 'doesn’t' : 'don’t'} match the figures` : 'Changes worked out. There were no claims to check',
      findings,
      blocks: [table('Changes', [col('id', 'Measure'), col('before', 'Before', 'num'), col('after', 'After', 'num'), col('points', 'Points', 'num'), col('rel', 'Relative', 'num'), col('claim', 'Claim'), col('verdict', 'Result')], out)],
      caveats: ['A claim passes if it is right to the number of decimals it shows.', 'Rates that were already rounded can shift the relative change noticeably when the starting rate is small.', 'Direction is read from common English words such as rose and fell.'],
      data: { rates: out.map((o) => o.d) },
    };
  },
};

function wilson(k, n) {
  const z = 1.959963985;
  const p = k / n;
  const d = 1 + (z * z) / n;
  const mid = (p + (z * z) / (2 * n)) / d;
  const half = (z * Math.sqrt((p * (1 - p)) / n + (z * z) / (4 * n * n))) / d;
  return [Math.max(0, mid - half), Math.min(1, mid + half)];
}

const denominatorCheck = {
  n: 37, id: 'denominator-check', name: 'Denominator check', group: GROUP,
  question: 'Out of how many?',
  explain: 'Turns counts and totals into comparable rates, and shows where ranking by raw count misleads. Missing, zero or impossible totals are flagged, and so are groups counted against different kinds of total.',
  inputs: [
    { key: 'groups', label: 'Groups', kind: 'table', columns: ['group', 'count', 'total'], extra: ['base', 'reported'], help: 'group, count, total, base, reported. “base” says what the total counts, such as residents. “reported” is a published rate to check.' },
    { key: 'per', label: 'Show rates per', kind: 'choice', options: [{ value: '100', label: '100 (percent)' }, { value: '1000', label: '1,000' }, { value: '100000', label: '100,000' }] },
  ],
  examples: [
    { name: 'Complaints in four districts', values: { per: '1000', groups: `group,count,total,base,reported
Eastmere,420,210000,residents,2.0
Holt Vale,95,19000,residents,5.0
Quarry Hill,130,,residents,
Port Arden,260,162500,residents,2.6` } },
    { name: 'Edge case: impossible, zero, tiny and mixed totals', values: { per: '100', groups: `group,count,total,base,reported
North clinic,14,12,tests,
South clinic,0,0,tests,
West clinic,2,5,tests,
East clinic,300,4000,patients,7.5` } },
  ],
  run(v) {
    const per = Number(v.per);
    const rows = readTable(v.groups, 'groups', { name: 'Groups', required: ['group', 'count', 'total'], optional: ['base', 'reported'] });
    const findings = [];
    const unit = per === 100 ? '%' : ` per ${fmt(per)}`;
    const out = rows.map((r) => {
      const at = ref('groups', r._at);
      const [c, t] = [numberIn(r, 'count', 'groups'), numberIn(r, 'total', 'groups')];
      const rep = numberIn({ ...r, reported: r.reported.replace(/\s*%$/, '') }, 'reported', 'groups');
      const bad = (why, level = 'flag') => { findings.push(finding(level, `${r.group}: ${why}`, [at])); return { r, at, c, t, rate: null, why }; };
      if (!c) return bad('no count was supplied.', 'unsure');
      if (!t) return bad('the total is missing, so no rate can be given.');
      if (c.value < 0 || t.value < 0) return bad('a count or total is negative.');
      if (t.value === 0) return bad('the total is zero, so no rate can be given.');
      if (c.value > t.value) return bad(`the count (${fmt(c.value)}) is larger than the total (${fmt(t.value)}). They probably measure different things.`);
      const rate = (c.value / t.value) * per;
      const whole = Number.isInteger(c.value) && Number.isInteger(t.value);
      const [lo, hi] = wilson(c.value, t.value).map((x) => x * per);
      if (t.value < 30) findings.push(finding('unsure', `${r.group}: a total of ${fmt(t.value)} is small. One more case would move the rate to ${fmt((Math.min(t.value, c.value + 1) / t.value) * per)}${unit}.`, [at]));
      if (rep && Math.abs(rep.value - rate) > 0.5 * 10 ** -rep.places + 1e-9) findings.push(finding('flag', `${r.group}: the reported rate is ${fmt(rep.value)}${unit}, but the figures give ${sig(rate)}${unit}.`, [at]));
      return { r, at, c, t, rate, lo: whole ? lo : null, hi: whole ? hi : null };
    });
    const ok = out.filter((o) => o.rate !== null);
    const bases = [...groupBy(ok, (o) => o.r.base.toLowerCase())];
    const named = bases.filter(([b]) => b);
    if (named.length > 1) findings.push(finding('flag', `The totals count different things (${list(named.map(([b]) => b))}), so rates shouldn’t be compared across them.`, ok.map((o) => o.at)));
    const noBase = ok.filter((o) => !o.r.base);
    if (noBase.length) findings.push(finding('unsure', `${plural(noBase.length, 'group')} ${noBase.length > 1 ? 'don’t' : 'doesn’t'} say what the total counts.`, noBase.map((o) => o.at)));
    if (named.length === 1 && ok.length > 1) {
      const [byCount, byRate] = [[...ok].sort((a, b) => b.c.value - a.c.value)[0], [...ok].sort((a, b) => b.rate - a.rate)[0]];
      if (byCount !== byRate) findings.push(finding('flag', `${byCount.r.group} has the most cases, but ${byRate.r.group} has the highest rate.`, [byCount.at, byRate.at]));
    }
    if (!findings.length) findings.push(finding('ok', 'Every total is usable and counts the same thing.'));
    return {
      headline: `${fmt(ok.length)} of ${plural(rows.length, 'group')} ${ok.length === 1 ? 'has' : 'have'} a usable rate`,
      findings,
      blocks: [
        ...(ok.length ? [bars(per === 100 ? 'Rate, in percent' : `Rate per ${fmt(per)}`, [...ok].sort((a, b) => b.rate - a.rate).slice(0, 30).map((o) => ({ label: o.r.group, value: o.rate, text: `${sig(o.rate)}${per === 100 ? '%' : ''}`, refs: [o.at] })))] : []),
        table('Groups', [col('g', 'Group'), col('c', 'Count', 'num'), col('t', 'Total', 'num'), col('b', 'Total counts'), col('rate', `Rate${unit === '%' ? ' (%)' : unit}`, 'num'), col('ci', '95% range', 'num')], out.map((o) => ({ g: o.r.group, c: o.c ? fmt(o.c.value) : 'Missing', t: o.t ? fmt(o.t.value) : 'Missing', b: o.r.base || 'Not stated', rate: o.rate === null ? 'No rate' : sig(o.rate), ci: o.lo === null || o.lo === undefined ? '' : `${sig(o.lo)} to ${sig(o.hi)}`, _refs: [o.at], _level: o.rate === null ? 'flag' : null }))),
      ],
      caveats: ['The 95% range (Wilson score) covers random variation only. It suits samples, and says little about a full count.', 'Groups can differ in age, reporting habits or time period. A rate doesn’t adjust for that.'],
      data: { per, groups: out.map((o) => ({ group: o.r.group, count: o.c?.value ?? null, total: o.t?.value ?? null, base: o.r.base || null, rate: o.rate === null ? null : round(o.rate, 6), low: o.lo ?? null, high: o.hi ?? null, problem: o.why ?? null })) },
    };
  },
};

const unitComparison = {
  n: 38, id: 'unit-comparison', name: 'Unit comparison', group: GROUP,
  question: 'Are these measurements the same once the units match?',
  explain: 'Converts reported measurements into one unit so they can be compared. Different kinds of quantity are refused, and so are units with more than one meaning, such as ton and gallon.',
  inputs: [
    { key: 'measurements', label: 'Measurements', kind: 'table', columns: ['source', 'value', 'unit'], help: 'source, value, unit.' },
    { key: 'target', label: 'Show results in', kind: 'short', optional: true, help: 'Such as km, tonnes or MWh. Leave blank to use the first row’s unit.' },
  ],
  examples: [
    { name: 'Four reports of one oil slick', values: { target: 'km²', measurements: `source,value,unit
Coastguard notice,14.2,km²
Harbour authority,1420,ha
Campaign leaflet,8.9,sq mi
News wire,3500,acres` } },
    { name: 'Edge case: a vague unit, a wrong quantity and temperatures', values: { target: '', measurements: `source,value,unit
Weather station,31.5,°C
Radio bulletin,88.7,°F
Visitor sign,304.65,K
Shipping note,12,tons
Tide board,4.1,m` } },
  ],
  run(v) {
    const rows = readTable(v.measurements, 'measurements', { name: 'Measurements', required: ['source', 'value', 'unit'] });
    const findings = [];
    const known = [];
    const refused = [];
    for (const r of rows) {
      const at = ref('measurements', r._at);
      const n = numberIn(r, 'value', 'measurements');
      if (!n) throw new InputError(`Line ${lineOf(r)} has no value.`, { input: 'measurements', ...r._at });
      const u = findUnit(r.unit);
      if (u.error) { refused.push({ r, at, why: u.error }); findings.push(finding('unsure', `${r.source} was left out: ${u.error}.`, [at])); } else known.push({ r, at, n, u });
    }
    let target = null;
    if (v.target.trim()) { target = findUnit(v.target); if (target.error) throw new InputError(`Results can’t be shown in that unit: ${target.error}.`, { input: 'target' }); } else target = known[0]?.u ?? null;
    const same = known.filter((k) => k.u.dim === target?.dim);
    for (const k of known.filter((x) => x.u.dim !== target?.dim)) { refused.push({ r: k.r, at: k.at, why: `it measures ${k.u.dim}, not ${target.dim}` }); findings.push(finding('flag', `${k.r.source} can’t be compared: it measures ${k.u.dim}, not ${target.dim}.`, [k.at])); }
    const name = v.target.trim() || same[0]?.r.unit;
    for (const k of same) k.out = convert(k.n.value, k.u, target);
    const first = same[0];
    const temp = target?.dim === 'temperature';
    // A gap smaller than what the written decimals can hide isn’t a disagreement.
    const slack = (k) => Math.abs(convert(k.n.value + 0.5 * 10 ** -k.n.places, k.u, target) - k.out);
    for (const k of same.slice(1)) {
      const d = k.out - first.out;
      k.agrees = Math.abs(d) <= slack(k) + slack(first) + Math.abs(first.out) * 1e-9;
      if (k.agrees) findings.push(finding('ok', `${k.r.source} agrees with ${first.r.source}${d ? `, allowing for the digits shown. They are ${sig(Math.abs(d))} ${name} apart` : ''}.`, [k.at, first.at]));
      else findings.push(finding('flag', `${k.r.source} is ${sig(Math.abs(d))} ${name} ${d > 0 ? 'more' : 'less'} than ${first.r.source}${!temp && first.out > 0 ? ` (${signed((d / first.out) * 100, 1)}%)` : ''}.`, [k.at, first.at]));
    }
    return {
      headline: same.length > 1 ? `${plural(same.length, 'measurement')} compared in ${name}${refused.length ? `, ${fmt(refused.length)} refused` : ''}` : 'Fewer than two measurements can be compared',
      findings,
      blocks: [
        ...(same.length > 1 && !temp && same.every((k) => k.out >= 0) ? [bars(`In ${name}`, same.map((k) => ({ label: k.r.source, value: k.out, text: `${sig(k.out)} ${name}`, refs: [k.at] })))] : []),
        table('Converted', [col('s', 'Source'), col('w', 'As written', 'num'), col('o', `In ${name ?? 'one unit'}`, 'num'), col('d', 'Against the first', 'num')], same.map((k) => ({ s: k.r.source, w: `${k.r.value} ${k.r.unit}`, o: sig(k.out), d: k === first ? 'Reference' : k.agrees && k.out === first.out ? 'Same' : k.agrees ? `${k.out > first.out ? '+' : '−'}${sig(Math.abs(k.out - first.out))}, within rounding` : `${k.out > first.out ? '+' : '−'}${sig(Math.abs(k.out - first.out))}`, _refs: [k.at] })), { empty: 'Nothing could be converted.' }),
        ...(refused.length ? [table('Refused', [col('s', 'Source'), col('w', 'As written'), col('why', 'Why')], refused.map((k) => ({ s: k.r.source, w: `${k.r.value} ${k.r.unit}`, why: k.why, _refs: [k.at], _level: 'unsure' })))] : []),
      ],
      caveats: ['The first comparable row is the reference. That doesn’t make it the correct one.', 'MB and GB are read as decimal units. Use MiB and GiB for binary ones.', 'Matching numbers don’t show that the sources measured the same place or time.'],
      data: { unit: name ?? null, dimension: target?.dim ?? null, converted: same.map((k) => ({ source: k.r.source, value: k.n.value, unit: k.r.unit, converted: k.out, difference: k === first ? null : Number((k.out - first.out).toPrecision(9)), agreesWithFirst: k === first ? null : k.agrees })), refused: refused.map((k) => ({ source: k.r.source, reason: k.why })) },
    };
  },
};

const totalCheck = {
  n: 39, id: 'total-check', name: 'Total check', group: GROUP,
  question: 'Do the parts add up to the headline?',
  explain: 'Adds the component rows and compares them with the reported total. The leftover difference is always shown, with a note on whether rounding alone could explain it.',
  inputs: [
    { key: 'headline', label: 'Reported total', kind: 'short', help: 'As published, such as 4.2 million or £1,250.' },
    { key: 'parts', label: 'Component rows', kind: 'table', columns: ['label', 'amount'], help: 'label, amount. Leave subtotals out, or they will be flagged.' },
    { key: 'rounding', label: 'The rows are', kind: 'choice', options: [{ value: 'exact', label: 'Exact figures' }, { value: 'rounded', label: 'Rounded to the digits shown' }] },
  ],
  examples: [
    { name: 'A grant total that is rounded', values: { headline: '4.2 million', rounding: 'exact', parts: `label,amount
Coastal repairs,1840500
Youth services,1125000
Library fund,730250
Small grants,491900` } },
    { name: 'Edge case: rounded rows and a hidden subtotal', values: { headline: '100.0', rounding: 'rounded', parts: `label,amount
Under 18,21.4
18 to 39,33.3
40 to 64,30.1
65 and over,15.1
Subtotal under 40,54.7` } },
  ],
  run(v) {
    const h = headlineNumber(v.headline);
    if (!h) throw new InputError(`“${v.headline}” can’t be read as a total. Use a form such as 1250, £1,250.00 or 4.2 million.`, { input: 'headline' });
    const rows = readTable(v.parts, 'parts', { name: 'Component rows', required: ['label', 'amount'] });
    for (const r of rows) { r.n = numberIn(r, 'amount', 'parts'); if (!r.n) throw new InputError(`Line ${lineOf(r)} has no amount.`, { input: 'parts', ...r._at }); }
    const at = (r) => ref('parts', r._at);
    const subs = rows.filter((r) => /\b(sub-?total|total|sum|overall)\b/i.test(r.label));
    const parts = rows.filter((r) => !subs.includes(r));
    if (!parts.length) throw new InputError('Every row looks like a total. Add the rows that make it up.', { input: 'parts' });
    const added = sum(parts.map((r) => r.n));
    const places = Math.max(...parts.map((r) => r.n.places));
    const diff = round(h.value - added, Math.max(places, 6));
    const slackParts = v.rounding === 'rounded' ? parts.reduce((a, r) => a + 0.5 * 10 ** -r.n.places, 0) : 0;
    const slack = (v.rounding === 'rounded' || h.scaled || places > 0 ? h.half : Number.isInteger(h.value) && h.half === 0.5 ? 0 : h.half) + slackParts;
    const within = Math.abs(diff) <= slack + 1e-9;
    const findings = [];
    if (!diff) findings.push(finding('ok', 'The rows add up to the reported total exactly.', parts.map(at)));
    else if (within) findings.push(finding('ok', `The difference of ${signed(diff, 6)} is small enough for rounding to explain. Rounding could hide up to ${fmt(slack, 6)}.`, parts.map(at)));
    else findings.push(finding('flag', `The reported total is ${fmt(Math.abs(diff), 6)} ${diff > 0 ? 'more' : 'less'} than the rows. Rounding could explain ${slack ? `at most ${fmt(slack, 6)}` : 'none of it'}.`, parts.map(at)));
    if (subs.length) findings.push(finding('unsure', `${list(subs.map((r) => quoted(r.label)))} ${subs.length > 1 ? 'look like totals and were' : 'looks like a total and was'} left out to avoid counting twice.`, subs.map(at)));
    if (!within) {
      const one = parts.filter((r) => Math.abs(r.n.value - Math.abs(diff)) <= slack + 1e-9);
      if (one.length) findings.push(finding('info', `The difference is the same size as ${list(one.map((r) => quoted(r.label)))}. That row may have been left out of the total or counted twice.`, one.map(at)));
    }
    const dup = [...groupBy(parts, (r) => r.label.toLowerCase()).values()].filter((g) => g.length > 1);
    for (const g of dup) findings.push(finding('unsure', `${quoted(g[0].label)} appears ${g.length} times. All of them were added.`, g.map(at)));
    return {
      headline: !diff ? 'The parts match the total' : within ? `Off by ${fmt(Math.abs(diff), 6)}, within rounding` : `Off by ${fmt(Math.abs(diff), 6)}, more than rounding explains`,
      findings,
      blocks: [
        table('Reconciliation', [col('what', 'Step'), col('n', 'Amount', 'num')], [
          { what: `Reported total, as written: ${v.headline.trim()}`, n: fmt(h.value, 6) }, { what: `Sum of ${plural(parts.length, 'row')}`, n: fmt(added, 6) },
          { what: 'Difference', n: signed(diff, 6) || '0', _total: true }, { what: 'Most that rounding can hide', n: fmt(slack, 6) },
        ]),
        table('Rows', [col('l', 'Row'), col('a', 'Amount', 'num'), col('s', 'Share of sum', 'num')], rows.map((r) => ({ l: r.label, a: fmt(r.n.value, 6), s: subs.includes(r) ? 'Left out' : added ? fmt((r.n.value / added) * 100, 1) + '%' : '', _refs: [at(r)], _level: subs.includes(r) ? 'unsure' : null }))),
      ],
      caveats: ['A total that matches can still hide two errors that cancel out.', 'Rows count as subtotals when the label contains total, subtotal, sum or overall.'],
      data: { reported: h.value, sum: added, difference: diff, roundingAllowance: round(slack, 6), withinRounding: within, leftOut: subs.map((r) => r.label) },
    };
  },
};

const outlierReview = {
  n: 40, id: 'outlier-review', name: 'Outlier review', group: GROUP,
  question: 'Which values are unusual, and do they distort the average?',
  explain: 'Measures how far each value sits from the median, using a scale that extreme values can’t stretch. It then shows how the average changes without the unusual ones. Nothing is deleted.',
  inputs: [
    { key: 'values', label: 'Observations', kind: 'table', columns: ['id', 'value'], help: 'id, value.' },
    { key: 'cutoff', label: 'Mark scores above', kind: 'number', min: 1, max: 20, help: '3.5 is a common choice. Lower marks more values.' },
  ],
  examples: [
    { name: 'Response times at nine stations', values: { cutoff: '3.5', values: `id,value
Ashby,7.1
Birchwood,6.8
Calder,7.9
Denholm,7.4
Easton,8.2
Fallow,6.5
Garrick,41.0
Hythe,7.7
Ibsley,7.0` } },
    { name: 'Edge case: most values identical', values: { cutoff: '3.5', values: `id,value
Mon,12
Tue,12
Wed,12
Thu,12
Fri,12
Sat,15
Sun,12` } },
  ],
  run(v) {
    const cutoff = setting(v.cutoff, 'cutoff', 'The score', { min: 1, max: 20 });
    const rows = readTable(v.values, 'values', { name: 'Observations', required: ['id', 'value'] });
    const at = (r) => ref('values', r._at);
    const blank = [];
    const set = rows.filter((r) => { r.n = numberIn(r, 'value', 'values'); if (!r.n) blank.push(r); return r.n; });
    const xs = set.map((r) => r.n.value);
    if (xs.length < 5) throw new InputError(`Outliers can’t be judged from ${plural(xs.length, 'value')}. Supply at least 5.`, { input: 'values' });
    const med = median(xs);
    const dev = xs.map((x) => Math.abs(x - med));
    const mad = median(dev);
    const aad = mean(dev);
    const scale = mad ? mad / 0.6745 : aad * 1.253314;
    const findings = [];
    for (const r of set) { r.score = scale ? (r.n.value - med) / scale : 0; r.odd = Math.abs(r.score) > cutoff; }
    const odd = set.filter((r) => r.odd);
    const kept = set.filter((r) => !r.odd);
    const m = mean(xs);
    const mk = kept.length ? mean(kept.map((r) => r.n.value)) : null;
    for (const r of odd) findings.push(finding('flag', `${r.id} (${sig(r.n.value)}) scores ${signed(r.score, 1)}, beyond your cut-off of ${fmt(cutoff)}. Check the record before treating it as an error.`, [at(r)]));
    if (!odd.length) findings.push(finding('ok', scale ? 'No value is beyond the cut-off.' : 'Every value is the same.'));
    if (odd.length && mk !== null) findings.push(finding('info', `The mean is ${sig(m)} with every value and ${sig(mk)} without the marked ${odd.length > 1 ? 'ones' : 'one'}. The median is ${sig(med)}.`, odd.map(at)));
    if (!mad && scale) findings.push(finding('unsure', 'More than half the values are identical, so the usual robust scale is zero. The average distance from the median was used in its place, which is less resistant to extremes.'));
    if (blank.length) findings.push(finding('unsure', `${plural(blank.length, 'row')} had no value and ${blank.length > 1 ? 'were' : 'was'} left out.`, blank.map(at)));
    if (xs.length < 10) findings.push(finding('unsure', `${xs.length} values is a small set. One different reading could change what counts as unusual.`));
    return {
      headline: odd.length ? `${plural(odd.length, 'unusual value')}; the mean goes from ${sig(m)} to ${sig(mk)} without ${odd.length > 1 ? 'them' : 'it'}` : 'No unusual values at this cut-off',
      findings,
      blocks: [
        strip('Where the values fall', set.map((r) => ({ label: r.id, value: r.n.value, text: sig(r.n.value), odd: r.odd, refs: [at(r)] })), { lines: [{ label: 'Median', value: med, text: sig(med) }, { label: 'Mean', value: m, text: sig(m) }] }),
        table('Averages', [col('what', 'Measure'), col('all', 'Every value', 'num'), col('kept', 'Without marked', 'num')], [{ what: 'Mean', all: sig(m), kept: sig(mk) }, { what: 'Median', all: sig(med), kept: sig(median(kept.map((r) => r.n.value))) }, { what: 'Number of values', all: fmt(xs.length), kept: fmt(kept.length) }]),
        table('Observations', [col('id', 'ID'), col('v', 'Value', 'num'), col('s', 'Score', 'num'), col('r', 'Result')], [...set].sort((a, b) => Math.abs(b.score) - Math.abs(a.score)).map((r) => ({ id: r.id, v: sig(r.n.value), s: signed(r.score, 1) || '0', r: r.odd ? 'Unusual' : 'Within range', _refs: [at(r)], _level: r.odd ? 'flag' : null }))),
      ],
      caveats: ['Unusual doesn’t mean wrong. An extreme value may be the story.', 'The score is distance from the median divided by the median absolute deviation, scaled to match a standard deviation.', 'It assumes the values are roughly symmetrical. Skewed data, such as incomes, will show more marks on one side.'],
      data: { median: med, medianAbsoluteDeviation: mad, mean: round(m, 6), meanWithoutMarked: mk === null ? null : round(mk, 6), cutoff, marked: odd.map((r) => ({ id: r.id, value: r.n.value, score: round(r.score, 4) })) },
    };
  },
};

export default [percentageAudit, denominatorCheck, unitComparison, totalCheck, outlierReview];
