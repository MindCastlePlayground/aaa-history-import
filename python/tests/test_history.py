import asyncio
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import json

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from aaa_history_import import (
    HISTORY_CAPABILITY, IMPORT_METHOD, HistoryValidationError, handle_history_import,
    validate_history, with_history_import,
)


def history(cwd="/project"):
    return {
        "cwd": cwd,
        "messages": [
            {"id": "s", "role": "system", "source": {"kind": "system"}, "content": [{"type": "text", "text": "rules"}]},
            {"role": "developer", "content": [{"type": "text", "text": "context"}]},
            {"role": "user", "content": [{"type": "image", "mimeType": "image/png", "data": "YWJj"}]},
            {"role": "assistant", "content": [
                {"type": "tool-call", "id": "a", "name": "read", "arguments": "not JSON"},
                {"type": "tool-call", "id": "b", "name": "read", "arguments": "{}"},
            ]},
            {"role": "tool", "toolCallId": "b", "isError": True, "content": [{"type": "text", "text": "failed"}]},
            {"role": "tool", "toolCallId": "a", "isError": False, "content": [{"type": "text", "text": "ok"}]},
            {"role": "assistant", "content": [{"type": "tool-call", "id": "a", "name": "again", "arguments": ""}]},
            {"role": "tool", "toolCallId": "a", "isError": False, "content": []},
        ],
    }


class SDKTests(unittest.TestCase):
    def test_capabilities_and_sanitization(self):
        original = {"_meta": {"other": 3}, "sessionCapabilities": {"resume": {}}}
        caps = with_history_import(original)
        self.assertEqual(caps["_meta"], {"other": 3, HISTORY_CAPABILITY: 1})
        self.assertNotIn(HISTORY_CAPABILITY, original["_meta"])
        raw = history()
        raw["messages"][0]["source"]["replayState"] = "private"
        raw["messages"][0]["replayState"] = "private"
        clean = validate_history(raw)
        self.assertNotIn("private", json.dumps(clean))
        self.assertEqual(clean["messages"][3]["content"][0]["arguments"], "not JSON")
        self.assertEqual(clean["messages"][4]["toolCallId"], "b")

    def test_invalid_histories(self):
        cases = []
        raw = history()
        raw["messages"].pop()
        cases.append(raw)
        raw = history()
        raw["messages"][4]["toolCallId"] = "missing"
        cases.append(raw)
        raw = history()
        raw["messages"][3]["content"][1]["id"] = "a"
        cases.append(raw)
        raw = history()
        raw["messages"][3]["content"][0]["arguments"] = {}
        cases.append(raw)
        raw = history()
        raw["messages"][4]["isError"] = 1
        cases.append(raw)
        raw = history()
        raw["messages"][0]["content"] = [{"type": "reasoning", "text": "private"}]
        cases.append(raw)
        raw = history()
        raw["messages"][2]["content"][0]["data"] = ""
        cases.append(raw)
        raw = history()
        raw["messages"][0]["id"] = ""
        cases.append(raw)
        for case in cases + [None, {"cwd": "", "messages": []}]:
            with self.subTest(case=case), self.assertRaises(HistoryValidationError):
                validate_history(case)

    def test_dispatch(self):
        request = {"jsonrpc": "2.0", "id": 42, "method": IMPORT_METHOD, "params": history()}

        async def importer(params):
            self.assertEqual(params["cwd"], "/project")
            return "new-session"

        result = asyncio.run(handle_history_import(request, importer))
        self.assertEqual(result, {"jsonrpc": "2.0", "id": 42, "result": {"sessionId": "new-session"}})
        self.assertIsNone(asyncio.run(handle_history_import({"jsonrpc": "2.0", "method": IMPORT_METHOD}, importer)))
        self.assertIsNone(asyncio.run(handle_history_import({**request, "method": "other"}, importer)))
        for invalid_id in [True, {}, []]:
            self.assertIsNone(asyncio.run(handle_history_import({**request, "id": invalid_id}, importer)))
        bad = asyncio.run(handle_history_import({**request, "params": None}, importer))
        self.assertEqual(bad["error"]["code"], -32602)

        def fail(_):
            raise RuntimeError("secret")

        for callback in [fail, lambda _: "", lambda _: "   ", lambda _: None]:
            failed = asyncio.run(handle_history_import(request, callback))
            self.assertEqual(failed["error"]["code"], -32603)
            self.assertNotIn("secret", json.dumps(failed))


class ExampleTests(unittest.TestCase):
    def test_stdio_import_resume_and_persistence(self):
        with tempfile.TemporaryDirectory() as temp:
            cwd = Path(temp) / "project"
            cwd.mkdir()
            other = Path(temp) / "other"
            other.mkdir()
            env = {**os.environ, "AAA_EXAMPLE_STATE_DIR": str(Path(temp) / "state")}

            def run(messages):
                payload = "".join(json.dumps(m, ensure_ascii=False) + "\n" for m in messages)
                process = subprocess.run(
                    [sys.executable, str(ROOT / "examples" / "agent.py")], input=payload,
                    text=True, encoding="utf-8", capture_output=True, env=env, timeout=15, check=True,
                )
                return [json.loads(line) for line in process.stdout.splitlines()]

            def req(i, method, params):
                return {"jsonrpc": "2.0", "id": i, "method": method, "params": params}

            init, imported, new = run([
                req(1, "initialize", {"protocolVersion": 1}),
                req(2, IMPORT_METHOD, history(str(cwd))),
                req(3, "session/new", {"cwd": str(cwd)}),
                {"jsonrpc": "2.0", "method": "session/cancel", "params": {}},
            ])
            self.assertEqual(init["result"]["agentCapabilities"]["_meta"][HISTORY_CAPABILITY], 1)
            sid = imported["result"]["sessionId"]
            self.assertNotEqual(sid, new["result"]["sessionId"])
            replies = run([
                req(4, "session/resume", {"sessionId": sid, "cwd": str(cwd)}),
                req(5, "session/resume", {"sessionId": sid, "cwd": str(other)}),
                req(6, "session/resume", {"sessionId": "../escape", "cwd": str(cwd)}),
                req(7, "session/prompt", {"sessionId": sid, "prompt": [{"type": "text", "text": "你好"}]}),
                req(8, "unknown", {}),
            ])
            self.assertEqual(replies[0]["result"]["sessionId"], sid)
            self.assertEqual(replies[1]["error"]["code"], -32602)
            self.assertEqual(replies[2]["error"]["code"], -32602)
            summary = json.loads(replies[3]["params"]["update"]["content"]["text"])
            self.assertEqual(summary["roles"], [m["role"] for m in history()["messages"]])
            self.assertEqual(summary["toolResults"][0], {"toolCallId": "b", "isError": True})
            self.assertEqual(summary["imageCount"], 1)
            self.assertEqual(summary["prompt"], "你好")
            self.assertEqual(summary["historyCount"], 8)
            self.assertEqual(replies[4]["result"]["stopReason"], "end_turn")
            self.assertEqual(replies[5]["error"]["code"], -32601)
            again = run([
                req(9, "session/prompt", {"sessionId": sid, "prompt": [{"type": "text", "text": "next"}]}),
                req(10, "session/resume", {"sessionId": sid, "cwd": str(cwd)}),
                req(11, "session/prompt", {"sessionId": sid, "prompt": [{"type": "text", "text": "next"}]}),
            ])
            self.assertEqual(again[0]["error"]["code"], -32602)
            self.assertEqual(json.loads(again[2]["params"]["update"]["content"]["text"])["historyCount"], 10)


if __name__ == "__main__":
    unittest.main()
