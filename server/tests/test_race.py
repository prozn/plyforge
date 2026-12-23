"""`race`, which the tests of overlapping requests rely on, fails one that didn't overlap."""

from functools import partial

import pytest

from conftest import StartInstance, race
from plyforge.db import Database


async def test_a_race_whose_request_does_not_pause_where_expected_fails(
    start_instance: StartInstance, own_database: str
) -> None:
    async with start_instance(database=Database.connect(own_database)) as instance:
        await instance.create_first_admin()
        lock = "LOCK TABLE users IN ACCESS EXCLUSIVE MODE"
        me = partial(instance.client.get, "/api/v1/me")

        with pytest.raises(AssertionError, match="the request never paused"):
            await race(own_database, "SELECT 1", me, me, at="FROM users")
        with pytest.raises(AssertionError, match=r"paused at .*, not at 'INSERT INTO tests'"):
            await race(own_database, lock, me, me, at="INSERT INTO tests")
