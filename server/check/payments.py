"""Stands in for the payment system while check.py runs. Prints what it does with each message."""

import os
import ssl

from payment_system import PaymentSystem, asker, server_for


def main() -> None:
    ask = asker("http://api:8000", os.environ["SEED_API_KEY"])
    system = PaymentSystem(os.environ["PAYMENT_SYSTEM_SECRET"], ask)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain("/authority/payments.pem")
    server = server_for(system, 443, host="")
    server.socket = context.wrap_socket(server.socket, server_side=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
