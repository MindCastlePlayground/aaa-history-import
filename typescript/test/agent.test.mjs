import test from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { mkdtemp, mkdir, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createInterface } from 'node:readline';
import { fileURLToPath } from 'node:url';

const agent = fileURLToPath(new URL('../examples/agent.mjs', import.meta.url));
function client(root) {
  const child = spawn(process.execPath, [agent], { env: { ...process.env, AAA_EXAMPLE_STATE_DIR: root }, stdio: ['pipe', 'pipe', 'pipe'] });
  const pending = new Map();
  const updates = [];
  let id = 0;
  const lines = createInterface({ input: child.stdout });
  lines.on('line', line => {
    const message = JSON.parse(line);
    if (message.method) { updates.push(message); return; }
    const waiter = pending.get(message.id);
    if (waiter) { pending.delete(message.id); waiter.resolve(message); }
  });
  child.on('exit', () => {
    for (const waiter of pending.values()) waiter.reject(Error('Agent exited'));
    pending.clear();
  });
  function request(method, params) {
    const current = ++id;
    return new Promise((resolve, reject) => {
      pending.set(current, { resolve, reject });
      child.stdin.write(JSON.stringify({ jsonrpc: '2.0', id: current, method, params }) + '\n');
    });
  }
  function notify(method, params) {
    child.stdin.write(JSON.stringify({ jsonrpc: '2.0', method, params }) + '\n');
  }
  async function close() {
    const done = new Promise(resolve => child.once('exit', resolve));
    child.stdin.end();
    await done;
  }
  return { request, notify, updates, close };
}

test('stdio import before new, resume across processes and preserve turns', { timeout: 15000 }, async t => {
  const temp = await mkdtemp(join(tmpdir(), 'history-sdk-test-'));
  const cwd = join(temp, 'project');
  const root = join(temp, 'state');
  await mkdir(cwd);
  t.after(() => rm(temp, { recursive: true, force: true, maxRetries: 5 }));
  const first = client(root);
  const init = await first.request('initialize', { protocolVersion: 1 });
  assert.equal(init.result.agentCapabilities._meta['aaa.dev/historyImport'], 1);
  assert.deepEqual(init.result.agentCapabilities.sessionCapabilities.resume, {});
  const messages = [
    { role: 'user', content: [{ type: 'image', mimeType: 'image/png', data: 'YWJj' }] },
    { role: 'assistant', content: [{ type: 'tool-call', id: 'x', name: 'read', arguments: '{bad' }] },
    { role: 'tool', toolCallId: 'x', isError: true, content: [{ type: 'text', text: 'failed' }] },
  ];
  const imported = await first.request('_aaa/import_history', { cwd, messages });
  const sessionId = imported.result.sessionId;
  assert.ok(sessionId);
  const created = await first.request('session/new', { cwd, mcpServers: [] });
  assert.notEqual(created.result.sessionId, sessionId);
  assert.equal(created.result.configOptions[0].currentValue, 'history-demo');
  first.notify('session/cancel', { sessionId });
  assert.equal((await first.request('unknown', {})).error.code, -32601);
  assert.equal((await first.request('session/resume', { sessionId, cwd: temp })).error.code, -32602);
  assert.ok((await first.request('session/resume', { sessionId, cwd })).result);
  const response = await first.request('session/prompt', { sessionId, prompt: [{ type: 'text', text: 'hello' }] });
  assert.equal(response.result.stopReason, 'end_turn');
  assert.deepEqual(JSON.parse(first.updates.at(-1).params.update.content.text), {
    roles: ['user', 'assistant', 'tool'], toolResults: [{ toolCallId: 'x', isError: true }],
    imageCount: 1, prompt: 'hello', historyCount: 3,
  });
  await first.close();
  const second = client(root);
  assert.ok((await second.request('session/resume', { sessionId, cwd })).result);
  await second.request('session/prompt', { sessionId, prompt: [{ type: 'text', text: 'again' }] });
  const summary = JSON.parse(second.updates.at(-1).params.update.content.text);
  assert.deepEqual(summary.roles, ['user', 'assistant', 'tool', 'user', 'assistant']);
  assert.equal(summary.historyCount, 5);
  await second.close();
});
