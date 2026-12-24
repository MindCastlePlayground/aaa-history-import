#!/usr/bin/env python3
"""Probe a stdio ACP agent for AAA History Import v1. Python 3.11+, no dependencies."""

from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path
from queue import Empty, Queue
from secrets import token_hex
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic

CAPABILITY = "aaa.dev/historyImport"
IMPORT = "_aaa/import_history"
PROMPT = "请只回复我在之前对话中让你记住的校验码。"
PNG = ("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR4"
       "2mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=")


def text(value):
    return {"type": "text", "text": value}


def snapshot(code, text_only=False):
    """One whole branch. Two independent tools finish in reverse order."""
    def msg(role, *blocks, **attrs):
        return {"role": role, "source": {}, "content": list(blocks), **attrs}

    data = [
        msg("system", text("历史对话的系统说明。")),
        msg("developer", text("历史对话的开发说明。")),
        msg("user", text("检查两个样本。")),
        msg("assistant", text("正在检查。"),
            {"type": "tool-call", "id": "a", "name": "sample", "arguments": '{"index":1}'},
            {"type": "tool-call", "id": "b", "name": "sample", "arguments": '{"index":2}'}),
        msg("tool", text("样本不可用"), toolCallId="b", isError=True),
        msg("tool", text("OK"), toolCallId="a", isError=False),
        msg("assistant", text("第一个样本正常，第二个不可用。")),
        msg("user", text(f"请记住校验码 {code}。")),
        msg("assistant", text("记好了。")),
    ]
    if not text_only:
        data[2]["content"].append({"type": "image", "mimeType": "image/png", "data": PNG})
    for i, item in enumerate(data, 1):
        item["id"] = f"m{i}"
        if item["role"] == "tool":
            item["source"]["callId"] = item["toolCallId"]
        if item["role"] == "assistant":
            item["source"].update(provider="sample", model="old-model")
    return data


class Failure(Exception):
    """Safe, local diagnostic. No server text, session IDs or command lines."""


class RpcError(Failure):
    def __init__(self, method, code):
        self.code = code
        super().__init__(f"{method}: JSON-RPC error {code}")


def require(ok, message):
    if not ok:
        raise Failure(message)


def valid_id(value):
    return isinstance(value, str) and bool(value.strip())


def read_lines(stream, inbox):
    try:
        for line in stream:
            if line.strip():
                inbox.put(line)
    finally:
        inbox.put(None)


