"""An Engine's datagen settings: the command template and extra arguments its workers
run its own datagen with, and the Build profile its Datagen runs build by default."""

import re
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest
from pydantic import TypeAdapter, ValidationError
from stub_engine import DATAGEN_ARGS, DATAGEN_COMMAND

from plyforge_protocol import DatagenArguments, DatagenCommand

if TYPE_CHECKING:
    from stub_engine import StubEngineRepo

    from conftest import Instance

ENGINE = "/api/v1/engines/stub"


async def test_an_engine_gains_datagen_settings(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.create_first_admin()
    registered = await instance.register_engine(stub_engine.url)
    await instance.client.post(f"{ENGINE}/profiles", json={"name": "datagen", "build_dir": "src"})

    saved = await instance.client.patch(
        ENGINE,
        json={
            "datagen_command": DATAGEN_COMMAND,
            "datagen_extra_args": DATAGEN_ARGS,
            "datagen_build_profile": "datagen",
        },
    )

    fields = ("datagen_command", "datagen_extra_args", "datagen_build_profile")
    assert [registered[field] for field in fields] == [None, "", None]
    assert saved.status_code == HTTPStatus.OK, saved.text
    engine = (await instance.client.get(ENGINE)).json()
    assert [engine[field] for field in fields] == [DATAGEN_COMMAND, DATAGEN_ARGS, "datagen"]
    entry = (await instance.client.get("/api/v1/audit")).json()["items"][0]
    assert entry["action"] == "engine.edited"
    assert entry["details"] == {
        "datagen_command": {"from": None, "to": DATAGEN_COMMAND},
        "datagen_extra_args": {"from": "", "to": DATAGEN_ARGS},
        "datagen_build_profile": {"from": None, "to": "datagen"},
    }

    # Null takes a setting away again; one left out stays.
    cleared = await instance.client.patch(
        ENGINE, json={"datagen_command": None, "datagen_build_profile": None}
    )
    assert [cleared.json()[field] for field in fields] == [None, DATAGEN_ARGS, None]


async def test_a_datagen_command_no_worker_could_run_is_refused(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    """One case stands for every bad command and argument; the unit tests below go through
    the reasons."""
    await instance.create_first_admin()
    await instance.register_engine(stub_engine.url)

    refused = await instance.client.patch(ENGINE, json={"datagen_command": "{exe} datagen"})

    assert refused.status_code == HTTPStatus.UNPROCESSABLE_CONTENT
    (error,) = refused.json()["errors"]
    assert (error["loc"], error["type"]) == (["body", "datagen_command"], "value_error")


@pytest.mark.parametrize(
    ("command", "reason"),
    [
        ("{exe} datagen {games} {out} {extra}", "must use {seed}"),
        ("sh -c {exe} {games} {out} {seed} {extra}", "must start with {exe}"),
        ("{exe} {games} {out} {seed} {extra} {book}", "{book} is not a placeholder"),
        ("{exe} {games} {out} {seed} --options={extra}", "must be a word of its own"),
        ("{exe} {games} {out} {seed} {extra} 'open", "never ends"),
        ("{exe} {games} {out}\n{seed} {extra}", "one line"),
    ],
)
def test_a_datagen_command_must_say_how_to_play_a_chunk(command: str, reason: str) -> None:
    with pytest.raises(ValidationError, match=re.escape(reason)):
        TypeAdapter(DatagenCommand).validate_python(command)


def test_datagen_arguments_must_split_into_words() -> None:
    with pytest.raises(ValidationError, match="never ends"):
        TypeAdapter(DatagenArguments).validate_python("--name 'open")


async def test_the_datagen_build_profile_is_one_the_engine_has_and_stays(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.create_first_admin()
    await instance.register_engine(stub_engine.url)

    unknown = await instance.client.patch(ENGINE, json={"datagen_build_profile": "nope"})
    await instance.client.post(f"{ENGINE}/profiles", json={"name": "old", "build_dir": "src"})
    await instance.client.patch(ENGINE, json={"datagen_build_profile": "old"})
    renamed = await instance.client.patch(f"{ENGINE}/profiles/old", json={"name": "new"})
    deleted = await instance.client.delete(f"{ENGINE}/profiles/new")

    assert unknown.status_code == HTTPStatus.UNPROCESSABLE_CONTENT
    assert unknown.json()["errors"][0]["loc"] == ["body", "datagen_build_profile"]
    assert renamed.json()["datagen_build_profile"] == "new"
    assert deleted.status_code == HTTPStatus.CONFLICT
    assert deleted.json()["type"] == "build-profile-in-use"
