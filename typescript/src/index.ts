export const HISTORY_CAPABILITY = 'aaa.dev/historyImport' as const;
export const IMPORT_METHOD = '_aaa/import_history' as const;

export type HistoryRole = 'system' | 'developer' | 'user' | 'assistant' | 'tool';
export interface HistorySource {
  kind?: string;
  provider?: string;
  model?: string;
  callId?: string;
  form?: string;
}
export type HistoryContent =
  | { type: 'text'; text: string }
  | { type: 'image'; mimeType: string; data: string }
  | { type: 'tool-call'; id: string; name: string; arguments: string };
interface MessageBase {
  id?: string;
  source?: HistorySource;
  content: HistoryContent[];
}
export type HistoryMessage = MessageBase & (
  | { role: 'system' | 'developer' | 'user' | 'assistant'; toolCallId?: never; isError?: never }
  | { role: 'tool'; toolCallId: string; isError: boolean }
);
export interface HistoryParams { cwd: string; messages: HistoryMessage[] }
export type HistoryImporter = (history: HistoryParams) => string | Promise<string>;
export type RpcId = string | number | null;
export type ImportResponse =
  | { jsonrpc: '2.0'; id: RpcId; result: { sessionId: string } }
  | { jsonrpc: '2.0'; id: RpcId; error: { code: -32602 | -32603; message: string } };

type RecordValue = Record<string, unknown>;
function record(value: unknown): value is RecordValue {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}
function nonempty(value: unknown): value is string {
  return typeof value === 'string' && value.trim().length > 0;
}
function invalid(): never { throw new TypeError('Invalid history parameters'); }

/** Merge the extension into an existing ACP agent capabilities object. */
export function withHistoryImport<T extends object>(agentCapabilities: T):
  T & { _meta: Record<string, unknown> & { [HISTORY_CAPABILITY]: 1 } } {
  const meta = (agentCapabilities as { _meta?: unknown })._meta;
  if (meta !== undefined && !record(meta)) throw new TypeError('Invalid capability metadata');
  return { ...agentCapabilities, _meta: { ...meta, [HISTORY_CAPABILITY]: 1 } } as
    T & { _meta: Record<string, unknown> & { [HISTORY_CAPABILITY]: 1 } };
}

/** Validate a complete v1 history. Returns a fresh, validated copy. */
export function validateHistory(params: unknown): HistoryParams {
  if (!record(params)) invalid();

  if (!nonempty(params.cwd) || !Array.isArray(params.messages)) invalid();
  const pending = new Set<string>();
  const messages: HistoryMessage[] = [];
  for (const raw of params.messages) {
    if (!record(raw)) invalid();
    const role = raw.role;
    if (role !== 'system' && role !== 'developer' && role !== 'user' && role !== 'assistant' && role !== 'tool') invalid();
    if (raw.id !== undefined && !nonempty(raw.id)) invalid();
    if (!Array.isArray(raw.content)) invalid();
    const base: MessageBase = { content: [] };
    if (raw.id !== undefined) base.id = raw.id;
    if (raw.source !== undefined) {
      if (!record(raw.source)) invalid();
      const names = ['kind', 'provider', 'model', 'callId', 'form'] as const;
      const source: HistorySource = {};
      for (const name of names) {
        const value = raw.source[name];
        if (value !== undefined) {
          if (typeof value !== 'string') invalid();
          source[name] = value;
        }
      }
      base.source = source;
    }
    if (role === 'tool') {
      if (!nonempty(raw.toolCallId) || typeof raw.isError !== 'boolean' || !pending.delete(raw.toolCallId)) invalid();
    } else if (raw.toolCallId !== undefined || raw.isError !== undefined) invalid();
    for (const block of raw.content) {
      if (!record(block)) invalid();
      if (block.type === 'text') {
        if (typeof block.text !== 'string') invalid();
        base.content.push({ type: 'text', text: block.text });
      } else if (block.type === 'image') {
        if (!nonempty(block.mimeType) || !nonempty(block.data)) invalid();
        base.content.push({ type: 'image', mimeType: block.mimeType, data: block.data });
      } else if (block.type === 'tool-call') {
        if (role !== 'assistant' || !nonempty(block.id) || !nonempty(block.name)
          || typeof block.arguments !== 'string' || pending.has(block.id)) invalid();
        pending.add(block.id);
        base.content.push({ type: 'tool-call', id: block.id, name: block.name, arguments: block.arguments });
      } else invalid();
    }
    if (role === 'tool') {
      messages.push({ ...base, role, toolCallId: raw.toolCallId as string, isError: raw.isError as boolean });
    } else messages.push({ ...base, role });
  }
  if (pending.size) invalid();
  return { cwd: params.cwd, messages };
}

/** Handle the extension request, leaving other methods and notifications to the host. */
export async function handleHistoryImport(request: unknown, importer: HistoryImporter): Promise<ImportResponse | undefined> {
  if (!record(request) || request.jsonrpc !== '2.0' || request.method !== IMPORT_METHOD || !Object.hasOwn(request, 'id')) return undefined;
  const id = request.id;
  if (id !== null && typeof id !== 'string' && !(typeof id === 'number' && Number.isFinite(id))) return undefined;
  let history: HistoryParams;
  try {
    history = validateHistory(request.params);
  } catch {
    return { jsonrpc: '2.0', id, error: { code: -32602, message: 'Invalid history parameters' } };
  }
  try {
    const sessionId = await importer(history);
    if (!nonempty(sessionId)) throw new TypeError();
    return { jsonrpc: '2.0', id, result: { sessionId } };
  } catch {
    return { jsonrpc: '2.0', id, error: { code: -32603, message: 'History import failed' } };
  }
}
