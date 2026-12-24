import { InputError, Union, bars, col, finding, fmt, groupBy, list, pct, plural, quoted, ref, round, signed, table } from '../lib/core.js';
import { readTable } from '../lib/csv.js';
import { daysBetween, iso, readDate, wholeDay } from '../lib/dates.js';
import { median, numberIn, setting, sum } from '../lib/num.js';
import { fold } from '../lib/text.js';
import { uniqueIds } from './reporting.js';

const GROUP = 'Public contracts and organisations';
const lineOf = (r) => r._at.line ?? r._at.record;

const LEGAL = new Set('ltd limited plc llp llc lp inc incorporated corp corporation co company gmbh ag kg sa sas sarl srl spa bv nv oy ab as aps pty the'.split(' '));
function nameKey(name) {
  const parts = fold(name).replace(/&/g, ' and ').replace(/\b(?:[a-z]\.){2,}/g, (m) => m.replace(/\./g, '')).split(/[^\p{L}\p{N}]+/u).filter(Boolean);
  const core = parts.filter((p) => !LEGAL.has(p));
  return (core.length ? core : parts).join(' ');
}
/** Shared letter pairs, 0 to 1. Word order is ignored. */
function likeness(a, b) {
  if (a === b) return 1;
  const grams = (s) => { const g = []; for (const w of s.split(' ').sort()) { const p = ` ${w} `; for (let i = 0; i < p.length - 1; i++) g.push(p.slice(i, i + 2)); } return g; };
  const [x, y] = [grams(a), grams(b)];
  const pool = [...y];
  let hit = 0;
  for (const g of x) { const i = pool.indexOf(g); if (i >= 0) { hit++; pool.splice(i, 1); } }
  return (2 * hit) / (x.length + y.length);
}