class Agent:
    def __init__(self, opt, env):
        self.opt = opt
        self.seq = 0
        self.inbox = Queue()
        self.proc = subprocess.Popen(
            opt.command, cwd=opt.cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        Thread(target=read_lines, args=(self.proc.stdout, self.inbox), daemon=True).start()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        try:
            self.proc.wait(timeout=1)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=2)
        self.proc.stdout.close()

    def send(self, **fields):
        wire = json.dumps({"jsonrpc": "2.0", **fields}, ensure_ascii=False, allow_nan=False)
        self.proc.stdin.write((wire + "\n").encode("utf-8"))
        self.proc.stdin.flush()

    def request(self, method, params):
        self.seq += 1
        self.updates = []
        deadline = monotonic() + self.opt.timeout
        self.send(id=self.seq, method=method, params=params)
        while True:
            left = deadline - monotonic()
            try:
                if left <= 0:
                    raise Empty
                line = self.inbox.get(timeout=left)
            except Empty:
                raise Failure(f"{method}: timed out") from None
            require(line is not None, f"{method}: stdout closed before response")
            try:
                item = json.loads(line.decode("utf-8"))
            except (ValueError, UnicodeError):
                raise Failure(f"{method}: stdout must contain UTF-8 JSON lines only") from None
            require(isinstance(item, dict) and item.get("jsonrpc") == "2.0",
                    f"{method}: expected JSON-RPC 2.0")
            if "method" in item:
                name = item["method"]
                require(valid_id(name) and "result" not in item and "error" not in item,
                        f"{method}: invalid incoming method")
                if "id" in item:
                    # This client offers no tools, filesystem or terminal access.
                    if name == "session/request_permission":
                        self.send(id=item["id"], result={"outcome": {"outcome": "cancelled"}})
                    else:
                        self.send(id=item["id"], error={"code": -32601, "message": "Method not found"})
                elif name == "session/update":
                    body = item.get("params")
                    require(isinstance(body, dict) and valid_id(body.get("sessionId"))
                            and isinstance(body.get("update"), dict)
                            and valid_id(body["update"].get("sessionUpdate")),
                            f"{method}: invalid session/update")
                    if method in ("session/resume", "session/load", "session/prompt"):
                        require(body["sessionId"] == params["sessionId"],
                                f"{method}: update routed to another session")
                    self.updates.append(body["update"])
                continue
            require(type(item.get("id")) is int and item["id"] == self.seq,
                    f"{method}: wrong response id")
            require(("error" in item) != ("result" in item), f"{method}: expected result or error")
            if "error" in item:
                error = item["error"]
                require(isinstance(error, dict) and type(error.get("code")) is int
                        and isinstance(error.get("message"), str), f"{method}: invalid JSON-RPC error")
                raise RpcError(method, error["code"])
            require(isinstance(item["result"], dict), f"{method}: expected an object result")
            return item["result"]

    def initialize(self):
        result = self.request("initialize", {
            "protocolVersion": 1, "clientCapabilities": {},
            "clientInfo": {"name": "aaa-history-check", "version": "1.0.0"},
        })
        version = result.get("protocolVersion")
        require(type(version) is int and version == 1, "Expected ACP protocolVersion 1")
        caps = result.get("agentCapabilities")
        meta = caps.get("_meta") if isinstance(caps, dict) else None
        v = meta.get(CAPABILITY) if isinstance(meta, dict) else None
        require(type(v) in (int, float) and v == 1, f"Expected numeric agentCapabilities._meta['{CAPABILITY}'] = 1")
        sessions = caps.get("sessionCapabilities")
        self.resume = isinstance(sessions, dict) and isinstance(sessions.get("resume"), dict)
        self.load = caps.get("loadSession") is True
        require(self.resume or self.load, "Missing sessionCapabilities.resume or loadSession")

    def import_history(self, messages):
        result = self.request(IMPORT, {"cwd": str(self.opt.cwd), "messages": messages})
        sid = result.get("sessionId")
        require(valid_id(sid), f"{IMPORT}: expected a new non-empty string sessionId")
        return sid

    def attach(self, sid, code):
        params = {"sessionId": sid, "cwd": str(self.opt.cwd), "mcpServers": []}
        method = "session/resume" if self.resume else "session/load"
        try:
            result = self.request(method, params)
        except RpcError as exc:
            if method != "session/resume" or exc.code != -32601 or not self.load:
                raise
            method = "session/load"
            result = self.request(method, params)
        require(result.get("sessionId", sid) == sid, f"{method}: replaced the imported session")
        replay = {u["sessionUpdate"] for u in self.updates}
        chunks = {"user_message_chunk", "agent_message_chunk"}
        if method == "session/load":
            require(chunks <= replay, "session/load: expected user and agent replay before response")
            words = [u.get("content") for u in self.updates if u["sessionUpdate"] == "user_message_chunk"]
            transcript = "".join(b["text"] for b in words if isinstance(b, dict)
                                 and b.get("type") == "text" and isinstance(b.get("text"), str))
            require(code in transcript, "session/load: imported user text missing from replay")
        else:
            require(not chunks.intersection(replay), "session/resume: unexpected history replay")
        return method

    def prompt(self, sid, code, messages):
        answer = self.request("session/prompt", {"sessionId": sid, "prompt": [text(PROMPT)]})
        require(answer.get("stopReason") == "end_turn", "Expected stopReason end_turn")
        parts = []
        for update in self.updates:
            if update["sessionUpdate"] == "agent_message_chunk":
                block = update.get("content")
                if isinstance(block, dict) and block.get("type") == "text":
                    require(isinstance(block.get("text"), str), "Invalid agent text chunk")
                    parts.append(block["text"])
        reply = "".join(parts)
        if self.opt.demo:
            try:
                report = json.loads(reply)
            except ValueError:
                raise Failure("Demo did not return a JSON summary") from None
            expected = {
                "prompt": PROMPT, "roles": [m["role"] for m in messages],
                "historyCount": len(messages),
                "imageCount": sum(b["type"] == "image" for m in messages for b in m["content"]),
                "toolResults": [{"toolCallId": m["toolCallId"], "isError": m["isError"]}
                                for m in messages if m["role"] == "tool"],
            }
            require(report == expected, "Demo history summary differs from the imported branch or prompt")
        else:
            require(code in reply, "The reply did not contain the random code from history")


