"""Thread-safe in-memory link store.

Kept deliberately simple: the assignment is about deployment and
observability, not persistence. Links are lost when the container restarts.
"""

import secrets
import string
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone

ALPHABET = string.ascii_letters + string.digits


class CodeTakenError(Exception):
    """A custom short code is already in use."""


@dataclass
class Link:
    code: str
    url: str
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    clicks: int = 0


class LinkStore:
    def __init__(self, code_length: int = 6) -> None:
        self._links: dict[str, Link] = {}
        self._lock = threading.Lock()
        self._code_length = code_length

    def create(self, url: str, code: str | None = None) -> Link:
        with self._lock:
            if code is None:
                code = self._new_code()
            elif code in self._links:
                raise CodeTakenError(code)
            link = Link(code=code, url=url)
            self._links[code] = link
            return link

    def get(self, code: str) -> Link | None:
        with self._lock:
            return self._links.get(code)

    def record_click(self, code: str) -> Link | None:
        with self._lock:
            link = self._links.get(code)
            if link is not None:
                link.clicks += 1
            return link

    def count(self) -> int:
        with self._lock:
            return len(self._links)

    def _new_code(self) -> str:
        while True:
            code = "".join(secrets.choice(ALPHABET) for _ in range(self._code_length))
            if code not in self._links:
                return code
