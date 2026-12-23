from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from plyforge.events import Broker
from plyforge.sign_in_throttle import SignInThrottle

if TYPE_CHECKING:
    from plyforge.api.schemas import InstanceEvent
    from plyforge.books import BookStore
    from plyforge.clock import Clock
    from plyforge.db import Database
    from plyforge.draws import Draws
    from plyforge.github import GitHub
    from plyforge.mirrors import Mirrors
    from plyforge.networks import NetworkStore
    from plyforge.pgns import PgnStore
    from plyforge.security import Passwords
    from plyforge.settings import Settings
    from plyforge.training_data import TrainingDataStore
    from plyforge.webhooks import Webhooks


@dataclass
class Services:
    """What request handlers share, held on the app for its lifetime."""

    settings: Settings
    database: Database
    clock: Clock
    # Where an SPSA test's signs and rounding come from.
    draws: Draws
    mirrors: Mirrors
    github: GitHub
    books: BookStore
    networks: NetworkStore
    pgns: PgnStore
    training_data: TrainingDataStore
    passwords: Passwords
    # The outbox of webhook events, and their delivery.
    webhooks: Webhooks
    # Live updates for the event streams.
    events: Broker[InstanceEvent] = field(default_factory=Broker)
    sign_in_throttle: SignInThrottle = field(default_factory=SignInThrottle)
    # Set once the first-start bootstrap has run.
    session_secret: bytes = b""

    @property
    def worker_files(self) -> tuple[BookStore, NetworkStore]:
        """The stores of the files Batches play with, which workers fetch by hash."""
        return (self.books, self.networks)