const supplierAliases = {
  n: 31, id: 'supplier-aliases', name: 'Supplier aliases', group: GROUP,
  question: 'Which of these supplier names are probably the same organisation?',
  explain: 'Groups spelling variants of organisation names. Different registration numbers always stay apart, however alike the names are. A record that could belong to two registered organisations is left for you to decide.',
  inputs: [
    { key: 'suppliers', label: 'Supplier records', kind: 'table', columns: ['id', 'name'], extra: ['registration', 'country'], help: 'id, name, registration, country. Use organisations only, not private individuals.' },
    { key: 'threshold', label: 'Name match needed (%)', kind: 'number', min: 50, max: 100 },
  ],
  examples: [
    { name: 'Six records from two spending files', values: { threshold: '80', suppliers: `id,name,registration,country
S1,Brackenfield Paving Ltd,00417722,GB
S2,BRACKENFIELD PAVING LIMITED,,GB
S3,Brackenfield Paving Ltd.,0041 7722,GB
S4,Brackenfield Paving (North) Ltd,09911834,GB
S5,Oriel & Finch Catering,,GB
S6,Oriel and Finch Catering LLP,OC300118,GB` } },
    { name: 'Edge case: one name, two registrations', values: { threshold: '80', suppliers: `id,name,registration,country
A,Summit Cleaning Ltd,11110001,GB
B,Summit Cleaning Limited,22220002,GB
C,Summit Cleaning,,GB
D,Høyland Rør AS,911222333,NO
E,Hoyland Ror,,NO
F,Renamed Holdings plc,11110001,GB` } },
  ],
  run(v) {
    const t = setting(v.threshold, 'threshold', 'The name match', { min: 50, max: 100 }) / 100;
    const rows = readTable(v.suppliers, 'suppliers', { name: 'Supplier records', required: ['id', 'name'], optional: ['registration', 'country'] });
    uniqueIds(rows, 'suppliers');
    if (rows.length > 1000) throw new InputError('This tool compares every pair, so it takes up to 1,000 records at a time.', { input: 'suppliers' });
    const at = (r) => ref('suppliers', r._at, r.id);
    for (const r of rows) {
      if (!r.name) throw new InputError(`Line ${lineOf(r)} has no name.`, { input: 'suppliers', ...r._at });
      r.key = nameKey(r.name);
      if (/^(\?+|-+|n\/?a|none|unknown|tbc)$/i.test(r.registration)) r.registration = '';
      const reg = r.registration.toUpperCase().replace(/[\s.-]/g, '');
      r.reg = reg ? `${r.country.toUpperCase()}:${reg}` : null;
    }
    const clash = (a, b) => a.country && b.country && a.country.toUpperCase() !== b.country.toUpperCase();
    const findings = [];
    const groups = [...groupBy(rows.filter((r) => r.reg), (r) => r.reg).values()].map((g) => ({ rows: g, registered: true }));
    for (const g of groups) {
      const odd = g.rows.filter((r) => likeness(r.key, g.rows[0].key) < t);
      if (odd.length) findings.push(finding('unsure', `${list(g.rows.map((r) => quoted(r.name)))} share registration ${g.rows[0].registration} but have different names. Check for a renaming or a typing error.`, g.rows.map(at)));
    }
    const loose = [];
    const either = [];
    for (const r of rows.filter((x) => !x.reg)) {
      const fits = groups.filter((g) => g.registered && g.rows.some((m) => m.reg && !clash(m, r) && likeness(m.key, r.key) >= t));
      const same = fits.filter((g) => g.rows.some((m) => m.reg && m.key === r.key));
      if (fits.length === 1 || same.length === 1) (same[0] ?? fits[0]).rows.push(r);
      else if (fits.length > 1) { either.push(r); findings.push(finding('unsure', `${r.id}, ${quoted(r.name)}, could belong to ${fits.length} registered organisations, so it wasn’t grouped.`, [at(r), ...fits.map((f) => at(f.rows[0]))])); } else loose.push(r);
    }
    const u = new Union(loose.length);
    loose.forEach((a, i) => loose.slice(i + 1).forEach((b, k) => { if (!clash(a, b) && likeness(a.key, b.key) >= t) u.join(i, i + 1 + k); }));
    groups.push(...[...groupBy(loose.map((r, i) => ({ r, i })), (x) => u.find(x.i)).values()].map((g) => ({ rows: g.map((x) => x.r), registered: false })));
    const merged = groups.filter((g) => g.rows.length > 1);
    for (const g of merged) findings.push(finding('flag', `Likely the same: ${list([...new Set(g.rows.map((r) => r.name))].map((n) => quoted(n)))}${g.registered ? `, registration ${g.rows.find((r) => r.reg).registration}` : ', with no registration number to confirm it'}.`, g.rows.map(at)));
    const reg = groups.filter((g) => g.registered);
    const bare = (s) => s.split(':')[1].replace(/^0+/, '');
    reg.forEach((a, i) => reg.slice(i + 1).forEach((b) => {
      const [x, y] = [a.rows[0], b.rows[0]];
      if (bare(x.reg) === bare(y.reg) && !clash(x, y)) findings.push(finding('unsure', `${x.id} and ${y.id} have registrations ${x.registration} and ${y.registration}, which differ only in leading zeros or a missing country. They were kept apart.`, [at(x), at(y)]));
      else if (likeness(x.key, y.key) >= t) findings.push(finding('info', `${quoted(x.name)} and ${quoted(y.name)} look alike but have different registration numbers, so they were kept apart.`, [at(x), at(y)]));
    }));
    const outRows = groups.map((g, i) => ({ group: `Group ${i + 1}`, names: [...new Set(g.rows.map((r) => r.name))].join('; '), ids: g.rows.map((r) => r.id).join(', '), reg: g.rows.find((r) => r.reg)?.registration ?? 'None supplied', _refs: g.rows.map(at) }));
    for (const r of either) outRows.push({ group: 'Undecided', names: r.name, ids: r.id, reg: 'None supplied', _refs: [at(r)], _level: 'unsure' });
    return {
      headline: `${plural(rows.length, 'record')} make ${plural(groups.length, 'likely organisation')}${either.length ? `, ${fmt(either.length)} undecided` : ''}`,
      findings,
      blocks: [table('Groups', [col('group', 'Group'), col('names', 'Names'), col('ids', 'Records'), col('reg', 'Registration')], outRows)],
      caveats: ['Alike names aren’t proof of the same organisation. Confirm each group in the official register.', 'Legal endings such as Ltd and GmbH are ignored when comparing names, and so are accents and word order.', 'Registration numbers are compared as you supplied them. This tool doesn’t look them up.'],
      data: { groups: groups.map((g) => ({ ids: g.rows.map((r) => r.id), names: [...new Set(g.rows.map((r) => r.name))], registration: g.rows.find((r) => r.reg)?.registration ?? null })), undecided: either.map((r) => r.id) },
    };
  },
};

