// Run a made-up outage through LanternKit's local API and print its report. Start the API first: lanternkit api
import { readFileSync } from 'node:fs';
import { homedir } from 'node:os';
import { join } from 'node:path';

type Run = { run_id: string; state: string; headline: string };
const authorization: string = readFileSync(join(homedir(), '.lantern-header'), 'utf8').trim().split(': ')[1];

async function call<T>(operation: string, given: object): Promise<T> {
  const reply = await fetch(`http://127.0.0.1:8770/v1/operations/${operation}`, {
    method: 'POST', redirect: 'error', headers: { authorization, 'content-type': 'application/json' }, body: JSON.stringify(given),
  });
  const answer = await reply.json();
  if (!reply.ok) throw new Error((answer as { error: string }).error);
  return answer as T;
}

const run = await call<Run>('outageloom_sample', { wait_seconds: 50 });
console.log(`${run.state}\n${run.headline}`);
console.log((await call<{ text: string }>('lantern_read_export', { run_id: run.run_id, name: 'incident.md' })).text);
