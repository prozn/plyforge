"""The shared contract between a Plyforge instance and its workers."""

from importlib.metadata import version

__version__ = version("plyforge-protocol")

# Bumped for every change to the worker protocol that an older worker can't follow.
PROTOCOL_VERSION = 1