function amounts(rows, input) {
  for (const r of rows) {
    r.n = numberIn(r, 'amount', input);
    if (!r.n) throw new InputError(`Line ${lineOf(r)} has no amount.`, { input, ...r._at });
  }
  const cur = [...new Set(rows.map((r) => (r.currency ?? '').toUpperCase()))];
  if (cur.length > 1) throw new InputError(`These rows mix currencies (${cur.map((c) => c || 'blank').join(', ')}). Convert them to one currency first, or run each separately.`, { input });
  return cur[0] ? cur[0] + ' ' : '';
}

const awardShares = {
  n: 32, id: 'award-shares', name: 'Award shares', group: GROUP,
  question: 'How concentrated is this spending, and does one award drive it?',
  explain: 'Shows each supplier’s share of total spend, then recalculates it without the awards you choose to leave out. The two results sit side by side, so you can see how much one large award matters.',
  inputs: [
    { key: 'awards', label: 'Awards', kind: 'table', columns: ['id', 'supplier', 'amount'], extra: ['currency'], help: 'id, supplier, amount, currency. All rows must use one currency.' },
    { key: 'exclude', label: 'Leave out these award ids', kind: 'short', optional: true, help: 'Separate several with commas. Leave blank for none.' },
  ],
  examples: [
    { name: 'Road repairs, with and without one large award', values: { exclude: 'W4', awards: `id,supplier,amount,currency
W1,Brackenfield Paving,120000,GBP
W2,Calder Surfacing,95000,GBP
W3,Brackenfield Paving,88000,GBP
W4,Tolland Civil Works,1450000,GBP
W5,Merrow Lining Co,64000,GBP
W6,Calder Surfacing,103000,GBP` } },
    { name: 'Edge case: a correction that takes a supplier below zero', values: { exclude: '', awards: `id,supplier,amount,currency
A1,Alder Print,18000,EUR
A2,Birch Print,7500,EUR
A3,birch print,-9000,EUR
A4,Cedar Print,0,EUR` } },
  ],
  run(v) {
    const rows = readTable(v.awards, 'awards', { name: 'Awards', required: ['id', 'supplier', 'amount'], optional: ['currency'] });
    const byId = uniqueIds(rows, 'awards');
    const cur = amounts(rows, 'awards');
    const drop = new Set(v.exclude.split(/[,;\s]+/).filter(Boolean));
    for (const d of drop) if (!byId.has(d)) throw new InputError(`There is no award with id “${d}” to leave out.`, { input: 'exclude' });
    if (drop.size === rows.length) throw new InputError('That leaves out every award. Keep at least one.', { input: 'exclude' });
    const at = (r) => ref('awards', r._at, r.id);
    const work = (set) => {
      const by = [...groupBy(set, (r) => r.supplier.trim().toLowerCase().replace(/\s+/g, ' ')).values()].map((g) => ({ name: g[0].supplier, total: sum(g.map((r) => r.n)), rows: g }));
      const pos = by.filter((s) => s.total > 0);
      const total = sum(pos.map((s) => ({ value: s.total, places: 2 })));
      for (const s of by) s.share = s.total > 0 && total > 0 ? s.total / total : null;
      by.sort((a, b) => b.total - a.total);
      return { by, total, hhi: total ? Math.round(pos.reduce((a, s) => a + (s.share * 100) ** 2, 0)) : null, top: pos.length ? by[0] : null, top3: by.slice(0, 3).reduce((a, s) => a + (s.share ?? 0), 0) };
    };
    const all = work(rows);
    const rest = drop.size ? work(rows.filter((r) => !drop.has(r.id))) : null;
    const findings = [];
    if (!all.top) findings.push(finding('unsure', 'No supplier has a total above zero, so shares can’t be given.'));
    else findings.push(finding('info', `${all.top.name} received ${pct(all.top.share)} of ${cur}${fmt(all.total)}.`, all.top.rows.map(at)));
    if (rest?.top) findings.push(finding('flag', `Without ${list([...drop])}, ${rest.top.name} leads with ${pct(rest.top.share)} of ${cur}${fmt(rest.total)}. The concentration index goes from ${fmt(all.hhi)} to ${fmt(rest.hhi)}.`, [...drop].map((d) => at(byId.get(d)))));
    if (rest && !rest.top) findings.push(finding('unsure', 'Nothing above zero is left once those awards are removed.'));
    const big = [...rows].sort((a, b) => b.n.value - a.n.value)[0];
    if (!drop.size && all.total && big.n.value / all.total > 0.3) findings.push(finding('unsure', `Award ${big.id} alone is ${pct(big.n.value / all.total)} of the total. Leave it out to see how much it matters.`, [at(big)]));
    for (const s of all.by.filter((x) => x.total <= 0)) findings.push(finding('unsure', `${s.name} has a net total of ${cur}${fmt(s.total)}, so it has no share and isn’t in the total.`, s.rows.map(at)));
    const neg = rows.filter((r) => r.n.value < 0);
    if (neg.length) findings.push(finding('info', `${plural(neg.length, 'negative amount')} ${neg.length > 1 ? 'were' : 'was'} netted against the same supplier.`, neg.map(at)));
    const find = (w, name) => w?.by.find((s) => s.name.toLowerCase() === name.toLowerCase());
    const chart = (w, title) => bars(title, w.by.filter((s) => s.share).slice(0, 15).map((s) => ({ label: s.name, value: s.share, text: `${pct(s.share)}, ${cur}${fmt(s.total)}`, refs: s.rows.map(at) })));
    return {
      headline: all.top ? `${all.top.name} has ${pct(all.top.share)} of spend${rest?.top ? `; without ${list([...drop])}, ${rest.top.name} leads with ${pct(rest.top.share)}` : ''}` : 'Shares can’t be calculated',
      findings,
      blocks: [
        ...(all.top ? [chart(all, 'All awards')] : []), ...(rest?.top ? [chart(rest, `Without ${list([...drop])}`)] : []),
        table('Suppliers', [col('name', 'Supplier'), col('n', 'Awards', 'num'), col('total', `Total${cur ? ` (${cur.trim()})` : ''}`, 'num'), col('share', 'Share', 'num'), ...(rest ? [col('after', 'Share after', 'num')] : [])], all.by.map((s) => ({ name: s.name, n: s.rows.length, total: fmt(s.total), share: s.share === null ? 'None' : pct(s.share), after: find(rest, s.name)?.share ? pct(find(rest, s.name).share) : 'None', _refs: s.rows.map(at) }))),
        table('Concentration', [col('what', 'Measure'), col('all', 'All awards', 'num'), ...(rest ? [col('rest', 'After leaving out', 'num')] : [])], [
          { what: 'Largest supplier', all: all.top ? pct(all.top.share) : 'None', rest: rest?.top ? pct(rest.top.share) : 'None' },
          { what: 'Largest three', all: pct(all.top3), rest: rest ? pct(rest.top3) : '' },
          { what: 'Concentration index (Herfindahl-Hirschman, 0 to 10,000)', all: fmt(all.hhi) || 'None', rest: rest ? fmt(rest.hhi) || 'None' : '' },
        ]),
      ],
      caveats: ['Concentration alone doesn’t show wrongdoing. Few suppliers may be able to do the work.', 'Suppliers are matched on the name exactly as written, ignoring capitals. Run Supplier aliases first if names vary.', 'Award value isn’t the same as money paid.'],
      data: { currency: cur.trim() || null, all: shareData(all), excluded: [...drop], after: rest ? shareData(rest) : null },
    };
  },
};
const shareData = (w) => ({ total: w.total, hhi: w.hhi, suppliers: w.by.map((s) => ({ supplier: s.name, total: s.total, share: s.share === null ? null : round(s.share, 6) })) });

