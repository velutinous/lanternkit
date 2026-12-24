import { InputError, col, finding, fmt, groupBy, list, passage, plural, quoted, ref, signed, table } from '../lib/core.js';
import { readLines, readTable, readText } from '../lib/csv.js';
import { checkZone, daysBetween, iso, isoTime, readDate, weekday, weekdaysBetween, wholeDay, zonedCandidates } from '../lib/dates.js';
import { median, setting } from '../lib/num.js';
import { diff, diffSegments, words } from '../lib/text.js';
import { uniqueIds } from './reporting.js';

const GROUP = 'Time and archive evidence';
const lineOf = (r) => r._at.line ?? r._at.record;

function gap(ms) {
  const m = Math.round(ms / 60000);
  if (m < 60) return `${m} min`;
  if (m < 2880) return `${Math.floor(m / 60)} h${m % 60 ? ` ${m % 60} min` : ''}`;
  return `${fmt(m / 1440, 1)} days`;
}

const timeline = {
  n: 26, id: 'timeline', name: 'Timeline', group: GROUP,
  question: 'In what order did these things really happen?',
  explain: 'Puts observations from different time zones onto one UTC timeline. Times with no zone, and times that happen twice or not at all when clocks change, are flagged and never guessed.',
  inputs: [{ key: 'events', label: 'Observations', kind: 'table', columns: ['time', 'event'], extra: ['zone', 'source'], help: 'time, zone, event, source. Put an offset in the time (+02:00) or a full zone name in “zone” (Europe/Paris).' }],
  examples: [
    { name: 'A ferry incident logged in three places', values: { events: `time,zone,event,source
2026-06-10 14:05,Europe/Athens,Distress call logged,Coast station
2026-06-10T11:20:00Z,,Position report received,Satellite provider
2026-06-10 12:50,Europe/London,Owner’s office informed,Company log
2026-06-10 13:10,Europe/Rome,Second vessel diverts,Bridge log` } },
    { name: 'Edge case: clocks going back and forward', values: { events: `time,zone,event,source
2025-10-26 01:30,Europe/London,Door sensor triggered,Building log
2025-10-26T01:10:00Z,,Alarm centre call,Phone record
2026-03-29 01:30,Europe/London,Badge used,Access system
2025-10-26 02:15,,Handwritten entry,Guard’s notebook
2025-10-26,,Photo with a date only,Camera roll` } },
  ],
  run(v) {
    const rows = readTable(v.events, 'events', { name: 'Observations', required: ['time', 'event'], optional: ['zone', 'source'] });
    const placed = [];
    const loose = [];
    const findings = [];
    const at = (r) => ref('events', r._at);
    for (const r of rows) {
      const zone = r.zone ? checkZone(r.zone, { ...r._at, input: 'events' }) : null;
      const d = readDate(r.time);
      const say = (why) => { loose.push({ r, why }); findings.push(finding('unsure', `${quoted(r.event)} can’t be placed: ${why}.`, [at(r)])); };
      if (!d.ok) { say(d.reason); continue; }
      if (d.precision !== 'time') { say(`it gives only a ${d.precision}, not a time`); continue; }
      if (d.utc !== null) {
        if (zone && !zonedCandidates(d.wall, zone).includes(d.utc)) findings.push(finding('flag', `${quoted(r.event)} has an offset that doesn’t match ${zone} on that date. The offset was used.`, [at(r)]));
        placed.push({ r, d, utc: d.utc });
        continue;
      }
      if (!zone) { say('it has no UTC offset or time zone'); continue; }
      const c = zonedCandidates(d.wall, zone);
      if (!c.length) say(`${r.time} never happened in ${zone}, because the clocks went forward`);
      else if (c.length > 1) say(`${r.time} happened twice in ${zone} when the clocks went back, at ${c.map((x) => isoTime(x).slice(11) + ' UTC').join(' and ')}`);
      else placed.push({ r, d, utc: c[0] });
    }
    placed.sort((a, b) => a.utc - b.utc);
    const written = [...placed].sort((a, b) => a.d.wall - b.d.wall);
    const moved = placed.filter((p, i) => written[i] !== p);
    if (moved.length) findings.unshift(finding('flag', `Sorting by the times as written gives a different order. ${plural(moved.length, 'observation')} would be out of place.`, moved.map((m) => at(m.r))));
    else if (placed.length > 1) findings.push(finding('ok', 'The order is the same whether sorted by UTC or by the times as written.'));
    const same = [...groupBy(placed, (p) => p.utc).values()].filter((g) => g.length > 1);
    for (const g of same) findings.push(finding('info', `${list(g.map((p) => quoted(p.r.event)))} share the same moment. Their order can’t be told from the times.`, g.map((p) => at(p.r))));
    return {
      headline: `${fmt(placed.length)} of ${plural(rows.length, 'observation')} placed in order${loose.length ? `, ${fmt(loose.length)} left unplaced` : ''}`,
      findings,
      blocks: [
        table('Timeline in UTC', [col('utc', 'UTC'), col('gap', 'After the last', 'num'), col('event', 'Event'), col('written', 'As written'), col('source', 'Source')], placed.map((p, i) => ({ utc: isoTime(p.utc), gap: i ? gap(p.utc - placed[i - 1].utc) : 'Start', event: p.r.event, written: `${p.r.time}${p.r.zone ? ` ${p.r.zone}` : ''}`, source: p.r.source, _refs: [at(p.r)] })), { empty: 'Nothing could be placed.' }),
        ...(loose.length ? [table('Not placed', [col('time', 'As written'), col('event', 'Event'), col('why', 'Why')], loose.map((l) => ({ time: l.r.time || 'Blank', event: l.r.event, why: l.why, _refs: [at(l.r)], _level: 'unsure' })))] : []),
      ],
      caveats: ['Zone rules come from this browser or Node version, and clocks on the original devices may have been wrong.', 'Order in time doesn’t show that one event caused another.'],
      data: { placed: placed.map((p) => ({ utc: new Date(p.utc).toISOString(), event: p.r.event, written: p.r.time, zone: p.r.zone || null, source: p.r.source || null })), unplaced: loose.map((l) => ({ event: l.r.event, written: l.r.time, reason: l.why })) },
    };
  },
};

