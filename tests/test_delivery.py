import threading
import uuid
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager
from datetime import timedelta
from typing import Any

import pytest
from django.db import connections
from django.db.models.signals import pre_save
from django.utils import timezone

from webhooks.models import Delivery, Endpoint
from webhooks.sender import SendResult
from webhooks.services import delivery as delivery_service
from webhooks.services.delivery import (
    LEASE,
    DeliveryPending,
    claim,
    record,
    redeliver,
    redeliver_finished,
)
from webhooks.services.queue import enqueue


def result(status: int | None = 200, **kwargs: Any) -> SendResult:
    return SendResult(started_at=timezone.now(), duration_ms=12, response_status=status, **kwargs)


def expire_lease(delivery: Delivery) -> None:
    Delivery.objects.filter(pk=delivery.pk).update(next_attempt_at=timezone.now())


def in_thread[T](pool: ThreadPoolExecutor, call: Callable[[], T]) -> Future[T]:
    def run() -> T:
        try:
            return call()
        finally:
            connections.close_all()

    return pool.submit(run)


@contextmanager
def claim_held_open(pool: ThreadPoolExecutor, pk: uuid.UUID) -> Iterator[Future[Delivery | None]]:
    """Run a claim in a thread that stops, inside its transaction, until the block ends."""
    selected, release = threading.Event(), threading.Event()

    def pause_first_writer(**kwargs: object) -> None:
        if not selected.is_set():
            selected.set()
            release.wait(timeout=20)

    pre_save.connect(pause_first_writer, sender=Delivery)
    try:
        future = in_thread(pool, lambda: claim(pk))
        assert selected.wait(timeout=10)
        yield future
    finally:
        release.set()
        pre_save.disconnect(pause_first_writer, sender=Delivery)


def test_claim_takes_a_due_delivery_for_one_lease(
    make_delivery: Callable[..., Delivery], django_assert_num_queries: Any
) -> None:
    pk = make_delivery().pk
    before = timezone.now()

    claimed = claim(pk)

    assert claimed is not None
    with django_assert_num_queries(0):
        assert claimed.event.payload == {"order": 1}
        assert claimed.endpoint.secret
    stored = Delivery.objects.get(pk=pk)
    assert claimed.attempt_count == stored.attempt_count == 1
    assert stored.status == Delivery.Status.PENDING
    assert stored.next_attempt_at is not None
    assert before + LEASE <= stored.next_attempt_at <= timezone.now() + LEASE
    assert claim(pk) is None


def test_expired_lease_can_be_claimed_again(make_delivery: Callable[..., Delivery]) -> None:
    delivery = make_delivery()
    claim(delivery.pk)
    expire_lease(delivery)

    again = claim(delivery.pk)

    assert again is not None
    assert again.attempt_count == 2


@pytest.mark.parametrize(
    "state",
    [
        {"next_attempt_at": timezone.now() + timedelta(hours=1)},
        {"status": "succeeded", "next_attempt_at": None, "completed_at": timezone.now()},
        {"status": "failed", "next_attempt_at": None, "completed_at": timezone.now()},
    ],
    ids=["not due", "succeeded", "failed"],
)
def test_delivery_that_is_not_due_is_left_alone(
    make_delivery: Callable[..., Delivery], state: dict[str, Any]
) -> None:
    pk = make_delivery(**state).pk
    before = Delivery.objects.values().get(pk=pk)

    assert claim(pk) is None
    assert Delivery.objects.values().get(pk=pk) == before


def test_delivery_to_an_inactive_endpoint_waits(
    make_delivery: Callable[..., Delivery], make_endpoint: Callable[..., Endpoint]
) -> None:
    pk = make_delivery(endpoint=make_endpoint(is_active=False)).pk
    before = Delivery.objects.values().get(pk=pk)

    assert claim(pk) is None
    assert Delivery.objects.values().get(pk=pk) == before


@pytest.mark.django_db
def test_unknown_delivery_is_not_claimed() -> None:
    assert claim(uuid.uuid4()) is None


