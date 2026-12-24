"""GitHub sign-in: the instance setting, joining with GitHub, signing in with it, and
linking and unlinking it. GitHub is the fake OAuth provider in `tools/fake_github.py`."""

from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING

import httpx2

from conftest import PASSWORD

if TYPE_CHECKING:
    from conftest import Instance


async def test_an_admin_turns_on_github_sign_in_with_the_callback_at_the_public_url(
    instance: Instance,
) -> None:
    await instance.create_first_admin()
    before = await instance.client.get("/auth/registration")

    await instance.enable_github()

    settings = await instance.client.get("/api/v1/instance/settings")
    # Its Training data cap comes from the free space on the disk.
    assert settings.json() | {"training_data_cap_mb": 0} == {
        "public_view": False,
        "allow_search_engines": False,
        "open_registration": False,
        "github_sign_in": True,
        "github_client_id": "Iv1.fakeclient",
        "github_client_secret_set": True,
        "github_callback_url": "http://plyforge.test/auth/github/callback",
        "max_book_mb": 512,
        "max_network_mb": 512,
        "pgn_retention_days": None,
        "pgn_max_mb": None,
        "training_data_retention_days": None,
        "training_data_max_mb": None,
        "training_data_cap_mb": 0,
    }
    assert before.json() == {"open": False, "github": False}
    assert (await instance.client.get("/auth/registration")).json() == {
        "open": False,
        "github": True,
    }


async def test_an_unlinked_github_sign_in_registers_a_pending_account(
    instance: Instance,
) -> None:
    await instance.create_first_admin()
    await instance.enable_github()
    await instance.open_registration()
    browser = await instance.browser()

    landed = await instance.github_sign_in(browser, "octocat")
    identity = await browser.get("/auth/github/identity")
    joined = await browser.post("/auth/register", json={"username": "octo", "github": True})

    assert landed == "/register?github=1"
    assert identity.json() == {"login": "octocat"}
    assert joined.status_code == HTTPStatus.CREATED, joined.text
    assert (await browser.get("/api/v1/me")).json() == {
        "username": "octo",
        "role": "member",
        "status": "pending",
        "datagen_permission": False,
    }
    methods = await browser.get("/api/v1/me/sign-in-methods")
    assert methods.json() == {"password": False, "github": "octocat"}


async def test_a_linked_github_account_signs_in(instance: Instance) -> None:
    await instance.create_first_admin()
    await instance.enable_github()
    token = await instance.invite("approver")
    browser = await instance.browser()
    await instance.github_sign_in(browser, "octocat", invite=token)
    await browser.post("/auth/register", json={"username": "octo", "github": True, "invite": token})

    elsewhere = await instance.browser()
    landed = await instance.github_sign_in(elsewhere, "octocat")

    assert landed == "/"
    assert (await elsewhere.get("/api/v1/me")).json() == {
        "username": "octo",
        "role": "approver",
        "status": "active",
        "datagen_permission": False,
    }


async def _start(browser: httpx2.AsyncClient, **params: str) -> str:
    """Start signing in with GitHub; returns GitHub's authorize page."""
    start = await browser.get("/auth/github/start", params=params)
    assert start.status_code == HTTPStatus.SEE_OTHER, start.text
    return start.headers["location"]


async def _landed(browser: httpx2.AsyncClient, callback: str) -> str:
    response = await browser.get(callback)
    assert response.status_code == HTTPStatus.SEE_OTHER, response.text
    return response.headers["location"]


async def _join_with_github(instance: Instance, username: str, login: str) -> httpx2.AsyncClient:
    """A browser signed in as `username`, who joined by an Invite with GitHub as `login`."""
    token = await instance.invite()
    browser = await instance.browser()
    await instance.github_sign_in(browser, login, invite=token)
    joined = await browser.post(
        "/auth/register", json={"username": username, "github": True, "invite": token}
    )
    assert joined.status_code == HTTPStatus.CREATED, joined.text
    return browser


async def test_an_invite_offers_github_and_skips_approval(instance: Instance) -> None:
    await instance.create_first_admin()
    await instance.enable_github()
    token = await instance.invite("approver")
    browser = await instance.browser()

    landed = await instance.github_sign_in(browser, "octocat", invite=token)
    joined = await browser.post(
        "/auth/register", json={"username": "octo", "github": True, "invite": token}
    )

    assert landed == f"/register?github=1&invite={token}"
    assert joined.json() == {
        "username": "octo",
        "role": "approver",
        "status": "active",
        "datagen_permission": False,
    }
    assert (await browser.get(f"/auth/invites/{token}")).status_code == HTTPStatus.NOT_FOUND