const archiveGaps = {
  n: 27, id: 'archive-gaps', name: 'Archive gaps', group: GROUP,
  question: 'Where are the long gaps between these archive captures?',
  explain: 'Finds stretches with no capture in a list of archive dates you supply, page by page. A gap means nobody captured the page then. It doesn’t mean the page was missing or deleted.',
  inputs: [
    { key: 'captures', label: 'Captures', kind: 'table', columns: ['captured'], extra: ['url', 'status'], help: 'captured, url, status. Dates or 14-digit archive timestamps. The url and status are optional.' },
    { key: 'days', label: 'Report gaps longer than (days)', kind: 'number', min: 1, max: 3650 },
  ],
  examples: [
    { name: 'Two pages from a public register', values: { days: '45', captures: `captured,url,status
20250103091500,https://register.example/fees,200
20250131114210,https://register.example/fees,200
20250627080000,https://register.example/fees,200
20250719100000,https://register.example/fees,200
2025-02-02,https://register.example/contact,200
2025-02-20,https://register.example/contact,404
2025-03-15,https://register.example/contact,200` } },
    { name: 'Edge case: repeats, a bad date and a single capture', values: { days: '30', captures: `captured,url,status
2026-01-05,https://notices.example/a,200
2026-01-05,https://notices.example/a,200
2026-02-31,https://notices.example/a,200
2026-02-04,https://notices.example/a,200
2026-01-09,https://notices.example/b,200` } },
  ],
  run(v) {
    const limit = setting(v.days, 'days', 'The gap length', { min: 1, max: 3650 });
    const rows = readTable(v.captures, 'captures', { name: 'Captures', required: ['captured'], optional: ['url', 'status'] });
    const at = (r) => ref('captures', r._at);
    const findings = [];
    const good = [];
    for (const r of rows) {
      const d = wholeDay(readDate(r.captured));
      if (!d.ok) findings.push(finding('unsure', `Line ${lineOf(r)} was left out: ${d.reason}.`, [at(r)]));
      else good.push({ r, day: d.from, t: d.utc ?? d.wall });
    }
    const gaps = [];
    const pages = [...groupBy(good, (g) => g.r.url || 'All captures')].map(([url, caps]) => {
      caps.sort((a, b) => a.t - b.t);
      const steps = caps.slice(1).map((c, i) => daysBetween(caps[i].day, c.day));
      caps.slice(1).forEach((c, i) => { if (steps[i] > limit) gaps.push({ url, from: caps[i], to: c, days: steps[i] }); });
      const failed = caps.filter((c) => /^[45]\d\d$/.test(c.r.status));
      if (failed.length) findings.push(finding('info', `${url}: ${plural(failed.length, 'capture')} recorded an error status (${list([...new Set(failed.map((c) => c.r.status))])}). The archive visited, but may not hold the page itself.`, failed.map((c) => at(c.r))));
      if (caps.length === 1) findings.push(finding('unsure', `${url} has one usable capture, so there is no gap to measure.`, [at(caps[0].r)]));
      const repeat = caps.length - new Set(caps.map((c) => c.t)).size;
      if (repeat) findings.push(finding('info', `${url} has ${plural(repeat, 'repeated timestamp')}. Repeats don’t affect the gaps.`));
      return { url, n: caps.length, first: iso(caps[0].day), last: iso(caps.at(-1).day), typical: steps.length ? fmt(median(steps), 1) : 'One capture', longest: steps.length ? fmt(Math.max(...steps)) : 'One capture', _refs: caps.slice(0, 12).map((c) => at(c.r)) };
    });
    gaps.sort((a, b) => b.days - a.days);
    findings.unshift(...gaps.slice(0, 50).map((g) => finding('flag', `${g.url}: no capture supplied between ${iso(g.from.day)} and ${iso(g.to.day)}, ${plural(g.days, 'day')}.`, [at(g.from.r), at(g.to.r)])));
    if (!gaps.length && good.length) findings.unshift(finding('ok', `No gap longer than ${plural(limit, 'day')}.`));
    return {
      headline: gaps.length ? `${plural(gaps.length, 'gap')} longer than ${plural(limit, 'day')}` : `No gap longer than ${plural(limit, 'day')}`,
      findings,
      blocks: [
        table('Gaps', [col('url', 'Page'), col('from', 'Last capture before'), col('to', 'Next capture'), col('days', 'Days', 'num')], gaps.map((g) => ({ url: g.url, from: iso(g.from.day), to: iso(g.to.day), days: fmt(g.days), _refs: [at(g.from.r), at(g.to.r)] })), { empty: 'None.' }),
        table('Pages', [col('url', 'Page'), col('n', 'Captures', 'num'), col('first', 'First'), col('last', 'Last'), col('typical', 'Typical days apart', 'num'), col('longest', 'Longest', 'num')], pages, { empty: 'No usable captures.' }),
      ],
      caveats: ['A gap can come from how often an archive crawls, access rules, or an incomplete list. It doesn’t show that anything was deleted or hidden.', 'Time before the first capture and after the last isn’t counted.', 'Days are calendar days between capture dates.'],
      data: { thresholdDays: limit, gaps: gaps.map((g) => ({ page: g.url, from: iso(g.from.day), to: iso(g.to.day), days: g.days })), skipped: rows.length - good.length },
    };
  },
};

