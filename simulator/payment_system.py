# /// script
# requires-python = ">=3.13"
# dependencies = ["httpx>=0.28"]
# ///
"""A pretend payment system, which hears from RiskShield when staff have decided on a held payment.

    uv run simulator/payment_system.py

For each message it checks who sent it, asks POST /v1/staff-decisions what staff decided, and shows
whether it would send the money. It moves no money, and forgets everything when you stop it. A real
one has to remember what it paid. `uv run simulator/run.py --wait` uses it for its own payments.
"""

import argparse
import base64
import binascii
import hashlib
import hmac
import json
import os
import sys
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock, Thread
from typing import Any

import httpx

ENV_FILE = Path(__file__).resolve().parents[1] / ".env"
PORT = 9000
# Messages are tiny, so anything larger isn't one.
MOST_BYTES = 10_000
# Someone could record a message and send it again later.
MOST_SECONDS_OLD = 5 * 60


class RefusedError(Exception):
    """This message isn't from RiskShield, or it's an old one."""


def check(secret: str, headers: Mapping[str, str], body: bytes, now: float) -> None:
    """As in the Standard Webhooks specification. It has libraries that do this for you."""
    message_id = headers.get("webhook-id", "")
    sent_at = headers.get("webhook-timestamp", "")
    if not (sent_at.isascii() and sent_at.isdigit()):
        raise RefusedError("It doesn't say when it was sent.")
    key = base64.b64decode(secret.removeprefix("whsec_"))
    # The exact bytes that arrived, before anything reads them.
    signed = f"{message_id}.{sent_at}.".encode() + body
    expected = b"v1," + base64.b64encode(hmac.new(key, signed, hashlib.sha256).digest())
    # There may be several, while the secret is being replaced.
    signatures = headers.get("webhook-signature", "").encode().split()
    if not any(hmac.compare_digest(expected, signature) for signature in signatures):
        raise RefusedError("The signature is wrong.")
    if abs(now - int(sent_at)) > MOST_SECONDS_OLD:
        raise RefusedError("It's too old, or a clock is wrong.")


class PaymentSystem:
    def __init__(
        self,
        secret: str,
        ask: Callable[[str], dict[str, Any]],
        held: Mapping[str, str] | None = None,
    ) -> None:
        """Held are the payments it knows about: the ID of the decision, and what to call it."""
        self.secret = secret
        self.ask = ask
        self.names = dict(held or {})
        self.waiting = set(self.names)
        self.paid: set[str] = set()
        self.lock = Lock()

    def receive(self, headers: Mapping[str, str], body: bytes) -> str:
        """What came of it. The message allows nothing by itself: only the answer does."""
        check(self.secret, headers, body, time.time())
        message = json.loads(body)
        if message["type"] != "staff_decision.ready":
            return f"Got a message of the type {message['type']}. Nothing to do"
        return self.settle(message["data"]["decision_id"])

    def settle(self, decision_id: str) -> str:
        """Ask what staff decided, and send the money if the answer is yes."""
        name = self.names.get(decision_id, decision_id)
        # One at a time, so the same payment can't be sent twice.
        with self.lock:
            if decision_id in self.paid:
                return f"{name}: sent already, so nothing to do"
            answer = self.ask(decision_id)
            if answer["status"] != "waiting":
                self.waiting.discard(decision_id)
            if answer["go_ahead"] is not True:
                return f"{name}: {answer['status']}, so the money stays"
            self.paid.add(decision_id)
            return f"{name}: {answer['status']}, so the money would be sent now"

    def wait_for_staff(self, every: float) -> None:
        """Until they have decided on every payment. It asks now and then, because a message can
        get lost, or none may be coming.
        """
        next_time, problem = 0.0, ""
        while self.waiting:
            if time.monotonic() >= next_time:
                try:
                    for decision_id in sorted(self.waiting):
                        if decision_id not in self.waiting:
                            continue  # a message has just come
                        result = self.settle(decision_id)
                        if decision_id not in self.waiting:
                            show(result)
                    problem = ""
                except httpx.HTTPError as error:
                    # Said once, because this tries again all the time.
                    if problem != (problem := type(error).__name__):
                        show(f"Can't ask RiskShield, trying again. {problem}")
                next_time = time.monotonic() + every
            time.sleep(min(every, 0.2))


def asker(url: str, api_key: str) -> Callable[[str], dict[str, Any]]:
    def ask(decision_id: str) -> dict[str, Any]:
        response = httpx.post(
            f"{url}/v1/staff-decisions",
            json={"decision_id": decision_id},
            headers={"X-API-Key": api_key},
            timeout=5,
        )
        response.raise_for_status()
        answer: dict[str, Any] = response.json()
        return answer

    return ask


def show(text: str) -> None:
    print(f"{datetime.now(UTC).astimezone():%H:%M:%S}  {text}", flush=True)


def server_for(system: PaymentSystem, port: int, host: str = "127.0.0.1") -> ThreadingHTTPServer:
    """By default, only this computer can reach it."""

    class Handler(BaseHTTPRequestHandler):
        timeout = 10

        def do_POST(self) -> None:
            length = self.headers.get("content-length", "")
            if not (length.isascii() and length.isdigit()) or int(length) > MOST_BYTES:
                return self.finish_with(400)
            headers = {name.lower(): value for name, value in self.headers.items()}
            try:
                show(system.receive(headers, self.rfile.read(int(length))))
            except RefusedError as error:
                show(f"Refused a message. {error}")
                return self.finish_with(401)
            except Exception as error:
                # RiskShield sends the message again later, as after any answer that isn't a 2xx.
                show(f"FAILED, so this will come again. {type(error).__name__}")
                return self.finish_with(500)
            self.finish_with(204)

        def finish_with(self, status: int) -> None:
            self.send_response(status)
            if status != 204:
                self.send_header("content-length", "0")
            self.end_headers()

        def log_message(self, *_: object) -> None:
            pass

    return ThreadingHTTPServer((host, port), Handler)


@contextmanager
def listening(server: ThreadingHTTPServer) -> Iterator[None]:
    """While something else goes on."""
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


def read_setting(name: str) -> str:
    """Empty if it isn't there."""
    if value := os.environ.get(name):
        return value
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text().splitlines():
            key, _, value = line.partition("=")
            if key.strip() == name and value.strip():
                return value.strip()
    return ""


def read_secret() -> str:
    secret = read_setting("PAYMENT_SYSTEM_SECRET")
    try:
        base64.b64decode(secret.removeprefix("whsec_"), validate=True)
    except binascii.Error:
        sys.exit("PAYMENT_SYSTEM_SECRET is wrong.")
    return secret


def main() -> None:
    parser = argparse.ArgumentParser(description="A pretend payment system.")
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument("--url", default="http://127.0.0.1:8000", help="where RiskShield is")
    args = parser.parse_args()
    secret, api_key = read_secret(), read_setting("SEED_API_KEY")
    if not secret or not api_key:
        name = "SEED_API_KEY" if secret else "PAYMENT_SYSTEM_SECRET"
        sys.exit(f"{name} is missing. Add it to {ENV_FILE}.")
    system = PaymentSystem(secret, asker(args.url, api_key))
    try:
        server = server_for(system, args.port)
    except OSError as error:
        sys.exit(f"Can't use port {args.port}: {error.strerror}. Choose another with --port.")
    show(f"Waiting for messages at http://127.0.0.1:{args.port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
