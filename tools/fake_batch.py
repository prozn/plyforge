"""A Batch as the instance would lease it, for the worker's tests."""

from plyforge_protocol import Batch

SHA = "0" * 40


def batch(**settings: object) -> Batch:
    side = {
        "engine": "stub",
        "repo_url": "file:///stub.git",
        "ref": "main",
        "sha": SHA,
        "build_dir": "src",
        "compilers": [{"compiler": "gcc"}],
    }
    return Batch.model_validate(
        {
            "id": 1,
            "test_id": 1,
            "pair_start": 0,
            "pair_count": 4,
            "opening_seed": 7,
            "lane": {"threads": 2},
            "concurrency": 2,
            "dev_threads": 1,
            "base_threads": 1,
            "tc": "10+0.1",
            "dev": side,
            "base": side,
            "lease_seconds": 300,
            **settings,
        }
    )
