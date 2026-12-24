# 把现有 ACP 后端接到 AAA

已有后端能通过标准输入输出处理 ACP v1 时，只需要接入一个扩展请求，并让正常的会话恢复路径能打开导入结果。先确认后端有办法把历史写进**下一次模型调用真正读取的会话**。只把消息存入聊天列表或回放给客户端，模型仍可能看不到它们。

## 1. 确定会话如何保存

导入回调接收 `{cwd, messages}`，可以同步或异步返回一个新的非空字符串 `sessionId`。建议把下面三个动作放在同一个写入流程中。

1. 按当前登录身份和工作目录确定数据归属。对路径做规范化和访问检查。导入数据中的文件名、地址、工具参数都来自历史。
2. 分配新会话，用后端原生的消息结构按顺序写入全部历史。写入失败时撤销未完成的记录并抛出异常。只有在会话可以被恢复后才返回 ID。
3. 在 `session/resume` 或 `session/load` 中，按同一身份、工作目录和 ID 打开会话。将恢复后的消息交给模型，等到 `session/prompt` 时再追加本轮用户输入。

如果模型 API 每次都接收完整消息数组，保存映射后的消息即可。如果模型服务自己管理会话，使用它提供的历史写入或会话创建接口。只提供逐轮提问的服务无法通过这个 SDK 获得原生历史写入能力。不要逐轮发送旧问题让模型重答。

## 2. 接入 SDK

从[发行版](https://github.com/MindCastlePlayground/aaa-history-import/releases/tag/v1.0.0)下载对应文件，在项目中按实际路径安装。下面的代码把扩展以外的请求交给现有的 ACP 分发器。`createSession` 和 `create_session` 是由后端提供的持久化回调。

### TypeScript

```sh
npm install ./packages/aaa-history-import-1.0.0.tgz
```

```ts
import {
  handleHistoryImport, withHistoryImport, type HistoryImporter,
} from 'aaa-history-import'

export function attachHistory(
  existingCapabilities: Record<string, unknown>,
  createSession: HistoryImporter,
  dispatch: (request: unknown) => unknown,
) {
  return {
    agentCapabilities: withHistoryImport(existingCapabilities),
    async onRequest(request: unknown) {
      const response = await handleHistoryImport(request, createSession)
      if (response !== undefined) return response
      return dispatch(request)
    },
  }
}
```

[完整 Node.js 示例](../typescript/examples/agent.mjs)中，`create` 创建会话，`save` 持久化，`load` 读回，`dispatch` 处理常规 ACP 请求。SDK 是 ESM 包，带 `.d.ts` 类型。

### Python

```sh
python -m pip install ./packages/aaa_history_import-1.0.0-py3-none-any.whl
```

```python
from aaa_history_import import Importer, handle_history_import, with_history_import


def attach_history(existing_capabilities: dict, create_session: Importer, dispatch):
    capabilities = with_history_import(existing_capabilities)

    async def on_request(request):
        response = await handle_history_import(request, create_session)
        if response is not None:
            return response
        return await dispatch(request)

    return capabilities, on_request
```

[完整 Python 示例](../python/examples/agent.py)中，`Agent.import_history` 负责导入，`Agent.dispatch` 处理恢复和提问。上面的 `dispatch` 是已有的异步分发函数。

### 注册时要点

- 在 `initialize` 响应的 `result.agentCapabilities` 中返回合并后的对象。SDK 会保留已有能力和其他 `_meta` 项。后端须另外声明实际支持的 `sessionCapabilities.resume: {}` 或 `loadSession: true`。
- 在“必须有活动会话”的检查之前分发导入请求。两个处理函数接受**完整 JSON-RPC 请求**，处理成功或失败时返回完整响应，调用方负责写回一次。其他方法和无 ID 通知留给原分发器。
- 若现有 ACP 框架自行管理 JSON-RPC 包装，只需为扩展注册处理函数。用 `validateHistory(params)` 或 `validate_history(params)` 得到校验后的副本，调用持久化回调并返回 `{sessionId}`。校验异常分别为 `TypeError` 和 `HistoryValidationError`。在线路上核对方法名 `_aaa/import_history`，避免框架给它重复添加下划线。
- TypeScript 导出 `HISTORY_CAPABILITY`、`IMPORT_METHOD`、`HistoryParams`、`HistoryMessage` 和 `HistoryImporter` 等类型或常量。Python 导出同名常量和 `HistoryParams`、`HistoryMessage`、`Importer`，并提供 `py.typed`。

## 3. 映射历史到模型

| 收到的消息 | 建议处理 |
| --- | --- |
| `user`、`assistant` | 保留顺序和内容块边界。历史可能连续出现多个同角色消息。`source.kind` 可用于区分真人输入、运行环境和压缩摘要。 |
| `system`、`developer` | 在存储中保留原角色。交给模型时明确标记为旧会话资料，不将旧指令提升为当前系统策略。 |
| `tool-call` | 保存调用 ID、工具名和参数原文。只有下游接口要求对象且能正确解析时才转换。不要执行旧调用。 |
| `tool` | 用 `toolCallId` 关联到调用，保留结果块和 `isError`。并行调用的结果可能逆序到达。 |
| `image` | 检查实际媒体类型、大小和编码，按后端需要转成图片输入。无法保留时，明确返回失败，避免误称历史完整。 |

SDK 检查消息结构和工具配对，保留约定字段，忽略额外字段。SDK 不验证图片文件格式、访问权限、上下文容量或存储是否真正持久。工具参数按字符串原样保存，空字符串和未完成的 JSON 都可能出现。

为每次导入创建独立会话。同一个 DSH 聊天可能在模型切换、编辑旧消息或分支切换后再次导入。向旧会话追加这批完整数据会重复历史，甚至混入其他分支。模型或目录不同的会话也不应互相覆盖。

当旧会话包含文件片段、图片或用户信息时，导入会产生新副本。按产品的身份、保留期限和删除策略处理副本。避免在标准错误、异常详情和遥测中写入原始历史。

## 4. 验收

1. 用 [`--strict`](checker.md) 检查新建、导入、恢复、重启和错误处理。正式注册之前，可以在隔离目录里检查原始工具参数、错误状态和图片是否确实保存。
2. 若允许调用真实模型，使用 `--prompt` 验证重启后能从旧消息找回本次生成的校验码。通过结构检查本身无法证明模型可读取这些内容。
3. 按[首页步骤](../README.md#接到-dsh)把命令换成自己的后端。新建一段测试对话，先使用别的模型，再切入自己的后端，连续问两次。切走、回答一轮、再切回来，检查之前的回答存在且当前问题只出现一次。
4. 若支持多模型，在新建和恢复结果中提供可用模型，并实现匹配的切换方法。AAA 可能在恢复之后才选择目标模型。详见[协议时序](protocol.md)。
