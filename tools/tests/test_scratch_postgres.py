"""Starting the tests' Postgres when Docker picks a host port that is in use."""

from typing import Self

import pytest
from docker.errors import APIError
from testcontainers.community.postgres import PostgresContainer

from scratch_postgres import START_ATTEMPTS, started

# As Docker words it, shortened.
IN_USE = "listen tcp4 0.0.0.0:33444: bind: address already in use"


class FakeDocker:
    """Hands out containers whose starts fail with `errors`, one each, then succeed."""

    def __init__(self, *errors: str) -> None:
        self.errors = list(errors)
        self.starts = 0
        self.stops = 0

    def new_container(self) -> PostgresContainer:
        docker = self

        class Container(PostgresContainer):
            def start(self) -> Self:
                docker.starts += 1
                if docker.errors:
                    raise APIError(docker.errors.pop(0))
                return self

            def stop(self, force: bool = True, delete_volume: bool = True) -> None:
                docker.stops += 1

        return Container("postgres:18")


def test_a_port_in_use_is_tried_again_on_another() -> None:
    docker = FakeDocker(IN_USE, IN_USE)

    started(docker.new_container)

    # The containers that never started are removed.
    assert (docker.starts, docker.stops) == (3, 2)


def test_it_gives_up_when_every_port_is_in_use() -> None:
    docker = FakeDocker(*[IN_USE] * (START_ATTEMPTS + 1))

    with pytest.raises(APIError, match="already in use"):
        started(docker.new_container)

    assert docker.starts == START_ATTEMPTS


def test_any_other_failure_shows_at_once() -> None:
    docker = FakeDocker("no such image")

    with pytest.raises(APIError, match="no such image"):
        started(docker.new_container)

    assert docker.starts == 1