def run(opt, passed):
    code = "AAA-" + token_hex(8)
    data = snapshot(code, opt.text_only)
    with TemporaryDirectory(prefix="aaa-acp-") as state:
        env = {**os.environ, "AAA_EXAMPLE_STATE_DIR": state}
        with Agent(opt, env) as agent:
            agent.initialize()
            passed.append("ACP v1 + AAA historyImport v1")
            sid = agent.import_history(data)
            passed.append("import before session/new" + (" (no image)" if opt.text_only else " + PNG"))
            passed.append(agent.attach(sid, code))
            if opt.demo:
                agent.prompt(sid, code, data)
                passed.append("demo: ordered roles, image count, tool results and current prompt")
        with Agent(opt, env) as agent:
            agent.initialize()
            passed.append("new process: " + agent.attach(sid, code))
            if opt.prompt or opt.demo:
                prior = list(data)
                if opt.demo:
                    prior.extend([{"role": "user", "content": []}, {"role": "assistant", "content": []}])
                agent.prompt(sid, code, prior)
                passed.append("demo: continued history" if opt.demo else "prompt: recalled random code")
            fresh = agent.import_history(data)
            require(fresh != sid, "Repeated import reused the previous sessionId")
            agent.attach(fresh, code)
            if opt.demo:
                agent.prompt(fresh, code, data)
            passed.append("new session on repeated import")
            if opt.strict or opt.demo:
                for label, bad in (("orphan result", [data[4]]), ("pending tool", [data[3]]),
                                   ("invalid role", [{**data[0], "role": "other"}])):
                    try:
                        agent.import_history(bad)
                    except RpcError as exc:
                        require(exc.code == -32602, f"{label}: expected -32602, received {exc.code}")
                    else:
                        raise Failure(f"Backend accepted {label}")
                passed.append("rejected malformed imports (-32602)")
        with Agent(opt, env) as agent:
            agent.initialize()
            result = agent.request("session/new", {"cwd": str(opt.cwd), "mcpServers": []})
            require(valid_id(result.get("sessionId")) and result["sessionId"] not in (sid, fresh),
                    "session/new: missing or reused sessionId")
            passed.append("session/new for a blank conversation")


def main():
    parser = argparse.ArgumentParser(description=__doc__, epilog="Example: python tools/check_acp.py --demo -- python python/examples/agent.py")
    parser.add_argument("--cwd", type=Path, default=Path.cwd(), help="child and ACP working directory")
    parser.add_argument("--timeout", type=float, default=20, help="seconds per request (default: 20)")
    parser.add_argument("--text-only", action="store_true", help="omit the PNG, keep tools and all roles")
    parser.add_argument("--strict", action="store_true", help="also submit malformed imports")
    parser.add_argument("--json", action="store_true", help="print a machine-readable result")
    parser.add_argument("--print-fixture", action="store_true", help="print one import request without running an agent")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--prompt", action="store_true", help="send one real prompt to check recall (may cost money)")
    mode.add_argument("--demo", action="store_true", help="exercise the bundled examples, including three prompts and --strict")
    parser.add_argument("command", nargs=argparse.REMAINDER, help="-- EXECUTABLE [ARG ...]")
    opt = parser.parse_args()
    opt.cwd = opt.cwd.resolve()
    if opt.print_fixture:
        print(json.dumps({"jsonrpc": "2.0", "id": 2, "method": IMPORT,
                          "params": {"cwd": str(opt.cwd), "messages": snapshot("AAA-SAMPLE", opt.text_only)}}, indent=2))
        return 0
    if opt.command[:1] == ["--"]:
        opt.command = opt.command[1:]
    if not opt.command or not opt.cwd.is_dir() or not math.isfinite(opt.timeout) or opt.timeout <= 0:
        parser.error("provide -- EXECUTABLE [ARG ...], an existing --cwd and a positive --timeout")
    passed, error = [], None
    try:
        run(opt, passed)
    except Failure as exc:
        error = str(exc)
    except (OSError, subprocess.SubprocessError) as exc:
        error = f"Agent process failed ({type(exc).__name__}). Check the executable, cwd and stdio."
    if opt.json:
        print(json.dumps({"ok": error is None, "passed": passed, "error": error}))
    else:
        for label in passed:
            print(f"PASS  {label}")
        if error:
            print(f"FAIL  {error}", file=sys.stderr)
        elif not (opt.demo or opt.prompt):
            print("No prompt sent. Use --prompt to test model recall.")
    return int(error is not None)


if __name__ == "__main__":
    sys.exit(main())
