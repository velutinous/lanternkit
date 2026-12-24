import { toCsv } from './csv.js';
import { VERSION } from './version.js';

const cell = (x) => (x && typeof x === 'object' ? x.v : x ?? '');
const esc = (s) => String(cell(s)).replace(/\s*\n\s*/g, ' ').replace(/([\\`*_[\]<>|])/g, '\\$1');
const where = (refs) => (refs ?? []).map((r) => `${r.input} ${r.label}`).join('; ');
const LEVEL = { flag: 'Check', unsure: 'Can’t tell', ok: 'Fine', info: 'Note' };

/** Everything needed to check or repeat the result: inputs, findings with their input lines, and structured data. */
export const toJson = (r) => JSON.stringify({ tool: r.tool, number: r.number, name: r.name, version: VERSION, inputs: r.inputs, headline: r.headline, findings: r.findings, data: r.data, caveats: r.caveats }, null, 2) + '\n';

export const tableCsv = (t) => toCsv([...t.columns.map((c) => c.label), 'Input lines'], t.rows.map((row) => [...t.columns.map((c) => cell(row[c.key])), where(row._refs)]));

export function toMarkdown(r) {
  const out = [`# ${r.name}: ${esc(r.headline)}`, ...(r.findings.length ? ['', '## Findings', ''] : [])];
  for (const f of r.findings) out.push(`- **${LEVEL[f.level]}.** ${esc(f.text)}${f.refs.length ? ` (${esc(where(f.refs))})` : ''}`);
  for (const b of r.blocks) {
    out.push('', `## ${esc(b.title)}`, '');
    if (b.type === 'table') {
      if (!b.rows.length) { out.push(b.empty ?? 'None.'); continue; }
      out.push(`| ${b.columns.map((c) => esc(c.label)).join(' | ')} | Input |`, `|${b.columns.map((c) => (c.type === 'num' ? '---:|' : '---|')).join('')}---|`);
      for (const row of b.rows) out.push(`| ${b.columns.map((c) => esc(row[c.key])).join(' | ')} | ${esc(where(row._refs))} |`);
    } else if (b.type === 'bars') for (const i of b.items) out.push(`- ${esc(i.label)}: ${esc(i.text)}`);
    else if (b.type === 'strip') for (const l of b.lines) out.push(`- ${l.label}: ${l.text}`);
    else if (b.type === 'document') out.push('```markdown', b.text.trimEnd().replace(/```/g, '`\u200b``'), '```');
    else if (b.type === 'passage') out.push(b.segments.map((s) => { const t = s.text.replace(/([\\`*_[\]<>|~])/g, '\\$1'); return s.mark && t.trim() ? t.replace(/^(\s*)([\s\S]*?)(\s*)$/, (_, a, x, z) => `${a}[${LABEL[s.mark] ?? s.mark}: ${x}]${z}`) : t; }).join('').trim().replace(/\n/g, '  \n'));
  }
  out.push('', '## Limits', '', ...r.caveats.map((c) => `- ${esc(c)}`), '', `Made with ${r.name} (OSINT Desk ${VERSION}). Nothing was fetched or sent.`);
  return out.join('\n') + '\n';
}
const LABEL = { add: 'added', del: 'removed', moved: 'moved', warn: 'left out', quote: 'quoted' };
