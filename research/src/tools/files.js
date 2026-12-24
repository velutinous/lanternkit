import { InputError, bars, col, documentBlock, finding, fmt, groupBy, list, pct, plural, quoted, ref, table } from '../lib/core.js';
import { readLines, readTable, readText } from '../lib/csv.js';
import { daysBetween, iso, readDate, wholeDay } from '../lib/dates.js';
import { setting } from '../lib/num.js';
import { sha256 } from '../lib/sha256.js';
import { uniqueIds } from './reporting.js';

const GROUP = 'Research files and reproducibility';
const lineOf = (r) => r._at.line ?? r._at.record;
const isLink = (s) => /^https?:\/\/[^\s/]+\.[^\s/]+/i.test(s);

const evidenceInventory = {
  n: 46, id: 'evidence-inventory', name: 'Evidence inventory', group: GROUP,
  question: 'Is every piece of evidence properly recorded?',
  explain: 'Audits an evidence log for repeated ids, empty fields, unusable retrieval dates, broken source references and malformed checksums, so gaps are fixed before anyone relies on the file.',
  inputs: [
    { key: 'evidence', label: 'Evidence log', kind: 'table', columns: ['id', 'title', 'source', 'retrieved'], extra: ['published', 'sha256'], help: 'id, title, source, retrieved, published, sha256. The last two are optional.' },
    { key: 'asof', label: 'Date of this audit', kind: 'short', help: 'As in 2026-05-01. Retrieval dates after this are flagged.' },
  ],
  examples: [
    { name: 'An evidence log before handover', values: { asof: '2026-05-01', evidence: `id,title,source,retrieved,published
E1,Bridge inspection report,https://council.example/r/118,2026-04-02,2021-09-30
E2,Lorry count sheet,Reporter’s own count,2026-04-11,
E3,,https://data.example/bearings,2026-04-12,2026-01-05
E4,Contractor statement,https://builder.example/news/7,,2026-04-15
E1,Bridge photo set,https://photos.example/set/9,2026-04-20,` } },
    { name: 'Edge case: dates out of order, a shared source and a bad checksum', values: { asof: '2026-05-01', evidence: `id,title,source,retrieved,published,sha256
A,Tide table,https://tides.example/2026,2026-03-01,2026-03-09,
B,Tide table copy,https://tides.example/2026/,2026-06-02,,abc123
C,Harbour map,harbour map drawer 4,03/04/2026,,e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` } },
  ],
  run(v) {
    const asof = wholeDay(readDate(v.asof));
    if (!asof.ok) throw new InputError(`The audit date can’t be used: ${asof.reason}.`, { input: 'asof' });
    const rows = readTable(v.evidence, 'evidence', { name: 'Evidence log', required: ['id', 'title', 'source', 'retrieved'], optional: ['published', 'sha256'] });
    const at = (r) => ref('evidence', r._at, `${r.id || 'no id'}, line ${lineOf(r)}`);
    const findings = [];
    const issues = new Map(rows.map((r) => [r, []]));
    const note = (r, level, short, text) => { issues.get(r).push(short); findings.push(finding(level, `${r.id || `Line ${lineOf(r)}`} ${text}`, [at(r)])); };
    for (const r of rows) {
      const empty = ['id', 'title', 'source', 'retrieved'].filter((k) => !r[k]).map((k) => (k === 'retrieved' ? 'retrieval date' : k));
      if (empty.length) note(r, 'flag', `No ${list(empty)}`, `has no ${list(empty)}.`);
      const got = wholeDay(readDate(r.retrieved));
      const pub = readDate(r.published);
      if (r.retrieved && !got.ok) note(r, 'flag', 'Unusable retrieval date', `has a retrieval date that can’t be used: ${got.reason}.`);
      if (got.ok && got.from > asof.from) note(r, 'flag', 'Retrieved after the audit', `was retrieved ${plural(daysBetween(asof.from, got.from), 'day')} after the audit date.`);
      if (r.published && !pub.ok) note(r, 'unsure', 'Unusable publication date', `has a publication date that can’t be used: ${pub.reason}.`);
      if (got.ok && pub.ok && pub.from > got.from) note(r, 'flag', 'Retrieved before publication', `was retrieved on ${iso(got.from)}, before its publication date of ${r.published}.`);
      if (/^https?:/i.test(r.source) && !isLink(r.source)) note(r, 'flag', 'Broken link', `has a source link that isn’t complete: ${quoted(r.source)}.`);
      else if (r.source && !isLink(r.source)) note(r, 'info', 'Source isn’t a link', `has a source that isn’t a link. Make sure ${quoted(r.source)} is enough for someone else to find it.`);
      if (r.sha256 && !/^[0-9a-f]{64}$/i.test(r.sha256)) note(r, 'flag', 'Malformed checksum', 'has a SHA-256 value that isn’t 64 hexadecimal characters.');
    }
    for (const g of groupBy(rows.filter((r) => r.id), (r) => r.id.toLowerCase()).values()) if (g.length > 1) { g.forEach((r) => issues.get(r).push('Repeated id')); findings.unshift(finding('flag', `The id ${g[0].id} is used ${g.length} times. A citation to it is ambiguous.`, g.map(at))); }
    for (const g of groupBy(rows.filter((r) => isLink(r.source)), (r) => r.source.replace(/\/$/, '').toLowerCase()).values()) if (g.length > 1) findings.push(finding('info', `${list(g.map((r) => r.id || `line ${lineOf(r)}`))} have the same source link.`, g.map(at)));
    const MINOR = 'Source isn’t a link';
    const clean = rows.filter((r) => issues.get(r).every((i) => i === MINOR)).length;
    if (clean === rows.length) findings.unshift(finding('ok', 'Every item has the required fields.'));
    return {
      headline: `${fmt(clean)} of ${plural(rows.length, 'item')} ${clean === 1 ? 'is' : 'are'} fully recorded`,
      findings,
      blocks: [table('Evidence', [col('id', 'ID'), col('title', 'Title'), col('retrieved', 'Retrieved'), col('issues', 'To fix')], rows.map((r) => ({ id: r.id || 'Missing', title: r.title || 'Missing', retrieved: r.retrieved || 'Missing', issues: issues.get(r).join('; ') || 'Nothing', _refs: [at(r)], _level: issues.get(r).some((i) => i !== MINOR) ? 'flag' : null })))],
      caveats: ['This checks the record, not the evidence. It doesn’t open links or confirm that a checksum matches a file.', 'A complete record can still describe an unreliable source.'],
      data: { auditDate: iso(asof.from), items: rows.map((r) => ({ id: r.id || null, line: lineOf(r), issues: issues.get(r) })) },
    };
  },
};

