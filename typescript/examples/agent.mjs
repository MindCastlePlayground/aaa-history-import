import { randomUUID } from 'node:crypto';
import { mkdir, readFile, realpath, rename, stat, writeFile } from 'node:fs/promises';
import { homedir } from 'node:os';
import { isAbsolute, join } from 'node:path';
import { createInterface } from 'node:readline';
import { handleHistoryImport, validateHistory, withHistoryImport } from '../dist/index.js';

const stateRoot = process.env.AAA_EXAMPLE_STATE_DIR ?? join(homedir(), '.aaa-history-import-example', 'typescript');
const active = new Set();
const configOptions = [{
  id: 'model', name: 'Model', category: 'model', type: 'select',
  currentValue: 'history-demo', options: [{ value: 'history-demo', name: 'History demo' }],
}];
const object = value => value !== null && typeof value === 'object' && !Array.isArray(value);
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/u;
function fail(code) { throw Object.assign(new Error(), { rpcCode: code }); }
function send(value) { process.stdout.write(JSON.stringify(value) + '\n'); }
async function directory(value) {
  if (typeof value !== 'string' || !isAbsolute(value)) fail(-32602);
  try {
    const path = await realpath(value);
    if (!(await stat(path)).isDirectory()) fail(-32602);
    return path;
  } catch { fail(-32602); }
}
function filename(id) {
  if (typeof id !== 'string' || !uuid.test(id)) fail(-32602);
  return join(stateRoot, id + '.json');
}
async function save(id, state) {
  const path = filename(id);
  await mkdir(stateRoot, { recursive: true, mode: 0o700 });
  const temporary = path + '.' + randomUUID() + '.tmp';
  await writeFile(temporary, JSON.stringify(state), { mode: 0o600, flag: 'wx' });
  await rename(temporary, path);
}
async function load(id) {
  const path = filename(id);
  try {
    const state = JSON.parse(await readFile(path, 'utf8'));
    return validateHistory(state);
  } catch { fail(-32602); }
}
async function create({ cwd, messages }) {
  const path = await directory(cwd);
  const sessionId = randomUUID();
  await save(sessionId, { cwd: path, messages });
  return sessionId;
}
function promptContent(prompt) {
  if (!Array.isArray(prompt)) fail(-32602);
  return prompt.map(block => {
    if (!object(block)) fail(-32602);
    if (block.type === 'text' && typeof block.text === 'string') return { type: 'text', text: block.text };
    if (block.type === 'image' && typeof block.mimeType === 'string' && block.mimeType.trim()
      && typeof block.data === 'string' && block.data.trim())
      return { type: 'image', mimeType: block.mimeType, data: block.data };
    fail(-32602);
  });
}
async function dispatch(request) {
  const { method, params = {} } = request;
  if (!['initialize', 'session/new', 'session/resume', 'session/cancel', 'session/prompt'].includes(method)) fail(-32601);
  if (!object(params)) fail(-32602);
  if (method === 'initialize') {
    if (params.protocolVersion !== 1) fail(-32602);
    return {
      protocolVersion: 1,
      agentInfo: { name: 'aaa-history-demo', version: '1.0.0' },
      agentCapabilities: withHistoryImport({ sessionCapabilities: { resume: {} }, promptCapabilities: { image: true } }),
    };
  }
  if (method === 'session/new') {
    const sessionId = await create({ cwd: params.cwd, messages: [] });
    active.add(sessionId);
    return { sessionId, configOptions };
  }
  if (method === 'session/resume') {
    const cwd = await directory(params.cwd);
    const state = await load(params.sessionId);
    if (cwd !== state.cwd) fail(-32602);
    active.add(params.sessionId);
    return { configOptions };
  }
  if (method === 'session/cancel') return {};
  if (method === 'session/prompt') {
    const { sessionId } = params;
    if (!active.has(sessionId)) fail(-32602);
    const state = await load(sessionId);
    const content = promptContent(params.prompt);
    const summary = {
      roles: state.messages.map(message => message.role),
      toolResults: state.messages.filter(message => message.role === 'tool')
        .map(({ toolCallId, isError }) => ({ toolCallId, isError })),
      imageCount: state.messages.reduce((count, message) =>
        count + message.content.filter(block => block.type === 'image').length, 0),
      prompt: content.filter(block => block.type === 'text').map(block => block.text).join(''),
      historyCount: state.messages.length,
    };
    const text = JSON.stringify(summary);
    state.messages.push({ role: 'user', content }, { role: 'assistant', content: [{ type: 'text', text }] });
    await save(sessionId, state);
    send({ jsonrpc: '2.0', method: 'session/update',
      params: { sessionId, update: { sessionUpdate: 'agent_message_chunk', content: { type: 'text', text } } } });
    return { stopReason: 'end_turn' };
  }
  fail(-32601);
}

if (!isAbsolute(stateRoot)) {
  process.stderr.write('AAA_EXAMPLE_STATE_DIR must be an absolute path.\n');
  process.exit(1);
}
const lines = createInterface({ input: process.stdin, crlfDelay: Infinity });
for await (const line of lines) {
  let request;
  try { request = JSON.parse(line); }
  catch { send({ jsonrpc: '2.0', id: null, error: { code: -32700, message: 'Parse error' } }); continue; }
  if (!object(request) || request.jsonrpc !== '2.0' || typeof request.method !== 'string') {
    send({ jsonrpc: '2.0', id: null, error: { code: -32600, message: 'Invalid request' } });
    continue;
  }
  if (!Object.hasOwn(request, 'id')) {
    if (request.method === 'session/cancel') { /* No ongoing work in this synchronous demo. */ }
    continue;
  }
  if (request.id !== null && typeof request.id !== 'string' && !Number.isFinite(request.id)) {
    send({ jsonrpc: '2.0', id: null, error: { code: -32600, message: 'Invalid request' } });
    continue;
  }
  const extension = await handleHistoryImport(request, create);
  if (extension) { send(extension); continue; }
  try { send({ jsonrpc: '2.0', id: request.id, result: await dispatch(request) }); }
  catch (error) {
    const code = [-32601, -32602].includes(error?.rpcCode) ? error.rpcCode : -32603;
    const message = code === -32601 ? 'Method not found' : code === -32602 ? 'Invalid parameters' : 'Internal error';
    send({ jsonrpc: '2.0', id: request.id, error: { code, message } });
  }
}
