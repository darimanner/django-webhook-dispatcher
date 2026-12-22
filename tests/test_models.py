import base64
from collections.abc import Callable

import pytest
from django.db import IntegrityError

from webhooks.models import Endpoint, Event, generate_secret


def test_generate_secret_is_prefixed_base64_of_32_bytes() -> None:
    secret = generate_secret()

    assert secret.startswith("whsec_")
    assert len(base64.b64decode(secret.removeprefix("whsec_"), validate=True)) == 32


def test_generate_secret_differs_between_calls() -> None:
    assert generate_secret() != generate_secret()


def test_endpoint_gets_its_own_secret(make_endpoint: Callable[..., Endpoint]) -> None:
    assert make_endpoint().secret != make_endpoint().secret


def test_endpoint_str_hides_the_secret(make_endpoint: Callable[..., Endpoint]) -> None:
    endpoint = make_endpoint()

    assert endpoint.secret not in str(endpoint)


def test_endpoint_without_event_types_is_rejected(
    make_endpoint: Callable[..., Endpoint],
) -> None:
    with pytest.raises(IntegrityError, match="endpoint_event_types_not_empty"):
        make_endpoint(event_types=[])


def test_events_without_idempotency_key_do_not_collide(
    make_event: Callable[..., Event],
) -> None:
    make_event(idempotency_key=None)
    make_event(idempotency_key=None)

    assert Event.objects.count() == 2


def test_idempotency_key_is_unique(make_event: Callable[..., Event]) -> None:
    make_event(idempotency_key="k")

    with pytest.raises(IntegrityError, match="event_idempotency_key_unique"):
        make_event(idempotency_key="k")
