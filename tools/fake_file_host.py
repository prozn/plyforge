"""A fake web host for files imported from a URL, such as Books.

The instance reaches it over an `httpx2.MockTransport`, as it would reach any https
server. A URL serves the bytes a test gave it with `serve`, or redirects with
`redirect`; any other URL answers 404.
"""

from dataclasses import dataclass, field

import httpx2


@dataclass
class FakeFileHost:
    files: dict[str, bytes] = field(default_factory=dict)
    redirects: dict[str, str] = field(default_factory=dict)
    # Every URL requested, in order.
    requested: list[str] = field(default_factory=list)

    @property
    def transport(self) -> httpx2.MockTransport:
        return httpx2.MockTransport(self._handle)

    def serve(self, url: str, content: bytes) -> str:
        """Serve `content` at `url`, and return the URL."""
        self.files[url] = content
        return url

    def redirect(self, url: str, to: str) -> str:
        self.redirects[url] = to
        return url

    def _handle(self, request: httpx2.Request) -> httpx2.Response:
        url = str(request.url)
        self.requested.append(url)
        if url in self.redirects:
            return httpx2.Response(302, headers={"Location": self.redirects[url]})
        if url in self.files:
            return httpx2.Response(200, content=self.files[url])
        return httpx2.Response(404, text="Not Found")