const revisionTracker = {
  n: 28, id: 'revision-tracker', name: 'Revision tracker', group: GROUP,
  question: 'What changed between two versions of this notice?',
  explain: 'Compares two versions of a public notice line by line. Spacing changes are ignored. Edited lines are shown word by word, and lines that only moved are listed separately.',
  inputs: [
    { key: 'before', label: 'Earlier version', kind: 'lines' },
    { key: 'after', label: 'Later version', kind: 'lines' },
    { key: 'case', label: 'Capital letters', kind: 'choice', options: [{ value: 'keep', label: 'Count changes in capitals' }, { value: 'ignore', label: 'Ignore changes in capitals' }] },
  ],
  examples: [
    { name: 'A consultation notice, revised', values: { case: 'keep', before: `Consultation on the Fen Lane depot
Responses must arrive by 30 June 2026.
Comments may be sent by post or email.
All responses will be published in full.
Contact the planning desk for large print.`, after: `Consultation on the  Fen Lane depot
Responses must arrive by 12 June 2026.
Comments may be sent by email.
Contact the planning desk for large print.
The depot will operate 24 hours a day.` } },
    { name: 'Edge case: only spacing changed, and a line moved', values: { case: 'keep', before: `Opening hours
  Monday to Friday, 9 to 5
Closed on public holidays
Free entry`, after: `Opening hours

Monday to Friday,   9 to 5
Free entry
Closed on public holidays` } },
  ],
  run(v) {
    const norm = (s) => { const t = s.replace(/\s+/gu, ' ').trim(); return v.case === 'ignore' ? t.toLowerCase() : t; };
    const read = (k, name) => readLines(readText(v[k], k, { name, allowEmpty: true }), k, { name, allowEmpty: true });
    const a = read('before', 'The earlier version');
    const b = read('after', 'The later version');
    if (!a.length && !b.length) throw new InputError('Both versions are empty.', { input: 'before' });
    const [na, nb] = [a, b].map((side) => new Map(side.map((x) => [x, norm(x.text)])));
    const ops = diff([...na.values()], [...nb.values()]);
    const at = (k, x) => ref(k, x._at, `${k === 'before' ? 'earlier' : 'later'} line ${x._at.line}`);
    const spacing = ops.filter((o) => o.op === 'same' && a[o.a].text !== b[o.b].text).length;
    let del = ops.filter((o) => o.op === 'del').map((o) => a[o.a]);
    let add = ops.filter((o) => o.op === 'add').map((o) => b[o.b]);
    const waiting = new Map();
    for (const y of add) { const k = nb.get(y); if (waiting.has(k)) waiting.get(k).push(y); else waiting.set(k, [y]); }
    const moved = [];
    for (const x of del) { const y = waiting.get(na.get(x))?.shift(); if (y) moved.push([x, y]); }
    const settled = new Set(moved.flat());
    del = del.filter((x) => !settled.has(x));
    add = add.filter((y) => !settled.has(y));
    // Pair a removed line with the added line that keeps most of its words. Only lines sharing a word are compared.
    const edits = [];
    const wordsOf = (x) => new Set(words(x.text).map((w) => w.w));
    const added = add.map((y) => ({ y, size: wordsOf(y).size }));
    const holding = new Map();
    add.forEach((y, k) => { for (const w of wordsOf(y)) { if (holding.has(w)) holding.get(w).push(k); else holding.set(w, [k]); } });
    for (const x of del) {
      const wx = wordsOf(x);
      const shared = new Map();
      for (const w of wx) for (const k of holding.get(w) ?? []) if (!settled.has(added[k].y)) shared.set(k, (shared.get(k) ?? 0) + 1);
      let best = null;
      for (const [k, n] of shared) { const s = n / (wx.size + added[k].size - n); if (!best || s > best.s || (s === best.s && k < best.k)) best = { k, s }; }
      if (best && best.s >= 0.4) { edits.push([x, added[best.k].y]); settled.add(x).add(added[best.k].y); }
    }
    del = del.filter((x) => !settled.has(x));
    add = add.filter((y) => !settled.has(y));
    const findings = [];
    const figures = (s) => words(s).filter((w) => /\d/.test(w.w)).map((w) => w.raw);
    for (const [x, y] of edits) {
      const [fx, fy] = [figures(x.text), figures(y.text)];
      const nums = fx.join() !== fy.join();
      findings.push(finding('flag', `Changed${nums ? `, including figures (${fx.join(', ') || 'none'} became ${fy.join(', ') || 'none'})` : ''}: ${quoted(y.text, 90)}`, [at('before', x), at('after', y)]));
    }
    for (const x of del) findings.push(finding('flag', `Removed: ${quoted(x.text, 90)}`, [at('before', x)]));
    for (const x of add) findings.push(finding('flag', `Added: ${quoted(x.text, 90)}`, [at('after', x)]));
    for (const [x, y] of moved) findings.push(finding('info', `Moved, same wording: ${quoted(x.text, 90)}`, [at('before', x), at('after', y)]));
    const changes = edits.length + del.length + add.length;
    if (!changes) findings.push(finding('ok', moved.length ? 'No wording was added or removed.' : 'The wording is the same.'));
    if (spacing) findings.push(finding('info', `${plural(spacing, 'line')} ${spacing > 1 ? 'differ' : 'differs'} only in ${v.case === 'ignore' ? 'spacing or capitals' : 'spacing'}, which was ignored.`));
    const editOf = new Map(edits.flatMap(([x, y]) => [[x, y], [y, x]]));
    const wasMoved = new Set(moved.flat());
    const segs = [];
    for (const o of ops) {
      if (o.op === 'same') segs.push({ mark: '', text: b[o.b].text + '\n' });
      else if (o.op === 'del') {
        const x = a[o.a];
        const y = editOf.get(x);
        if (y) segs.push(...diffSegments(x.text, words(x.text), y.text, words(y.text)).segments, { mark: '', text: '\n' });
        else segs.push({ mark: wasMoved.has(x) ? 'moved' : 'del', text: x.text }, { mark: '', text: '\n' });
      } else {
        const y = b[o.b];
        if (!editOf.has(y)) segs.push({ mark: wasMoved.has(y) ? 'moved' : 'add', text: y.text }, { mark: '', text: '\n' });
      }
    }
    return {
      headline: changes ? `${plural(edits.length, 'line')} changed, ${fmt(del.length)} removed, ${fmt(add.length)} added` : moved.length ? `No wording changed, ${plural(moved.length, 'line')} moved` : 'No wording changed',
      findings,
      blocks: [passage('Both versions together', segs, { legend: { add: 'Added', del: 'Removed', ...(moved.length ? { moved: 'Moved' } : {}) } })],
      caveats: ['This shows what changed between these two texts, not when, why or by whom.', 'Changes in punctuation alone mark the line as changed but no single word.'],
      data: { changed: edits.map(([x, y]) => ({ before: x.text, after: y.text, beforeLine: x._at.line, afterLine: y._at.line })), removed: del.map((x) => ({ text: x.text, line: x._at.line })), added: add.map((x) => ({ text: x.text, line: x._at.line })), moved: moved.map(([x, y]) => ({ text: x.text, from: x._at.line, to: y._at.line })), spacingOnly: spacing },
    };
  },
};

