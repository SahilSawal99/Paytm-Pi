"""Stands in for Claude while check.py runs. Prints what it gets."""

import ssl

from pretend_claude import server_for


def main() -> None:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain("/authority/claude.pem")
    server = server_for(443, host="")
    server.socket = context.wrap_socket(server.socket, server_side=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