async def test_an_unlinked_github_sign_in_cant_register_while_registration_is_closed(
    instance: Instance,
) -> None:
    await instance.create_first_admin()
    await instance.enable_github()
    browser = await instance.browser()

    await instance.github_sign_in(browser, "octocat")
    joined = await browser.post("/auth/register", json={"username": "octo", "github": True})

    assert joined.status_code == HTTPStatus.FORBIDDEN
    assert joined.json()["type"] == "registration-closed"


async def test_registering_with_github_needs_a_recent_github_sign_in(
    instance: Instance,
) -> None:
    await instance.create_first_admin()
    await instance.enable_github()
    await instance.open_registration()
    browser = await instance.browser()
    never = await (await instance.browser()).post(
        "/auth/register", json={"username": "octo", "github": True}
    )

    await instance.github_sign_in(browser, "octocat")
    instance.clock.advance(timedelta(minutes=11))
    late = await browser.post("/auth/register", json={"username": "octo", "github": True})

    assert never.status_code == late.status_code == HTTPStatus.BAD_REQUEST
    assert never.json()["type"] == late.json()["type"] == "github-identity-missing"


async def test_registering_needs_a_password_or_github(instance: Instance) -> None:
    await instance.create_first_admin()
    await instance.open_registration()
    browser = await instance.browser()

    neither = await browser.post("/auth/register", json={"username": "octo"})
    both = await browser.post(
        "/auth/register", json={"username": "octo", "password": PASSWORD, "github": True}
    )

    assert neither.status_code == both.status_code == HTTPStatus.UNPROCESSABLE_CONTENT


async def test_cancelling_at_github_signs_nobody_in(instance: Instance) -> None:
    await instance.create_first_admin()
    await instance.enable_github()
    browser = await instance.browser()

    landed = await _landed(browser, instance.github.deny(await _start(browser)))

    assert landed == "/sign-in?github_error=github-denied"
    assert (await browser.get("/api/v1/me")).status_code == HTTPStatus.UNAUTHORIZED


async def test_a_callback_started_in_another_browser_is_refused(instance: Instance) -> None:
    """Someone can't sign a victim in as themselves by sending them their callback link."""
    await instance.create_first_admin()
    await instance.enable_github()
    await _join_with_github(instance, "mallory", "mallory-gh")
    attacker = await instance.browser()
    victim = await instance.browser()

    callback = instance.github.authorize(await _start(attacker), "mallory-gh")
    landed = await _landed(victim, callback)

    assert landed == "/sign-in?github_error=github-state-invalid"
    assert (await victim.get("/api/v1/me")).status_code == HTTPStatus.UNAUTHORIZED


async def test_a_callback_with_a_garbled_state_is_refused(instance: Instance) -> None:
    await instance.create_first_admin()
    await instance.enable_github()
    browser = await instance.browser()
    await _start(browser)

    landed = await _landed(browser, "/auth/github/callback?code=abc&state=%C3%A9t%C3%A9")

    assert landed == "/sign-in?github_error=github-state-invalid"


async def test_a_stolen_code_cant_sign_in_another_browser(instance: Instance) -> None:
    """PKCE binds GitHub's code to the browser that started the sign-in, so a code that
    leaks from the victim's callback is useless in a sign-in the attacker started."""
    await instance.create_first_admin()
    await instance.enable_github()
    await _join_with_github(instance, "octo", "octocat")
    victim = await instance.browser()
    attacker = await instance.browser()
    stolen = httpx2.URL(instance.github.authorize(await _start(victim), "octocat"))
    own = httpx2.URL(instance.github.authorize(await _start(attacker), "mallory"))

    landed = await _landed(attacker, str(own.copy_set_param("code", stolen.params["code"])))

    assert landed == "/sign-in?github_error=github-failed"
    assert (await attacker.get("/api/v1/me")).status_code == HTTPStatus.UNAUTHORIZED


