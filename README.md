# AAA History Import

让自己的 ACP 后端接续 DeepSeek Harness（DSH）里已有的对话。适配者在后端实现一次历史导入，AAA for DSH 就能在切换模型时交给它按顺序排列的消息、图片、工具调用和结果。当前问题单独发送。

[下载 1.0.0 开发套件](https://github.com/MindCastlePlayground/aaa-history-import/releases/download/v1.0.0/aaa-history-import-kit-1.0.0.zip) · [接入已有后端](docs/adapters.md) · [协议 v1](docs/protocol.md) · [兼容性检查](docs/checker.md) · [AAA 插件](https://github.com/MindCastlePlayground/aaa-dsh-releases/releases)

## 先跑通示例

下载上面的开发套件，解压后进入含有 `README.md` 的目录。两个示例都能在本地运行，无需模型账号。检查工具需要 Python 3.11 或更新版本，运行 TypeScript 示例还需要 Node.js 22 或更新版本。

```sh
python tools/check_acp.py --demo -- python python/examples/agent.py
python tools/check_acp.py --demo -- node typescript/examples/agent.mjs
```

任选一条。看到 `PASS  new process: session/resume` 和 `PASS  demo: continued history`，说明后端重启后还能继续已导入的会话。检查器也会核对角色、图片数量、两次逆序返回的工具结果、错误标志和当前问题。

从 Git 克隆或下载 GitHub 自动生成的 Source code 压缩包时，Python 示例可直接运行。TypeScript 示例需要先编译一次。

```sh
npm ci --prefix typescript
npm run build --prefix typescript
```

## 接到 DSH

1. 安装并启用 [AAA for DSH 0.8.0](https://github.com/MindCastlePlayground/aaa-dsh-releases/releases/tag/v0.8.0) 或支持扩展 v1 的后续版本。插件管理器中选择 `dsh-acp-bridge-*.tgz`。本仓库的 SDK 包供后端开发使用。
2. 打开 **设置 → AAA → 自定义配置**，填写下表中的一行。将示例目录换成实际解压位置。程序和脚本分开填写，启动参数每行一项，路径含空格时也无需加引号。

| 示例 | ACP 程序 | 启动参数（一个参数） |
| --- | --- | --- |
| Python | `python` 或 `python.exe` 的完整路径 | `C:\AAA Kit\python\examples\agent.py` |
| TypeScript | `node` 或 `node.exe` 的完整路径 | `C:\AAA Kit\typescript\examples\agent.mjs` |

3. 点击 **测试连接并获取模型**，选中 `History demo` 并保存。也可在高级选项中把 `AAA_EXAMPLE_STATE_DIR` 设为独立的私有目录，使用绝对路径。
4. 在一段只有测试数据的聊天里，先用另一个模型聊一轮，再切到示例后端，发送 `继续`。返回的 JSON 中，`roles` 应包含此前的 `user` 和 `assistant`，`prompt` 应为 `继续`。再次提问，之前的问答会进入历史。

示例只报告收到的结构，方便检查交接。`historyCount` 统计历史消息，可能包括系统提示和运行环境信息。示例会把历史明文保存在本机，默认分别位于用户主目录的 `.aaa-history-import-example/python` 和 `.aaa-history-import-example/typescript`。用完后可删除专用测试目录。检查器自动为示例使用临时目录。

## 选择接入方式

| 已有项目 | 下一步 |
| --- | --- |
| TypeScript / Node.js ESM | [下载 npm 安装包](https://github.com/MindCastlePlayground/aaa-history-import/releases/download/v1.0.0/aaa-history-import-1.0.0.tgz) · [SDK](typescript/README.md) · [完整示例](typescript/examples/agent.mjs) |
| Python 3.11+ | [下载 wheel](https://github.com/MindCastlePlayground/aaa-history-import/releases/download/v1.0.0/aaa_history_import-1.0.0-py3-none-any.whl) · [SDK](python/README.md) · [完整示例](python/examples/agent.py) |
| 其他语言或现有 ACP 框架 | 按[线上的消息格式](docs/protocol.md)处理 `_aaa/import_history`，用[独立检查器](tools/check_acp.py)验证 |

两个 SDK 都没有第三方运行时依赖。开发套件 ZIP 在 `packages/` 中附带相同的安装包。安装到自己的项目后，后端仍负责账号认证、会话存储、模型上下文和工具权限。

## 测试自己的 ACP 程序

```sh
python tools/check_acp.py --strict -- my-agent acp
```

将 `my-agent acp` 换成后端的实际启动命令。默认会新建测试会话，导入合成历史并重启进程，不发送 `session/prompt`。加 `--prompt` 可让真实模型从历史中找回随机校验码，可能产生调用费用。运行前请阅读[检查范围与数据说明](docs/checker.md)。

## 开发与测试

```sh
npm ci --prefix typescript
npm test --prefix typescript
python -m unittest discover -s python/tests -v
python -m unittest discover -s tests -v
```

主分支和拉取请求会在 Windows 与 Linux 上执行上述测试及两个示例的 `--demo` 检查。
