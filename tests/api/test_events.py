import json
import uuid
from collections.abc import Callable
from typing import Any

import pytest
from kombu.exceptions import OperationalError
from rest_framework.test import APIClient

from config import celery_app
from webhooks.models import Delivery, Endpoint, Event

LIST_URL = "/api/v1/events/"
NEW_EVENT = {"type": "order.created", "payload": {"order": 1}}


def detail_url(pk: object) -> str:
    return f"{LIST_URL}{pk}/"


def post(api: APIClient, body: Any, **headers: str) -> Any:
    raw = body if isinstance(body, str) else json.dumps(body)
    return api.post(LIST_URL, data=raw, content_type="application/json", headers=headers)


def nested(depth: int) -> Any:
    value: Any = 1
    for _ in range(depth):
        value = [value]
    return value


@pytest.mark.parametrize(("method", "url"), [("post", LIST_URL), ("get", detail_url(uuid.uuid4()))])
def test_requests_without_a_token_get_401(method: str, url: str) -> None:
    assert getattr(APIClient(), method)(url).status_code == 401


def test_event_is_created_then_retrieved(
    api: APIClient, make_endpoint: Callable[..., Endpoint]
) -> None:
    make_endpoint()

    created = post(api, NEW_EVENT)

    assert created.status_code == 201
    event = Event.objects.get()
    assert event.deliveries.count() == 1
    assert created.data["id"] == str(event.pk)
    assert created.data["type"] == "order.created"
    assert created.data["payload"] == {"order": 1}
    assert api.get(detail_url(event.pk)).data == created.data


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("error", [OperationalError("no broker"), RuntimeError("unexpected")])
def test_event_is_accepted_when_publishing_fails(
    api: APIClient,
    make_endpoint: Callable[..., Endpoint],
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
) -> None:
    make_endpoint()

    def fail(name: str, args: list[str]) -> None:
        raise error

    monkeypatch.setattr(celery_app, "send_task", fail)

    assert post(api, NEW_EVENT).status_code == 201
    delivery = Delivery.objects.get()
    assert delivery.status == Delivery.Status.PENDING
    assert delivery.attempt_count == 0


def test_events_have_no_list_update_or_delete(
    api: APIClient, make_event: Callable[..., Event]
) -> None:
    url = detail_url(make_event().pk)

    assert api.get(LIST_URL).status_code == 405
    assert api.patch(url).status_code == 405
    assert api.delete(url).status_code == 405


def test_every_allowed_character_works_in_a_type_name(api: APIClient) -> None:
    name = "Order.created_v2-EU"
    endpoint = {"url": "https://example.com/hook", "event_types": [name]}
    assert api.post("/api/v1/endpoints/", endpoint, format="json").status_code == 201

    assert post(api, {"type": name, "payload": {}}).status_code == 201
    assert Delivery.objects.count() == 1


def test_repeated_key_returns_200_and_other_content_409(api: APIClient) -> None:
    first = post(api, NEW_EVENT, **{"Idempotency-Key": "order-1"})
    repeat = post(api, NEW_EVENT, **{"Idempotency-Key": "order-1"})
    conflict = post(api, NEW_EVENT | {"payload": {"order": 2}}, **{"Idempotency-Key": "order-1"})

    assert [first.status_code, repeat.status_code, conflict.status_code] == [201, 200, 409]
    assert repeat.data == first.data
    assert "Idempotency-Key" in conflict.data["detail"]
    assert Event.objects.get().idempotency_key == "order-1"


@pytest.mark.parametrize("key", ["", "x" * 256, "a\x00b"])
def test_unusable_idempotency_key_is_400(api: APIClient, key: str) -> None:
    response = post(api, NEW_EVENT, **{"Idempotency-Key": key})

    assert response.status_code == 400
    assert "Idempotency-Key" in response.data
    assert not Event.objects.exists()


def test_idempotency_key_of_255_characters_is_accepted(api: APIClient) -> None:
    assert post(api, NEW_EVENT, **{"Idempotency-Key": "x" * 255}).status_code == 201


@pytest.mark.parametrize("filler", ["x", "\u00e9"])
@pytest.mark.parametrize(("size", "status"), [(262_144, 201), (262_145, 400)])
def test_payload_limit_counts_compact_utf8_bytes(
    api: APIClient, filler: str, size: int, status: int
) -> None:
    room = size - len('{"a":""}')
    width = len(filler.encode())
    value = filler * (room // width) + "x" * (room % width)

    # The request itself is larger: escaped and spaced.
    response = post(api, {"type": "order.created", "payload": {"a": value}})

    assert response.status_code == status


@pytest.mark.parametrize(
    "body",
    [
        {"type": "order.created"},
        {"type": "order.created", "payload": None},
        {"type": "order.created", "payload": [1]},
        {"type": "order.created", "payload": "text"},
        {"type": "order.created", "payload": 1},
        {"payload": {}},
        {"type": "", "payload": {}},
        {"type": None, "payload": {}},
        {"type": "x" * 101, "payload": {}},
        {"type": "a\x00b", "payload": {}},
        {"type": "a\ud800b", "payload": {}},
        {"type": "order created", "payload": {}},
        {"type": "order.*", "payload": {}},
        {"type": "\u00f6rder.created", "payload": {}},
        {"type": "order.created", "payload": {"a": "x\x00y"}},
        {"type": "order.created", "payload": {"x\x00y": 1}},
        {"type": "order.created", "payload": {"a": [{"b": "\x00"}]}},
        {"type": "order.created", "payload": {"a": "\ud800"}},
        {"type": "order.created", "payload": {"\udfff": 1}},
        '{"type": "order.created", "payload": {"a": 1e400}}',
        '{"type": "order.created", "payload": {"a": NaN}}',
        {"type": "order.created", "payload": {"a": nested(100)}},
        '{"type": "order.created", "payload": {"a": ' + "[" * 100_000 + "]" * 100_000 + "}}",
        "[]",
        "not json",
    ],
    ids=lambda body: repr(body)[:60],
)
def test_input_that_cannot_be_stored_is_400(api: APIClient, body: object) -> None:
    response = post(api, body)

    assert response.status_code == 400
    assert not Event.objects.exists()


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"a": nested(99)},
        {"a": "\\u0000 as six characters, not NUL", "emoji": "\U0001f600"},
        {"a": 1e308, "b": None, "c": [True, 1.5]},
    ],
)
def test_unusual_but_storable_payload_is_accepted(api: APIClient, payload: dict[str, Any]) -> None:
    created = post(api, {"type": "order.created", "payload": payload})

    assert created.status_code == 201
    assert api.get(detail_url(created.data["id"])).status_code == 200