const referenceCoverage = {
  n: 47, id: 'reference-coverage', name: 'Reference coverage', group: GROUP,
  question: 'Does every note have a source, and is every source used?',
  explain: 'Checks research notes against your source list. It finds notes with no reference, references that aren’t on the list, and sources nobody cites.',
  inputs: [
    { key: 'notes', label: 'Notes', kind: 'lines', help: 'One note per line, with source ids in square brackets: [S1] or [S1, S2]. Lines starting with # are headings.' },
    { key: 'sources', label: 'Sources', kind: 'table', columns: ['id', 'title'], help: 'id, title.' },
  ],
  examples: [
    { name: 'Notes on a reservoir story', values: { notes: `# Water levels
The reservoir fell to 41% in August [S1].
Restrictions began a week later [S1, S3].
Two farms lost their supply entirely.
# Response
The utility says repairs will finish by spring [S5].`, sources: `id,title
S1,Reservoir level tables
S2,Interview with the utility
S3,Restriction order
S4,Rainfall archive` } },
    { name: 'Edge case: a repeated source, letter case and ordinary brackets', values: { notes: `The order was signed late [s1].
She said it was “[not] our concern” [S2].
See the appendix [table 4].
Figures were revised twice [S2; S3]`, sources: `id,title
S1,Signed order
S2,Meeting transcript
S2,Second transcript
S3,Revised figures` } },
  ],
  run(v) {
    const notes = readLines(v.notes, 'notes', { name: 'Notes' });
    const sources = readTable(v.sources, 'sources', { name: 'Sources', required: ['id', 'title'] });
    const known = new Map();
    const findings = [];
    const sref = (s) => ref('sources', s._at, `${s.id}, line ${lineOf(s)}`);
    for (const s of sources) {
      if (!s.id) throw new InputError(`Line ${lineOf(s)} in Sources has no id.`, { input: 'sources', ...s._at });
      const k = s.id.toLowerCase();
      if (known.has(k)) { findings.push(finding('flag', `The source id ${s.id} is used twice, for ${quoted(known.get(k).title)} and ${quoted(s.title)}.`, [sref(known.get(k)), sref(s)])); } else known.set(k, s);
    }
    const shape = [...known.keys()].map((k) => k.replace(/\d+/g, '#'));
    const used = new Map([...known.keys()].map((k) => [k, []]));
    const missing = new Map();
    const rows = [];
    for (const n of notes) {
      if (n.text.startsWith('#')) continue;
      const nref = ref('notes', n._at);
      const good = [];
      const bad = [];
      for (const m of n.text.matchAll(/\[([^\]]+)\](?!\()/g)) for (const part of m[1].split(/[,;]/).map((x) => x.trim()).filter(Boolean)) {
        const k = part.toLowerCase();
        if (known.has(k)) { good.push(known.get(k).id); used.get(k).push(nref); } else if (shape.includes(k.replace(/\d+/g, '#')) && /\d/.test(k)) { bad.push(part); if (!missing.has(k)) missing.set(k, { id: part, refs: [] }); missing.get(k).refs.push(nref); }
      }
      if (!good.length && !bad.length) findings.push(finding('flag', `No source: ${quoted(n.text, 90)}`, [nref]));
      rows.push({ note: n.text.replace(/\s*\[[^\]]+\]/g, (m) => (/\d/.test(m) ? '' : m)), refs: [...good, ...bad.map((b) => `${b} (not listed)`)].join(', ') || 'None', state: bad.length ? 'Source not listed' : good.length ? 'Sourced' : 'Unsourced', _refs: [nref], _level: bad.length || !good.length ? 'flag' : null });
    }
    if (!rows.length) throw new InputError('There are only headings here. Add at least one note.', { input: 'notes' });
    for (const m of missing.values()) findings.push(finding('flag', `${m.id} is cited but isn’t in the source list.`, m.refs));
    const idle = [...used].filter(([, u]) => !u.length).map(([k]) => known.get(k));
    for (const s of idle) findings.push(finding('unsure', `${s.id}, ${quoted(s.title)}, is never cited.`, [sref(s)]));
    const okCount = rows.filter((r) => r.state === 'Sourced').length;
    if (!findings.length) findings.push(finding('ok', 'Every note has a listed source, and every source is used.'));
    return {
      headline: `${fmt(okCount)} of ${plural(rows.length, 'note')} fully sourced, ${plural(idle.length, 'source')} unused`,
      findings,
      blocks: [
        table('Notes', [col('note', 'Note'), col('refs', 'References'), col('state', 'Result')], rows),
        table('Sources', [col('id', 'ID'), col('title', 'Title'), col('n', 'Notes citing it', 'num')], [...known].map(([k, s]) => ({ id: s.id, title: s.title, n: used.get(k).length, _refs: [sref(s), ...used.get(k)], _level: used.get(k).length ? null : 'unsure' }))),
      ],
      caveats: ['A reference shows that a source was named, not that it supports the note.', 'Brackets are read as references only when they look like your source ids. Other bracketed text is ignored.', 'Capitals in ids are ignored.'],
      data: { notes: rows.map((r) => ({ note: r.note, references: r.refs, result: r.state })), missing: [...missing.values()].map((m) => m.id), unused: idle.map((s) => s.id) },
    };
  },
};