@pytest.mark.django_db(transaction=True)
def test_two_workers_cannot_claim_one_delivery(make_delivery: Callable[..., Delivery]) -> None:
    pk = make_delivery().pk

    with ThreadPoolExecutor(max_workers=2) as pool:
        with claim_held_open(pool, pk) as first:
            second = in_thread(pool, lambda: claim(pk)).result(timeout=5)

        assert second is None
        assert first.result(timeout=10) is not None
    assert Delivery.objects.get(pk=pk).attempt_count == 1


@pytest.mark.django_db(transaction=True)
def test_claim_does_not_block_other_deliveries_of_the_endpoint(
    make_delivery: Callable[..., Delivery], make_endpoint: Callable[..., Endpoint]
) -> None:
    endpoint = make_endpoint()
    pk, other = (make_delivery(endpoint=endpoint).pk for _ in range(2))

    with ThreadPoolExecutor(max_workers=2) as pool:
        with claim_held_open(pool, pk):
            claimed = in_thread(pool, lambda: claim(other)).result(timeout=5)

    assert claimed is not None


def test_success_finishes_the_delivery(make_delivery: Callable[..., Delivery]) -> None:
    claimed = claim(make_delivery().pk)
    assert claimed is not None
    sent = result(200, response_body="thanks")

    record(claimed, sent)

    stored = Delivery.objects.get()
    assert stored.status == Delivery.Status.SUCCEEDED
    assert stored.next_attempt_at is None
    assert stored.completed_at is not None
    attempt = stored.attempts.get()
    assert attempt.number == 1
    assert attempt.started_at == sent.started_at
    assert attempt.duration_ms == 12
    assert attempt.response_status == 200
    assert attempt.response_body == "thanks"
    assert attempt.error == ""


@pytest.mark.parametrize(("used", "delay"), [(0, 30), (3, 1920)])
def test_failure_schedules_the_next_attempt(
    make_delivery: Callable[..., Delivery], used: int, delay: int
) -> None:
    claimed = claim(make_delivery(attempt_count=used).pk)
    assert claimed is not None
    before = timezone.now()

    record(claimed, result(None, error="ReadTimeout: too slow"))

    stored = Delivery.objects.get()
    assert stored.status == Delivery.Status.PENDING
    assert stored.completed_at is None
    assert stored.next_attempt_at is not None
    earliest, latest = timedelta(seconds=delay * 0.8), timedelta(seconds=delay * 1.2)
    assert before + earliest <= stored.next_attempt_at <= timezone.now() + latest
    attempt = stored.attempts.get()
    assert attempt.response_status is None
    assert attempt.error == "ReadTimeout: too slow"


# The second case is a redelivered row: it was granted one attempt on top of the usual eight.
@pytest.mark.parametrize(("used", "allowed"), [(7, 8), (8, 9)])
def test_failure_of_the_last_attempt_fails_the_delivery(
    make_delivery: Callable[..., Delivery], used: int, allowed: int
) -> None:
    claimed = claim(make_delivery(attempt_count=used, max_attempts=allowed).pk)
    assert claimed is not None

    record(claimed, result(500))

    stored = Delivery.objects.get()
    assert stored.status == Delivery.Status.FAILED
    assert stored.next_attempt_at is None
    assert stored.completed_at is not None
    assert stored.attempts.get().number == allowed


def test_delivery_abandoned_on_its_last_attempt_is_failed_by_the_next_claim(
    make_delivery: Callable[..., Delivery],
) -> None:
    delivery = make_delivery(attempt_count=7)
    assert claim(delivery.pk) is not None

    assert claim(delivery.pk) is None
    assert Delivery.objects.get().status == Delivery.Status.PENDING

    expire_lease(delivery)
    assert claim(delivery.pk) is None

    stored = Delivery.objects.get()
    assert stored.status == Delivery.Status.FAILED
    assert stored.next_attempt_at is None
    assert stored.completed_at is not None
    assert stored.attempt_count == 8
    assert not stored.attempts.exists()


