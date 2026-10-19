"""Exercise real SMTP/TLS only inside the disposable verification stack."""

import json
import os
import socket
import socketserver
import threading
import time
from unittest.mock import patch
from urllib.request import urlopen

from app.email_service import send_email


def main():
    if os.environ.get("BMH_DISPOSABLE_STACK") != "1":
        raise SystemExit("Requires the disposable verification stack")

    settings = {
        "MAIL_SERVER": "mail", "MAIL_PORT": 1025,
        "MAIL_USERNAME": "synthetic", "MAIL_PASSWORD": "synthetic",
        "MAIL_DEFAULT_SENDER": "sender@example.test", "MAIL_USE_TLS": True,
    }

    def captured_count():
        with urlopen("http://mail:8025/api/v1/messages", timeout=5) as response:
            return json.load(response)["total"]

    before = captured_count()
    with patch.dict(os.environ, {"SSL_CERT_FILE": "/etc/ssl/certs/ca-certificates.crt"}):
        assert send_email("Rejected untrusted certificate", ["transport@example.test"],
                          "<p>Synthetic</p>", custom_settings=settings) is False
    assert captured_count() == before, "Untrusted TLS must not deliver a message"

    wrong_host = dict(settings, MAIL_SERVER=socket.gethostbyname("mail"))
    assert send_email("Rejected hostname", ["transport@example.test"],
                      "<p>Synthetic</p>", custom_settings=wrong_host) is False
    assert captured_count() == before, "Hostname mismatch must not deliver a message"

    assert send_email("Trusted TLS delivery", ["transport@example.test"],
                      "<p>Synthetic</p>", custom_settings=settings) is True
    assert captured_count() == before + 1
    print("PASS: real trusted SMTP delivery; untrusted certificate and wrong hostname rejected", flush=True)

    release = threading.Event()

    class SilentGreeting(socketserver.BaseRequestHandler):
        def handle(self):
            release.wait(5)

    with socketserver.TCPServer(("127.0.0.1", 0), SilentGreeting) as server:
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05})
        thread.start()
        try:
            stalled = dict(settings, MAIL_SERVER="127.0.0.1", MAIL_PORT=server.server_address[1])
            started = time.monotonic()
            with patch("app.email_service.SMTP_TIMEOUT_SECONDS", 0.2):
                assert send_email("Stalled greeting", ["transport@example.test"],
                                  "<p>Synthetic</p>", custom_settings=stalled) is False
            assert time.monotonic() - started < 3, "SMTP greeting did not time out"
        finally:
            release.set()
            server.shutdown()
            thread.join(timeout=5)
    print("PASS: a real stalled SMTP greeting returns failure within its socket deadline", flush=True)


if __name__ == "__main__":
    main()