async def test_a_callback_with_a_disguised_code_still_checks_the_state(
    instance: Instance,
) -> None:
    """`%63ode` decodes to `code`, so the state check must not depend on how the
    callback's query is spelt."""
    await instance.create_first_admin()
    await instance.enable_github()
    browser = await instance.browser()
    await _start(browser)

    landed = await _landed(browser, "/auth/github/callback?%63ode=abc&state=forged")

    assert landed == "/sign-in?github_error=github-state-invalid"


async def test_cancelling_at_github_keeps_the_invite(instance: Instance) -> None:
    await instance.create_first_admin()
    await instance.enable_github()
    token = await instance.invite()
    browser = await instance.browser()

    landed = await _landed(browser, instance.github.deny(await _start(browser, invite=token)))

    assert landed == f"/register?invite={token}&github_error=github-denied"


async def test_a_callback_works_once(instance: Instance) -> None:
    await instance.create_first_admin()
    await instance.enable_github()
    await _join_with_github(instance, "octo", "octocat")
    browser = await instance.browser()
    callback = instance.github.authorize(await _start(browser), "octocat")
    await _landed(browser, callback)
    await browser.post("/auth/sign-out")

    again = await _landed(browser, callback)

    assert again == "/sign-in?github_error=github-state-invalid"
    assert (await browser.get("/api/v1/me")).status_code == HTTPStatus.UNAUTHORIZED


async def test_a_wrong_client_secret_fails_the_sign_in(instance: Instance) -> None:
    await instance.create_first_admin()
    await instance.enable_github()
    await instance.client.patch(
        "/api/v1/instance/settings", json={"github_client_secret": "not-the-secret"}
    )
    browser = await instance.browser()

    landed = await instance.github_sign_in(browser, "octocat")

    assert landed == "/sign-in?github_error=github-failed"


async def test_github_sign_in_needs_an_oauth_app(instance: Instance) -> None:
    await instance.create_first_admin()

    turned_on = await instance.client.patch(
        "/api/v1/instance/settings", json={"github_sign_in": True}
    )

    assert turned_on.status_code == HTTPStatus.UNPROCESSABLE_CONTENT
    assert turned_on.json()["type"] == "github-app-missing"


async def test_turning_github_sign_in_off_stops_github_sign_ins(instance: Instance) -> None:
    await instance.create_first_admin()
    await instance.enable_github()
    await _join_with_github(instance, "octo", "octocat")
    browser = await instance.browser()
    authorize = await _start(browser)

    await instance.client.patch("/api/v1/instance/settings", json={"github_sign_in": False})
    midway = await _landed(browser, instance.github.authorize(authorize, "octocat"))
    start = await browser.get("/auth/github/start")

    assert midway == "/sign-in?github_error=github-disabled"
    assert start.headers["location"] == "/sign-in?github_error=github-disabled"
    assert (await browser.get("/api/v1/me")).status_code == HTTPStatus.UNAUTHORIZED


async def test_a_deactivated_account_cant_sign_in_with_github(instance: Instance) -> None:
    await instance.create_first_admin()
    await instance.enable_github()
    await _join_with_github(instance, "octo", "octocat")
    await instance.client.patch("/api/v1/users/octo", json={"status": "deactivated"})
    browser = await instance.browser()

    landed = await instance.github_sign_in(browser, "octocat")

    assert landed == "/sign-in?github_error=account-deactivated"
    assert (await browser.get("/api/v1/me")).status_code == HTTPStatus.UNAUTHORIZED


async def test_a_renamed_github_account_still_signs_in(instance: Instance) -> None:
    await instance.create_first_admin()
    await instance.enable_github()
    await _join_with_github(instance, "octo", "octocat")
    instance.github.rename("octocat", "octodog")
    browser = await instance.browser()

    landed = await instance.github_sign_in(browser, "octodog")

    assert landed == "/"
    methods = await browser.get("/api/v1/me/sign-in-methods")
    assert methods.json() == {"password": False, "github": "octodog"}


async def test_a_member_links_github_and_signs_in_with_it(instance: Instance) -> None:
    await instance.create_first_admin()
    await instance.enable_github()
    grace = await instance.join("grace")

    landed = await instance.github_link(grace, "gracehopper")
    elsewhere = await instance.browser()
    signed_in = await instance.github_sign_in(elsewhere, "gracehopper")

    assert landed == "/account"
    assert (await grace.get("/api/v1/me/sign-in-methods")).json() == {
        "password": True,
        "github": "gracehopper",
    }
    assert signed_in == "/"
    assert (await elsewhere.get("/api/v1/me")).json()["username"] == "grace"


