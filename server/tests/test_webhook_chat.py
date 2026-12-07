"""Discord and Slack messages, within what each accepts."""

from plyforge.models import WebhookFormat
from plyforge.webhooks import DISCORD_TITLE_LENGTH, Message, chat_message


def test_a_discord_title_is_cut_to_what_discord_accepts() -> None:
    """An untitled test is named by its refs, which may be 255 characters each."""
    title = "Test 1 (stub): " + "r" * 255 + " vs main created"
    cut = title[: DISCORD_TITLE_LENGTH - 1] + "…"

    body = chat_message(WebhookFormat.DISCORD, Message(title, "No games yet", "http://x/tests/1"))

    assert body == {
        "embeds": [{"title": cut, "description": "No games yet", "url": "http://x/tests/1"}]
    }