const deadlineShifts = {
  n: 29, id: 'deadline-shifts', name: 'Deadline shifts', group: GROUP,
  question: 'How far did each deadline move?',
  explain: 'Compares original and revised deadlines and gives the days moved, with a plus for later and a minus for earlier. Weekday counts are included, and so are deadlines that now fall on a weekend.',
  inputs: [{ key: 'deadlines', label: 'Deadlines', kind: 'table', columns: ['id', 'original', 'revised'], extra: ['title'], help: 'id, title, original, revised.' }],
  examples: [
    { name: 'Four public consultations', values: { deadlines: `id,title,original,revised
N1,Harbour dredging,2026-03-20,2026-04-17
N2,School transport,2026-05-29,2026-05-15
N3,Allotment rules,2026-06-01,2026-06-01
N4,Market licences,2026-02-27,2026-03-01` } },
    { name: 'Edge case: missing, ambiguous and impossible dates', values: { deadlines: `id,title,original,revised
A,Bus lane order,2026-07-01,
B,Tree works,03/04/2026,2026-04-10
C,Noise permit,2026-02-29,2026-03-05
D,Leap day notice,2028-02-28,2028-03-01` } },
  ],
  run(v) {
    const rows = readTable(v.deadlines, 'deadlines', { name: 'Deadlines', required: ['id', 'original', 'revised'], optional: ['title'] });
    const findings = [];
    const out = rows.map((r) => {
      const [a, b] = [wholeDay(readDate(r.original)), wholeDay(readDate(r.revised))];
      const at = ref('deadlines', r._at);
      const name = r.title || r.id;
      if (!a.ok || !b.ok) {
        const why = [!a.ok && `original date: ${a.reason}`, !b.ok && `revised date: ${b.reason}`].filter(Boolean).join('; ');
        findings.push(finding('unsure', `${name} can’t be compared. ${why[0].toUpperCase() + why.slice(1)}.`, [at]));
        return { r, name, days: null, at };
      }
      const days = daysBetween(a.from, b.from);
      const wk = weekdaysBetween(a.from, b.from);
      findings.push(finding(days ? 'flag' : 'ok', days ? `${name} moved ${plural(Math.abs(days), 'day')} ${days > 0 ? 'later' : 'earlier'}.` : `${name} didn’t move.`, [at]));
      if (days && /Sat|Sun/.test(weekday(b.from))) findings.push(finding('info', `${name} now falls on a ${weekday(b.from) === 'Sat' ? 'Saturday' : 'Sunday'}.`, [at]));
      return { r, name, a, b, days, wk, at };
    });
    const good = out.filter((o) => o.days !== null);
    const [later, earlier] = [good.filter((o) => o.days > 0).length, good.filter((o) => o.days < 0).length];
    return {
      headline: `${fmt(later)} moved later, ${fmt(earlier)} earlier, ${fmt(good.length - later - earlier)} unchanged${good.length < rows.length ? `, ${fmt(rows.length - good.length)} not comparable` : ''}`,
      findings,
      blocks: [table('Deadlines', [col('name', 'Deadline'), col('from', 'Original'), col('to', 'Revised'), col('days', 'Days moved', 'num'), col('wk', 'Weekdays moved', 'num')], out.map((o) => ({ name: o.name, from: o.a ? `${weekday(o.a.from)} ${iso(o.a.from)}` : o.r.original || 'Missing', to: o.b ? `${weekday(o.b.from)} ${iso(o.b.from)}` : o.r.revised || 'Missing', days: o.days === null ? 'Not comparable' : signed(o.days), wk: o.days === null ? '' : signed(o.wk), _refs: [o.at], _level: o.days === null ? 'unsure' : null })))],
      caveats: ['Days are calendar days between the dates as written. Times of day are ignored.', 'Weekday counts leave out Saturdays and Sundays only. Public holidays aren’t known to this tool.'],
      data: { deadlines: out.map((o) => ({ id: o.r.id, original: o.a ? iso(o.a.from) : null, revised: o.b ? iso(o.b.from) : null, daysMoved: o.days, weekdaysMoved: o.wk ?? null })) },
    };
  },
};

