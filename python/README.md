# AAA History Import for Python

Typed, dependency-free helpers for implementing the AAA History Import Extension v1 in an ACP agent.

Download the [release wheel](https://github.com/MindCastlePlayground/aaa-history-import/releases/tag/v1.0.0) and run `python -m pip install ./aaa_history_import-1.0.0-py3-none-any.whl` with Python 3.11 or newer.

Use `with_history_import(capabilities)` in the `initialize` response's `agentCapabilities`. Pass incoming JSON-RPC requests to `await handle_history_import(request, importer)`. It returns a response for extension requests and `None` for other methods or notifications. The importer receives validated `{"cwd": ..., "messages": ...}` and returns a new session ID, synchronously or asynchronously. The importer must persist history without executing historical tool calls. Implement ACP session resume in your agent separately.

Run the stdio example from the kit or repository with `python examples/agent.py`. It stores plain JSON under `~/.aaa-history-import-example/python` and produces a summary without calling a model. Set `AAA_EXAMPLE_STATE_DIR` to an absolute, private directory to change the location. Remove test histories when you no longer need them.

From the Python project directory, run `python -m unittest discover -s tests` and `python -m build --no-isolation --wheel`.
