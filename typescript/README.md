# AAA History Import for TypeScript

An ESM SDK for the AAA History Import Extension v1 and a model-free ACP stdio example. Requires Node.js 22 or newer.

## Build and run

```sh
npm ci
npm run build
npm test
node examples/agent.mjs
```

The example reads one JSON-RPC message per line from stdin and writes responses and notifications to stdout. It stores plain JSON under `~/.aaa-history-import-example/typescript` by default. Set `AAA_EXAMPLE_STATE_DIR` to an absolute, private directory to change the location. Remove test histories when you no longer need them.

Install the [release package](https://github.com/MindCastlePlayground/aaa-history-import/releases/tag/v1.0.0) in an existing ESM project with `npm install ./aaa-history-import-1.0.0.tgz`.

## Integrating an ACP agent

```ts
import {
  withHistoryImport, handleHistoryImport,
  type HistoryParams,
} from 'aaa-history-import';

const agentCapabilities = withHistoryImport({
  sessionCapabilities: { resume: {} },
});

async function importHistory(history: HistoryParams): Promise<string> {
  // Persist history using your agent's session store and return its new ID.
  return await sessionStore.create(history);
}

async function onRequest(request: unknown) {
  const response = await handleHistoryImport(request, importHistory);
  if (response !== undefined) return response;
  return dispatchOtherRequest(request);
}
```

Advertise `agentCapabilities` in the initialize result. Register the handler before requiring a new session. The importer must create a session that can be resumed using the returned ID. Importing history must never execute previous tool calls.

The SDK exports `HISTORY_CAPABILITY`, `IMPORT_METHOD`, `withHistoryImport`, `validateHistory` and `handleHistoryImport`, together with TypeScript types for messages, content, sources, parameters, importers and responses. `validateHistory` accepts unknown input and returns a validated copy or throws. Unknown fields are discarded. Source metadata is optional and limited to `kind`, `provider`, `model`, `callId` and `form`. Hidden reasoning content is rejected.

`handleHistoryImport` accepts a JSON-RPC request and an importer returning a nonempty string or a promise of one. It returns a response for the extension, or `undefined` for other methods and notifications. Invalid history yields `-32602`. Importer failures and invalid return values yield `-32603` without exposing exception details.

## Example behavior

The example advertises resume and the extension, and supports `session/new`, `session/resume`, `session/prompt` and `session/cancel`. Imported sessions can be resumed in another process using the same state directory and working directory. Each prompt emits a JSON summary in an `agent_message_chunk` and persists the new user and assistant messages. The summary describes the history before the current turn. No model or tools are called.

Tool calls retain their original argument strings, including malformed JSON. Results are paired by ID, including out-of-order results and errors. An ID can be reused after its previous call has completed. Duplicate active calls and unmatched calls or results are rejected.