const duplicateAwards = {
  n: 33, id: 'duplicate-awards', name: 'Duplicate awards', group: GROUP,
  question: 'Are any awards listed twice, and do the copies agree?',
  explain: 'Finds references that appear more than once. Exact repeats, conflicting amounts and other differences are kept separate, and you see how much each choice changes the total.',
  inputs: [{ key: 'awards', label: 'Awards', kind: 'table', columns: ['reference', 'supplier', 'amount'], extra: ['date', 'currency'], help: 'reference, supplier, amount, date, currency.' }],
  examples: [
    { name: 'A merged contract register', values: { awards: `reference,supplier,amount,date
CN-2041,Alder Print,18500,2026-01-12
CN-2042,Fenwick Data,72000,2026-01-15
CN-2041,Alder Print,18500,2026-01-12
CN-2043,Merrow Lining Co,41000,2026-02-02
CN-2042,Fenwick Data,79000,2026-01-15` } },
    { name: 'Edge case: formats, blanks and a different supplier', values: { awards: `reference,supplier,amount,date
cn 3001,Alder Print,"1,200.00",2026-03-01
CN-3001,Alder Print,1200,2026-03-01
CN-3002,Birch Print,900,2026-03-02
CN-3002,Cedar Print,900,2026-03-02
,Unknown Ltd,450,2026-03-04` } },
  ],
  run(v) {
    const rows = readTable(v.awards, 'awards', { name: 'Awards', required: ['reference', 'supplier', 'amount'], optional: ['date', 'currency'] });
    const cur = amounts(rows, 'awards');
    const at = (r) => ref('awards', r._at);
    const same = (s) => s.trim().toLowerCase().replace(/\s+/g, ' ');
    const findings = [];
    const blank = rows.filter((r) => !r.reference);
    const groups = [...groupBy(rows.filter((r) => r.reference), (r) => r.reference.toUpperCase().replace(/[\s\-_/.]/g, '')).values()].filter((g) => g.length > 1).map((g) => {
      const vals = [...new Set(g.map((r) => r.n.value))].sort((a, b) => a - b);
      const others = ['supplier', 'date'].filter((k) => new Set(g.map((r) => same(r[k]))).size > 1);
      const kind = vals.length > 1 ? 'conflict' : others.length ? 'differs' : 'repeat';
      const styles = [...new Set(g.map((r) => r.reference))];
      const name = styles[0];
      const how = styles.length > 1 ? ` The reference is written ${list(styles.map((s) => quoted(s)))}.` : '';
      if (kind === 'conflict') findings.push(finding('flag', `${name} appears ${g.length} times with different amounts: ${list(vals.map((x) => cur + fmt(x)))}.${others.length ? ` The ${list(others)} also differs.` : ''}${how}`, g.map(at)));
      if (kind === 'differs') findings.push(finding('unsure', `${name} appears ${g.length} times with the same amount but a different ${list(others)}. It may be a shared or reused reference.${how}`, g.map(at)));
      if (kind === 'repeat') findings.push(finding('info', `${name} is an exact repeat, listed ${g.length} times.${how}`, g.map(at)));
      return { name, g, vals, kind, others };
    });
    if (blank.length) findings.push(finding('unsure', `${plural(blank.length, 'row')} ${blank.length > 1 ? 'have' : 'has'} no reference and can’t be checked.`, blank.map(at)));
    if (!groups.length) findings.push(finding('ok', 'No reference appears more than once.'));
    const all = sum(rows.map((r) => r.n));
    const S = (xs) => sum(xs.map((x) => ({ value: x, places: 4 })));
    const once = S([all, ...groups.filter((g) => g.kind === 'repeat').map((g) => -g.g[0].n.value * (g.g.length - 1))]);
    const conf = groups.filter((g) => g.kind === 'conflict');
    const lo = S([once, ...conf.map((c) => c.vals[0] - sum(c.g.map((r) => r.n)))]);
    const hi = S([once, ...conf.map((c) => c.vals.at(-1) - sum(c.g.map((r) => r.n)))]);
    return {
      headline: groups.length ? `${plural(groups.length, 'repeated reference')}, ${fmt(conf.length)} with conflicting amounts` : 'No repeated references',
      findings,
      blocks: [
        table('Repeated references', [col('name', 'Reference'), col('n', 'Rows', 'num'), col('kind', 'Type'), col('amounts', 'Amounts', 'num'), col('gap', 'Gap', 'num')], groups.map((g) => ({ name: g.name, n: g.g.length, kind: { conflict: 'Conflicting amounts', differs: `Different ${list(g.others)}`, repeat: 'Exact repeat' }[g.kind], amounts: g.vals.map((x) => fmt(x)).join(', '), gap: fmt(g.vals.at(-1) - g.vals[0]), _refs: g.g.map(at), _level: g.kind === 'conflict' ? 'flag' : g.kind === 'differs' ? 'unsure' : null })), { empty: 'None.' }),
        table('Effect on the total', [col('what', 'How you count'), col('total', `Total${cur ? ` (${cur.trim()})` : ''}`, 'num')], [
          { what: 'Every row', total: fmt(all) }, { what: 'Exact repeats once', total: fmt(once) },
          ...(conf.length ? [{ what: 'Also conflicts once, lowest amount', total: fmt(lo) }, { what: 'Also conflicts once, highest amount', total: fmt(hi) }] : []),
        ]),
      ],
      caveats: ['A repeated reference can be a lot, an extension or an amendment. Check the notice before removing it.', 'Spaces, dashes, dots and capitals are ignored when matching references.'],
      data: { repeated: groups.map((g) => ({ reference: g.name, type: g.kind, amounts: g.vals, rows: g.g.map(lineOf) })), totals: { everyRow: all, repeatsOnce: once, conflictsLow: conf.length ? lo : null, conflictsHigh: conf.length ? hi : null }, withoutReference: blank.length },
    };
  },
};

