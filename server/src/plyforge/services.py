from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from plyforge.clock import Clock
    from plyforge.db import Database
    from plyforge.mirrors import Mirrors
    from plyforge.settings import Settings


@dataclass
class Services:
    """What request handlers share, held on the app for its lifetime."""

    settings: Settings
    database: Database
    clock: Clock
    mirrors: Mirrors
    # Set once the first-start bootstrap has run.
    session_secret: bytes = b""
