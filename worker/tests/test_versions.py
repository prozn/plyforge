"""The worker, its protocol and the instance share one version."""

from importlib.metadata import requires, version


def test_the_worker_needs_the_protocol_of_its_own_version() -> None:
    """A worker relaunched as an instance's version then speaks that version's protocol,
    never a newer one the instance would refuse."""
    pinned = [r for r in requires("plyforge-worker") or [] if r.startswith("plyforge-protocol")]

    assert pinned == [f"plyforge-protocol=={version('plyforge-worker')}"]
    assert version("plyforge-protocol") == version("plyforge-worker")
