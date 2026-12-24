# 检查自己的 ACP 后端

[check_acp.py](../tools/check_acp.py) 是独立的 Python 3.11+ 脚本，只用标准库。它会启动指定命令，使用真实的标准输入输出交换 JSON-RPC 消息，关闭并重新启动后端。无需安装 SDK 或 DSH。

## 常用命令

```sh
python tools/check_acp.py -- my-agent acp
python tools/check_acp.py --strict --timeout 45 --json -- my-agent acp
python tools/check_acp.py --prompt -- my-agent acp
python tools/check_acp.py --print-fixture
```

把 `--` 后的部分换成完整启动命令，程序和参数分别传递。检查器直接启动子进程，不展开管道和 shell 变量。Windows 上可直接给出可执行文件和脚本路径。

```powershell
python tools/check_acp.py --strict --cwd "C:\Work\Demo" -- "C:\Program Files\nodejs\node.exe" "C:\My Agent\agent.mjs"
```

请使用可信程序和隔离测试账号。检查器会继承当前进程的环境，向后端提供测试目录和合成历史。它不提供文件、终端或 MCP 工具，收到权限请求会返回取消。后端自身的启动和存储逻辑仍会执行，可能在本机或服务端留下测试会话。请勿在命令行中放入凭据。检查器不会打印后端原始输出或错误正文。

## 检查范围

| 模式 | 会做什么 |
| --- | --- |
| 默认 | 检查握手和扩展版本，直接导入 9 条历史，恢复，重启再恢复，重复导入并核对新的 ID，最后检查空白 `session/new`。不发送模型提问。 |
| `--strict` | 追加孤立工具结果、未完成调用、无效角色三次导入，要求返回 `-32602`。 |
| `--prompt` | 重启恢复后发送一次提问，核对助手文本里是否有仅出现在历史中的随机校验码。可能产生费用。可与 `--strict` 组合。 |
| `--demo` | 专用于随套件提供的两个无模型示例，包含 `--strict`。发送三次提问，核对历史角色、图片数量、工具结果与错误标记，验证连续对话和新会话隔离。与 `--prompt` 互斥。 |
| `--text-only` | 去掉历史中的 PNG，仍保留五种角色和工具记录。只能说明无图场景的结果。 |
| `--cwd PATH` | 同时指定子进程目录与请求中的 `cwd`，默认为当前目录。指定后建议使用脚本绝对路径。 |
| `--timeout N` | 每次请求等待响应的秒数，默认 20。模型推理较慢时可增加。 |
| `--print-fixture` | 打印一条可复用的导入请求并退出。使用固定测试码，包含当前或指定的目录路径。不会启动后端。 |
| `--json` | 输出一个包含 `ok`、`passed` 和 `error` 的 JSON 对象，适用于持续集成。 |

测试数据包含历史系统和开发者消息、中文文本、一张 1×1 PNG、两个同时发出的工具调用、先失败后成功的逆序结果，以及一条记忆校验码的问答。运行 `--demo` 时，检查器通过 `AAA_EXAMPLE_STATE_DIR` 隔离示例数据，在结束时清理临时目录。其他后端需要自行配置测试数据位置。

**退出码**为 `0` 表示所选检查通过，`1` 表示兼容性或进程错误，`2` 表示命令行参数有误。默认检查证明接口和会话 ID 能正常流转。`session/resume` 不回放消息，若要判断存储是否完整，还需检查自己的会话记录或使用 `--prompt`。一次正确回忆只覆盖该文本，不能证明所有图片、工具和权限在目标模型中都按预期生效。

## 排查失败

| 现象 | 先检查 |
| --- | --- |
| `Expected numeric` | `initialize.result.agentCapabilities._meta` 是否含数值 `"aaa.dev/historyImport": 1`。 |
| 导入返回 `-32601` | 扩展方法是否注册在请求路由上，线路上是否恰好有一个前导下划线。 |
| 导入返回 `-32602` | 对照 `--print-fixture` 检查角色、工具配对和字符串参数。用 `--text-only` 单独定位图片支持。 |
| `new process` 前后失败 | 会话是否仅存在于内存，进程重启后能否在同一工作目录和账号下打开。 |
| `session/load` 回放失败 | 在返回结果之前发出历史消息，保留原用户消息及其校验码。只恢复上下文的实现应声明 `resume`。 |
| `stdout must contain UTF-8 JSON lines only` | 把日志、启动横幅和调试输出移到 stderr。 |
| `reply did not contain` | 检查模型请求的历史是否包含校验码，并核对模型是否遵循提问。工具不会把校验码塞进当前问题。 |
| `Demo history summary` | 确认运行的是配套示例。自己的后端请使用默认检查或 `--prompt`。 |
