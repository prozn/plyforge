"""Conventions every HTTP route shares: CSRF, problem details, paging, health."""

from http import HTTPStatus
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from conftest import Instance


async def test_an_unsafe_cookie_request_without_the_csrf_header_is_refused(
    instance: Instance,
) -> None:
    await instance.create_first_admin()
    request = instance.client.build_request("POST", "/auth/sign-out")
    del request.headers["X-Plyforge-CSRF"]

    response = await instance.client.send(request)

    assert response.status_code == HTTPStatus.FORBIDDEN
    assert response.json()["type"] == "csrf-header-missing"
    assert (await instance.client.get("/api/v1/me")).status_code == HTTPStatus.OK


async def test_sign_in_needs_the_csrf_header_too(instance: Instance) -> None:
    request = instance.client.build_request(
        "POST", "/auth/sign-in", json={"username": "ada", "password": "correct horse"}
    )
    del request.headers["X-Plyforge-CSRF"]

    assert (await instance.client.send(request)).status_code == HTTPStatus.FORBIDDEN


async def test_bearer_requests_skip_the_csrf_check(instance: Instance) -> None:
    request = instance.client.build_request(
        "POST", "/auth/sign-out", headers={"Authorization": "Bearer plf_example"}
    )
    del request.headers["X-Plyforge-CSRF"]

    assert (await instance.client.send(request)).status_code == HTTPStatus.NO_CONTENT


async def test_safe_requests_need_no_csrf_header(instance: Instance) -> None:
    await instance.create_first_admin()
    request = instance.client.build_request("GET", "/api/v1/me")
    del request.headers["X-Plyforge-CSRF"]

    assert (await instance.client.send(request)).status_code == HTTPStatus.OK


async def test_signed_out_requests_get_a_401_problem(instance: Instance) -> None:
    response = await instance.client.get("/api/v1/me")

    assert response.status_code == HTTPStatus.UNAUTHORIZED
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json() == {
        "type": "unauthenticated",
        "title": "Unauthorized",
        "status": 401,
        "detail": "Sign in to continue.",
    }


async def test_unknown_routes_get_a_404_problem(instance: Instance) -> None:
    await instance.create_first_admin()
    response = await instance.client.get("/api/v1/nothing-here")

    assert response.status_code == HTTPStatus.NOT_FOUND
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json() == {"type": "about:blank", "title": "Not Found", "status": 404}


async def test_invalid_requests_list_their_errors(instance: Instance) -> None:
    response = await instance.client.post(
        "/auth/setup", json={"token": "x", "username": "ada", "password": "short"}
    )

    assert response.status_code == HTTPStatus.UNPROCESSABLE_CONTENT
    body = response.json()
    assert body["type"] == "validation-error"
    assert [error["loc"] for error in body["errors"]] == [["body", "password"]]


async def test_lists_are_paged_with_limit_offset_and_total(instance: Instance) -> None:
    await instance.create_first_admin(username="ada")

    first = await instance.client.get("/api/v1/users", params={"limit": 1, "offset": 0})
    past_the_end = await instance.client.get("/api/v1/users", params={"offset": 5})

    assert first.json() == {
        "items": [
            {"username": "ada", "role": "admin", "status": "active", "datagen_permission": False}
        ],
        "total": 1,
        "limit": 1,
        "offset": 0,
    }
    assert past_the_end.json() == {"items": [], "total": 1, "limit": 50, "offset": 5}


async def test_a_page_holds_at_most_200_items(instance: Instance) -> None:
    await instance.create_first_admin()

    response = await instance.client.get("/api/v1/users", params={"limit": 201})

    assert response.status_code == HTTPStatus.UNPROCESSABLE_CONTENT
    assert response.json()["errors"][0]["loc"] == ["query", "limit"]


async def test_health_check_answers_without_signing_in(instance: Instance) -> None:
    response = await instance.client.get("/healthz", headers={"Cookie": ""})

    assert response.status_code == HTTPStatus.OK
    assert response.json() == {"status": "ok"}


async def test_the_schema_and_docs_are_served(instance: Instance) -> None:
    await instance.create_first_admin()
    schema = await instance.client.get("/api/v1/openapi.json")
    docs = await instance.client.get("/api/docs")

    assert schema.status_code == HTTPStatus.OK
    assert schema.json()["paths"]["/api/v1/me"]["get"]["operationId"] == "get_me"
    assert docs.status_code == HTTPStatus.OK


async def test_a_bearer_request_is_never_signed_in_by_the_cookie(instance: Instance) -> None:
    """Bearer requests skip the CSRF check, so the cookie must not count for them."""
    await instance.create_first_admin()

    response = await instance.client.get(
        "/api/v1/me", headers={"Authorization": "Bearer plf_not_a_token"}
    )

    assert response.status_code == HTTPStatus.UNAUTHORIZED
