import { InputError, col, finding, fmt, groupBy, list, passage, pct, plural, quoted, ref, round, span, table, Union } from '../lib/core.js';
import { readTable, readText } from '../lib/csv.js';
import { iso, isoTime, readDate } from '../lib/dates.js';
import { setting } from '../lib/num.js';
import { diff, overlap, sentences, sharedRuns, shingles, words } from '../lib/text.js';

const uniqueIds = (rows, input, key = 'id') => {
  const seen = new Map();
  for (const r of rows) {
    if (!r[key]) throw new InputError(`Line ${r._at.line ?? r._at.record} has no “${key}”.`, { input, ...r._at });
    if (seen.has(r[key])) throw new InputError(`“${r[key]}” is used twice, on lines ${seen.get(r[key])._at.line ?? '?'} and ${r._at.line ?? '?'}. Give each row its own “${key}”.`, { input, ...r._at });
    seen.set(r[key], r);
  }
  return seen;
};
export { uniqueIds };

const sourceFamilies = {
  n: 21, id: 'source-families', name: 'Source families', group: 'Reporting and source checks',
  question: 'Which of these reports share the same wording?',
  explain: 'Groups reports whose wording overlaps, and shows the longest passages they have in common. Use it before counting how many outlets “confirmed” something: ten reports built on one release are one trail to follow, not ten.',
  inputs: [
    { key: 'reports', label: 'Reports', kind: 'table', columns: ['id', 'text'], extra: ['publisher', 'date'], help: 'One report per row: id, publisher, text. A date is optional.' },
    { key: 'threshold', label: 'Group when this share of wording matches (%)', kind: 'number', min: 10, max: 100 },
  ],
  examples: [
    { name: 'Four reports on a bridge closure', values: { threshold: '50', reports: `id,publisher,text
R1,Harbour Gazette,"The Millrace Bridge will close for eleven weeks from 4 May while engineers replace worn bearings, the council said on Tuesday. Buses will be diverted through Quay Street."
R2,Northside Post,"The Millrace Bridge will close for eleven weeks from 4 May while engineers replace worn bearings. Shops on the east side fear a loss of trade."
R3,Vale Radio,"Drivers face disruption: the Millrace Bridge will close for eleven weeks from 4 May while engineers replace worn bearings, the council said on Tuesday."
R4,Tidewater Weekly,"Our reporter counted 212 lorries crossing Millrace Bridge in one hour. A 2021 inspection we obtained had already rated two bearings as poor."` } },
    { name: 'Edge case: a chain, and a report too short to judge', values: { threshold: '40', reports: `id,publisher,text
A,First Wire,"Water samples from the reservoir met the published limits on all nine days of testing according to the regional laboratory"
B,Second Wire,"Water samples from the reservoir met the published limits on all nine days although residents still report a metallic taste in the evenings"
C,Third Wire,"Although residents still report a metallic taste in the evenings the utility has not opened a new investigation this month"
D,Fourth Wire,"Samples met limits"` } },
  ],
  semantic: { input: 'reports', text: 'text' },
  run(v) {
    const threshold = setting(v.threshold, 'threshold', 'The matching share', { min: 10, max: 100 }) / 100;
    const rows = readTable(v.reports, 'reports', { name: 'Reports', required: ['id', 'text'], optional: ['publisher', 'date'] });
    uniqueIds(rows, 'reports');
    if (rows.length > 400) throw new InputError('This tool compares every pair, so it takes up to 400 reports at a time.', { input: 'reports' });
    const items = rows.map((r) => { const w = words(r.text); return { r, w, s: shingles(w), short: w.length < 8 }; });
    const at = (x) => ref('reports', x.r._at, x.r.id);
    const u = new Union(items.length);
    const pairs = [];
    for (let i = 0; i < items.length; i++) for (let j = i + 1; j < items.length; j++) {
      const [a, b] = [items[i], items[j]];
      if (a.short || b.short) continue;
      const o = overlap(a.s, b.s);
      const linked = o.containment >= threshold;
      if (linked) u.join(i, j);
      if (o.shared) pairs.push({ i, j, ...o, linked });
    }
    const groups = [...groupBy(items.map((x, i) => ({ ...x, i })).filter((x) => !x.short), (x) => u.find(x.i)).values()];
    const families = groups.filter((g) => g.length > 1);
    const findings = [];
    families.forEach((g, n) => {
      const inside = pairs.filter((p) => u.find(p.i) === u.find(g[0].i));
      const direct = inside.filter((p) => p.linked).length;
      const all = (g.length * (g.length - 1)) / 2;
      findings.push(finding('flag', `Family ${n + 1}: ${list(g.map((x) => x.r.publisher || x.r.id))} share wording. This doesn’t show who wrote it first, or whether they used a common source.`, g.map(at)));
      if (direct < all) findings.push(finding('unsure', `Family ${n + 1} is a chain: ${direct} of its ${all} pairs reach your threshold directly. The other reports are linked only through a neighbour.`, g.map(at)));
    });
    for (const g of groups.filter((x) => x.length === 1)) findings.push(finding('info', `${g[0].r.publisher || g[0].r.id} doesn’t reach the threshold with any other report. That doesn’t prove it is independent.`, [at(g[0])]));
    for (const x of items.filter((y) => y.short)) findings.push(finding('unsure', `${x.r.publisher || x.r.id} has only ${plural(x.w.length, 'word')}, too few to compare.`, [at(x)]));
    const label = (i) => items[i].r.publisher || items[i].r.id;
    const linked = pairs.filter((p) => p.linked).sort((a, b) => b.containment - a.containment);
    const shared = linked.slice(0, 40).flatMap((p) => sharedRuns(items[p.i].w, items[p.j].w, 5).slice(0, 2).map((run) => {
      const w = items[p.i].w;
      return { a: label(p.i), b: label(p.j), words: run.len, text: items[p.i].r.text.slice(w[run.a].start, w[run.a + run.len - 1].end), _refs: [at(items[p.i]), at(items[p.j])] };
    }));
    return {
      headline: families.length ? `${plural(families.length, 'family', 'families')} of shared wording among ${plural(rows.length, 'report')}` : `No shared wording at this threshold among ${plural(rows.length, 'report')}`,
      findings,
      blocks: [
        table('Pairs with overlapping wording', [col('a', 'Report'), col('b', 'Compared with'), col('share', 'Of the shorter report', 'num'), col('jaccard', 'Of both together', 'num'), col('linked', 'Grouped')],
          [...pairs].sort((a, b) => b.containment - a.containment).slice(0, 200).map((p) => ({ a: label(p.i), b: label(p.j), share: pct(p.containment, 0), jaccard: pct(p.jaccard, 0), linked: p.linked ? 'Yes' : 'No', _refs: [at(items[p.i]), at(items[p.j])] })), { empty: 'No pair shares a run of three words.' }),
        table('Longest shared passages', [col('text', 'Wording'), col('words', 'Words', 'num'), col('a', 'In'), col('b', 'And in')], shared, { empty: 'No grouped pair shares a run of five words.' }),
      ],
      caveats: ['Matching counts three-word runs, so a paraphrase or translation isn’t caught.', 'Shared wording can come from a press release, an agency, a public record or a quotation. Read the passages before drawing a conclusion.'],
      data: { families: families.map((g) => g.map((x) => x.r.id)), pairs: pairs.map((p) => ({ a: items[p.i].r.id, b: items[p.j].r.id, containment: round(p.containment, 4), jaccard: round(p.jaccard, 4), grouped: p.linked })) },
    };
  },
};

