import base64
from collections.abc import Callable

import pytest
from django.db import IntegrityError
from django.db.models import ProtectedError
from django.utils import timezone

from webhooks.models import Delivery, DeliveryAttempt, Endpoint, Event, generate_secret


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


def test_endpoint_accepts_an_internal_host_without_a_dot(
    make_endpoint: Callable[..., Endpoint],
) -> None:
    make_endpoint(url="http://web:8000/hook").full_clean()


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


def test_new_delivery_is_pending_with_eight_attempts(
    make_delivery: Callable[..., Delivery],
) -> None:
    delivery = make_delivery()

    assert delivery.status == Delivery.Status.PENDING
    assert delivery.attempt_count == 0
    assert delivery.max_attempts == 8


def test_event_is_delivered_to_an_endpoint_once(
    make_delivery: Callable[..., Delivery],
) -> None:
    first = make_delivery()

    with pytest.raises(IntegrityError, match="delivery_unique_per_event_endpoint"):
        make_delivery(event=first.event, endpoint=first.endpoint)


@pytest.mark.parametrize("status", [Delivery.Status.SUCCEEDED, Delivery.Status.FAILED])
def test_finished_delivery_has_completed_at_and_no_next_attempt(
    make_delivery: Callable[..., Delivery], status: str
) -> None:
    make_delivery(status=status, next_attempt_at=None, completed_at=timezone.now())


def test_pending_delivery_requires_next_attempt_at(
    make_delivery: Callable[..., Delivery],
) -> None:
    with pytest.raises(IntegrityError, match="delivery_next_attempt_iff_pending"):
        make_delivery(next_attempt_at=None)


def test_finished_delivery_rejects_next_attempt_at(
    make_delivery: Callable[..., Delivery],
) -> None:
    with pytest.raises(IntegrityError, match="delivery_next_attempt_iff_pending"):
        make_delivery(status=Delivery.Status.SUCCEEDED, completed_at=timezone.now())


def test_pending_delivery_rejects_completed_at(
    make_delivery: Callable[..., Delivery],
) -> None:
    with pytest.raises(IntegrityError, match="delivery_completed_iff_finished"):
        make_delivery(completed_at=timezone.now())


def test_finished_delivery_requires_completed_at(
    make_delivery: Callable[..., Delivery],
) -> None:
    with pytest.raises(IntegrityError, match="delivery_completed_iff_finished"):
        make_delivery(status=Delivery.Status.FAILED, next_attempt_at=None)


def test_unknown_delivery_status_is_rejected(
    make_delivery: Callable[..., Delivery],
) -> None:
    with pytest.raises(IntegrityError, match="delivery_status_valid"):
        make_delivery(status="lost", next_attempt_at=None, completed_at=timezone.now())


def test_endpoint_with_deliveries_cannot_be_deleted(
    make_delivery: Callable[..., Delivery],
) -> None:
    delivery = make_delivery()

    with pytest.raises(ProtectedError):
        delivery.endpoint.delete()


def test_deleting_an_event_removes_its_delivery_log(
    make_delivery: Callable[..., Delivery],
) -> None:
    delivery = make_delivery()
    delivery.attempts.create(number=1, started_at=timezone.now(), duration_ms=5)

    delivery.event.delete()

    assert not Delivery.objects.exists()
    assert not DeliveryAttempt.objects.exists()


def test_attempt_number_is_unique_within_a_delivery(
    make_delivery: Callable[..., Delivery],
) -> None:
    delivery = make_delivery()
    delivery.attempts.create(number=1, started_at=timezone.now(), duration_ms=5)

    with pytest.raises(IntegrityError, match="attempt_number_unique_per_delivery"):
        delivery.attempts.create(number=1, started_at=timezone.now(), duration_ms=5)
