"""Stands in for Slack while check.py runs. Prints each message it gets, as one line of JSON."""

import json
import os
import ssl
from http.server import BaseHTTPRequestHandler, HTTPServer


class Slack(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        text = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["text"]
        known = self.path == os.environ["WEBHOOK_PATH"]
        if known:
            print(json.dumps(text))
        self.send_response(200 if known else 404)
        self.end_headers()
        self.wfile.write(b"ok" if known else b"no_service")

    def log_message(self, *_: object) -> None:
        """Only the messages are of interest."""


def main() -> None:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain("/slack/certificate.pem")
    server = HTTPServer(("", 443), Slack)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