def test_late_success_of_the_last_attempt_still_counts(
    make_delivery: Callable[..., Delivery],
) -> None:
    delivery = make_delivery(attempt_count=7)
    late = claim(delivery.pk)
    assert late is not None
    expire_lease(delivery)
    claim(delivery.pk)

    record(late, result(200))

    assert Delivery.objects.get().status == Delivery.Status.SUCCEEDED


def test_late_worker_logs_its_attempt_without_touching_the_delivery(
    make_delivery: Callable[..., Delivery],
) -> None:
    delivery = make_delivery()
    late = claim(delivery.pk)
    expire_lease(delivery)
    current = claim(delivery.pk)
    assert late is not None and current is not None
    before = Delivery.objects.values().get()

    record(late, result(500))

    assert Delivery.objects.values().get() == before
    record(current, result(200))
    stored = Delivery.objects.get()
    assert stored.status == Delivery.Status.SUCCEEDED
    assert list(stored.attempts.order_by("number").values_list("number", "response_status")) == [
        (1, 500),
        (2, 200),
    ]


@pytest.mark.django_db(transaction=True)
def test_late_record_waits_for_a_claim_in_progress(make_delivery: Callable[..., Delivery]) -> None:
    delivery = make_delivery()
    late = claim(delivery.pk)
    assert late is not None
    expire_lease(delivery)

    with ThreadPoolExecutor(max_workers=2) as pool:
        with claim_held_open(pool, delivery.pk):
            recording = in_thread(pool, lambda: record(late, result(500)))
            with pytest.raises(TimeoutError):
                recording.result(timeout=0.5)
        recording.result(timeout=10)

    stored = Delivery.objects.get()
    assert stored.status == Delivery.Status.PENDING
    assert stored.attempt_count == 2
    assert stored.attempts.get().number == 1


def finished(status: str = "failed", attempt_count: int = 8) -> dict[str, Any]:
    return {
        "status": status,
        "attempt_count": attempt_count,
        "next_attempt_at": None,
        "completed_at": timezone.now(),
    }


@pytest.mark.parametrize(
    ("status", "used", "is_active"),
    [("succeeded", 1, True), ("failed", 8, True), ("failed", 8, False)],
    ids=["succeeded", "failed", "inactive endpoint"],
)
def test_redelivery_grants_a_finished_delivery_one_more_attempt(
    make_delivery: Callable[..., Delivery],
    make_endpoint: Callable[..., Endpoint],
    django_capture_on_commit_callbacks: Any,
    published: list[tuple[str, list[str]]],
    status: str,
    used: int,
    is_active: bool,
) -> None:
    endpoint = make_endpoint(is_active=is_active)
    pk = make_delivery(endpoint=endpoint, **finished(status, used)).pk
    before = timezone.now()

    with django_capture_on_commit_callbacks(execute=True):
        returned = redeliver(pk)
        assert published == []

    stored = Delivery.objects.get()
    assert stored.status == returned.status == Delivery.Status.PENDING
    assert stored.attempt_count == used
    assert stored.max_attempts == returned.max_attempts == used + 1
    assert stored.completed_at is None
    assert stored.next_attempt_at is not None
    assert before <= stored.next_attempt_at <= timezone.now()
    assert published == [("webhooks.deliver", [str(pk)])]


def test_pending_delivery_is_not_redelivered(
    make_delivery: Callable[..., Delivery],
    django_capture_on_commit_callbacks: Any,
    published: list[tuple[str, list[str]]],
) -> None:
    pk = make_delivery().pk
    before = Delivery.objects.values().get()

    with django_capture_on_commit_callbacks(execute=True):
        with pytest.raises(DeliveryPending):
            redeliver(pk)

    assert Delivery.objects.values().get() == before
    assert published == []


@pytest.mark.parametrize(
    ("status", "outcome"),
    [(500, Delivery.Status.PENDING), (200, Delivery.Status.SUCCEEDED)],
    ids=["failure is only logged", "success counts"],
)
def test_report_of_a_stalled_worker_after_a_redelivery(
    make_delivery: Callable[..., Delivery], status: int, outcome: str
) -> None:
    delivery = make_delivery(attempt_count=7)
    stalled = claim(delivery.pk)
    assert stalled is not None
    expire_lease(delivery)
    claim(delivery.pk)  # no attempts left, so this fails the row
    due_at = redeliver(delivery.pk).next_attempt_at

    record(stalled, result(status))

    stored = Delivery.objects.get()
    assert stored.status == outcome
    assert stored.max_attempts == 9
    # A failure must leave the redelivery due, not push it back by the retry delay.
    assert stored.next_attempt_at == (due_at if outcome == Delivery.Status.PENDING else None)
    assert stored.attempts.get().number == 8


