# AAA History Import Extension v1

AAA for DSH 0.8.0 引入的 ACP v1 扩展。能力键为 `aaa.dev/historyImport`，方法名为 `_aaa/import_history`。版本号 `1` 只描述这个扩展。后端通过 [ACP 扩展机制](https://agentclientprotocol.com/protocol/v1/extensibility)声明能力并处理请求。

## 调用顺序

| 场景 | AAA 的调用 |
| --- | --- |
| 测试连接、发现模型、新建空白聊天 | `initialize` → `session/new` |
| 需要交接历史 | `initialize` → `_aaa/import_history` → `session/resume` 或 `session/load` → 可选的模型选择 → `session/prompt` |
| 正在使用同一会话 | `session/prompt` |
| 后端进程已重启，已有会话仍有效 | `initialize` → `session/resume` 或 `session/load` → 可选的模型选择 → `session/prompt` |

AAA 不保证在导入前调用 `session/new`。导入请求包含当前分支的完整可用历史，排除本轮待发送的问题。每次导入都创建新会话。历史写入和模型推理是两次独立操作。

使用 [ACP stdio](https://agentclientprotocol.com/protocol/v1/transports)。每行一个 UTF-8 JSON-RPC 2.0 对象，诊断写入 stderr，收到通知时不返回响应。下方示例为便于阅读进行了缩进，真正发送时每条消息占一行。

## 协商能力

响应 `initialize` 时，将下面的结构放在 `result` 中。

```json
{
  "protocolVersion": 1,
  "agentCapabilities": {
    "_meta": { "aaa.dev/historyImport": 1 },
    "sessionCapabilities": { "resume": {} }
  }
}
```

`1` 是数字，字符串 `"1"` 和布尔值 `true` 都不会启用该扩展。只支持 `session/load` 的后端可以将 `sessionCapabilities` 替换为 `"loadSession": true`。缺少两种恢复能力时，AAA 无法打开导入结果。

未声明该扩展的普通自定义后端由 AAA 0.8.0 进行文本交接，旧图片不会随文本发送。AAA 单独支持的内置适配器有各自的导入方式。声明扩展后，导入或恢复失败会终止这一轮，当前问题不会改用文本重发。

## 导入请求

```json
{
  "jsonrpc": "2.0",
  "id": 2,
  "method": "_aaa/import_history",
  "params": {
    "cwd": "/work/project",
    "messages": [
      {
        "id": "m1", "role": "user", "source": { "kind": "user" },
        "content": [{ "type": "text", "text": "查一下构建结果。" }]
      },
      {
        "id": "m2", "role": "assistant", "source": { "model": "old-model" },
        "content": [
          { "type": "tool-call", "id": "c1", "name": "read_build", "arguments": "{\"run\":42}" }
        ]
      },
      {
        "id": "m3", "role": "tool", "toolCallId": "c1", "isError": false,
        "content": [{ "type": "text", "text": "通过" }]
      },
      {
        "id": "m4", "role": "assistant",
        "content": [{ "type": "text", "text": "第 42 次构建已通过。" }]
      }
    ]
  }
}
```

`cwd` 是后端可访问的工作目录绝对路径。`messages` 是按顺序排列的数组。请求不要求目标模型、原会话 ID 或 `mcpServers`。创建会话时不要依赖这些字段。

| 消息字段 | 类型与语义 |
| --- | --- |
| `role` | `system`、`developer`、`user`、`assistant` 或 `tool` |
| `content` | 有序内容块数组。工具结果可以为空数组。 |
| `id` | 可选非空字符串，标识历史中的消息。 |
| `source` | 可选对象。保留 `kind`、`provider`、`model`、`callId`、`form` 五个可选字符串字段。 |
| `toolCallId` | 仅 `tool` 消息必填。对应前面 `tool-call` 块的 `id`，不能拿消息 ID 代替。 |
| `isError` | 仅 `tool` 消息必填。布尔值，`true` 表示执行失败。 |

| 内容块 | 字段 |
| --- | --- |
| `text` | `type: "text"` 和字符串 `text` |
| `image` | `type: "image"`、`mimeType` 和不含 data URL 前缀的 Base64 字符串 `data` |
| `tool-call` | 仅用于 `assistant`。`type: "tool-call"`、非空 `id`、非空 `name` 和原始字符串 `arguments` |

同一助手消息可以发起多个工具调用，按调用 ID 配对结果。拒绝重复的未完成调用、找不到调用的结果和导入结束时仍未完成的调用。完成后遇到相同 ID，SDK 允许新的配对。AAA 0.8.0 发送时会为重复使用的已完成调用 ID 分配新 ID，并同步后续结果。

DSH 发来的历史可能包含系统提示、运行环境、技能说明或 `source.kind = "compact-checkpoint"` 的摘要。经过压缩的片段只能导入现有摘要。工具增删事件会被转为文字。AAA 不会在这条扩展中迁移隐藏推理和后端私有回放状态。

## 成功与失败

成功时在落盘或服务端写入完成后返回新的非空 ID，原样回传请求的 `id`。

```json
{"jsonrpc":"2.0","id":2,"result":{"sessionId":"new-session-42"}}
```

两个 SDK 采用下列错误约定。错误中不需要包含对话内容或堆栈。

| 错误码 | 使用条件 |
| --- | --- |
| `-32602` | 参数、角色、内容块或工具配对无效。SDK 会在调用存储回调前拒绝请求。 |
| `-32603` | 回调失败，或回调没有返回可用的新会话 ID。 |
| `-32601` | 后端未实现该方法。此时不应声明支持扩展。 |

## 恢复和推理

```json
{"jsonrpc":"2.0","id":3,"method":"session/resume","params":{"cwd":"/work/project","mcpServers":[],"sessionId":"new-session-42"}}
{"jsonrpc":"2.0","id":3,"result":{}}
{"jsonrpc":"2.0","id":4,"method":"session/prompt","params":{"sessionId":"new-session-42","prompt":[{"type":"text","text":"刚才是第几次构建？"}]}}
{"jsonrpc":"2.0","method":"session/update","params":{"sessionId":"new-session-42","update":{"sessionUpdate":"agent_message_chunk","content":{"type":"text","text":"第 42 次。"}}}}
{"jsonrpc":"2.0","id":4,"result":{"stopReason":"end_turn"}}
```

- `session/resume` 直接恢复，不回放旧消息。`session/load` 使用同样的请求参数，在响应前通过 `session/update` 回放历史。恢复响应可以不带 `sessionId`，带上时须与请求一致。参见 [ACP 会话建立与恢复](https://agentclientprotocol.com/protocol/v1/session-setup)。
- 同时声明两种能力时，AAA 优先尝试 `session/resume`。只有它返回 `-32601` 时 AAA 才尝试已声明的 `session/load`。
- `mcpServers` 由当前宿主在新建或恢复时传入，可能含真实的工具服务。使用当前授权连接它们，不能根据旧工具记录变更权限或重新执行旧操作。
- 如果提供多个模型，可在新建和恢复结果中返回 `configOptions`，其中包含 `type: "select"`、`category: "model"` 的配置项，并实现 `session/set_config_option`。AAA 也识别旧式 `models.availableModels` 和 `session/set_model`。只提供默认模型时可省略选择器。
- 只有本轮 `session/prompt` 开始推理。按 [ACP Prompt Turn](https://agentclientprotocol.com/protocol/v1/prompt-turn)发送更新、处理取消并返回停止原因。
