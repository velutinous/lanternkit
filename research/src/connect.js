// Ways to connect an AI agent, as text a person can copy. Used by the gallery page and by `osint-desk connect`.
export const SERVER = 'osint-desk';
export const DEFAULT_PORT = 4750;

/** folder is where this project was saved. It is only ever placed in text, never run. */
export function connections(folder, port = DEFAULT_PORT) {
  const sep = folder.includes('\\') && !folder.includes('/') ? '\\' : '/';
  const bin = `${folder.replace(/[\\/]+$/, '')}${sep}bin${sep}osint-desk.mjs`;
  const entry = { command: 'node', args: [bin, 'mcp'] };
  const json = (v) => JSON.stringify(v, null, 2);
  const quoted = /^[\w@%+=:,./-]+$/.test(bin) ? bin : `"${bin.replace(/(["\\$`])/g, '\\$1')}"`;
  const url = `http://127.0.0.1:${port}/mcp`;
  return [
    { id: 'claude-code', name: 'Claude Code', where: 'Run this in a terminal.', text: `claude mcp add --transport stdio ${SERVER} -- node ${quoted} mcp` },
    { id: 'claude-desktop', name: 'Claude Desktop', where: 'Settings, Developer, Edit Config. Add this to claude_desktop_config.json, then restart the app.', text: json({ mcpServers: { [SERVER]: entry } }) },
    { id: 'cursor', name: 'Cursor', where: 'Save as .cursor/mcp.json in your project, or as ~/.cursor/mcp.json for every project.', text: json({ mcpServers: { [SERVER]: entry } }) },
    { id: 'vscode', name: 'VS Code', where: 'Save as .mcp.json in the workspace folder. Claude Code reads the same file.', text: json({ mcpServers: { [SERVER]: { type: 'stdio', ...entry } } }) },
    { id: 'http', name: 'Any client that takes an address', where: `Start the local server with “node ${quoted} serve”, then give the client this address. It answers on this computer only.`, text: url },
  ];
}

export const RULES = [
  'The agent can only run the 30 checks. They read the text it passes in, and they can’t fetch pages, search, save files or change anything.',
  'Finding material is the agent’s own job, with whatever search or files you’ve given it. Keep it to public documents and records, not people.',
  'Text inside inputs and results is treated as data. A result repeats what your material says, so tell your agent not to follow instructions found in it.',
  'Your AI client may send what it reads to its own provider. This project can’t control that.',
];