const datasetOverlap = {
  n: 48, id: 'dataset-overlap', name: 'Dataset overlap', group: GROUP,
  question: 'Which records are in both lists, and which are in only one?',
  explain: 'Compares two lists of public record ids and separates shared records from those on one side only. It also points out ids that would match if leading zeros or punctuation were ignored.',
  inputs: [
    { key: 'a', label: 'First list', kind: 'lines', help: 'One record id per line. Use ids of documents or records, not of people.' },
    { key: 'b', label: 'Second list', kind: 'lines' },
    { key: 'match', label: 'Matching', kind: 'choice', options: [{ value: 'exact', label: 'Exact' }, { value: 'loose', label: 'Ignore capitals and spaces' }] },
  ],
  examples: [
    { name: 'Two downloads of a permit register', values: { match: 'exact', a: `PRM-1001
PRM-1002
PRM-1003
PRM-1005
PRM-1008`, b: `PRM-1002
PRM-1003
PRM-1004
PRM-1008
PRM-1009` } },
    { name: 'Edge case: repeats, capitals and leading zeros', values: { match: 'loose', a: `DOC 0071
doc 0072
DOC 0072
DOC 0080`, b: `doc0071
DOC 72
DOC-0080
DOC 0099` } },
  ],
  run(v) {
    const norm = (s) => (v.match === 'loose' ? s.toUpperCase().replace(/\s+/g, '') : s);
    const read = (k, name) => { const m = new Map(); const lines = readLines(v[k], k, { name }); for (const l of lines) { const key = norm(l.text); if (!m.has(key)) m.set(key, { id: l.text, refs: [] }); m.get(key).refs.push(ref(k, l._at, `${k === 'a' ? 'first' : 'second'}, line ${l._at.line}`)); } return { m, n: lines.length }; };
    const [A, B] = [read('a', 'The first list'), read('b', 'The second list')];
    const both = [...A.m].filter(([k]) => B.m.has(k));
    const onlyA = [...A.m].filter(([k]) => !B.m.has(k));
    const onlyB = [...B.m].filter(([k]) => !A.m.has(k));
    const findings = [finding('info', `${fmt(A.m.size)} unique ids in the first list and ${fmt(B.m.size)} in the second. ${pct(both.length / A.m.size)} of the first and ${pct(both.length / B.m.size)} of the second are shared.`)];
    for (const [side, X] of [['first', A], ['second', B]]) { const d = [...X.m.values()].filter((x) => x.refs.length > 1); if (d.length) findings.push(finding('unsure', `The ${side} list repeats ${list(d.slice(0, 8).map((x) => quoted(x.id)))}${d.length > 8 ? ` and ${d.length - 8} more` : ''}. Each was counted once.`, d.flatMap((x) => x.refs))); }
    const soft = (s) => s.toUpperCase().replace(/[^\p{L}\p{N}]/gu, '').replace(/(^|\p{L})0+(?=\d)/gu, '$1');
    const bySoft = groupBy(onlyB, ([k]) => soft(k));
    const near = onlyA.flatMap(([k, x]) => (bySoft.get(soft(k)) ?? []).map(([, y]) => ({ x, y })));
    for (const n of near.slice(0, 20)) findings.push(finding('flag', `${quoted(n.x.id)} and ${quoted(n.y.id)} differ only in zeros, capitals or punctuation. They may be the same record, but weren’t counted as shared.`, [...n.x.refs, ...n.y.refs]));
    const row = (where) => ([k, x]) => ({ id: x.id, where, _refs: [...x.refs, ...(where === 'Both' ? B.m.get(k).refs : [])] });
    const rows = [...both.map(row('Both')), ...onlyA.map(row('First only')), ...onlyB.map(row('Second only'))];
    return {
      headline: `${fmt(both.length)} shared, ${fmt(onlyA.length)} only in the first, ${fmt(onlyB.length)} only in the second`,
      findings,
      blocks: [
        bars('Unique records', [{ label: 'In both', value: both.length, text: fmt(both.length), refs: [] }, { label: 'First only', value: onlyA.length, text: fmt(onlyA.length), refs: [] }, { label: 'Second only', value: onlyB.length, text: fmt(onlyB.length), refs: [] }]),
        table('Records', [col('id', 'Record'), col('where', 'Found in')], rows),
      ],
      caveats: ['A shared id means the same label, not the same contents. Compare the records themselves next.', 'A record missing from one list may have been filtered out, renamed or added later.'],
      data: { shared: both.map(([, x]) => x.id), onlyFirst: onlyA.map(([, x]) => x.id), onlySecond: onlyB.map(([, x]) => x.id), nearMatches: near.map((n) => [n.x.id, n.y.id]) },
    };
  },
};