const chronologyCheck = {
  n: 30, id: 'chronology-check', name: 'Chronology check', group: GROUP,
  question: 'Do any of these dates contradict each other?',
  explain: 'Checks a set of documents for impossible sequences: a document that refers to one dated later, a higher revision dated before a lower one, or two documents that each refer to the other.',
  inputs: [{ key: 'documents', label: 'Documents', kind: 'table', columns: ['id', 'date'], extra: ['series', 'revision', 'references'], help: 'id, date, series, revision, references. Separate several references with a semicolon.' }],
  examples: [
    { name: 'A site plan that cites its own future', values: { documents: `id,date,series,revision,references
PLAN-1,2025-02-10,PLAN,1,
PLAN-2,2025-06-18,PLAN,2,PLAN-1
MEMO-7,2025-04-02,,,PLAN-2
LETTER-3,2025-07-01,,,PLAN-2; MEMO-7` } },
    { name: 'Edge case: vague dates, a swapped revision and mutual references', values: { documents: `id,date,series,revision,references
SPEC-A,2024-05-20,SPEC,1,
SPEC-B,2024-05-03,SPEC,2,SPEC-A
NOTE-1,May 2024,,,SPEC-A
MIN-4,2024-08-01,,,MIN-5
MIN-5,2024-08-01,,,MIN-4; ANNEX-9` } },
  ],
  run(v) {
    const rows = readTable(v.documents, 'documents', { name: 'Documents', required: ['id', 'date'], optional: ['series', 'revision', 'references'] });
    const byId = uniqueIds(rows, 'documents');
    const at = (r) => ref('documents', r._at, `${r.id}, line ${lineOf(r)}`);
    const findings = [];
    const checks = [];
    for (const r of rows) {
      r.d = readDate(r.date);
      if (!r.d.ok) findings.push(finding('unsure', `${r.id} can’t be checked: ${r.d.reason}.`, [at(r)]));
      r.cites = r.references.split(/[;|]/).map((s) => s.trim()).filter(Boolean);
      r.rev = r.revision === '' ? null : setting(r.revision, 'documents', `Line ${lineOf(r)}: revision`);
    }
    // first must not be later than second.
    const compare = (first, second, rule) => {
      if (!first.d.ok || !second.d.ok) return;
      let state = 'consistent';
      if (first.d.utc !== null && second.d.utc !== null) state = first.d.utc > second.d.utc ? 'impossible' : 'consistent';
      else if (first.d.from > second.d.to) state = 'impossible';
      else if (first.d.to > second.d.from) state = 'uncertain';
      else if (first.d.to === second.d.from) state = 'sameday';
      checks.push({ rule, first: `${first.id} (${first.date})`, second: `${second.id} (${second.date})`, state, _refs: [at(first), at(second)], _level: { impossible: 'flag', uncertain: 'unsure', sameday: 'unsure' }[state] });
      return state;
    };
    for (const r of rows) for (const c of r.cites) {
      const t = byId.get(c);
      if (!t) { findings.push(finding('unsure', `${r.id} refers to ${c}, which isn’t in this list.`, [at(r)])); continue; }
      if (t === r) { findings.push(finding('info', `${r.id} refers to itself.`, [at(r)])); continue; }
      const s = compare(t, r, `${r.id} refers to ${t.id}`);
      if (s === 'impossible') findings.push(finding('flag', `${r.id} is dated ${r.date} but refers to ${t.id}, dated ${daysBetween(r.d.to, t.d.from) >= 1 ? plural(daysBetween(r.d.to, t.d.from), 'day') + ' later' : 'later the same day'}.`, [at(r), at(t)]));
      if (s === 'uncertain') findings.push(finding('unsure', `${r.id} refers to ${t.id}, but their dates are too vague to tell which came first.`, [at(r), at(t)]));
      if (s === 'sameday') findings.push(finding('unsure', `${r.id} refers to ${t.id}, and both have the same date. Which came first isn’t known.`, [at(r), at(t)]));
      if (t.cites.includes(r.id) && rows.indexOf(t) > rows.indexOf(r)) findings.push(finding('flag', `${r.id} and ${t.id} each refer to the other. One of them was probably edited after its date.`, [at(r), at(t)]));
    }
    for (const [s, g] of groupBy(rows.filter((r) => r.series && r.rev !== null), (r) => r.series)) {
      g.sort((a, b) => a.rev - b.rev);
      for (let i = 1; i < g.length; i++) {
        if (g[i].rev === g[i - 1].rev) { findings.push(finding('flag', `${s} has two documents numbered revision ${g[i].rev}: ${g[i - 1].id} and ${g[i].id}.`, [at(g[i - 1]), at(g[i])])); continue; }
        const st = compare(g[i - 1], g[i], `${s} revision ${g[i - 1].rev} before ${g[i].rev}`);
        if (st === 'impossible') findings.push(finding('flag', `${s} revision ${g[i].rev} is dated before revision ${g[i - 1].rev}.`, [at(g[i - 1]), at(g[i])]));
      }
    }
    const bad = checks.filter((c) => c.state === 'impossible').length;
    if (!findings.some((f) => f.level === 'flag')) findings.unshift(finding('ok', 'No impossible sequence found.'));
    return {
      headline: bad ? `${plural(bad, 'impossible sequence')} in ${plural(checks.length, 'check')}` : `No impossible date order in ${plural(checks.length, 'check')}`,
      findings,
      blocks: [table('Checks made', [col('rule', 'Check'), col('first', 'Should come first'), col('second', 'Should come second'), col('state', 'Result')], checks.map((c) => ({ ...c, state: { impossible: 'Impossible as dated', uncertain: 'Can’t tell', sameday: 'Same day, order unknown', consistent: 'Consistent' }[c.state] })), { empty: 'There were no references or revisions to check.' })],
      caveats: ['An impossible order means at least one date, reference or number is wrong. It doesn’t say which, or why.', 'For documents dated the same day, the order is known only if both have times and offsets.'],
      data: { checks: checks.map(({ rule, first, second, state }) => ({ rule, first, second, state })) },
    };
  },
};

export default [timeline, archiveGaps, revisionTracker, deadlineShifts, chronologyCheck];
