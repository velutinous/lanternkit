import { InputError, col, finding, fmt, groupBy, list, passage, plural, quoted, ref, round, span, table } from '../lib/core.js';
import { readLines, readTable, readText } from '../lib/csv.js';
import { iso, monthNumber, readDate } from '../lib/dates.js';
import { setting, toNumber } from '../lib/num.js';
import { diff, diffSegments, sentences, words } from '../lib/text.js';
import { uniqueIds } from './reporting.js';

const GROUP = 'Publishing and media provenance';
const lineOf = (r) => r._at.line ?? r._at.record;

const TRACKING = /^(utm_[a-z_]+|gclid|gbraid|wbraid|dclid|gclsrc|fbclid|msclkid|yclid|twclid|ttclid|igshid|igsh|mc_cid|mc_eid|_hsenc|_hsmi|hsctatracking|mkt_tok|oly_anon_id|oly_enc_id|vero_id|vero_conv|_ga|_gl|s_cid|wickedid|rb_clickid|li_fat_id|epik)$/i;
const MAYBE = /^(ref|ref_src|ref_url|source|src|si|cid|campaign|cmp|cmpid|share|via|feature|trk|spm)$/i;
const SIGNED = /^(hash|expires|googleaccessid|awsaccesskeyid|st|se|sv|md5)$/i;
const STRONG = /^(x-(amz|goog|oss|ms)-.+|(.*[-_])?(signature|signed|sign|sig|hmac|token|credentials?|auth|authorization|jwt)|(api|access)?[-_]?key|key-pair-id|policy|authkey)$/i;
const plain = (s) => { try { return decodeURIComponent(s.replace(/\+/g, ' ')); } catch { return s; } };