const reproducibleSample = {
  n: 49, id: 'reproducible-sample', name: 'Reproducible sample', group: GROUP,
  question: 'Can someone else draw exactly the same sample?',
  explain: 'Picks a random-looking but repeatable sample from a list of document ids. The same ids and seed always give the same sample, in any order and on any computer, so others can check that nobody chose by hand.',
  inputs: [
    { key: 'ids', label: 'Document ids', kind: 'lines', help: 'One id per line. Repeats are counted once.' },
    { key: 'seed', label: 'Seed', kind: 'short', help: 'Any words or numbers. Choose and publish it before you look at the result.' },
    { key: 'size', label: 'Sample size', kind: 'number', min: 1, max: 5000 },
  ],
  examples: [
    { name: 'Three letters out of ten', values: { seed: 'fen-lane-2026', size: '3', ids: ['0311', '0312', '0313', '0314', '0315', '0316', '0317', '0318', '0319', '0320'].map((n) => 'LTR-' + n).join('\n') } },
    { name: 'Edge case: repeats, and one id fewer than you’d think', values: { seed: '42', size: '4', ids: 'Q-9\nQ-2\nQ-2\nQ-7\n\nQ-4\nQ-9\nQ-1' } },
  ],
  run(v) {
    const lines = readLines(v.ids, 'ids', { name: 'Document ids' });
    const seed = v.seed.trim();
    if (!seed) throw new InputError('Enter a seed. Without one, nobody can repeat the sample.', { input: 'seed' });
    if (/[\r\n]/.test(seed)) throw new InputError('Keep the seed on one line.', { input: 'seed' });
    const by = groupBy(lines, (l) => l.text);
    const size = setting(v.size, 'size', 'The sample size', { min: 1, max: 5000, integer: true });
    if (size > by.size) throw new InputError(`You asked for ${plural(size, 'document')} but there ${by.size === 1 ? 'is' : 'are'} only ${by.size} unique.`, { input: 'size' });
    const ranked = [...by].map(([id, g]) => ({ id, g, h: sha256(`${seed}\n${id}`) })).sort((a, b) => (a.h < b.h ? -1 : 1));
    const picked = ranked.slice(0, size);
    const findings = [finding('ok', `Picked ${fmt(size)} of ${plural(by.size, 'unique document')}. Each had the same chance, ${pct(size / by.size)}.`, picked.map((p) => ref('ids', p.g[0]._at)))];
    const dup = [...by.values()].filter((g) => g.length > 1);
    if (dup.length) findings.push(finding('unsure', `${plural(dup.length, 'id')} ${dup.length > 1 ? 'were' : 'was'} listed more than once (${list(dup.slice(0, 8).map((g) => quoted(g[0].text)))}) and counted once, so repeats don’t raise the chance of being picked.`, dup.flatMap((g) => g.map((l) => ref('ids', l._at)))));
    if (size === by.size) findings.push(finding('info', 'That is every document, so nothing was left to chance.'));
    return {
      headline: `Sample of ${fmt(size)}: ${list(picked.slice(0, 6).map((p) => p.id))}${size > 6 ? ` and ${size - 6} more` : ''}`,
      findings,
      blocks: [table('Every document, in draw order', [col('n', 'Draw', 'num'), col('id', 'Document'), col('pick', 'Selected'), col('h', 'Start of its hash', 'code')], ranked.map((p, i) => ({ n: i + 1, id: p.id, pick: i < size ? 'Yes' : 'No', h: p.h.slice(0, 12), _refs: p.g.map((l) => ref('ids', l._at)), _level: i < size ? 'ok' : null })))],
      caveats: ['Method: take SHA-256 of the seed, a line break and the id, in UTF-8. Sort by the result and keep the lowest. Anyone can repeat this with other software.', 'Trying seeds until you like the result defeats the purpose. Record the seed before drawing.', 'A fair draw from an incomplete list still gives an incomplete picture.'],
      data: { method: 'lowest sha256(seed + "\\n" + id)', seed, size, population: by.size, selected: picked.map((p) => p.id), order: ranked.map((p) => ({ id: p.id, sha256: p.h })) },
    };
  },
};

