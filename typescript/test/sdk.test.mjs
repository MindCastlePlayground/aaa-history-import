import test from 'node:test';
import assert from 'node:assert/strict';
import { HISTORY_CAPABILITY, IMPORT_METHOD, withHistoryImport, validateHistory, handleHistoryImport } from '../dist/index.js';

const call = id => ({ type: 'tool-call', id, name: 'read', arguments: 'not necessarily JSON' });
const msg = (role, content, extra = {}) => ({ role, content, ...extra });
const result = (id, isError = false) => msg('tool', [{ type: 'text', text: 'result' }], { toolCallId: id, isError });
const history = () => ({
  cwd: '/project',
  messages: [
    msg('system', [{ type: 'text', text: 'system' }]),
    msg('developer', [{ type: 'text', text: 'developer' }]),
    msg('user', [{ type: 'image', mimeType: 'image/png', data: 'YWJj' }], { source: { kind: 'user', replayState: 'secret' } }),
    msg('assistant', [call('a'), call('b')]),
    result('b', true), result('a'),
    msg('assistant', [call('a')]), result('a'),
  ],
});

test('capabilities merge without changing inputs', () => {
  const capabilities = { sessionCapabilities: { resume: {} }, _meta: { other: true } };
  const merged = withHistoryImport(capabilities);
  assert.deepEqual(merged._meta, { other: true, [HISTORY_CAPABILITY]: 1 });
  assert.deepEqual(capabilities._meta, { other: true });
  assert.deepEqual(merged.sessionCapabilities, { resume: {} });
  assert.throws(() => withHistoryImport({ _meta: [] }), TypeError);
});

test('validates and copies complete history, preserving images and raw arguments', () => {
  const input = history();
  const output = validateHistory(input);
  assert.equal(output.messages.length, 8);
  assert.deepEqual(output.messages[2].source, { kind: 'user' });
  assert.deepEqual(output.messages[2].content, input.messages[2].content);
  assert.equal(output.messages[3].content[0].arguments, 'not necessarily JSON');
  assert.equal(output.messages[4].isError, true);
  assert.notEqual(output.messages, input.messages);
});

test('rejects malformed and incomplete histories', () => {
  const invalid = [
    null, {}, { cwd: '', messages: [] }, { cwd: '/p', messages: {} },
    ...[
      [result('missing')],
      [msg('assistant', [call('a'), call('a')]), result('a')],
      [msg('assistant', [call('a')])],
      [msg('user', [call('a')]), result('a')],
      [msg('assistant', [{ ...call('a'), arguments: {} }]), result('a')],
      [msg('assistant', [{ type: 'reasoning', text: 'hidden' }])],
      [msg('user', [{ type: 'image', mimeType: 'image/png', data: '' }])],
      [msg('assistant', [call('a')]), msg('tool', [], { toolCallId: 'a' })],
      [msg('user', [], { source: { model: 4 } })],
    ].map(messages => ({ cwd: '/p', messages })),
  ];
  for (const value of invalid) assert.throws(() => validateHistory(value), /Invalid history parameters/);
});

test('JSON-RPC routing and errors do not expose importer details', async () => {
  let calls = 0;
  const importer = async value => { calls++; assert.equal(value.cwd, '/project'); return 'new-session'; };
  const request = { jsonrpc: '2.0', id: 0, method: IMPORT_METHOD, params: history() };
  assert.equal(await handleHistoryImport({ ...request, method: 'other' }, importer), undefined);
  assert.equal(await handleHistoryImport({ ...request, jsonrpc: '1.0' }, importer), undefined);
  const { id, ...notification } = request;
  assert.equal(await handleHistoryImport(notification, importer), undefined);
  assert.deepEqual(await handleHistoryImport(request, importer),
    { jsonrpc: '2.0', id: 0, result: { sessionId: 'new-session' } });
  assert.equal(calls, 1);
  assert.equal((await handleHistoryImport({ ...request, params: {} }, importer)).error.code, -32602);
  for (const failure of [() => { throw Error('private'); }, () => '', () => 42, async () => { throw Error('private'); }]) {
    const response = await handleHistoryImport(request, failure);
    assert.equal(response.error.code, -32603);
    assert.doesNotMatch(JSON.stringify(response), /private/);
  }
});
