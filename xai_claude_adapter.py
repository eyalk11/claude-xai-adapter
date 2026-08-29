"""Local compatibility adapter from Claude Code's Anthropic requests to xAI."""

from __future__ import annotations

import argparse
import json
import os
import random
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import requests


UPSTREAM = "https://api.x.ai"
RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504, 529}
MAX_UPSTREAM_ATTEMPTS = 4
_trace_lock = threading.Lock()
TRACE_FILE: Path | None = None
HOP_BY_HOP_HEADERS = {
    "connection",
    "content-length",
    "host",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailers",
    "transfer-encoding",
    "upgrade",
}


def resolve_refs(node: Any, defs: dict[str, Any], depth: int = 0) -> Any:
    """Inline #/$defs/... references; xAI's strict validator rejects $ref/$defs."""
    if depth > 20:
        return {"type": "object"}
    if isinstance(node, dict):
        if "$ref" in node:
            ref = node.get("$ref")
            name = ref.rsplit("/", 1)[-1] if isinstance(ref, str) and ref.startswith("#/$defs/") else None
            target = defs.get(name)
            if isinstance(target, dict):
                merged = dict(target)
                merged.update({k: v for k, v in node.items() if k != "$ref"})
                return resolve_refs(merged, defs, depth + 1)
            stripped = {k: v for k, v in node.items() if k != "$ref"}
            return resolve_refs(stripped, defs, depth + 1) if stripped else {"type": "object"}
        return {k: resolve_refs(v, defs, depth + 1) for k, v in node.items() if k != "$defs"}
    if isinstance(node, list):
        return [resolve_refs(v, defs, depth + 1) for v in node]
    return node


def normalize_schema(schema: Any) -> None:
    """Make JSON Schemas acceptable to xAI's strict tool validator."""
    if isinstance(schema, dict):
        if schema.get("type") == "object" and schema.get("required") is None:
            schema["required"] = []
        for value in schema.values():
            normalize_schema(value)
    elif isinstance(schema, list):
        for value in schema:
            normalize_schema(value)


def _content_blocks(content: Any) -> list[dict[str, Any]]:
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    if isinstance(content, list):
        return [block for block in content if isinstance(block, dict)]
    return []


def _merge_message_content(left: Any, right: Any) -> list[dict[str, Any]]:
    return _content_blocks(left) + _content_blocks(right)


def normalize_request(body: dict[str, Any]) -> dict[str, Any]:
    """Repair fields emitted by recent Claude Code versions."""
    # Auto mode's side query supplies Anthropic stop_sequences. xAI translates
    # that to an unsupported stop parameter for Grok and rejects the request.
    body.pop("stop_sequences", None)

    for tool in body.get("tools", []):
        if isinstance(tool, dict):
            schema = tool.get("input_schema")
            if isinstance(schema, dict):
                defs = schema.get("$defs")
                schema = resolve_refs(schema, defs if isinstance(defs, dict) else {})
                tool["input_schema"] = schema
            normalize_schema(schema)

    messages = body.get("messages")
    if not isinstance(messages, list):
        return body

    inline_system: list[dict[str, Any]] = []
    normalized_messages: list[dict[str, Any]] = []
    for message in messages:
        if not isinstance(message, dict):
            continue
        if message.get("role") == "system":
            inline_system.extend(_content_blocks(message.get("content")))
            continue

        # Removing an inline system message can expose adjacent equal roles.
        # Anthropic-compatible endpoints expect alternating user/assistant turns.
        if normalized_messages and normalized_messages[-1].get("role") == message.get("role"):
            normalized_messages[-1]["content"] = _merge_message_content(
                normalized_messages[-1].get("content"), message.get("content")
            )
        else:
            normalized_messages.append(message)

    if inline_system:
        body["system"] = _content_blocks(body.get("system")) + inline_system
    body["messages"] = normalized_messages
    return body


def _trace(event: str, **fields: Any) -> None:
    """Write opt-in diagnostics without request text, tool inputs, or credentials."""
    trace_file = TRACE_FILE
    if trace_file is None:
        configured = os.environ.get("XAI_ADAPTER_TRACE_FILE")
        trace_file = Path(configured) if configured else None
    if trace_file is None:
        return
    record = {"time": time.time(), "event": event, **fields}
    with _trace_lock:
        with trace_file.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(record, separators=(",", ":")) + "\n")