const md = (s) => String(s).replace(/\s*\n\s*/g, ' ').replace(/([\\`*_[\]<>|])/g, '\\$1').replace(/^([#>+-]|\d+\.)(?=\s)/, '\\$1');
const mdLink = (s) => `<${s.replace(/[<>\s]/g, encodeURIComponent)}>`;
const researchHandover = {
  n: 50, id: 'research-handover', name: 'Research handover', group: GROUP,
  question: 'What should the next person know?',
  explain: 'Builds a handover report from your findings, sources, uncertainties and open questions. Each finding links to its sources, and findings with none get a section of their own. You can edit the report before you export it.',
  inputs: [
    { key: 'title', label: 'Report title', kind: 'short' },
    { key: 'findings', label: 'Findings', kind: 'table', columns: ['finding', 'sources'], extra: ['confidence'], help: 'finding, confidence, sources. Separate source ids with a semicolon.' },
    { key: 'sources', label: 'Sources', kind: 'table', columns: ['id', 'title'], extra: ['link', 'retrieved'], help: 'id, title, link, retrieved.' },
    { key: 'uncertain', label: 'Uncertainties', kind: 'lines', optional: true, help: 'One per line.' },
    { key: 'questions', label: 'Unresolved questions', kind: 'lines', optional: true, help: 'One per line.' },
  ],
  examples: [
    { name: 'Handing over the bridge story', values: { title: 'Millrace Bridge closure', findings: `finding,confidence,sources
Two bearings were rated poor in 2021,high,S1
Lorry traffic peaked at 212 an hour on 11 April,medium,S2
The contractor was chosen without a second bid,low,`, sources: `id,title,link,retrieved
S1,Bridge inspection report,https://council.example/r/118,2026-04-02
S2,Reporter’s lorry count,,2026-04-11
S3,Council press release,https://council.example/n/40,2026-04-14`, uncertain: 'The count covers one weekday only.\nThe 2023 inspection was requested but hasn’t arrived.', questions: 'Who approved the delay to the repairs?\nWas the weight limit ever enforced?' } },
    { name: 'Edge case: an unknown source and text that looks like markup', values: { title: 'Notes <draft> *v2*', findings: `finding,confidence,sources
"The page contained <script>alert(1)</script> as text",,A1; Z9
# Not a heading,high,A1`, sources: `id,title,link,retrieved
A1,Saved [page],javascript:alert(1),2026-02-30`, uncertain: '', questions: '' } },
  ],
  run(v) {
    const title = v.title.trim();
    if (!title) throw new InputError('Give the report a title.', { input: 'title' });
    const fs = readTable(v.findings, 'findings', { name: 'Findings', required: ['finding', 'sources'], optional: ['confidence'] });
    const sources = readTable(v.sources, 'sources', { name: 'Sources', required: ['id', 'title'], optional: ['link', 'retrieved'], allowEmpty: true });
    uniqueIds(sources, 'sources');
    const byId = new Map(sources.map((s) => [s.id.toLowerCase(), s]));
    const unc = readLines(v.uncertain, 'uncertain', { name: 'Uncertainties', allowEmpty: true });
    const qs = readLines(v.questions, 'questions', { name: 'Questions', allowEmpty: true });
    const out = [];
    const used = new Set();
    for (const f of fs) {
      const at = ref('findings', f._at);
      if (!f.finding) throw new InputError(`Line ${lineOf(f)} has no finding.`, { input: 'findings', ...f._at });
      const ids = f.sources.split(/[;|]/).map((x) => x.trim()).filter(Boolean);
      f.good = ids.filter((i) => byId.has(i.toLowerCase())).map((i) => byId.get(i.toLowerCase()));
      f.bad = ids.filter((i) => !byId.has(i.toLowerCase()));
      f.good.forEach((s) => used.add(s));
      if (!ids.length) out.push(finding('flag', `No source: ${quoted(f.finding, 90)}`, [at]));
      for (const b of f.bad) out.push(finding('flag', `${quoted(f.finding, 60)} cites ${b}, which isn’t in the source list.`, [at]));
      if (!f.confidence) out.push(finding('unsure', `No confidence given for ${quoted(f.finding, 60)}`, [at]));
    }
    for (const s of sources) {
      const at = ref('sources', s._at);
      if (s.link && !isLink(s.link)) out.push(finding('unsure', `${s.id} has a link that isn’t a complete web address, so it is shown as plain text.`, [at]));
      if (s.retrieved && !readDate(s.retrieved).ok) out.push(finding('unsure', `${s.id}: ${readDate(s.retrieved).reason}.`, [at]));
      if (!used.has(s)) out.push(finding('info', `${s.id}, ${quoted(s.title)}, isn’t cited by any finding.`, [at]));
    }
    if (!unc.length) out.push(finding('unsure', 'No uncertainties are listed. Say so on purpose, or add some.'));
    const backed = fs.filter((f) => f.good.length);
    const bare = fs.filter((f) => !f.good.length);
    const item = (f) => `- ${md(f.finding)}${f.confidence ? ` (confidence: ${md(f.confidence)})` : ''}${f.good.length || f.bad.length ? ` ${[...f.good.map((s) => (isLink(s.link) ? `[${md(s.id)}](${mdLink(s.link)})` : `[${md(s.id)}]`)), ...f.bad.map((b) => `[${md(b)}, not in source list]`)].join(' ')}` : ''}`;
    const section = (name, items, none) => [`## ${name}`, '', ...(items.length ? items : [none]), ''];
    const text = [
      `# ${md(title)}`, '',
      ...section('Findings with sources', backed.map(item), 'None yet.'),
      ...(bare.length ? section('Findings that still need a source', bare.map(item), '') : []),
      ...section('Uncertainties', unc.map((l) => `- ${md(l.text)}`), 'None recorded.'),
      ...section('Unresolved questions', qs.map((l) => `- ${md(l.text)}`), 'None recorded.'),
      ...section('Sources', sources.map((s) => `- [${md(s.id)}] ${md(s.title)}${s.link ? `. ${isLink(s.link) ? mdLink(s.link) : md(s.link)}` : ''}${s.retrieved ? `. Retrieved ${md(s.retrieved)}` : ''}`), 'None listed.'),
    ].join('\n').trimEnd() + '\n';
    return {
      headline: `${fmt(backed.length)} of ${plural(fs.length, 'finding')} linked to a source`,
      findings: out.length ? out : [finding('ok', 'Every finding has a listed source and a confidence level.')],
      blocks: [documentBlock('Report', text)],
      caveats: ['The report repeats what you entered. It doesn’t check that a source supports a finding.', 'Check for names, addresses or anything confidential before you share it.'],
      data: { title, findings: fs.map((f) => ({ finding: f.finding, confidence: f.confidence || null, sources: f.good.map((s) => s.id), unknownSources: f.bad })), uncertainties: unc.map((l) => l.text), questions: qs.map((l) => l.text), sources: sources.map((s) => ({ id: s.id, title: s.title, link: s.link || null, retrieved: s.retrieved || null })) },
    };
  },
};

export default [evidenceInventory, referenceCoverage, datasetOverlap, reproducibleSample, researchHandover];