const tenderWindows = {
  n: 34, id: 'tender-windows', name: 'Tender windows', group: GROUP,
  question: 'How long did bidders have to respond?',
  explain: 'Measures the days between publication and closing for each tender, and marks windows shorter than a limit you set or that end before they begin. It makes no legal judgement.',
  inputs: [
    { key: 'tenders', label: 'Tenders', kind: 'table', columns: ['id', 'published', 'closes'], extra: ['title'], help: 'id, title, published, closes.' },
    { key: 'days', label: 'Mark windows shorter than (days)', kind: 'number', min: 0, max: 365 },
  ],
  examples: [
    { name: 'Five notices from one authority', values: { days: '21', tenders: `id,title,published,closes
T1,Library shelving,2026-02-02,2026-03-04
T2,Emergency boilers,2026-02-10,2026-02-14
T3,Grounds upkeep,2026-02-11,2026-03-04
T4,Payroll software,2026-03-01,2026-04-10
T5,Water testing,2026-04-09,2026-03-09` } },
    { name: 'Edge case: exact times and a missing date', values: { days: '1', tenders: `id,title,published,closes
A,Short auction,2026-05-05T09:00:00+01:00,2026-05-05T17:00:00+01:00
B,Same-day notice,2026-05-06,2026-05-06
C,Open-ended list,2026-05-07,
D,Overnight call,2026-05-07T18:00:00Z,2026-05-08T19:00:00Z` } },
  ],
  run(v) {
    const limit = setting(v.days, 'days', 'The limit', { min: 0, max: 365 });
    const rows = readTable(v.tenders, 'tenders', { name: 'Tenders', required: ['id', 'published', 'closes'], optional: ['title'] });
    uniqueIds(rows, 'tenders');
    const findings = [];
    const out = rows.map((r) => {
      const at = ref('tenders', r._at);
      const name = r.title || r.id;
      const [a, b] = [wholeDay(readDate(r.published)), wholeDay(readDate(r.closes))];
      if (!a.ok || !b.ok) { findings.push(finding('unsure', `${name} can’t be measured: ${!a.ok ? 'published, ' + a.reason : 'closes, ' + b.reason}.`, [at])); return { r, name, at, days: null, state: 'Not measurable' }; }
      const exact = a.utc !== null && b.utc !== null;
      const days = exact ? round((b.utc - a.utc) / 86400000, 2) : daysBetween(a.from, b.from);
      const length = exact && Math.abs(days) < 3 ? `${fmt((b.utc - a.utc) / 3600000, 1)} hours` : plural(days, 'day');
      const state = days < 0 ? 'Closes before it opens' : days < limit ? 'Shorter than your limit' : 'At or above your limit';
      if (days < 0) findings.push(finding('flag', `${name} closes ${length.replace('−', '')} before it was published. One of the dates is probably wrong.`, [at]));
      else if (days < limit) findings.push(finding('flag', `${name} was open for ${length}, under your limit of ${plural(limit, 'day')}.`, [at]));
      return { r, name, at, a, b, days, length, state };
    });
    const ok = out.filter((o) => o.days !== null && o.days >= 0);
    const short = ok.filter((o) => o.days < limit).length;
    const neg = out.filter((o) => o.days < 0 && o.days !== null).length;
    if (!short && !neg && ok.length) findings.unshift(finding('ok', 'No short or negative windows.'));
    return {
      headline: `${plural(short, 'short window')} and ${fmt(neg)} negative among ${plural(rows.length, 'tender')}`,
      findings,
      blocks: [
        ...(ok.length ? [bars('Days open', ok.map((o) => ({ label: o.name, value: o.days, text: o.length, refs: [o.at], level: o.days < limit ? 'flag' : null })), { mark: limit, markLabel: `Your limit, ${plural(limit, 'day')}` })] : []),
        table('Tenders', [col('name', 'Tender'), col('from', 'Published'), col('to', 'Closes'), col('days', 'Days', 'num'), col('state', 'Result')], out.map((o) => ({ name: o.name, from: o.a ? iso(o.a.from) : o.r.published || 'Missing', to: o.b ? iso(o.b.from) : o.r.closes || 'Missing', days: o.days === null ? '' : fmt(o.days), state: o.state, _refs: [o.at], _level: o.days === null ? 'unsure' : o.days < limit ? 'flag' : null }))),
      ],
      caveats: ['The limit is yours. Legal minimums depend on the place, the procedure and the value, and this tool doesn’t apply any.', 'Days are counted from date to date. Hours are used only when both ends give a time and UTC offset.', ok.length ? `The median window, leaving out negative ones, is ${plural(round(median(ok.map((o) => o.days)), 1), 'day')}.` : 'There were no windows to average.'],
      data: { limitDays: limit, tenders: out.map((o) => ({ id: o.r.id, days: o.days, result: o.state })) },
    };
  },
};