const linkCleaner = {
  n: 41, id: 'link-cleaner', name: 'Link cleaner', group: GROUP,
  question: 'What is left of this link without the tracking?',
  explain: 'Previews links with known tracking parameters removed. Everything else keeps its exact spelling and order. Links that carry a signature or access token are left untouched, because changing them can break them. No link is opened.',
  inputs: [{ key: 'links', label: 'Links', kind: 'lines', help: 'One link per line.' }],
  examples: [
    { name: 'Links copied from newsletters', values: { links: `https://council.example/minutes?year=2026&utm_source=newsletter&utm_medium=email&item=7
https://news.example/story/4821?fbclid=IwAR0abc123#comments
https://files.example/report.pdf?X-Amz-Signature=9f2c&X-Amz-Expires=600&utm_source=mail
https://search.example/?q=flood+risk%20map&page=2` } },
    { name: 'Edge case: doubtful parameters, encoding and bad links', values: { links: `https://shop.example/item?ref=homepage&id=88
https://data.example/view?q=caf%C3%A9&utm%5Fcampaign=x&q=second
https://user:secret@portal.example/?gclid=1
javascript:alert(1)
not a link
https://blog.example/post?utm_source=a&utm_medium=b` } },
  ],
  run(v) {
    const lines = readLines(v.links, 'links', { name: 'Links' });
    const findings = [];
    const out = lines.map((l) => {
      const at = ref('links', l._at);
      const m = /^(https?):\/\/([^/?#\s]+)([^?#\s]*)(?:\?([^#\s]*))?(#\S*)?$/i.exec(l.text);
      if (!m) { findings.push(finding('unsure', `Line ${l._at.line} isn’t a complete http or https link, so it was left as it is.`, [at])); return { at, before: l.text, after: l.text, removed: [], state: 'Not a web link' }; }
      const secret = m[2].includes('@');
      if (secret) findings.push(finding('flag', `Line ${l._at.line} has a user name or password before the site name. Don’t publish it as it stands.`, [at]));
      const params = m[4] === undefined ? [] : m[4].split('&').map((raw) => ({ raw, name: plain(raw.split('=')[0]) }));
      const strong = params.filter((p) => STRONG.test(p.name));
      if (strong.length) {
        findings.push(finding('info', `Line ${l._at.line} is signed or carries a token (${list([...new Set(strong.map((p) => p.name))])}), so nothing was removed. Anyone with this link may be able to open the file.`, [at]));
        return { at, before: l.text, after: l.text, removed: [], state: 'Signed, left alone' };
      }
      const gone = params.filter((p) => TRACKING.test(p.name));
      const kept = params.filter((p) => !TRACKING.test(p.name));
      const doubt = kept.filter((p) => MAYBE.test(p.name));
      const sigish = kept.filter((p) => SIGNED.test(p.name));
      if (doubt.length) findings.push(finding('unsure', `Line ${l._at.line} keeps ${list([...new Set(doubt.map((p) => quoted(p.name)))])}, which may be tracking or may be needed.`, [at]));
      if (sigish.length) findings.push(finding('unsure', `Line ${l._at.line} keeps ${list([...new Set(sigish.map((p) => quoted(p.name)))])}, which may be part of an access check.`, [at]));
      const query = kept.map((p) => p.raw).join('&');
      const after = gone.length ? `${m[1]}://${m[2]}${m[3]}${query ? '?' + query : ''}${m[5] ?? ''}` : l.text;
      return { at, before: l.text, after, removed: gone.map((p) => p.name), state: gone.length ? 'Cleaned' : 'Nothing to remove' };
    });
    const cleaned = out.filter((o) => o.removed.length);
    if (cleaned.length) findings.unshift(finding('ok', `Removed ${list([...new Set(cleaned.flatMap((o) => o.removed))])} from ${plural(cleaned.length, 'link')}.`, cleaned.map((o) => o.at)));
    const dup = [...groupBy(out.filter((o) => o.state !== 'Not a web link'), (o) => o.after).values()].filter((g) => g.length > 1);
    for (const g of dup) findings.push(finding('info', `Lines ${list(g.map((o) => String(o.at.line)))} are the same link once cleaned.`, g.map((o) => o.at)));
    return {
      headline: `${fmt(cleaned.length)} of ${plural(lines.length, 'link')} cleaned`,
      findings,
      blocks: [table('Links', [col('after', 'Result', 'code'), col('removed', 'Removed'), col('state', 'What happened')], out.map((o) => ({ after: o.after, removed: o.removed.join(', ') || 'Nothing', state: o.state, _refs: [o.at], _level: o.state === 'Not a web link' ? 'unsure' : null })))],
      caveats: ['No link was opened, so this doesn’t show that a cleaned link still works. Test it before publishing.', 'Tracking inside the path, or inside a redirecting link, isn’t detected.', `The list holds common tracking names such as utm_source, gclid and fbclid. Others are kept.`],
      data: { links: out.map((o) => ({ line: o.at.line, before: o.before, after: o.after, removed: o.removed, result: o.state })) },
    };
  },
};

/** Matches whole sentences first, so one that only moved isn't reported as lost, then compares what is left word by word. */
function compareCopies(a, b) {
  const split = (t) => sentences(t).map((s, i, all) => {
    const ws = words(s.text);
    ws.forEach((w, k) => { w.tail = s.text.slice(w.end, ws[k + 1]?.start ?? s.text.length); });
    if (ws.length) { ws[0].lead = s.text.slice(0, ws[0].start); ws.at(-1).tail += i < all.length - 1 ? t.slice(s.end, all[i + 1].start) : ''; }
    return { ws, key: ws.map((w) => w.w).join(' ') };
  }).filter((s) => s.ws.length);
  const [A, B] = [split(a), split(b)];
  const ops = diff(A.map((s) => s.key), B.map((s) => s.key));
  const spare = ops.filter((o) => o.op === 'del').map((o) => A[o.a]);
  const moved = new Set();
  for (const o of ops) if (o.op === 'add') { const i = spare.findIndex((s) => s.key === B[o.b].key); if (i >= 0) { moved.add(spare[i]).add(B[o.b]); spare.splice(i, 1); } }
  const segments = [];
  const parts = [];
  let same = 0;
  const text = (ws) => ws.map((w) => (w.lead ?? '') + w.raw + w.tail).join('');
  const put = (mark, t) => { const l = segments.at(-1); if (l && l.mark === mark && mark !== 'moved') l.text += t; else segments.push({ mark, text: t }); };
  let hunk = [[], []];
  const flush = () => {
    const [x, y] = hunk;
    let run = null;
    for (const o of diff(x, y, (p, q) => p.w === q.w)) {
      if (o.op === 'same') { same++; run = null; put('', text([y[o.b]])); continue; }
      const w = o.op === 'del' ? x[o.a] : y[o.b];
      if (run?.op !== o.op) parts.push((run = { op: o.op, ws: [] }));
      run.ws.push(w);
      put(o.op, text([w]) + (/\s$/.test(w.tail) || o.op === 'add' ? '' : ' '));
    }
    hunk = [[], []];
  };
  for (const o of ops) {
    if (o.op === 'del') { if (!moved.has(A[o.a])) hunk[0].push(...A[o.a].ws); continue; }
    const s = B[o.b];
    if (o.op === 'add' && !moved.has(s)) { hunk[1].push(...s.ws); continue; }
    flush();
    same += s.ws.length;
    if (o.op === 'add') parts.push({ op: 'moved', ws: s.ws });
    put(o.op === 'add' ? 'moved' : '', text(s.ws));
  }
  flush();
  const kind = { del: 'missing', add: 'added', moved: 'moved' };
  return { segments, same, count: B.reduce((n, s) => n + s.ws.length, 0), parts: parts.map((p) => ({ kind: kind[p.op], n: p.ws.length, text: text(p.ws).trim() })) };
}

const mirrorCheck = {
  n: 42, id: 'mirror-check', name: 'Mirror check', group: GROUP,
  question: 'Do these copies say the same thing?',
  explain: 'Compares text from several copies of a page with one reference copy, and marks the passages that are missing or added. The reference is only a starting point, not the true version.',
  inputs: [
    { key: 'copies', label: 'Copies', kind: 'table', columns: ['id', 'text'], extra: ['source'], help: 'id, source, text. Put cells that contain commas or line breaks in quotation marks.' },
    { key: 'reference', label: 'Compare against (id)', kind: 'short', optional: true, help: 'Leave blank to use the first row.' },
  ],
  examples: [
    { name: 'A safety notice on three sites', values: { reference: 'M1', copies: `id,source,text
M1,Agency site,"Boil tap water for one minute before drinking. The notice covers Elm Ward and Quay Ward. It will be reviewed on Friday."
M2,Regional mirror,"Boil tap water for one minute before drinking. The notice covers Elm Ward. It will be reviewed on Friday."
M3,Community page,"Boil tap water for one minute before drinking. The notice covers Elm Ward and Quay Ward. Bottled water is free at the town hall. It will be reviewed on Friday."` } },
    { name: 'Edge case: different punctuation, and an unrelated page', values: { reference: '', copies: `id,source,text
A,First copy,"The archive opens on Monday, at nine."
B,Second copy,"the archive opens on Monday — at nine"
C,Third copy,"This page has moved. Please update your bookmarks."` } },
  ],
  semantic: { input: 'copies', text: 'text' },
  run(v) {
    const rows = readTable(v.copies, 'copies', { name: 'Copies', required: ['id', 'text'], optional: ['source'] });
    const byId = uniqueIds(rows, 'copies');
    if (rows.length < 2) throw new InputError('Add at least two copies to compare.', { input: 'copies' });
    const base = v.reference.trim() ? byId.get(v.reference.trim()) : rows[0];
    if (!base) throw new InputError(`There is no copy with id “${v.reference}”.`, { input: 'reference' });
    const at = (r) => ref('copies', r._at, r.id);
    const wb = words(base.text);
    if (!wb.length) throw new InputError('The reference copy has no words in it.', { input: 'copies', ...base._at });
    const findings = [];
    const blocks = [];
    const label = (r) => r.source || r.id;
    const out = rows.filter((r) => r !== base).map((r) => {
      const { parts, segments, same, count } = compareCopies(base.text, r.text);
      const share = (2 * same) / (wb.length + count);
      if (!parts.length) findings.push(finding('ok', `${label(r)} has the same words as ${label(base)}${r.text === base.text ? '' : '. Only punctuation, capitals or spacing differ'}.`, [at(r)]));
      else if (share < 0.4) findings.push(finding('unsure', `${label(r)} shares ${fmt(share * 100, 0)}% of its words with ${label(base)}. It may be a different page.`, [at(r), at(base)]));
      else for (const p of parts) findings.push(finding(p.kind === 'moved' ? 'info' : 'flag', `${label(r)} ${{ missing: 'is missing', added: 'adds', moved: 'has the same words in a different place:' }[p.kind]} ${quoted(p.text, 120)}`, [at(r), at(base)]));
      blocks.push(passage(`${label(r)}, against ${label(base)}`, segments, { legend: { add: 'Only in this copy', del: 'Missing from this copy', ...(parts.some((p) => p.kind === 'moved') ? { moved: 'Moved' } : {}) } }));
      return { r, parts, share };
    });
    const differ = out.filter((o) => o.parts.some((p) => p.kind !== 'moved')).length;
    return {
      headline: `${fmt(differ)} of ${plural(out.length, 'copy', 'copies')} ${differ === 1 ? 'differs' : 'differ'} from ${label(base)}`,
      findings,
      blocks: [table('Copies', [col('s', 'Copy'), col('share', 'Words in common', 'num'), col('m', 'Missing words', 'num'), col('a', 'Added words', 'num')], out.map((o) => ({ s: label(o.r), share: fmt(o.share * 100, 0) + '%', m: o.parts.filter((p) => p.kind === 'missing').reduce((x, p) => x + p.n, 0), a: o.parts.filter((p) => p.kind === 'added').reduce((x, p) => x + p.n, 0), _refs: [at(o.r)] }))), ...blocks],
      caveats: ['A difference may come from when each copy was saved, or how its text was extracted. It doesn’t show that anyone altered it.', 'Capitals, accents and punctuation are ignored.'],
      data: { reference: base.id, copies: out.map((o) => ({ id: o.r.id, inCommon: round(o.share, 4), differences: o.parts })) },
    };
  },
};

const SMALL = { one: 1, two: 2, three: 3, four: 4, five: 5, six: 6, seven: 7, eight: 8, nine: 9, ten: 10, eleven: 11, twelve: 12, thirteen: 13, fourteen: 14, fifteen: 15, sixteen: 16, seventeen: 17, eighteen: 18, nineteen: 19, twenty: 20, thirty: 30, forty: 40, fifty: 50, sixty: 60, seventy: 70, eighty: 80, ninety: 90, hundred: 100 };
const MON = '(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)';
const DATES = new RegExp(`\\b\\d{4}-\\d{2}-\\d{2}\\b|\\b\\d{1,2}[/.]\\d{1,2}[/.]\\d{4}\\b|\\b\\d{1,2}(?:st|nd|rd|th)?\\s+${MON}\\b(?:,?\\s+\\d{4}\\b)?|\\b${MON}\\s+\\d{1,2}(?:st|nd|rd|th)?\\b(?!\\d)(?:,?\\s+\\d{4}\\b)?|\\b${MON}\\s+\\d{4}\\b`, 'giu');

function facts(text) {
  const dates = [];
  const masked = text.replace(DATES, (m, i) => {
    if (typeof i !== 'number') return m;
    let key;
    const short = /^(?:(\d{1,2})(?:st|nd|rd|th)?\s+([a-z]+)|([a-z]+)\s+(\d{1,2})(?:st|nd|rd|th)?)$/i.exec(m);
    if (short) { const mo = monthNumber(short[2] ?? short[3]); key = `--${String(mo).padStart(2, '0')}-${String(short[1] ?? short[4]).padStart(2, '0')}`; } else {
      const d = readDate(m);
      key = !d.ok ? null : d.precision === 'month' ? iso(d.from).slice(0, 7) : iso(d.from);
      if (!d.ok) { dates.push({ raw: m, key: null, reason: d.reason, start: i, end: i + m.length }); return ' '.repeat(m.length); }
    }
    dates.push({ raw: m, key, start: i, end: i + m.length });
    return ' '.repeat(m.length);
  });
  const nums = [];
  const re = /(?<![\p{L}\p{N}])(\d[\d,]*(?:\.\d+)?)(?:\s*(%|per ?cent|thousand|million|billion))?|\b([a-z]+)\b/giu;
  for (let m; (m = re.exec(masked)); ) {
    let value;
    if (m[1]) { const n = toNumber(m[1].replace(/,$/, '')); if (!n) continue; value = n.value * ({ thousand: 1e3, million: 1e6, billion: 1e9 }[m[2]?.toLowerCase()] ?? 1); } else { if (!Object.hasOwn(SMALL, m[3].toLowerCase()) || m[3].toLowerCase() === 'one') continue; value = SMALL[m[3].toLowerCase()]; }
    const pctg = /%|cent/i.test(m[2] ?? '');
    const next = /^[\s-]*([\p{L}]+)/u.exec(masked.slice(m.index + m[0].length))?.[1]?.toLowerCase() ?? '';
    const word = /^(of|in|on|at|to|and|or|by|for|from|with|the|a|were|was|are|is)$/.test(next) ? '' : next;
    nums.push({ raw: m[0].trim(), value: round(value, 9), pct: pctg, word, noun: word.replace(/(?<!s)s$/, ''), start: m.index, end: m.index + m[0].trimEnd().length });
  }
  return { dates, nums };
}
/** Two dates agree if the shorter one is simply less precise. */
function dateFits(a, b) {
  if (!a || !b) return null;
  if (a === b) return 'same';
  if (a.startsWith('--') || b.startsWith('--')) { const [s, l] = a.startsWith('--') ? [a, b] : [b, a]; return !l.startsWith('--') && l.length === 10 && l.slice(5) === s.slice(2) ? 'vague' : null; }
  return a.startsWith(b) || b.startsWith(a) ? 'vague' : null;
}

const captionComparison = {
  n: 43, id: 'caption-comparison', name: 'Caption comparison', group: GROUP,
  question: 'Do two captions for the same picture disagree on numbers or dates?',
  explain: 'Pulls the dates and numbers out of two captions and lines them up, so a changed count or date stands out from ordinary rewording. It works on the text only and never looks at the image.',
  inputs: [
    { key: 'asset', label: 'Media asset', kind: 'short', optional: true, help: 'A file name or reference, for your notes.' },
    { key: 'a', label: 'First caption', kind: 'prose', rows: 3 },
    { key: 'b', label: 'Second caption', kind: 'prose', rows: 3 },
  ],
  examples: [
    { name: 'A march, captioned twice', values: { asset: 'IMG_2207', a: 'Around 1,200 people march along Quay Street on 14 March 2026, closing 3 junctions.', b: 'About 2,100 people marched on Quay Street on 15 March 2026. Three junctions were closed.' } },
    { name: 'Edge case: less precise, in words, and an ambiguous date', values: { asset: 'archive-019', a: 'Twelve volunteers clear the beach, 4 May 2025. 40% of the shore was covered.', b: '12 volunteers clear the beach in May 2025. Work resumed on 05/06/2025 with 40 tonnes removed.' } },
  ],
  run(v) {
    const [ta, tb] = [readText(v.a, 'a', { name: 'The first caption' }), readText(v.b, 'b', { name: 'The second caption' })];
    const [A, B] = [facts(ta), facts(tb)];
    const sp = (k, x) => span(k, k === 'a' ? ta : tb, x.start, x.end, `${k === 'a' ? 'first' : 'second'}: ${x.raw}`);
    const rows = [];
    const findings = [];
    const push = (type, x, y, state, level) => rows.push({ type, a: x?.raw ?? 'Not mentioned', b: y?.raw ?? 'Not mentioned', state, _refs: [x && sp('a', x), y && sp('b', y)].filter(Boolean), _level: level });
    const take = (arr, i) => arr.splice(i, 1)[0];
    const [da, db] = [[...A.dates], [...B.dates]];
    for (const want of ['same', 'vague']) for (const x of [...da]) { const j = db.findIndex((y) => dateFits(x.key, y.key) === want); if (j >= 0) { const y = take(db, j); da.splice(da.indexOf(x), 1); push('Date', x, y, want === 'same' ? 'Same' : 'Agrees, one is less precise', null); } }
    for (const [k, arr] of [['a', da], ['b', db]]) for (const x of [...arr].filter((y) => !y.key)) { arr.splice(arr.indexOf(x), 1); push('Date', k === 'a' ? x : null, k === 'b' ? x : null, 'Can’t be read', 'unsure'); findings.push(finding('unsure', `A date in the ${k === 'a' ? 'first' : 'second'} caption can’t be compared: ${x.reason}.`, [sp(k, x)])); }
    while (da.length && db.length) { const [x, y] = [da.shift(), db.shift()]; push('Date', x, y, 'Different', 'flag'); findings.push(finding('flag', `The dates differ: ${x.raw} and ${y.raw}.`, [sp('a', x), sp('b', y)])); }
    const [na, nb] = [[...A.nums], [...B.nums]];
    const match = (test, state, level) => { for (const x of [...na]) { const j = nb.findIndex((y) => x.pct === y.pct && test(x, y)); if (j >= 0) { const y = take(nb, j); na.splice(na.indexOf(x), 1); push('Number', x, y, state, level); if (level) findings.push(finding(level, `The numbers differ: ${quoted(`${x.raw} ${x.word}`.trim())} and ${quoted(`${y.raw} ${y.word}`.trim())}.`, [sp('a', x), sp('b', y)])); } } };
    match((x, y) => x.value === y.value && x.noun === y.noun, 'Same', null);
    match((x, y) => x.noun && x.noun === y.noun, 'Different', 'flag');
    match((x, y) => x.value === y.value, 'Same number, check what it counts', null);
    for (const [k, d, type] of [['a', da, 'Date'], ['b', db, 'Date'], ['a', na, 'Number'], ['b', nb, 'Number']]) for (const x of d) { push(type, k === 'a' ? x : null, k === 'b' ? x : null, 'Only in one', 'unsure'); findings.push(finding('unsure', `Only the ${k === 'a' ? 'first' : 'second'} caption gives ${quoted(type === 'Number' ? `${x.raw} ${x.word}`.trim() : x.raw)}.`, [sp(k, x)])); }
    const bad = rows.filter((r) => r._level === 'flag').length;
    if (!bad) findings.unshift(finding(rows.length ? 'ok' : 'info', rows.length ? 'No numbers or dates contradict each other.' : 'Neither caption has a number or date to compare.'));
    return {
      headline: `${plural(bad, 'conflict')} in numbers and dates${v.asset.trim() ? ` for ${v.asset.trim()}` : ''}`,
      findings,
      blocks: [table('Numbers and dates', [col('type', 'Type'), col('a', 'First caption'), col('b', 'Second caption'), col('state', 'Result')], rows, { empty: 'None found.' }), passage('Wording, second against first', diffSegments(ta, words(ta), tb, words(tb)).segments, { legend: { add: 'Only in the second', del: 'Only in the first' } })],
      caveats: ['The picture isn’t examined, and neither caption is assumed to be right.', 'Numbers in words are read in English up to twenty, and in tens to ninety. “One” is skipped because it is often not a count.', 'Numbers are paired by the word that follows them, so unusual phrasing can be missed.'],
      data: { asset: v.asset.trim() || null, compared: rows.map(({ type, a, b, state }) => ({ type, first: a, second: b, result: state })) },
    };
  },
};

const PLACEHOLDER = /^(unknown|n\/?a|none|tbc|tbd|todo|\?+|-+|x+|untitled|not known|various|internet|google|web)$/i;
function readLicence(s) {
  const t = s.toLowerCase().replace(/[-_]/g, ' ').replace(/\s+/g, ' ').trim();
  if (/^cc ?0\b|public domain/.test(t)) return { name: 'Public domain or CC0', notes: [] };
  if (/^(cc|creative commons)\b/.test(t)) {
    const notes = [];
    if (/\bnc\b|non ?commercial/.test(t)) notes.push('non-commercial use only');
    if (/\bnd\b|no ?deriv/.test(t)) notes.push('no adapted versions');
    if (/\bsa\b|share ?alike/.test(t)) notes.push('adaptations must carry the same licence');
    return { name: 'Creative Commons', notes, problem: !/\bby\b|attribution/.test(t) ? 'doesn’t say which Creative Commons licence' : !/\d\.\d/.test(t) ? 'has no version number' : null };
  }
  if (/^(ogl|open government licence)/.test(t)) return { name: 'Open Government Licence', notes: [], problem: /\d/.test(t) ? null : 'has no version number' };
  if (/all rights reserved|copyright|©|rights managed/.test(t)) return { name: 'Rights reserved', notes: ['needs permission from the owner'] };
  if (/fair (use|dealing)/.test(t)) return { name: 'Fair use claim', notes: ['a legal argument, not a licence'] };
  if (/permission|own work|staff|commissioned/.test(t)) return { name: 'By permission or in-house', notes: ['keep the written permission or contract on file'] };
  return { name: 'Not recognised', notes: [], problem: 'isn’t a licence name this tool knows' };
}

const licenceReview = {
  n: 44, id: 'licence-review', name: 'Licence review', group: GROUP,
  question: 'Which assets are missing credit, title, licence or source?',
  explain: 'Goes through a list of images, clips or files and finds gaps in the credit line: missing fields, placeholders such as “unknown”, and licences without a version. It finds gaps. It doesn’t confirm that you have the rights.',
  inputs: [{ key: 'assets', label: 'Asset list', kind: 'table', columns: ['asset'], extra: ['title', 'credit', 'licence', 'source'], help: 'asset, title, credit, licence, source. “license” is also accepted.' }],
  examples: [
    { name: 'Pictures for one article', values: { assets: `asset,title,credit,licence,source
bridge.jpg,Millrace Bridge at dusk,Harbour Archive,CC BY 4.0,https://archive.example/4411
crowd.jpg,Market day,,CC BY-NC-SA 4.0,https://photos.example/88
map.png,Flood zones,Regional Survey,,https://maps.example/flood
portrait.jpg,unknown,Studio Fen,All rights reserved,` } },
    { name: 'Edge case: vague licences and a repeated file', values: { assets: `asset,title,credit,licence,source
clip.mp4,Harbour siren,Sound Library,Creative Commons,https://sounds.example/5
clip.mp4,Harbour siren,Sound Library,CC BY,sounds folder
chart.svg,Rainfall,Weather Office,free to use,https://weather.example/r
poster.png,Tide poster,n/a,CC0,https://posters.example/2` } },
  ],
  run(v) {
    const raw = readTable(v.assets, 'assets', { name: 'Asset list', required: ['asset'], optional: ['title', 'credit', 'source'] });
    const findings = [];
    const F = ['title', 'credit', 'licence', 'source'];
    const cols = raw.columns;
    const rows = raw.map((r) => {
      const at = ref('assets', r._at);
      const f = { title: r.title, credit: r.credit, licence: r.licence || r.license || '', source: r.source };
      const missing = F.filter((k) => !f[k]);
      const vague = F.filter((k) => f[k] && PLACEHOLDER.test(f[k]));
      const lic = f.licence && !vague.includes('licence') ? readLicence(f.licence) : null;
      const name = r.asset || `Line ${lineOf(r)}`;
      if (!r.asset) findings.push(finding('flag', `Line ${lineOf(r)} has no asset name.`, [at]));
      if (missing.length) findings.push(finding('flag', `${name} has no ${list(missing)}.`, [at]));
      if (vague.length) findings.push(finding('flag', `${name} has a placeholder for ${list(vague)}: ${list(vague.map((k) => quoted(f[k])))}.`, [at]));
      if (lic?.problem) findings.push(finding('unsure', `${name}: the licence ${quoted(f.licence)} ${lic.problem}.`, [at]));
      if (lic?.notes.length) findings.push(finding('info', `${name}: check the terms of ${quoted(f.licence)} (${lic.notes.join('; ')}).`, [at]));
      if (f.source && !vague.includes('source') && !/^https?:\/\/[^\s/]+\.[^\s/]+/i.test(f.source)) findings.push(finding('unsure', `${name}: the source ${quoted(f.source)} isn’t a link, so others can’t follow it.`, [at]));
      return { name, f, missing, vague, lic, at, complete: !missing.length && !vague.length && !lic?.problem && !!r.asset };
    });
    for (const g of [...groupBy(rows, (r) => r.name.toLowerCase()).values()].filter((x) => x.length > 1)) findings.push(finding('unsure', `${g[0].name} is listed ${g.length} times${new Set(g.map((r) => r.f.licence)).size > 1 ? ' with different licences' : ''}.`, g.map((r) => r.at)));
    const done = rows.filter((r) => r.complete).length;
    if (!findings.some((f) => f.level === 'flag')) findings.unshift(finding('ok', 'Every asset has a title, credit, licence and source.'));
    const show = (r, k) => (r.missing.includes(k) ? { v: 'Missing', mark: 'dispute' } : r.vague.includes(k) ? { v: `${r.f[k]} (placeholder)`, mark: 'warn' } : { v: r.f[k] });
    return {
      headline: `${fmt(done)} of ${plural(rows.length, 'asset')} ${done === 1 ? 'has' : 'have'} complete details`,
      findings,
      blocks: [table('Assets', [col('name', 'Asset'), ...F.map((k) => col(k, k[0].toUpperCase() + k.slice(1), 'cell')), col('kind', 'Licence type')], rows.map((r) => ({ name: r.name, ...Object.fromEntries(F.map((k) => [k, show(r, k)])), kind: r.lic?.name ?? 'None', _refs: [r.at] })))],
      caveats: ['Complete details aren’t a clearance. This tool can’t tell whether the licence is genuine, or covers your use or the people shown.', 'No source link was opened.', ...(cols.includes('license') && cols.includes('licence') ? ['The list has both “licence” and “license”. The first was used where both are filled in.'] : [])],
      data: { assets: rows.map((r) => ({ asset: r.name, missing: r.missing, placeholders: r.vague, licenceType: r.lic?.name ?? null, licenceProblem: r.lic?.problem ?? null, complete: r.complete })) },
    };
  },
};

const HOUR = 3600000;
const timestampConsistency = {
  n: 45, id: 'timestamp-consistency', name: 'Timestamp consistency', group: GROUP,
  question: 'Do the capture and publication times fit together?',
  explain: 'Checks the capture and publication times you supply for each item. It flags items published before they were captured, and times without a UTC offset. It reads only what you type in, and draws no conclusion about places or people.',
  inputs: [
    { key: 'items', label: 'Media items', kind: 'table', columns: ['id', 'captured', 'published'], extra: ['modified'], help: 'id, captured, published, modified. Give offsets where you know them, as in 2026-03-04T10:00+01:00.' },
    { key: 'gap', label: 'Mark items published more than this many days later', kind: 'number', min: 0, max: 36500 },
  ],
  examples: [
    { name: 'Four clips from one afternoon', values: { gap: '30', items: `id,captured,published,modified
clip-1,2026-04-08T14:10:00+02:00,2026-04-08T13:05:00Z,
clip-2,2026-04-08T15:30:00+02:00,2026-04-08T13:05:00Z,
clip-3,2026-04-08 14:40,2026-04-08T16:00:00Z,
clip-4,2024-11-02T09:00:00+01:00,2026-04-08T17:00:00Z,` } },
    { name: 'Edge case: no offsets, but still impossible', values: { gap: '30', items: `id,captured,published,modified
A,2026-05-03 09:00,2026-05-01 09:00,
B,2026-05-01 20:00,2026-05-01 18:00,
C,2026-05-01,2026-05-01T10:00:00Z,2026-04-30T10:00:00Z
D,,2026-05-02T10:00:00Z,` } },
  ],
  run(v) {
    const limit = setting(v.gap, 'gap', 'The number of days', { min: 0, max: 36500 });
    const rows = readTable(v.items, 'items', { name: 'Media items', required: ['id', 'captured', 'published'], optional: ['modified'] });
    uniqueIds(rows, 'items');
    // Without an offset, the real moment is somewhere between UTC+14 and UTC-12.
    const range = (d) => (d.utc !== null ? [d.utc, d.utc] : [d.precision === 'time' ? d.wall - 14 * HOUR : d.from - 14 * HOUR, d.precision === 'time' ? d.wall + 12 * HOUR : d.to + 36 * HOUR]);
    const order = (a, b) => { const [x, y] = [range(a), range(b)]; return x[1] <= y[0] ? 'ok' : x[0] > y[1] ? 'impossible' : 'unsure'; };
    const span2 = (ms) => (Math.abs(ms) < 2 * HOUR ? plural(Math.round(Math.abs(ms) / 60000), 'minute') : Math.abs(ms) < 48 * HOUR ? `${fmt(Math.abs(ms) / HOUR, 1)} hours` : `${fmt(Math.abs(ms) / 24 / HOUR, 1)} days`);
    const findings = [];
    const out = rows.map((r) => {
      const at = ref('items', r._at);
      const d = { captured: readDate(r.captured), published: readDate(r.published), modified: readDate(r.modified) };
      let state = 'Consistent';
      let level = null;
      const set = (l, s, text) => { if (!level || l === 'flag') { level = l; state = s; } findings.push(finding(l, `${r.id}: ${text}`, [at])); };
      for (const k of ['captured', 'published', 'modified']) {
        if (!d[k].ok && !(k === 'modified' && d[k].missing)) set('unsure', d[k].missing ? `No ${k} time` : `Unusable ${k} time`, `${k} time can’t be used, ${d[k].reason}.`);
        else if (d[k].ok && d[k].utc === null) set('unsure', 'Offset missing', d[k].precision === 'time' ? `the ${k} time has no UTC offset.` : `the ${k} value is only a ${d[k].precision}.`);
      }
      const { captured: c, published: p, modified: m } = d;
      let gap = '';
      if (c.ok && p.ok) {
        const o = order(c, p);
        const exact = c.utc !== null && p.utc !== null;
        if (exact) gap = `${p.utc < c.utc ? '−' : ''}${span2(p.utc - c.utc)}`;
        if (o === 'impossible') set('flag', 'Published before capture', exact ? `published ${span2(p.utc - c.utc)} before it was captured.` : 'published before it was captured, whatever the missing offset is.');
        else if (o === 'unsure') set('unsure', 'Order depends on the offset', 'which came first depends on the missing offset.');
        else if (range(p)[0] - range(c)[1] > limit * 24 * HOUR) set('info', 'Long gap', `published ${exact ? span2(p.utc - c.utc) : `more than ${fmt(limit)} days`} after capture. It may be archive material.`);
      }
      if (c.ok && m.ok && order(c, m) === 'impossible') set('flag', 'Modified before capture', 'last modified before it was captured.');
      return { id: r.id, c: c.ok && c.utc !== null ? new Date(c.utc).toISOString().slice(0, 16).replace('T', ' ') : r.captured || 'Missing', p: p.ok && p.utc !== null ? new Date(p.utc).toISOString().slice(0, 16).replace('T', ' ') : r.published || 'Missing', gap: gap || 'Not exact', state, _refs: [at], _level: level === 'info' ? null : level };
    });
    const bad = out.filter((o) => o._level === 'flag').length;
    if (!findings.length) findings.push(finding('ok', 'Every item has offsets and a possible order.'));
    return {
      headline: `${plural(bad, 'impossible order')} and ${fmt(out.filter((o) => o._level === 'unsure').length)} that can’t be settled, of ${plural(rows.length, 'item')}`,
      findings,
      blocks: [table('Items', [col('id', 'Item'), col('c', 'Captured (UTC if known)'), col('p', 'Published (UTC if known)'), col('gap', 'Delay', 'num'), col('state', 'Result')], out)],
      caveats: ['Device clocks can be wrong, and file times can be reset by copying. A mismatch is a reason to ask, not proof of fakery.', 'A UTC offset isn’t a location. This tool infers nothing about where or who.', 'It checks the times you typed in. It doesn’t open media files or read their metadata.'],
      data: { items: out.map((o) => ({ id: o.id, captured: o.c, published: o.p, delay: o.gap, result: o.state })) },
    };
  },
};

export default [linkCleaner, mirrorCheck, captionComparison, licenceReview, timestampConsistency];