def _request_shape(body: dict[str, Any]) -> dict[str, Any]:
    """Return structural fields that cannot expose conversation content."""
    messages = body.get("messages")
    tools = body.get("tools")
    system = body.get("system")
    return {
        "model": body.get("model"),
        "stream": body.get("stream"),
        "max_tokens": body.get("max_tokens"),
        "message_count": len(messages) if isinstance(messages, list) else 0,
        "tool_count": len(tools) if isinstance(tools, list) else 0,
        "system_block_count": len(system) if isinstance(system, list) else int(bool(system)),
        "body_keys": sorted(body.keys()),
    }


class AdapterHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, _format: str, *args: object) -> None:
        # Avoid logging request metadata or credentials.
        return

    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        if self.path == "/health":
            payload = b'{"status":"ok"}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return
        self.send_error(404)

    def do_POST(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        api_key = os.environ.get("XAI_API_KEY")
        _trace(
            "incoming",
            path=self.path,
            content_length=self.headers.get("Content-Length"),
            transfer_encoding=bool(self.headers.get("Transfer-Encoding")),
            has_api_key=bool(api_key),
        )
        if not api_key:
            self.send_error(500, "XAI_API_KEY is not configured")
            return

        try:
            length = int(self.headers.get("Content-Length", "0"))
            raw_body = self.rfile.read(length)
            body = normalize_request(json.loads(raw_body))
            encoded_body = json.dumps(body, separators=(",", ":")).encode("utf-8")
        except (ValueError, json.JSONDecodeError) as error:
            self.send_error(400, f"Invalid JSON request: {error}")
            return

        headers = {
            name: value
            for name, value in self.headers.items()
            if name.lower() not in HOP_BY_HOP_HEADERS
            and name.lower() not in {"authorization", "x-api-key"}
        }
        headers["Authorization"] = f"Bearer {api_key}"
        headers["Content-Type"] = "application/json"

        request_id = f"{time.time_ns():x}-{threading.get_ident():x}"
        _trace("request", request_id=request_id, path=self.path, **_request_shape(body))

        try:
            upstream = None
            for attempt in range(MAX_UPSTREAM_ATTEMPTS):
                upstream = requests.post(
                    f"{UPSTREAM}{self.path}",
                    headers=headers,
                    data=encoded_body,
                    stream=True,
                    timeout=(15, 600),
                )
                content_type = upstream.headers.get("Content-Type", "")
                _trace(
                    "upstream",
                    request_id=request_id,
                    attempt=attempt + 1,
                    status=upstream.status_code,
                    content_type=content_type.split(";", 1)[0],
                )

                if upstream.status_code not in RETRYABLE_STATUS_CODES:
                    break
                if attempt == MAX_UPSTREAM_ATTEMPTS - 1:
                    break

                retry_after = upstream.headers.get("Retry-After")
                upstream.close()
                try:
                    delay = min(float(retry_after), 8.0) if retry_after else 0.0
                except ValueError:
                    delay = 0.0
                if delay <= 0:
                    delay = min(0.5 * (2**attempt) + random.uniform(0.0, 0.25), 4.0)
                time.sleep(delay)

            assert upstream is not None
            self.send_response(upstream.status_code)
            for name, value in upstream.headers.items():
                if name.lower() not in HOP_BY_HOP_HEADERS and name.lower() != "content-encoding":
                    self.send_header(name, value)
            self.send_header("Connection", "close")
            self.end_headers()

            response_bytes = 0
            for chunk in upstream.iter_content(chunk_size=8192):
                if chunk:
                    self.wfile.write(chunk)
                    self.wfile.flush()
                    response_bytes += len(chunk)
            _trace(
                "complete",
                request_id=request_id,
                status=upstream.status_code,
                response_bytes=response_bytes,
            )
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            # Claude may cancel a streaming request after it has enough data.
            # Treat that as a normal client disconnect instead of printing a
            # socketserver traceback on Linux.
            _trace("client_disconnected", request_id=request_id)
        except requests.RequestException as error:
            try:
                if not self.wfile.closed:
                    self.send_error(502, f"xAI request failed: {error}")
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                _trace("client_disconnected", request_id=request_id)
        finally:
            if upstream is not None:
                upstream.close()
            self.close_connection = True


def main() -> None:
    global TRACE_FILE

    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--port-file", type=Path, required=True)
    parser.add_argument("--trace-file", type=Path)
    args = parser.parse_args()
    TRACE_FILE = args.trace_file

    server = ThreadingHTTPServer(("127.0.0.1", args.port), AdapterHandler)
    args.port_file.write_text(str(server.server_port), encoding="ascii")
    _trace("startup", port=server.server_port)
    server.serve_forever()


if __name__ == "__main__":
    main()