const budgetVariance = {
  n: 35, id: 'budget-variance', name: 'Budget variance', group: GROUP,
  question: 'Which lines came in over or under the estimate?',
  explain: 'Compares published estimates with actual spending, in money and in percent. Lines with a zero estimate show the money difference only, because a percentage of nothing means nothing.',
  inputs: [
    { key: 'budget', label: 'Budget lines', kind: 'table', columns: ['item', 'estimate', 'actual'], extra: ['currency'], help: 'item, estimate, actual. Leave the actual blank if it isn’t published.' },
    { key: 'percent', label: 'Mark differences of at least (%)', kind: 'number', min: 0, max: 1000 },
  ],
  examples: [
    { name: 'A town’s capital programme', values: { percent: '10', budget: `item,estimate,actual
Swimming pool roof,480000,655000
Playground surfacing,90000,71500
Street lighting,310000,318000
Flood barrier,0,42000
Archive digitising,25000,` } },
    { name: 'Edge case: income lines, zero to zero and brackets', values: { percent: '5', budget: `item,estimate,actual
Permit income,-60000,-48000
Reserve fund,0,0
Legal fees,"12,000","(1,500)"
Grant returned,5000,0` } },
  ],
  run(v) {
    const limit = setting(v.percent, 'percent', 'The difference', { min: 0, max: 1000 });
    const rows = readTable(v.budget, 'budget', { name: 'Budget lines', required: ['item', 'estimate', 'actual'], optional: ['currency'] });
    const cur = [...new Set(rows.map((r) => r.currency.toUpperCase()))];
    if (cur.length > 1) throw new InputError(`These rows mix currencies (${cur.map((c) => c || 'blank').join(', ')}). Use one currency.`, { input: 'budget' });
    const findings = [];
    const out = rows.map((r) => {
      const at = ref('budget', r._at);
      const [e, a] = [numberIn(r, 'estimate', 'budget'), numberIn(r, 'actual', 'budget')];
      if (!e || !a) { findings.push(finding('unsure', `${r.item} has no ${!e ? 'estimate' : 'actual'}, so it isn’t in the totals.`, [at])); return { r, at, e, a, diff: null, p: null, note: `No ${!e ? 'estimate' : 'actual'}` }; }
      const diff = sum([a, { value: -e.value, places: e.places }]);
      const p = e.value > 0 ? diff / e.value : null;
      let note = diff > 0 ? 'Over' : diff < 0 ? 'Under' : 'On estimate';
      if (e.value === 0 && diff) { note = 'Zero estimate'; findings.push(finding('flag', `${r.item} had a zero estimate and an actual of ${fmt(a.value)}. No percentage can be given.`, [at])); } else if (e.value < 0) { note = 'Negative estimate'; findings.push(finding('unsure', `${r.item} has a negative estimate, probably income. The difference is ${signed(diff)}. A percentage would mislead.`, [at])); } else if (p !== null && Math.abs(p) * 100 >= limit && diff) findings.push(finding('flag', `${r.item} is ${pct(Math.abs(p))} ${diff > 0 ? 'over' : 'under'} its estimate, ${signed(diff)}.`, [at]));
      if (e.value >= 0 && a.value < 0) findings.push(finding('unsure', `${r.item} has a negative actual. Check whether it is a refund or a bracket misread.`, [at]));
      return { r, at, e, a, diff, p, note };
    });
    const ok = out.filter((o) => o.diff !== null);
    const [te, ta] = [sum(ok.map((o) => o.e)), sum(ok.map((o) => o.a))];
    const td = sum(ok.map((o) => ({ value: o.diff, places: 4 })));
    if (!findings.length) findings.push(finding('ok', `Every line is within ${fmt(limit)}% of its estimate.`));
    return {
      headline: ok.length ? `${signed(td)} against estimate overall${te > 0 ? ` (${signed((td / te) * 100, 1)}%)` : ''}, on ${plural(ok.length, 'comparable line')}` : 'No line has both an estimate and an actual',
      findings,
      blocks: [table('Lines', [col('item', 'Item'), col('e', 'Estimate', 'num'), col('a', 'Actual', 'num'), col('diff', 'Difference', 'num'), col('p', 'Percent', 'num'), col('note', 'Result')], [
        ...out.map((o) => ({ item: o.r.item, e: o.e ? fmt(o.e.value) : 'Missing', a: o.a ? fmt(o.a.value) : 'Missing', diff: o.diff === null ? '' : signed(o.diff), p: o.p === null ? 'None' : signed(o.p * 100, 1) + '%', note: o.note, _refs: [o.at], _level: o.diff === null ? 'unsure' : null })),
        ...(ok.length ? [{ item: 'Comparable lines together', e: fmt(te), a: fmt(ta), diff: signed(td), p: te > 0 ? signed((td / te) * 100, 1) + '%' : 'None', note: td > 0 ? 'Over' : td < 0 ? 'Under' : 'On estimate', _total: true }] : []),
      ])],
      caveats: ['Over or under the estimate isn’t good or bad in itself. Scope, timing and prices may have changed.', 'Figures aren’t adjusted for inflation.', 'Lines missing either figure are left out of the totals.'],
      data: { lines: out.map((o) => ({ item: o.r.item, estimate: o.e?.value ?? null, actual: o.a?.value ?? null, difference: o.diff, percent: o.p === null ? null : round(o.p * 100, 4), result: o.note })), totals: { estimate: te, actual: ta, difference: td } },
    };
  },
};

export default [supplierAliases, awardShares, duplicateAwards, tenderWindows, budgetVariance];
