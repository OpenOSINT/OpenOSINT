"""A local HTTP server that speaks the three model APIs and answers from a script. Not a test module."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

FAKE_KEY = "sk-ant-FAKE-SECRET-123"
ANSWER = "## Summary\n" + "It resolves. " * 40
ERROR = {"error": {"type": "invalid_request_error", "message": f"raw body: x-api-key {FAKE_KEY}"}}


class StandIn:
    """Each request takes the next step of ``steps``: tool, text, empty, error, or any other text to say."""

    def __init__(self) -> None:
        self.steps: list[str] = []
        self.requests: list[dict] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):  # /api/tags: the page asks whether Ollama is there
                self._send(200, "application/json", '{"models": []}')

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.requests.append(body)
                step = outer.steps.pop(0)
                if step == "error":
                    return self._send(400, "application/json", json.dumps(ERROR))
                text = {"tool": "", "empty": "", "text": ANSWER}.get(step, step)
                is_tool = step == "tool"
                if self.path.endswith("/messages"):
                    reply = _anthropic(text, is_tool)
                    if body.get("stream"):
                        return self._send(200, "text/event-stream", _anthropic_events(reply))
                elif self.path.endswith("/chat/completions"):
                    reply = _openai(text, is_tool)
                else:
                    reply = _ollama(text, is_tool)
                self._send(200, "application/json", json.dumps(reply))

            def _send(self, status, kind, text):
                data = text.encode()
                self.send_response(status)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def _anthropic(text, is_tool):
    tool = {"type": "tool_use", "id": "t1", "name": "search_dns", "input": {"input": "example.com"}}
    content = [tool] if is_tool else [{"type": "text", "text": text}] if text else []
    return {"id": "m", "type": "message", "role": "assistant", "model": "m", "content": content,
            "stop_reason": "tool_use" if is_tool else "end_turn", "stop_sequence": None,
            "usage": {"input_tokens": 1, "output_tokens": 1}}


def _anthropic_events(reply):
    events = [{"type": "message_start", "message": {**reply, "content": [], "stop_reason": None}}]
    for i, block in enumerate(reply["content"]):
        is_tool = block["type"] == "tool_use"
        start = {**block, "input": {}} if is_tool else {"type": "text", "text": ""}
        delta = ({"type": "input_json_delta", "partial_json": json.dumps(block["input"])} if is_tool
                 else {"type": "text_delta", "text": block["text"]})
        events += [{"type": "content_block_start", "index": i, "content_block": start},
                   {"type": "content_block_delta", "index": i, "delta": delta},
                   {"type": "content_block_stop", "index": i}]
    events += [{"type": "message_delta", "delta": {"stop_reason": reply["stop_reason"], "stop_sequence": None},
                "usage": {"output_tokens": 1}}, {"type": "message_stop"}]
    return "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)


def _openai(text, is_tool):
    call = {"id": "t1", "type": "function", "function": {"name": "search_dns", "arguments": '{"input": "example.com"}'}}
    message = {"role": "assistant", "content": text, **({"tool_calls": [call]} if is_tool else {})}
    return {"id": "c", "object": "chat.completion", "created": 0, "model": "m",
            "choices": [{"index": 0, "message": message, "finish_reason": "tool_calls" if is_tool else "stop"}]}


def _ollama(text, is_tool):
    call = {"function": {"name": "search_dns", "arguments": {"input": "example.com"}}}
    message = {"role": "assistant", "content": text, **({"tool_calls": [call]} if is_tool else {})}
    return {"model": "m", "created_at": "2026-01-01T00:00:00Z", "message": message, "done": True}
