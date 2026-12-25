"""Tiny stdlib-only OpenAI-compatible server for container smoke tests."""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path.endswith("/models"):
            self._json({"data": [{"id": "pandary-smoke-model"}]})
        else:
            self.send_error(404)

    def do_POST(self) -> None:
        if not self.path.endswith("/chat/completions"):
            self.send_error(404)
            return
        length = int(self.headers.get("Content-Length", "0"))
        request = json.loads(self.rfile.read(length) or b"{}")
        encoded = json.dumps(request.get("messages", []))
        content = (
            json.dumps(
                {
                    "title": "Adjustable wrench",
                    "attributes": [
                        {"key": "object_type", "value": "adjustable wrench", "confidence": 0.98},
                        {"key": "material", "value": "steel", "confidence": 0.9},
                    ],
                    "tags": ["garage", "repair"],
                }
            )
            if "Pandary inventory stage" in encoded
            else "OK"
        )
        self._json(
            {
                "choices": [{"message": {"content": content}}],
                "usage": {"total_tokens": 42},
            }
        )

    def log_message(self, format: str, *args: object) -> None:
        del format, args

    def _json(self, value: object) -> None:
        encoded = json.dumps(value).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 9000), Handler).serve_forever()