def test_bulk_redelivery_reopens_the_finished_ones_and_queues_them_together(
    make_delivery: Callable[..., Delivery],
    django_capture_on_commit_callbacks: Any,
    published: list[tuple[str, list[str]]],
) -> None:
    failed = make_delivery(**finished()).pk
    succeeded = make_delivery(**finished("succeeded", 2)).pk
    pending = make_delivery().pk
    untouched = Delivery.objects.values().get(pk=pending)

    with django_capture_on_commit_callbacks(execute=True) as callbacks:
        reopened = redeliver_finished([failed, succeeded, pending, uuid.uuid4()])

    assert reopened == 2
    assert Delivery.objects.values().get(pk=pending) == untouched
    stored = Delivery.objects.filter(pk__in=[failed, succeeded], status=Delivery.Status.PENDING)
    assert dict(stored.values_list("pk", "max_attempts")) == {failed: 9, succeeded: 3}
    # One publisher for the lot: a dead broker then costs one timeout, not one per row.
    assert len(callbacks) == 1
    assert sorted(args[0] for _, args in published) == sorted([str(failed), str(succeeded)])


@pytest.mark.django_db(transaction=True)
def test_bulk_redelivery_skips_what_a_concurrent_call_has_reopened(
    make_delivery: Callable[..., Delivery], monkeypatch: pytest.MonkeyPatch
) -> None:
    pk = make_delivery(**finished()).pk

    with ThreadPoolExecutor(max_workers=2) as pool:
        with enqueue_held_open(monkeypatch) as stopped:
            first = in_thread(pool, lambda: redeliver(pk))
            assert stopped.wait(timeout=10)
            second = in_thread(pool, lambda: redeliver_finished([pk]))
            with pytest.raises(TimeoutError):
                second.result(timeout=0.5)
        first.result(timeout=10)

        assert second.result(timeout=10) == 0


@pytest.mark.django_db
def test_redelivery_of_an_unknown_delivery_raises() -> None:
    with pytest.raises(Delivery.DoesNotExist):
        redeliver(uuid.uuid4())


@contextmanager
def enqueue_held_open(monkeypatch: pytest.MonkeyPatch) -> Iterator[threading.Event]:
    """Stop the first caller of enqueue, inside its transaction, until the block ends.

    Yields the event that is set once that caller has stopped.
    """
    stopped, release = threading.Event(), threading.Event()

    def pause_first_call(delivery_ids: Iterable[uuid.UUID]) -> None:
        if not stopped.is_set():
            stopped.set()
            release.wait(timeout=20)
        enqueue(delivery_ids)

    monkeypatch.setattr(delivery_service, "enqueue", pause_first_call)
    try:
        yield stopped
    finally:
        release.set()


@pytest.mark.django_db(transaction=True)
def test_two_simultaneous_redeliveries_grant_one_attempt(
    make_delivery: Callable[..., Delivery],
    monkeypatch: pytest.MonkeyPatch,
    published: list[tuple[str, list[str]]],
) -> None:
    pk = make_delivery(**finished()).pk

    with ThreadPoolExecutor(max_workers=2) as pool:
        with enqueue_held_open(monkeypatch) as stopped:
            first = in_thread(pool, lambda: redeliver(pk))
            assert stopped.wait(timeout=10)
            second = in_thread(pool, lambda: redeliver(pk))
            with pytest.raises(TimeoutError):
                second.result(timeout=0.5)
        first.result(timeout=10)
        with pytest.raises(DeliveryPending):
            second.result(timeout=10)

    assert Delivery.objects.get().max_attempts == 9
    assert published == [("webhooks.deliver", [str(pk)])]
