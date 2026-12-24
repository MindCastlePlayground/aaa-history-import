"""Exercise the public CLI with a real child that only supports history replay."""

import json
import os
from pathlib import Path
import subprocess
import sys
import time
import unittest
from uuid import uuid4

CHECKER = Path(__file__).resolve().parents[1] / "tools" / "check_acp.py"


def mock_agent(mode):
    def emit(**payload):
        print(json.dumps({"jsonrpc": "2.0", **payload}), flush=True)

    def chunk(role, message):
        emit(method="session/update", params={"sessionId": sid, "update": {
            "sessionUpdate": role + "_message_chunk", "content": {"type": "text", "text": message},
        }})

    root = Path(os.environ["AAA_EXAMPLE_STATE_DIR"])
    for line in sys.stdin.buffer:
        request = json.loads(line)
        method, params, rid = request["method"], request["params"], request["id"]
        if method == "initialize":
            if mode == "noisy":
                print("PRIVATE debug output", flush=True)
            if mode == "hang":
                time.sleep(10)
            caps = {"_meta": {"aaa.dev/historyImport": True if mode == "boolean" else 1},
                    "loadSession": True}
            if mode == "fallback":
                caps["sessionCapabilities"] = {"resume": {}}
            emit(id=rid, result={"protocolVersion": 1, "agentCapabilities": caps})
        elif method == "_aaa/import_history":
            if mode == "rpc-error":
                emit(id=rid, error={"code": -32603, "message": "PRIVATE", "data": params})
                continue
            if len(params["messages"]) < 2:
                emit(id=rid, error={"code": -32602, "message": "invalid"})
                continue
            sid = "fixed" if mode == "reused" else uuid4().hex
            (root / sid).write_text(json.dumps(params["messages"]), encoding="utf-8")
            emit(id=rid, result={"sessionId": sid})
        elif method == "session/resume":
            emit(id=rid, error={"code": -32601, "message": "method not found"})
        elif method == "session/load":
            sid = params["sessionId"]
            data = json.loads((root / sid).read_text(encoding="utf-8"))
            if mode != "no-replay":
                for msg in data:
                    if msg["role"] in ("assistant", "user"):
                        for block in msg["content"]:
                            if block["type"] == "text":
                                chunk("user" if msg["role"] == "user" else "agent", block["text"])
            emit(id=rid, result={"sessionId": "wrong" if mode == "wrong-id" else sid})
        elif method == "session/prompt":
            if mode not in ("recall", "forgot"):
                raise AssertionError("Default probe unexpectedly sent a prompt")
            emit(id="perm", method="session/request_permission", params={"sessionId": sid})
            permission = json.loads(sys.stdin.buffer.readline())
            assert permission["result"]["outcome"]["outcome"] == "cancelled"
            assert "AAA-" not in json.dumps(params)
            chunk("agent", data[-2]["content"][0]["text"] if mode == "recall" else "no code")
            emit(id=rid, result={"stopReason": "end_turn"})
        elif method == "session/new":
            emit(id=rid, result={"sessionId": uuid4().hex})


class CheckerTests(unittest.TestCase):
    def probe(self, mode, *options, error=None):
        proc = subprocess.run(
            [sys.executable, str(CHECKER), "--json", *options, "--", sys.executable, __file__, "agent", mode],
            capture_output=True, text=True, timeout=15,
        )
        self.assertNotIn("PRIVATE", proc.stdout + proc.stderr)
        self.assertEqual(proc.returncode, 0 if error is None else 1, proc.stderr + proc.stdout)
        result = json.loads(proc.stdout)
        self.assertIs(result["ok"], error is None)
        if error is not None:
            self.assertIn(error, result["error"])
        return result

    def test_load_only_and_negotiated_fallback(self):
        for mode in ("load", "fallback"):
            with self.subTest(mode=mode):
                result = self.probe(mode, "--strict")
                self.assertIn("new process: session/load", result["passed"])

    def test_recall_requires_code_and_denies_permissions(self):
        self.probe("recall", "--prompt", "--text-only")
        self.probe("forgot", "--prompt", error="random code")

    def test_protocol_failures_and_redaction(self):
        for mode, error in (("no-replay", "replay"), ("boolean", "numeric"),
                            ("noisy", "UTF-8"), ("wrong-id", "replaced"),
                            ("reused", "reused"), ("rpc-error", "-32603")):
            with self.subTest(mode=mode):
                self.probe(mode, error=error)

    def test_timeout(self):
        self.probe("hang", "--timeout", "0.5", error="timed out")


if __name__ == "__main__":
    if sys.argv[1:2] == ["agent"]:
        mock_agent(sys.argv[2])
    else:
        unittest.main()
