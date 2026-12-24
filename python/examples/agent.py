"""A local, model-free ACP agent demonstrating AAA history import."""

from __future__ import annotations

import asyncio
import json
import math
import os
from pathlib import Path
import re
import sys
import tempfile
import uuid
from typing import Any

source = Path(__file__).resolve().parents[1] / "src"
if (source / "aaa_history_import").is_dir():
    sys.path.insert(0, str(source))
from aaa_history_import import handle_history_import, with_history_import


class InvalidParams(ValueError):
    pass


def state_directory() -> Path:
    configured = os.environ.get("AAA_EXAMPLE_STATE_DIR")
    path = Path(configured) if configured else Path.home() / ".aaa-history-import-example" / "python"
    if not path.is_absolute():
        raise ValueError("State directory must be absolute.")
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    return path.resolve()


def canonical_cwd(value: Any) -> str:
    if not isinstance(value, str) or not value or not Path(value).is_absolute() or not Path(value).is_dir():
        raise InvalidParams()
    return os.path.normcase(str(Path(value).resolve()))


def session_file(root: Path, session_id: Any) -> Path:
    if not isinstance(session_id, str) or not re.fullmatch(r"[0-9a-f]{32}", session_id):
        raise InvalidParams()
    return root / (session_id + ".json")


def save(root: Path, session_id: str, record: dict[str, Any]) -> None:
    destination = session_file(root, session_id)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=root, delete=False) as handle:
            temporary = Path(handle.name)
            json.dump(record, handle, ensure_ascii=False)
        os.replace(temporary, destination)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def load(root: Path, session_id: Any, cwd: Any = None) -> dict[str, Any]:
    path = session_file(root, session_id)
    try:
        with path.open(encoding="utf-8") as handle:
            record = json.load(handle)
    except FileNotFoundError:
        raise InvalidParams() from None
    if cwd is not None and record["cwd"] != canonical_cwd(cwd):
        raise InvalidParams()
    return record


def session_options(session_id: str) -> dict[str, Any]:
    return {
        "sessionId": session_id,
        "configOptions": [{
            "id": "model", "name": "Model", "category": "model", "type": "select",
            "currentValue": "history-demo",
            "options": [{"value": "history-demo", "name": "History demo"}],
        }],
    }


def send(message: dict[str, Any]) -> None:
    print(json.dumps({"jsonrpc": "2.0", **message}, ensure_ascii=False, separators=(",", ":")), flush=True)


class Agent:
    def __init__(self, root: Path):
        self.root = root
        self.active: set[str] = set()

    def create(self, cwd: Any, messages: list[Any]) -> str:
        directory = canonical_cwd(cwd)
        session_id = uuid.uuid4().hex
        save(self.root, session_id, {"cwd": directory, "messages": messages})
        return session_id

    def import_history(self, params: Any) -> str:
        return self.create(params["cwd"], params["messages"])

    async def dispatch(self, request: dict[str, Any]) -> dict[str, Any] | None:
        imported = await handle_history_import(request, self.import_history)
        if imported is not None:
            return imported
        if "id" not in request:
            # Cancellation is a notification. This synchronous example has no pending model work.
            return None
        response = {"id": request["id"]}
        method = request.get("method")
        params = request.get("params", {})
        try:
            if not isinstance(params, dict):
                raise InvalidParams()
            if method == "initialize":
                if type(params.get("protocolVersion")) is not int or params["protocolVersion"] != 1:
                    raise InvalidParams()
                result = {
                    "protocolVersion": 1,
                    "agentCapabilities": with_history_import({
                        "sessionCapabilities": {"resume": {}}, "promptCapabilities": {"image": True},
                    }),
                    "agentInfo": {"name": "aaa-history-import-example", "version": "1.0.0"},
                }
            elif method == "session/new":
                session_id = self.create(params.get("cwd"), [])
                self.active.add(session_id)
                result = session_options(session_id)
            elif method == "session/resume":
                session_id = params.get("sessionId")
                cwd = canonical_cwd(params.get("cwd"))
                load(self.root, session_id, cwd)
                self.active.add(session_id)
                result = session_options(session_id)
            elif method == "session/prompt":
                session_id = params.get("sessionId")
                if not isinstance(session_id, str) or session_id not in self.active:
                    raise InvalidParams()
                record = load(self.root, session_id)
                prompt = params.get("prompt")
                if not isinstance(prompt, list):
                    raise InvalidParams()
                content = []
                for block in prompt:
                    if not isinstance(block, dict):
                        raise InvalidParams()
                    if block.get("type") == "text" and isinstance(block.get("text"), str):
                        content.append({"type": "text", "text": block["text"]})
                    elif (block.get("type") == "image" and isinstance(block.get("mimeType"), str)
                          and block["mimeType"].strip() and isinstance(block.get("data"), str) and block["data"].strip()):
                        content.append({"type": "image", "mimeType": block["mimeType"], "data": block["data"]})
                    else:
                        raise InvalidParams()
                history = record["messages"]
                summary = {
                    "roles": [message["role"] for message in history],
                    "toolResults": [
                        {"toolCallId": message["toolCallId"], "isError": message["isError"]}
                        for message in history if message["role"] == "tool"
                    ],
                    "imageCount": sum(block["type"] == "image" for message in history for block in message["content"]),
                    "prompt": "".join(block["text"] for block in content if block["type"] == "text"),
                    "historyCount": len(history),
                }
                reply = json.dumps(summary, ensure_ascii=False, separators=(",", ":"))
                history.extend([
                    {"id": uuid.uuid4().hex, "role": "user", "content": content},
                    {"id": uuid.uuid4().hex, "role": "assistant", "content": [{"type": "text", "text": reply}]},
                ])
                save(self.root, session_id, record)
                send({"method": "session/update", "params": {
                    "sessionId": session_id,
                    "update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": reply}},
                }})
                result = {"stopReason": "end_turn"}
            elif method == "session/cancel":
                result = {}
            else:
                return {**response, "error": {"code": -32601, "message": "Method not found."}}
        except InvalidParams:
            return {**response, "error": {"code": -32602, "message": "Invalid parameters."}}
        except Exception:
            return {**response, "error": {"code": -32603, "message": "Internal error."}}
        return {**response, "result": result}


async def main() -> None:
    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8")
        sys.stdout.reconfigure(encoding="utf-8")
    agent = Agent(state_directory())
    for line in sys.stdin:
        try:
            request = json.loads(line)
        except json.JSONDecodeError:
            send({"id": None, "error": {"code": -32700, "message": "Parse error."}})
            continue
        if not isinstance(request, dict) or request.get("jsonrpc") != "2.0" or not isinstance(request.get("method"), str):
            send({"id": None, "error": {"code": -32600, "message": "Invalid request."}})
            continue
        request_id = request.get("id")
        if (isinstance(request_id, bool) or not isinstance(request_id, (str, int, float, type(None)))
                or isinstance(request_id, float) and not math.isfinite(request_id)):
            send({"id": None, "error": {"code": -32600, "message": "Invalid request."}})
            continue
        response = await agent.dispatch(request)
        if response is not None:
            send(response)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (OSError, ValueError):
        print("Could not initialize the example agent.", file=sys.stderr)
        sys.exit(1)
