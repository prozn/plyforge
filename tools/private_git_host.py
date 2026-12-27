"""A private git host: bare repos served over smart HTTP, readable only with a token.

It stands in for a host such as GitHub serving a private repo. git sends the token as a
basic-auth password, with any username; a request without it gets 401, as from a real
host. Each request runs `git http-backend` as a CGI script, so clones and fetches speak
git's real protocol. It listens on 127.0.0.1 in a background thread:

    with PrivateGitHost(root, token="s3cret") as host:
        url = host.url("stub-engine.git")
"""

import base64
import os
import subprocess
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import TYPE_CHECKING, Self
from urllib.parse import urlsplit

if TYPE_CHECKING:
    from pathlib import Path

_HEADER_END = b"\r\n\r\n"


class PrivateGitHost:
    def __init__(self, root: Path, token: str) -> None:
        self.root = root
        self.token = token
        # Every request, as (method, path), for checking who fetched what.
        self.requests: list[tuple[str, str]] = []
        # Clear it to leave requests unanswered, as a slow host does, until it is set.
        self.answering = threading.Event()
        self.answering.set()
        # Set once a request waits for that.
        self.waiting = threading.Event()
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def url(self, repo: str) -> str:
        host, port = self._server.server_address[:2]
        return f"http://{host!s}:{port}/{repo}"

    def __enter__(self) -> Self:
        self._thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join()

    def _authorized(self, header: str | None) -> bool:
        scheme, _, encoded = (header or "").partition(" ")
        if scheme.lower() != "basic":
            return False
        try:
            _, _, password = base64.b64decode(encoded).decode().partition(":")
        except ValueError:
            return False
        return password == self.token

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        host = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:
                """Keep the test output quiet."""

            def do_GET(self) -> None:
                self._serve()

            def do_POST(self) -> None:
                self._serve()

            def _serve(self) -> None:
                host.requests.append((self.command, self.path))
                if not host.answering.is_set():
                    host.waiting.set()
                    host.answering.wait()
                if not host._authorized(self.headers.get("Authorization")):
                    self.send_response(HTTPStatus.UNAUTHORIZED)
                    self.send_header("WWW-Authenticate", 'Basic realm="private"')
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self._run_backend()

            def _run_backend(self) -> None:
                url = urlsplit(self.path)
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                env = {
                    **os.environ,
                    "GIT_PROJECT_ROOT": str(host.root),
                    "GIT_HTTP_EXPORT_ALL": "1",
                    "REQUEST_METHOD": self.command,
                    "PATH_INFO": url.path,
                    "QUERY_STRING": url.query,
                    "CONTENT_TYPE": self.headers.get("Content-Type", ""),
                    "CONTENT_LENGTH": str(len(body)),
                    "HTTP_CONTENT_ENCODING": self.headers.get("Content-Encoding", ""),
                    "HTTP_GIT_PROTOCOL": self.headers.get("Git-Protocol", ""),
                    "REMOTE_USER": "reader",
                    "REMOTE_ADDR": "127.0.0.1",
                }
                result = subprocess.run(
                    ["git", "http-backend"],  # noqa: S607  # git from PATH, like every git call
                    input=body,
                    env=env,
                    capture_output=True,
                    check=False,
                )
                head, _, payload = result.stdout.partition(_HEADER_END)
                headers = [line.split(":", 1) for line in head.decode().splitlines() if ":" in line]
                status = HTTPStatus.OK
                for name, value in headers:
                    if name.lower() == "status":
                        status = HTTPStatus(int(value.split()[0]))
                self.send_response(status)
                for name, value in headers:
                    if name.lower() != "status":
                        self.send_header(name, value.strip())
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        return Handler