async def test_a_github_account_links_to_one_account(instance: Instance) -> None:
    await instance.create_first_admin()
    await instance.enable_github()
    await _join_with_github(instance, "octo", "octocat")
    grace = await instance.join("grace")

    landed = await instance.github_link(grace, "octocat")

    assert landed == "/account?github_error=github-linked-elsewhere"
    methods = await grace.get("/api/v1/me/sign-in-methods")
    assert methods.json() == {"password": True, "github": None}


async def test_linking_another_github_account_needs_an_unlink_first(instance: Instance) -> None:
    await instance.create_first_admin()
    await instance.enable_github()
    grace = await instance.join("grace")
    await instance.github_link(grace, "gracehopper")

    landed = await instance.github_link(grace, "grace-alt")

    assert landed == "/account?github_error=github-already-linked"


async def test_linking_needs_a_signed_in_account(instance: Instance) -> None:
    await instance.create_first_admin()
    await instance.enable_github()
    browser = await instance.browser()

    start = await browser.post("/auth/github/link")

    assert start.status_code == HTTPStatus.UNAUTHORIZED


async def test_another_site_cant_start_linking(instance: Instance) -> None:
    """Linking starts with an unsafe request, so a cross-site page can't link someone's
    GitHub account behind their back; a sign-in a page starts never links."""
    await instance.create_first_admin()
    await instance.enable_github()
    grace = await instance.join("grace")

    forged = await grace.post("/auth/github/link", headers={"X-Plyforge-CSRF": ""})
    landed = await instance.github_sign_in(grace, "gracehopper", link="true")

    assert forged.status_code == HTTPStatus.FORBIDDEN
    assert forged.json()["type"] == "csrf-header-missing"
    assert landed == "/register?github=1"
    methods = await grace.get("/api/v1/me/sign-in-methods")
    assert methods.json() == {"password": True, "github": None}


async def test_a_link_finishes_only_for_the_account_that_started_it(
    instance: Instance,
) -> None:
    await instance.create_first_admin()
    await instance.enable_github()
    await instance.join("hopper")
    browser = await instance.join("grace")
    start = await browser.post("/auth/github/link")

    await browser.post("/auth/sign-out")
    await browser.post("/auth/sign-in", json={"username": "hopper", "password": PASSWORD})
    landed = await _landed(browser, instance.github.authorize(start.json()["url"], "gracehopper"))

    assert landed == "/account?github_error=github-state-invalid"
    methods = await browser.get("/api/v1/me/sign-in-methods")
    assert methods.json() == {"password": True, "github": None}


async def test_a_member_unlinks_github_and_signs_in_with_their_password(
    instance: Instance,
) -> None:
    await instance.create_first_admin()
    await instance.enable_github()
    grace = await instance.join("grace")
    await instance.github_link(grace, "gracehopper")

    unlinked = await grace.delete("/auth/github")
    elsewhere = await instance.browser()
    landed = await instance.github_sign_in(elsewhere, "gracehopper")

    assert unlinked.status_code == HTTPStatus.NO_CONTENT
    assert (await grace.get("/api/v1/me/sign-in-methods")).json() == {
        "password": True,
        "github": None,
    }
    assert landed == "/register?github=1"
    assert (await elsewhere.get("/api/v1/me")).status_code == HTTPStatus.UNAUTHORIZED


async def test_github_cant_be_unlinked_from_an_account_without_a_password(
    instance: Instance,
) -> None:
    await instance.create_first_admin()
    await instance.enable_github()
    octo = await _join_with_github(instance, "octo", "octocat")

    unlinked = await octo.delete("/auth/github")

    assert unlinked.status_code == HTTPStatus.CONFLICT
    assert unlinked.json()["type"] == "last-sign-in-method"
    methods = await octo.get("/api/v1/me/sign-in-methods")
    assert methods.json() == {"password": False, "github": "octocat"}


async def test_a_github_only_account_cant_sign_in_with_a_password(instance: Instance) -> None:
    await instance.create_first_admin()
    await instance.enable_github()
    await _join_with_github(instance, "octo", "octocat")
    browser = await instance.browser()

    signed_in = await browser.post("/auth/sign-in", json={"username": "octo", "password": ""})

    assert signed_in.status_code == HTTPStatus.UNAUTHORIZED
