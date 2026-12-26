"""Keep-alive check: a health endpoint that answers passes, and nothing listening fails."""

import socket
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

from app.ops.health_check import check_once


class _Ok(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{"status":"ok"}')

    def log_message(self, format: str, *args: object) -> None:
        return None


def test_check_passes_when_the_health_endpoint_answers() -> None:
    server = HTTPServer(("127.0.0.1", 0), _Ok)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/health"
        assert check_once(url, timeout_s=5) is True
    finally:
        server.shutdown()
        server.server_close()


def test_check_fails_when_nothing_is_listening() -> None:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    assert check_once(f"http://127.0.0.1:{port}/health", timeout_s=2) is False
