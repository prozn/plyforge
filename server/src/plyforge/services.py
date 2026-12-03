from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from plyforge.events import Broker

if TYPE_CHECKING:
    from httpx2 import AsyncBaseTransport

    from plyforge.api.schemas import TestEvent
    from plyforge.books import BookStore
    from plyforge.clock import Clock
    from plyforge.db import Database
    from plyforge.github import GitHub
    from plyforge.mirrors import Mirrors
    from plyforge.settings import Settings


@dataclass
class Services:
    """What request handlers share, held on the app for its lifetime."""

    settings: Settings
    database: Database
    clock: Clock
    mirrors: Mirrors
    github: GitHub
    books: BookStore
    # Where files imported from a URL are downloaded over: the network, unless tests
    # replace it.
    downloads: AsyncBaseTransport | None = None
    # Live updates for the event streams.
    events: Broker[TestEvent] = field(default_factory=Broker)
    # Set once the first-start bootstrap has run.
    session_secret: bytes = b""
