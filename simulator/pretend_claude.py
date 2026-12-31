# /// script
# requires-python = ">=3.13"
# ///
"""A pretend Claude, for trying out the summaries of cases without a key and without paying:

    uv run simulator/pretend_claude.py

Then start the program that writes them in another window, from the backend folder:

    CLAUDE_API_KEY=pretend CLAUDE_URL=http://127.0.0.1:9001 uv run python -m app.summaries

It understands nothing, and only repeats some of the facts it gets. It shows them here too, so you
can see exactly what Claude would get.
"""

import argparse
import json
import re
import sys
import time
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

PORT = 9001
MOST_BYTES = 100_000


def summary_of(facts: str) -> dict[str, str]:
    """One sentence for each part, with numbers that are all in the facts."""

    def first(pattern: str) -> str:
        found = re.search(pattern, facts, re.MULTILINE)
        return found[1] if found else "nothing"

    payments = first(r"^(Waiting for .+)$")
    usual = first(r"^What was usual for the customer:\n- (.+)$")
    payment = first(r"^(₹.+), (?:held|blocked)$")
    return {
        "what_happened": f"This is only a pretend summary. {payments}.",
        "unusual": f"What was usual before the first payment: {usual}.",
        "check_first": f"Ask the customer whether they know about this payment: {payment}.",
    }


def answer_to(request: dict[str, Any]) -> dict[str, Any]:
    text: str = request["messages"][-1]["content"]
    facts = text.partition("<facts>\n")[2].partition("\n</facts>")[0]
    summary = json.dumps(summary_of(facts), ensure_ascii=False)
    return {
        "id": "msg_pretend",
        "type": "message",
        "role": "assistant",
        "model": request["model"],
        "content": [{"type": "text", "text": summary}],
        "stop_reason": "end_turn",
        "stop_sequence": None,
        # Only roughly.
        "usage": {
            "input_tokens": len(request["system"] + text) // 4,
            "output_tokens": len(summary) // 4,
        },
    }


def show(text: str) -> None:
    print(f"{datetime.now(UTC).astimezone():%H:%M:%S}  {text}", flush=True)


def server_for(port: int, host: str = "127.0.0.1", seconds: float = 0) -> ThreadingHTTPServer:
    """By default, only this computer can reach it."""

    class Handler(BaseHTTPRequestHandler):
        timeout = 10

        def do_POST(self) -> None:
            length = self.headers.get("content-length", "")
            if not (length.isascii() and length.isdigit()) or int(length) > MOST_BYTES:
                return self.finish_with(413, "request_too_large")
            body = self.rfile.read(int(length))
            if self.path != "/v1/messages":
                return self.finish_with(404, "not_found_error")
            if not self.headers.get("authorization", "").startswith("Bearer "):
                return self.finish_with(401, "authentication_error")
            try:
                request = json.loads(body)
                answer = answer_to(request)
            except (ValueError, LookupError, TypeError, AttributeError):
                return self.finish_with(400, "invalid_request_error")
            show("Asked for a summary. This is what Claude would get:")
            print(request["messages"][-1]["content"], flush=True)
            time.sleep(seconds)
            self.send(200, answer)

        def finish_with(self, status: int, kind: str) -> None:
            show(f"Refused a request: {kind}")
            self.send(status, {"type": "error", "error": {"type": kind, "message": "Pretend."}})

        def send(self, status: int, answer: dict[str, Any]) -> None:
            content = json.dumps(answer).encode()
            self.send_response(status)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)

        def log_message(self, *_: object) -> None:
            pass

    return ThreadingHTTPServer((host, port), Handler)


def main() -> None:
    parser = argparse.ArgumentParser(description="A pretend Claude.")
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument("--seconds", type=float, default=3, help="how long it takes to answer")
    args = parser.parse_args()
    try:
        server = server_for(args.port, seconds=args.seconds)
    except OSError as error:
        sys.exit(f"Can't use port {args.port}: {error.strerror}. Choose another with --port.")
    show(f"Waiting for requests at http://127.0.0.1:{args.port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
