"""Standard Webhooks signing, checked against the specification's own example."""

from plyforge.webhooks import sign


def test_signs_as_the_standard_webhooks_example() -> None:
    """The example from the Standard Webhooks specification and its reference libraries."""
    signature = sign(
        "whsec_MfKQ9r8GKYqrTwjUPD8ILPZIo2LaLaSw",
        "msg_p5jXN8AQM9LWM0D4loKWxJek",
        1614265330,
        b'{"test": 2432232314}',
    )
    assert signature == "v1,g0hM9SsE+OTPJTGt/tmIKtSyZlE3uFJELVlNIOLJ1OE="
