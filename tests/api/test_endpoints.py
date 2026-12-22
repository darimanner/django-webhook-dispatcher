import base64
import json
import uuid
from collections.abc import Callable
from typing import Any

import pytest
from django.utils import timezone
from pytest_django import Settings
from rest_framework.test import APIClient

from webhooks.api.serializers import EndpointSerializer
from webhooks.models import Endpoint

LIST_URL = "/api/v1/endpoints/"
NEW_ENDPOINT = {"url": "https://example.com/hook", "event_types": ["order.created"]}


def detail_url(pk: object) -> str:
    return f"{LIST_URL}{pk}/"


def send(api: APIClient, method: str, url: str, body: Any) -> Any:
    # ensure_ascii keeps lone surrogates as escapes, the way a hostile client would send them.
    return getattr(api, method)(url, data=json.dumps(body), content_type="application/json")


@pytest.mark.parametrize(
    ("method", "url"),
    [
        ("get", LIST_URL),
        ("post", LIST_URL),
        ("get", detail_url(uuid.uuid4())),
        ("patch", detail_url(uuid.uuid4())),
        ("delete", detail_url(uuid.uuid4())),
    ],
)
def test_requests_without_a_token_get_401(method: str, url: str) -> None:
    response = getattr(APIClient(), method)(url)

    assert response.status_code == 401
    assert response["WWW-Authenticate"] == "Token"


def test_secret_is_returned_by_create_only(api: APIClient) -> None:
    created = send(api, "post", LIST_URL, NEW_ENDPOINT)

    assert created.status_code == 201
    endpoint = Endpoint.objects.get()
    assert created.data["secret"] == endpoint.secret
    for response in (
        api.get(detail_url(endpoint.pk)),
        api.get(LIST_URL),
        send(api, "patch", detail_url(endpoint.pk), {"is_active": False}),
    ):
        assert response.status_code == 200
        assert endpoint.secret not in response.content.decode()
        assert "secret" not in response.content.decode()


def test_client_cannot_choose_the_secret(api: APIClient) -> None:
    created = send(api, "post", LIST_URL, NEW_ENDPOINT | {"secret": "whsec_mine"})
    endpoint = Endpoint.objects.get()
    send(api, "patch", detail_url(endpoint.pk), {"secret": "whsec_mine"})

    endpoint.refresh_from_db()
    assert created.data["secret"] == endpoint.secret != "whsec_mine"


def test_patch_changes_the_endpoint(api: APIClient, make_endpoint: Callable[..., Endpoint]) -> None:
    endpoint = make_endpoint()

    response = send(
        api,
        "patch",
        detail_url(endpoint.pk),
        {"is_active": False, "event_types": ["order.paid"]},
    )

    assert response.status_code == 200
    endpoint.refresh_from_db()
    assert not endpoint.is_active
    assert endpoint.event_types == ["order.paid"]


def test_patch_does_not_undo_a_concurrent_switch_off(
    make_endpoint: Callable[..., Endpoint],
) -> None:
    stale = make_endpoint()
    last_update = stale.updated_at
    Endpoint.objects.update(is_active=False)
    serializer = EndpointSerializer(stale, data={"description": "Orders"}, partial=True)
    serializer.is_valid(raise_exception=True)

    serializer.save()

    stored = Endpoint.objects.get()
    assert stored.description == "Orders"
    assert not stored.is_active
    assert stored.updated_at > last_update


@pytest.mark.parametrize("method", ["put", "delete"])
def test_endpoints_cannot_be_replaced_or_deleted(
    api: APIClient, make_endpoint: Callable[..., Endpoint], method: str
) -> None:
    endpoint = make_endpoint()

    assert send(api, method, detail_url(endpoint.pk), NEW_ENDPOINT).status_code == 405
    assert Endpoint.objects.filter(pk=endpoint.pk).exists()


def test_unknown_endpoint_is_404(api: APIClient) -> None:
    assert api.get(detail_url(uuid.uuid4())).status_code == 404
    assert api.get(detail_url("not-a-uuid")).status_code == 404


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("event_types", []),
        ("event_types", [""]),
        ("event_types", ["order.created", "order.created"]),
        ("event_types", None),
        ("event_types", "order.created"),
        ("event_types", ["x" * 101]),
        ("event_types", ["a\x00b"]),
        ("event_types", ["a\ud800b"]),
        ("event_types", ["order created"]),
        ("event_types", ["order.*"]),
        ("event_types", ["order,paid"]),
        ("event_types", ["\u00f6rder.created"]),
        ("url", ""),
        ("url", "http://example.com/hook"),
        ("url", "https://user:password@example.com/hook"),
        ("url", "https://example.com/" + "x" * 2048),
        ("url", "https://example.com/a\x00b"),
        ("url", "https://example.com/a\ud800b"),
        ("description", "a\x00b"),
        ("description", "a\ud800b"),
    ],
)
def test_invalid_field_is_rejected_on_create_and_patch(
    api: APIClient, make_endpoint: Callable[..., Endpoint], field: str, value: object
) -> None:
    created = send(api, "post", LIST_URL, NEW_ENDPOINT | {field: value})

    assert created.status_code == 400
    assert field in created.data

    patched = send(api, "patch", detail_url(make_endpoint().pk), {field: value})

    assert patched.status_code == 400
    assert field in patched.data


def test_trusted_host_may_use_http(api: APIClient, settings: Settings) -> None:
    settings.WEBHOOKS_TRUSTED_HOSTS = ["web"]

    response = send(api, "post", LIST_URL, NEW_ENDPOINT | {"url": "http://web:8000/hook"})

    assert response.status_code == 201


def test_too_deeply_nested_body_is_rejected(api: APIClient) -> None:
    body = '{"event_types": ' + "[" * 100_000 + "]" * 100_000 + "}"

    response = api.post(LIST_URL, data=body, content_type="application/json")

    assert response.status_code == 400


@pytest.mark.parametrize("position", ["garbage", "a\x00b", "2026-13-45"])
def test_forged_cursor_is_404(api: APIClient, position: str) -> None:
    cursor = base64.b64encode(f"p={position}".encode()).decode()

    assert api.get(LIST_URL, {"cursor": cursor}).status_code == 404


def test_list_is_cursor_paginated_newest_first_with_a_stable_order(
    api: APIClient, make_endpoint: Callable[..., Endpoint]
) -> None:
    for _ in range(60):
        make_endpoint()
    # Equal timestamps: only a tie-breaker keeps the pages apart.
    Endpoint.objects.update(created_at=timezone.now())

    first = api.get(LIST_URL)
    second = api.get(first.data["next"])

    assert len(first.data["results"]) == 50
    assert second.data["next"] is None
    ids = [item["id"] for item in first.data["results"] + second.data["results"]]
    assert ids == sorted(str(pk) for pk in Endpoint.objects.values_list("pk", flat=True))[::-1]
