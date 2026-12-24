"""Helpers for the AAA History Import Extension v1."""

from __future__ import annotations

import inspect
import math
from collections.abc import Awaitable, Callable
from typing import Any, Literal, NotRequired, TypedDict

HISTORY_CAPABILITY = "aaa.dev/historyImport"
IMPORT_METHOD = "_aaa/import_history"

Role = Literal["system", "developer", "user", "assistant", "tool"]


class HistorySource(TypedDict, total=False):
    kind: str
    provider: str
    model: str
    callId: str
    form: str


class TextBlock(TypedDict):
    type: Literal["text"]
    text: str


class ImageBlock(TypedDict):
    type: Literal["image"]
    mimeType: str
    data: str


class ToolCallBlock(TypedDict):
    type: Literal["tool-call"]
    id: str
    name: str
    arguments: str


HistoryBlock = TextBlock | ImageBlock | ToolCallBlock


class HistoryMessage(TypedDict):
    role: Role
    content: list[HistoryBlock]
    id: NotRequired[str]
    source: NotRequired[HistorySource]
    toolCallId: NotRequired[str]
    isError: NotRequired[bool]


class HistoryParams(TypedDict):
    cwd: str
    messages: list[HistoryMessage]


class ImportResult(TypedDict):
    sessionId: str


Importer = Callable[[HistoryParams], str | Awaitable[str]]


class HistoryValidationError(ValueError):
    """The request does not contain a complete, valid history."""


def with_history_import(agent_capabilities: dict[str, Any]) -> dict[str, Any]:
    """Return capabilities with the extension advertised, preserving other metadata."""
    result = dict(agent_capabilities)
    meta = result.get("_meta", {})
    if not isinstance(meta, dict):
        raise ValueError("Invalid capability metadata.")
    result["_meta"] = {**meta, HISTORY_CAPABILITY: 1}
    return result


def _string(value: Any, *, nonempty: bool = False) -> str:
    if not isinstance(value, str) or (nonempty and not value.strip()):
        raise HistoryValidationError("Invalid history parameters.")
    return value


def validate_history(params: Any) -> HistoryParams:
    """Validate and copy wire history, retaining only defined fields."""
    if not isinstance(params, dict) or not isinstance(params.get("messages"), list):
        raise HistoryValidationError("Invalid history parameters.")
    cwd = _string(params.get("cwd"), nonempty=True)
    messages: list[HistoryMessage] = []
    pending: set[str] = set()
    for raw in params["messages"]:
        if not isinstance(raw, dict):
            raise HistoryValidationError("Invalid history parameters.")
        role = raw.get("role")
        if role not in ("system", "developer", "user", "assistant", "tool"):
            raise HistoryValidationError("Invalid history parameters.")
        if not isinstance(raw.get("content"), list):
            raise HistoryValidationError("Invalid history parameters.")
        message: HistoryMessage = {"role": role, "content": []}
        if "id" in raw:
            message["id"] = _string(raw["id"], nonempty=True)
        if "source" in raw:
            source = raw["source"]
            if not isinstance(source, dict):
                raise HistoryValidationError("Invalid history parameters.")
            clean_source: HistorySource = {}
            for key in ("kind", "provider", "model", "callId", "form"):
                if key in source:
                    clean_source[key] = _string(source[key])  # type: ignore[literal-required]
            message["source"] = clean_source
        if role == "tool":
            call_id = _string(raw.get("toolCallId"), nonempty=True)
            if not isinstance(raw.get("isError"), bool) or call_id not in pending:
                raise HistoryValidationError("Invalid history parameters.")
            message["toolCallId"] = call_id
            message["isError"] = raw["isError"]
            pending.remove(call_id)
        elif "toolCallId" in raw or "isError" in raw:
            raise HistoryValidationError("Invalid history parameters.")
        for block in raw["content"]:
            if not isinstance(block, dict):
                raise HistoryValidationError("Invalid history parameters.")
            kind = block.get("type")
            if kind == "text":
                message["content"].append({"type": "text", "text": _string(block.get("text"))})
            elif kind == "image":
                message["content"].append({
                    "type": "image", "mimeType": _string(block.get("mimeType"), nonempty=True),
                    "data": _string(block.get("data"), nonempty=True),
                })
            elif kind == "tool-call" and role == "assistant":
                call_id = _string(block.get("id"), nonempty=True)
                if call_id in pending:
                    raise HistoryValidationError("Invalid history parameters.")
                pending.add(call_id)
                message["content"].append({
                    "type": "tool-call", "id": call_id, "name": _string(block.get("name"), nonempty=True),
                    "arguments": _string(block.get("arguments")),
                })
            else:
                raise HistoryValidationError("Invalid history parameters.")
        messages.append(message)
    if pending:
        raise HistoryValidationError("Invalid history parameters.")
    return {"cwd": cwd, "messages": messages}


async def handle_history_import(request: Any, importer: Importer) -> dict[str, Any] | None:
    """Handle an extension request, or return None for other methods and notifications."""
    if (not isinstance(request, dict) or request.get("jsonrpc") != "2.0"
            or request.get("method") != IMPORT_METHOD or "id" not in request):
        return None
    request_id = request["id"]
    if (isinstance(request_id, bool) or not isinstance(request_id, (str, int, float, type(None)))
            or isinstance(request_id, float) and not math.isfinite(request_id)):
        return None
    response = {"jsonrpc": "2.0", "id": request["id"]}
    try:
        params = validate_history(request.get("params"))
    except HistoryValidationError:
        return {**response, "error": {"code": -32602, "message": "Invalid history parameters."}}
    try:
        session_id = importer(params)
        if inspect.isawaitable(session_id):
            session_id = await session_id
        if not isinstance(session_id, str) or not session_id.strip():
            raise ValueError("Invalid session ID.")
    except Exception:
        return {**response, "error": {"code": -32603, "message": "History import failed."}}
    return {**response, "result": {"sessionId": session_id}}


__all__ = [
    "HISTORY_CAPABILITY", "IMPORT_METHOD", "Role", "HistorySource", "TextBlock",
    "ImageBlock", "ToolCallBlock", "HistoryBlock", "HistoryMessage", "HistoryParams",
    "ImportResult", "Importer", "HistoryValidationError", "with_history_import",
    "validate_history", "handle_history_import",
]
