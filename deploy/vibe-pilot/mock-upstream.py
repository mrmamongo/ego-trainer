"""Deterministic OpenAI-compatible upstream for the local Bifrost pilot."""

import hmac
import json
import os
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

MODELS = ("gpt-4o-mini", "gpt-4.1-mini")
ANSWER = "Cogito mock upstream replied."
USAGE = {"prompt_tokens": 9, "completion_tokens": 6, "total_tokens": 15}


class Upstream(BaseHTTPRequestHandler):
    def send_body(self, status, content_type, body):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, status, body):
        self.send_body(status, "application/json", json.dumps(body).encode())

    def require_key(self):
        expected = "Bearer " + os.environ["VIBE_MOCK_UPSTREAM_KEY"]
        if hmac.compare_digest(self.headers.get("Authorization", ""), expected):
            return True
        self.send_json(401, {"error": {"message": "Mock upstream key required."}})
        return False

    def do_GET(self):
        path = urlsplit(self.path).path
        if path == "/health":
            self.send_json(200, {"status": "ok"})
        elif path == "/v1/models":
            if self.require_key():
                self.send_json(200, {"object": "list", "data": [{"id": model, "object": "model"} for model in MODELS]})
        else:
            self.send_error(404)

    def do_POST(self):
        if urlsplit(self.path).path != "/v1/chat/completions":
            self.send_error(404)
            return
        if not self.require_key():
            return
        try:
            payload = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
        except ValueError:
            self.send_json(400, {"error": {"message": "Expected a JSON body."}})
            return
        model = payload.get("model") if isinstance(payload, dict) else None
        if model not in MODELS:
            self.send_json(404, {"error": {"message": "Unknown mock model."}})
            return

        common = {"id": "chatcmpl-cogito-mock", "created": int(time.time()), "model": model}
        if payload.get("stream"):
            chunk = {**common, "object": "chat.completion.chunk"}
            events = [
                {**chunk, "choices": [{"index": 0, "delta": {"role": "assistant", "content": ANSWER}, "finish_reason": None}]},
                {**chunk, "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
            ]
            if (payload.get("stream_options") or {}).get("include_usage"):
                events.append({**chunk, "choices": [], "usage": USAGE})
            body = "".join(f"data: {json.dumps(event)}\n\n" for event in events) + "data: [DONE]\n\n"
            self.send_body(200, "text/event-stream", body.encode())
            return

        self.send_json(200, {
            **common,
            "object": "chat.completion",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": ANSWER}, "finish_reason": "stop"}],
            "usage": USAGE,
        })


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8000), Upstream).serve_forever()
