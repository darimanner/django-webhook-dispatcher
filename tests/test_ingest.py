from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from typing import Any

import pytest
from django.db import connection, connections
from django.db.models.signals import pre_save
from django.utils import timezone

from webhooks.models import Delivery, Endpoint, Event
from webhooks.services.ingest import IdempotencyConflict, ingest_event
from webhooks.services.queue import DELIVER_TASK

PAYLOAD = {"order": 1}


def test_event_fans_out_to_active_endpoints_subscribed_to_the_exact_type(
    make_endpoint: Callable[..., Endpoint],
) -> None:
    subscribed = {
        make_endpoint().pk,
        make_endpoint(event_types=["order.paid", "order.created"]).pk,
    }
    make_endpoint(is_active=False)
    make_endpoint(event_types=["order.paid"])
    make_endpoint(event_types=["order", "order.created.v2", "Order.created"])
    before = timezone.now()

    event, created = ingest_event(event_type="order.created", payload=PAYLOAD)

    deliveries = list(event.deliveries.all())
    assert created
    assert {delivery.endpoint_id for delivery in deliveries} == subscribed
    for delivery in deliveries:
        assert delivery.status == Delivery.Status.PENDING
        assert delivery.attempt_count == 0
        assert delivery.next_attempt_at is not None
        assert before <= delivery.next_attempt_at <= timezone.now()


@pytest.mark.django_db(transaction=True)
def test_every_new_delivery_is_enqueued_and_a_replay_enqueues_nothing(
    make_endpoint: Callable[..., Endpoint], published: list[tuple[str, list[str]]]
) -> None:
    make_endpoint()
    make_endpoint()

    event, _ = ingest_event(event_type="order.created", payload=PAYLOAD, idempotency_key="k1")
    ingest_event(event_type="order.created", payload=PAYLOAD, idempotency_key="k1")

    assert sorted(published) == sorted(
        (DELIVER_TASK, [str(delivery.pk)]) for delivery in event.deliveries.all()
    )


@pytest.mark.django_db
def test_events_without_a_key_are_never_deduplicated() -> None:
    first, _ = ingest_event(event_type="order.created", payload=PAYLOAD)
    second, created = ingest_event(event_type="order.created", payload=PAYLOAD)

    assert created
    assert first.pk != second.pk


def test_same_key_and_content_returns_the_event_without_new_deliveries(
    make_endpoint: Callable[..., Endpoint],
) -> None:
    make_endpoint()
    first, _ = ingest_event(event_type="order.created", payload=PAYLOAD, idempotency_key="k1")
    make_endpoint()

    second, created = ingest_event(
        event_type="order.created", payload=PAYLOAD, idempotency_key="k1"
    )

    assert not created
    assert second.pk == first.pk
    assert Delivery.objects.count() == 1


@pytest.mark.django_db
def test_replay_survives_the_number_rewriting_of_jsonb() -> None:
    payload = {"big": 1e20, "negative_zero": -0.0, "tiny": 1e-7}
    first, _ = ingest_event(event_type="order.created", payload=payload, idempotency_key="k1")

    second, created = ingest_event(
        event_type="order.created", payload=payload, idempotency_key="k1"
    )

    assert not created
    assert second.pk == first.pk


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("event_type", "payload"),
    [
        ("order.created", {"order": 2}),
        ("order.created", {"order": True}),
        ("order.created", {"order": "1"}),
        ("order.paid", PAYLOAD),
    ],
)
def test_same_key_with_other_content_is_a_conflict(
    event_type: str, payload: dict[str, Any]
) -> None:
    ingest_event(event_type="order.created", payload=PAYLOAD, idempotency_key="k1")

    with pytest.raises(IdempotencyConflict):
        ingest_event(event_type=event_type, payload=payload, idempotency_key="k1")

    assert Event.objects.count() == 1


def test_failed_fan_out_leaves_no_event(
    make_endpoint: Callable[..., Endpoint], monkeypatch: pytest.MonkeyPatch
) -> None:
    make_endpoint()

    def fail(*args: object, **kwargs: object) -> None:
        raise RuntimeError("fan-out failed")

    monkeypatch.setattr(Delivery.objects, "bulk_create", fail)

    with pytest.raises(RuntimeError):
        ingest_event(event_type="order.created", payload=PAYLOAD)

    assert not Event.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_concurrent_requests_with_one_key_store_one_event(
    make_endpoint: Callable[..., Endpoint],
) -> None:
    make_endpoint()
    # Both threads are inside their transaction and about to insert when the barrier opens.
    barrier = Barrier(2, timeout=10)
    backends: set[int] = set()

    def meet_before_insert(**kwargs: object) -> None:
        backends.add(connection.connection.info.backend_pid)
        barrier.wait()

    def ingest() -> tuple[Event, bool]:
        try:
            return ingest_event(event_type="order.created", payload=PAYLOAD, idempotency_key="k1")
        finally:
            connections.close_all()

    pre_save.connect(meet_before_insert, sender=Event)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(ingest) for _ in range(2)]
            results = [future.result(timeout=30) for future in futures]
    finally:
        pre_save.disconnect(meet_before_insert, sender=Event)

    assert len(backends) == 2
    assert sorted(created for _, created in results) == [False, True]
    assert results[0][0].pk == results[1][0].pk
    assert Event.objects.count() == 1
    assert Delivery.objects.count() == 1