const NEGATION = /^(not|no|never|none|neither|nor|cannot|without|nobody|nothing|hardly|barely|.+n't)$/;
const QUALIFIER = /^(if|unless|except|however|but|although|though|only|may|might|could|would|should|preliminary|provisional|draft|estimated|estimate|approximately|about|around|roughly|alleged|allegedly|reportedly|apparently|appears|suggests|likely|unlikely|possible|possibly|perhaps|some|partly|partially|pending|subject|provided|until|initially|initial|unverified|unconfirmed|limited|yet|excluding|assuming|depending)$/;

/** Finds the quote's closest place in the source: every word of the quote against any stretch of the source. */
function locate(q, s, from = 0) {
  const n = q.length;
  const m = s.length - from;
  if ((n + 1) * (m + 1) > 16_000_000) throw new InputError('The source and the quotation are too long to align. Shorten the source to the relevant section.', { input: 'source' });
  const w = m + 1;
  const d = new Uint16Array((n + 1) * w);
  for (let i = 1; i <= n; i++) {
    d[i * w] = i;
    for (let j = 1; j <= m; j++) d[i * w + j] = Math.min(d[(i - 1) * w + j - 1] + (q[i - 1].w === s[from + j - 1].w ? 0 : 1), d[(i - 1) * w + j] + 1, d[i * w + j - 1] + 1);
  }
  let end = 0;
  for (let j = 0; j <= m; j++) if (d[n * w + j] < d[n * w + end]) end = j;
  const cost = d[n * w + end];
  let i = n;
  let j = end;
  while (i > 0) {
    if (j > 0 && d[i * w + j] === d[(i - 1) * w + j - 1] + (q[i - 1].w === s[from + j - 1].w ? 0 : 1)) { i--; j--; } else if (d[i * w + j] === d[(i - 1) * w + j] + 1) i--; else j--;
  }
  return { cost, a: from + j, b: from + end };
}

const quoteContext = {
  n: 22, id: 'quote-context', name: 'Quote context', group: 'Reporting and source checks',
  question: 'What did this quotation leave out?',
  explain: 'Finds a quotation in its source, puts the surrounding sentences back, and marks negations and qualifiers that the quotation doesn’t show. It also catches wording that was changed and words dropped behind an ellipsis.',
  inputs: [
    { key: 'quote', label: 'Quotation', kind: 'prose', rows: 3, help: 'Paste it as published. Mark cuts with … or [...].' },
    { key: 'source', label: 'Source text', kind: 'prose', rows: 9, help: 'The transcript, report or statement it came from.' },
    { key: 'context', label: 'Sentences to show on each side', kind: 'number', min: 0, max: 5 },
  ],
  examples: [
    { name: 'A quotation cut before its condition', values: { context: '1', quote: 'The new filter removes the contaminant completely', source: 'We tested nine households over six weeks. These are preliminary figures and have not been reviewed. The new filter removes the contaminant completely, but only when the cartridge is changed every ten days. We would not recommend it for wells without further testing. A larger trial starts in autumn.' } },
    { name: 'Edge case: an ellipsis that hides a “not”', values: { context: '1', quote: '“The committee found that the contract … complied with the published rules”', source: 'Members met twice in March. The committee found that the contract did not, in three respects, demonstrate that it complied with the published rules. The committee found that the contract register was complete.' } },
  ],
  run(v) {
    const source = readText(v.source, 'source', { name: 'The source text' });
    const quote = readText(v.quote, 'quote', { name: 'The quotation' });
    const context = setting(v.context, 'context', 'Sentences on each side', { min: 0, max: 5, integer: true });
    const sw = words(source);
    const parts = quote.split(/\[\s*(?:\.{3}|…)\s*\]|\(\s*(?:\.{3}|…)\s*\)|\.{3,}|…/).map(words).filter((p) => p.length);
    if (!parts.length) throw new InputError('The quotation has no words in it.', { input: 'quote' });
    if (!sw.length) throw new InputError('The source text has no words in it.', { input: 'source' });
    const hits = [];
    let from = 0;
    for (const p of parts) { const h = locate(p, sw, from); hits.push({ ...h, p }); from = h.b; }
    const total = parts.reduce((a, p) => a + p.length, 0);
    const cost = hits.reduce((a, h) => a + h.cost, 0);
    if (cost / total > 0.4 || hits.some((h) => h.b <= h.a)) {
      return {
        headline: 'The quotation wasn’t found in this source',
        findings: [finding('flag', `The closest stretch of the source differs in ${cost} of ${plural(total, 'word')}, which is too many to call it a match.`, hits.filter((h) => h.b > h.a).map((h) => span('source', source, sw[h.a].start, sw[h.b - 1].end, 'closest passage')))],
        blocks: [], caveats: ['The quotation may come from another version of the source, a translation, or a different speaker.'],
        data: { found: false, wordsChanged: cost, words: total },
      };
    }
    const sents = sentences(source);
    const [qs, qe] = [sw[hits[0].a].start, sw[hits.at(-1).b - 1].end];
    const first = sents.findIndex((s) => s.end > qs);
    const last = sents.findLastIndex((s) => s.start < qe);
    const lo = Math.max(0, first - context);
    const hi = Math.min(sents.length - 1, last + context);
    const inQuote = (k) => hits.some((h) => k >= h.a && k < h.b);
    const changed = [];
    const dropped = new Set();
    for (const h of hits) {
      const src = sw.slice(h.a, h.b);
      const ops = diff(src, h.p, (x, y) => x.w === y.w);
      for (const o of ops) if (o.op === 'del') { dropped.add(h.a + o.a); changed.push({ t: 'source', k: h.a + o.a }); } else if (o.op === 'add') changed.push({ t: 'quote', w: h.p[o.b].raw });
    }
    const segs = [];
    const marks = [];
    let pos = sents[lo].start;
    const stop = sents[hi].end;
    sw.forEach((w, k) => {
      if (w.start < pos || w.end > stop) return;
      if (w.start > pos) segs.push({ mark: inQuote(k) && k > 0 && inQuote(k - 1) ? 'quote' : '', text: source.slice(pos, w.start) });
      const omitted = !inQuote(k) || dropped.has(k);
      const kind = omitted && NEGATION.test(w.w) ? 'negation' : omitted && QUALIFIER.test(w.w) ? 'qualifier' : null;
      if (kind) {
        const where = dropped.has(k) ? 'dropped from inside the quotation' : k > hits[0].a && k < hits.at(-1).b ? 'behind the ellipsis' : w.start >= sents[first].start && w.end <= sents[last].end ? 'in the same sentence' : 'in a nearby sentence';
        const sent = sents.find((s) => s.start <= w.start && s.end >= w.end);
        marks.push({ kind, word: w.raw, where, sentence: sent.text, close: where !== 'in a nearby sentence', at: span('source', source, w.start, w.end, quoted(w.raw)) });
      }
      segs.push({ mark: kind ? 'warn' : omitted ? '' : 'quote', text: source.slice(w.start, w.end) });
      pos = w.end;
    });
    segs.push({ mark: '', text: source.slice(pos, stop) });
    const merged = segs.reduce((a, s) => { if (!s.text) return a; const l = a.at(-1); if (l && l.mark === s.mark && s.mark !== 'warn') l.text += s.text; else a.push({ ...s }); return a; }, []);
    const near = marks.filter((m) => m.close);
    const far = marks.filter((m) => !m.close);
    const place = hits.map((h) => span('source', source, sw[h.a].start, sw[h.b - 1].end, 'quoted passage'));
    const findings = [];
    if (cost) findings.push(finding('flag', `The quotation isn’t word for word: ${plural(cost, 'word')} changed, added or dropped.${changed.some((c) => c.t === 'quote') ? ` Not in the source at this point: ${list(changed.filter((c) => c.t === 'quote').slice(0, 8).map((c) => quoted(c.w)))}.` : ''}`, place));
    else findings.push(finding('ok', parts.length > 1 ? 'Each part of the quotation appears word for word, in order.' : 'The quotation appears word for word.', place));
    for (const [kind, label] of [['negation', 'Negation'], ['qualifier', 'Qualifier']]) {
      const g = near.filter((m) => m.kind === kind);
      if (g.length) findings.push(finding('flag', `${label} left out ${list([...new Set(g.map((m) => m.where))])}: ${list([...new Set(g.map((m) => quoted(m.word)))])}.`, g.map((m) => m.at)));
    }
    if (far.length) findings.push(finding('unsure', `Nearby sentences contain ${list([...new Set(far.map((m) => quoted(m.word)))].slice(0, 10))}. Check whether they change the meaning.`, far.map((m) => m.at)));
    if (!marks.length) findings.push(finding('ok', 'No listed negation or qualifier was left out of the surrounding text shown here.'));
    const places = [];
    if (parts.length === 1) for (let i = 0; i + parts[0].length <= sw.length; i++) if (parts[0].every((w, k) => sw[i + k].w === w.w)) places.push(i);
    if (places.length > 1) findings.push(finding('unsure', `These words appear ${places.length} times in the source. The first is shown.`, places.map((i) => span('source', source, sw[i].start, sw[i + parts[0].length - 1].end))));
    return {
      headline: near.length ? `The quotation leaves out ${plural(near.length, 'word')} that may change its meaning` : cost ? 'The quotation differs from the source' : 'The quotation matches the source',
      findings,
      blocks: [
        passage('The quotation in context', merged, { legend: { quote: 'Quoted', warn: 'Left out: negation or qualifier' } }),
        table('Words to check', [col('word', 'Word'), col('kind', 'Type'), col('where', 'Where'), col('sentence', 'Full sentence')], marks.map((m) => ({ ...m, _refs: [m.at] })), { empty: 'None found.' }),
      ],
      caveats: ['Marked words come from a fixed English list. A qualification can be made without any of them, and a marked word may be harmless.', 'Letter case, accents and punctuation are ignored when matching.'],
      data: { found: true, exact: cost === 0, wordsChanged: cost, omitted: marks.map(({ kind, word, where, sentence }) => ({ kind, word, where, sentence })), passage: { start: qs, end: qe } },
    };
  },
};

const POSITIONS = { support: 'supports', supports: 'supports', supported: 'supports', dispute: 'disputes', disputes: 'disputes', disputed: 'disputes', denies: 'disputes', mention: 'mentions', mentions: 'mentions', neutral: 'mentions', unclear: 'mentions' };
const claimMatrix = {
  n: 23, id: 'claim-matrix', name: 'Claim matrix', group: 'Reporting and source checks',
  question: 'Who supports, disputes or says nothing about each claim?',
  explain: 'Lays out every source against every claim, using positions you recorded and the passages behind them. It shows conflict and silence side by side. It never adds up the sources to decide what is true.',
  inputs: [
    { key: 'claims', label: 'Claims', kind: 'table', columns: ['id', 'claim'], help: 'One claim per row: id, claim.' },
    { key: 'positions', label: 'What each source says', kind: 'table', columns: ['claim', 'source', 'position'], extra: ['passage'], help: 'claim (the id), source, position (supports, disputes or mentions), passage. Leave a source out where it is silent.' },
  ],
  examples: [
    { name: 'Three sources on a depot fire', values: { claims: `id,claim
C1,The fire started in the battery store
C2,The alarm sounded before staff left
C3,The depot had passed its last inspection`, positions: `claim,source,position,passage
C1,Fire service log,supports,"Seat of fire: battery store, east wall."
C1,Operator statement,disputes,"We do not accept that the fire began in the battery store."
C2,Fire service log,mentions,"Alarm panel records recovered, not yet read."
C2,Shift worker account,supports,"The bell was going when we walked out."
C3,Operator statement,supports,"The site passed inspection in January."` } },
    { name: 'Edge case: a source that contradicts itself', values: { claims: `id,claim
C1,Overtime was paid in full
C2,The rota was published on time`, positions: `claim,source,position,passage
C1,Payroll note,supports,"Overtime cleared in the June run."
C1,Payroll note,disputes,"Eleven overtime claims remain unpaid."
C1,Union bulletin,disputes,` } },
  ],
  run(v) {
    const claims = readTable(v.claims, 'claims', { name: 'Claims', required: ['id', 'claim'] });
    const byId = uniqueIds(claims, 'claims');
    const pos = readTable(v.positions, 'positions', { name: 'Positions', required: ['claim', 'source', 'position'], optional: ['passage'], allowEmpty: true });
    for (const p of pos) {
      if (!byId.has(p.claim)) throw new InputError(`Line ${p._at.line ?? p._at.record} refers to claim “${p.claim}”, which isn’t in the claims list.`, { input: 'positions', ...p._at });
      if (!p.source) throw new InputError(`Line ${p._at.line ?? p._at.record} has no source.`, { input: 'positions', ...p._at });
      p.pos = Object.hasOwn(POSITIONS, p.position.toLowerCase()) ? POSITIONS[p.position.toLowerCase()] : null;
      if (!p.pos) throw new InputError(`Line ${p._at.line ?? p._at.record}: position “${p.position}” isn’t one of supports, disputes or mentions.`, { input: 'positions', ...p._at });
    }
    const sources = [...new Set(pos.map((p) => p.source))];
    const at = (p) => ref('positions', p._at, `${p.source}, line ${p._at.line ?? p._at.record}`);
    const findings = [];
    const matrix = claims.map((c) => {
      const mine = pos.filter((p) => p.claim === c.id);
      const by = (k) => [...new Set(mine.filter((p) => p.pos === k).map((p) => p.source))];
      const [sup, dis] = [by('supports'), by('disputes')];
      const both = sup.filter((s) => dis.includes(s));
      const silent = sources.filter((s) => !mine.some((p) => p.source === s));
      const refs = mine.map(at);
      for (const s of both) findings.push(finding('flag', `${s} both supports and disputes ${c.id}. Check the passages, dates or speakers.`, mine.filter((p) => p.source === s).map(at)));
      if (sup.some((s) => !both.includes(s)) && dis.length || dis.some((s) => !both.includes(s)) && sup.length) findings.push(finding('flag', `${c.id} is in conflict: ${list(sup)} ${sup.length > 1 ? 'support' : 'supports'} it and ${list(dis)} ${dis.length > 1 ? 'dispute' : 'disputes'} it.`, refs));
      if (!mine.length) findings.push(finding('unsure', `No listed source addresses ${c.id}: ${quoted(c.claim)}.`, [ref('claims', c._at)]));
      else if (sup.length === 1 && !dis.length) findings.push(finding('info', `${c.id} rests on one source, ${sup[0]}.`, refs));
      const row = { claim: `${c.id}. ${c.claim}`, _refs: [ref('claims', c._at)] };
      sources.forEach((s, i) => {
        const cell = mine.filter((p) => p.source === s);
        const kinds = [...new Set(cell.map((p) => p.pos))];
        row['s' + i] = { v: kinds.length ? kinds.map((k) => k[0].toUpperCase() + k.slice(1)).join(' and ') : 'Silent', mark: kinds.length > 1 ? 'warn' : { supports: 'support', disputes: 'dispute', mentions: 'mention' }[kinds[0]] ?? 'silent', refs: cell.map((p) => ref('positions', p._at)) };
      });
      return { row, data: { claim: c.id, supports: sup, disputes: dis, mentions: by('mentions'), silent, conflict: sup.length > 0 && dis.length > 0 } };
    });
    const bare = pos.filter((p) => !p.passage);
    if (bare.length) findings.push(finding('unsure', `${plural(bare.length, 'position')} ${bare.length > 1 ? 'have' : 'has'} no passage to back ${bare.length > 1 ? 'them' : 'it'} up.`, bare.map(at)));
    const conflicts = matrix.filter((m) => m.data.conflict).length;
    return {
      headline: `${plural(conflicts, 'claim')} of ${claims.length} in conflict, across ${plural(sources.length, 'source')}`,
      findings,
      blocks: [
        table('Claims by source', [col('claim', 'Claim'), ...sources.map((s, i) => col('s' + i, s, 'cell'))], matrix.map((m) => m.row)),
        table('Passages', [col('claim', 'Claim'), col('source', 'Source'), col('pos', 'Position'), col('passage', 'Passage')], pos.map((p) => ({ claim: p.claim, source: p.source, pos: p.pos, passage: p.passage || 'None supplied', _refs: [at(p)] }))),
      ],
      caveats: ['The positions are yours. This tool arranges them and doesn’t read the passages to check them.', 'Silence means no position was recorded. It isn’t agreement or denial.', 'More sources on one side doesn’t make that side right.'],
      data: { claims: matrix.map((m) => m.data) },
    };
  },
};

const YES = /^(y|yes|true|1|original)$/i;
const NO = /^(n|no|false|0|)$/i;
const citationLoops = {
  n: 24, id: 'citation-loops', name: 'Citation loops', group: 'Reporting and source checks',
  question: 'Do these publications only cite each other?',
  explain: 'Follows who cites whom and finds circular chains. For each loop it checks whether any link leads out to a publication you marked as original evidence.',
  inputs: [
    { key: 'publications', label: 'Publications', kind: 'table', columns: ['id', 'title'], extra: ['original'], help: 'id, title, original. Put yes under original for first-hand evidence such as a dataset or an interview.' },
    { key: 'citations', label: 'Citations', kind: 'table', columns: ['from', 'to'], help: 'One citation per row: the id that cites, then the id it cites.' },
  ],
  examples: [
    { name: 'A statistic that goes round in a circle', values: { publications: `id,title,original
P1,Trade blog on parcel theft,no
P2,Regional news feature,no
P3,Industry fact sheet,no
P4,Local crime survey tables,yes
P5,Consumer advice page,no`, citations: `from,to
P1,P2
P2,P3
P3,P1
P5,P4` } },
    { name: 'Edge case: a loop with a way out, a self-citation and a missing entry', values: { publications: `id,title,original
A,Policy brief,no
B,Think-piece,no
C,Field measurements,yes
D,Working paper,no`, citations: `from,to
A,B
B,A
B,C
D,D
D,X9` } },
  ],
  run(v) {
    const pubs = readTable(v.publications, 'publications', { name: 'Publications', required: ['id', 'title'], optional: ['original'] });
    const byId = uniqueIds(pubs, 'publications');
    for (const p of pubs) if (!YES.test(p.original) && !NO.test(p.original)) throw new InputError(`Line ${p._at.line ?? p._at.record}: write yes or no under “original”, not “${p.original}”.`, { input: 'publications', ...p._at });
    const cites = readTable(v.citations, 'citations', { name: 'Citations', required: ['from', 'to'], allowEmpty: true });
    const out = new Map(pubs.map((p) => [p.id, []]));
    const unknown = [];
    for (const c of cites) {
      if (!c.from || !c.to) throw new InputError(`Line ${c._at.line ?? c._at.record} needs both “from” and “to”.`, { input: 'citations', ...c._at });
      if (!byId.has(c.from) || !byId.has(c.to)) unknown.push(c);
      if (byId.has(c.from) && byId.has(c.to)) out.get(c.from).push(c);
    }
    const isOriginal = (id) => YES.test(byId.get(id).original);
    // Tarjan's method, without recursion. A group is finished only after everything it leads to, so the
    // original evidence each group can reach is known by the time it's needed.
    const pos = new Map(pubs.map((p, k) => [p.id, k]));
    const order = new Map();
    const low = new Map();
    const open = [];
    const isOpen = new Set();
    const originalsFrom = new Map();
    const comps = [];
    const close = (id) => {
      const comp = [];
      let x;
      do { x = open.pop(); isOpen.delete(x); comp.push(x); } while (x !== id);
      const found = new Set(comp.filter(isOriginal));
      for (const m of comp) for (const c of out.get(m)) for (const o of originalsFrom.get(c.to) ?? []) found.add(o);
      const sorted = [...found].sort((m, n) => pos.get(m) - pos.get(n));
      for (const m of comp) originalsFrom.set(m, sorted);
      if (comp.length > 1 || out.get(id).some((c) => c.to === id)) comps.push(comp.sort((m, n) => pos.get(m) - pos.get(n)));
    };
    for (const p of pubs) {
      if (order.has(p.id)) continue;
      const enter = (id) => { order.set(id, order.size); low.set(id, order.get(id)); open.push(id); isOpen.add(id); return { id, k: 0 }; };
      const work = [enter(p.id)];
      while (work.length) {
        const at = work.at(-1);
        const next = out.get(at.id)[at.k++]?.to;
        if (next === undefined) {
          work.pop();
          if (work.length) low.set(work.at(-1).id, Math.min(low.get(work.at(-1).id), low.get(at.id)));
          if (low.get(at.id) === order.get(at.id)) close(at.id);
        } else if (!order.has(next)) work.push(enter(next));
        else if (isOpen.has(next)) low.set(at.id, Math.min(low.get(at.id), order.get(next)));
      }
    }
    comps.sort((m, n) => pos.get(m[0]) - pos.get(n[0]));
    const refOf = (c) => ref('citations', c._at);
    const findings = [];
    const loops = comps.map((ids) => {
      const set = new Set(ids);
      // Shortest route from the first member back to itself, so the chain can be read aloud.
      const prev = new Map();
      const q = [ids[0]];
      let last = null;
      while (q.length && !last) { const x = q.shift(); for (const c of out.get(x)) { if (!set.has(c.to)) continue; if (c.to === ids[0]) { last = c; break; } if (!prev.has(c.to)) { prev.set(c.to, c); q.push(c.to); } } }
      const chain = [last];
      while (chain[0].from !== ids[0]) chain.unshift(prev.get(chain[0].from));
      const originals = originalsFrom.get(ids[0]);
      const inside = originals.filter((x) => set.has(x));
      const path = [...chain.map((c) => c.from), ids[0]].join(' cites ');
      if (ids.length === 1) findings.push(finding('flag', `${ids[0]} cites itself.`, chain.map(refOf)));
      else if (!originals.length) findings.push(finding('flag', `Circular chain with no original evidence: ${path}.`, chain.map(refOf)));
      else findings.push(finding('unsure', `Circular chain, but ${inside.length ? 'it includes' : 'a link leads out to'} original evidence (${list(originals)}): ${path}. Check which claims that evidence supports.`, chain.map(refOf)));
      return { ids, path, originals };
    });
    if (!loops.length) findings.push(finding('ok', 'No circular citations in this list.'));
    for (const c of unknown) findings.push(finding('unsure', `${c.from} cites ${c.to}, but ${byId.has(c.from) ? c.to : byId.has(c.to) ? c.from : 'neither'} ${byId.has(c.from) || byId.has(c.to) ? 'isn’t' : 'is'} in the publications list, so the trail stops there.`, [refOf(c)]));
    const rows = pubs.map((p) => {
      const orig = originalsFrom.get(p.id);
      const direct = out.get(p.id);
      return { id: p.id, title: p.title, cites: direct.map((c) => c.to).join(', ') || 'Nothing listed', trail: isOriginal(p.id) ? 'Is original evidence' : orig.length ? `Reaches ${list(orig)}` : 'No original found', _refs: [ref('publications', p._at)], _level: isOriginal(p.id) || orig.length ? null : 'flag' };
    });
    const stranded = loops.filter((l) => !l.originals.length).length;
    return {
      headline: loops.length ? `${plural(loops.length, 'loop')} found, ${stranded} with no original evidence` : 'No loops found',
      findings,
      blocks: [table('Where each publication leads', [col('id', 'ID'), col('title', 'Title'), col('cites', 'Cites'), col('trail', 'Original evidence')], rows)],
      caveats: ['Only the citations you listed are followed. A publication may cite evidence that isn’t in this list.', '“Original” is your own marking and isn’t checked.'],
      data: { loops: loops.map((l) => ({ members: l.ids, chain: l.path, originals: l.originals })), publications: rows.map(({ id, trail }) => ({ id, trail })), unlisted: unknown.map((c) => ({ from: c.from, to: c.to })) },
    };
  },
};

const firstMention = {
  n: 25, id: 'first-mention', name: 'First mention', group: 'Reporting and source checks',
  question: 'Where does this phrase first appear in what I have?',
  explain: 'Finds the earliest dated item in your set that contains a phrase. Items with missing, partial or ambiguous dates are kept apart, because any of them could be earlier.',
  inputs: [
    { key: 'phrase', label: 'Phrase', kind: 'short', help: 'Whole words, in order. Case and accents are ignored.' },
    { key: 'documents', label: 'Dated items', kind: 'table', columns: ['id', 'date', 'text'], extra: ['source'], help: 'id, date, source, text. Leave the date blank if you don’t know it.' },
  ],
  examples: [
    { name: 'Tracing the phrase “quiet corridor”', values: { phrase: 'quiet corridor', documents: `id,date,source,text
D1,2025-09-14,Transport committee minutes,"Members asked whether a quiet corridor could be trialled."
D2,2025-06-02,Residents’ newsletter,"We call it the Quiet Corridor and we want it on Elm Road."
D3,,Undated leaflet,"Back the quiet corridor now."
D4,2025-05-20,Council press notice,"A quieter corridor is under study."
D5,2025-11-01,Planning statement,"The quiet corridor opens next year."` } },
    { name: 'Edge case: a month-only date that might come first', values: { phrase: 'night ferry', documents: `id,date,source,text
A,2024-03-18,Port bulletin,"Talks on a night ferry have begun."
B,March 2024,Archive scan,"The Night Ferry question returns."
C,03/04/2024,Imported table,"No plans for a night ferry."
D,2024-02-30,Mistyped record,"The night ferry is popular."` } },
  ],
  run(v) {
    const docs = readTable(v.documents, 'documents', { name: 'Dated items', required: ['id', 'date', 'text'], optional: ['source'] });
    const phrase = words(String(v.phrase ?? ''));
    if (!phrase.length) throw new InputError('Enter a phrase to look for.', { input: 'phrase' });
    const hits = [];
    for (const d of docs) {
      const w = words(d.text);
      const i = w.findIndex((_, k) => phrase.every((p, n) => w[k + n]?.w === p.w));
      if (i < 0) continue;
      const [s, e] = [w[i].start, w[i + phrase.length - 1].end];
      const date = readDate(d.date);
      if (date.ok && date.utc !== null) date.from = date.to = Math.floor(date.utc / 86400000) * 86400000;
      hits.push({ d, date, excerpt: `${s > 60 ? '…' : ''}${d.text.slice(Math.max(0, s - 60), e + 60)}${e + 60 < d.text.length ? '…' : ''}` });
    }
    const at = (h) => ref('documents', h.d._at, `${h.d.id}, line ${h.d._at.line ?? h.d._at.record}`);
    const text = quoted(String(v.phrase).trim());
    if (!hits.length) return { headline: `${text} doesn’t appear in these items`, findings: [finding('info', `Checked ${plural(docs.length, 'item')}. Matching is on whole words, so other forms of the phrase aren’t counted.`)], blocks: [], caveats: ['This covers only the items you supplied.'], data: { phrase: v.phrase, matches: [] } };
    const dated = hits.filter((h) => h.date.ok).sort((a, b) => a.date.from - b.date.from || a.date.to - b.date.to || (a.date.utc ?? a.date.wall) - (b.date.utc ?? b.date.wall));
    const undated = hits.filter((h) => !h.date.ok);
    const findings = [];
    let firsts = [];
    if (dated.length) {
      const limit = Math.min(...dated.map((h) => h.date.to));
      const could = dated.filter((h) => h.date.from <= limit);
      const timed = could.every((h) => h.date.utc !== null) && could.length > 1;
      firsts = timed ? could.filter((h) => h.date.utc === Math.min(...could.map((x) => x.date.utc))) : could;
      const show = (h) => `${h.d.source || h.d.id} (${h.d.date})`;
      if (firsts.length === 1) findings.push(finding('ok', `Earliest dated occurrence supplied: ${show(firsts[0])}.`, firsts.map(at)));
      else findings.push(finding('unsure', `The earliest can’t be settled between ${list(firsts.map(show))}. Their dates overlap.`, firsts.map(at)));
    } else findings.push(finding('unsure', 'Every matching item lacks a usable date, so no earliest can be given.', hits.map(at)));
    for (const h of undated) findings.push(finding('unsure', `${h.d.source || h.d.id} also contains the phrase and could be earlier: ${h.date.reason}.`, [at(h)]));
    const rows = [...dated, ...undated].map((h) => ({ date: h.date.ok ? h.d.date : h.d.date || 'Missing', reads: h.date.ok ? (h.date.from === h.date.to ? iso(h.date.from) : `${iso(h.date.from)} to ${iso(h.date.to)}`) : 'Not usable', source: h.d.source || h.d.id, excerpt: h.excerpt, _refs: [at(h)], _level: firsts.includes(h) ? 'ok' : h.date.ok ? null : 'unsure' }));
    return {
      headline: firsts.length === 1 ? `Earliest supplied mention: ${firsts[0].date.utc !== null ? isoTime(firsts[0].date.utc) + ' UTC' : firsts[0].d.date}` : 'The earliest supplied mention isn’t certain',
      findings,
      blocks: [table(`Items containing ${text}`, [col('date', 'Date as written'), col('reads', 'Read as'), col('source', 'Source'), col('excerpt', 'Excerpt')], rows)],
      caveats: ['This is the earliest item in your set. It isn’t evidence that the phrase was first published there.', `${plural(docs.length, 'item')} searched, ${fmt(docs.length - hits.length)} without the phrase.`],
      data: { phrase: v.phrase, earliest: firsts.map((h) => h.d.id), certain: firsts.length === 1 && !undated.length, matches: rows.map(({ date, reads, source }) => ({ date, reads, source })) },
    };
  },
};

export default [sourceFamilies, quoteContext, claimMatrix, citationLoops, firstMention];
