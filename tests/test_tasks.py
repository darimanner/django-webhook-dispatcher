from collections.abc import Callable
from datetime import timedelta
from functools import partial

import httpx
import pytest
from celery.exceptions import SoftTimeLimitExceeded
from django.db import connection
from django.utils import timezone

from config import celery_app
from webhooks import tasks
from webhooks.models import Delivery, Endpoint
from webhooks.sender import SendResult, send
from webhooks.services.delivery import LEASE
from webhooks.services.queue import DELIVER_TASK


def test_task_answers_to_the_published_name() -> None:
    assert tasks.deliver.name == DELIVER_TASK
    assert tasks.deliver.ignore_result


def test_task_gives_up_well_before_its_lease_ends() -> None:
    assert tasks.deliver.soft_time_limit == tasks.SOFT_TIME_LIMIT
    assert tasks.deliver.time_limit == tasks.HARD_TIME_LIMIT
    # The slack covers storing the result and small clock differences between workers.
    assert tasks.SOFT_TIME_LIMIT * 2 <= LEASE.total_seconds()
    assert tasks.SOFT_TIME_LIMIT + 10 <= tasks.HARD_TIME_LIMIT <= LEASE.total_seconds() - 10


@pytest.mark.django_db(transaction=True)
def test_delivery_is_sent_once_and_outside_any_transaction(
    make_delivery: Callable[..., Delivery], monkeypatch: pytest.MonkeyPatch
) -> None:
    delivery = make_delivery()
    in_transaction: list[bool] = []

    def receive(request: httpx.Request) -> httpx.Response:
        in_transaction.append(connection.in_atomic_block)
        # Committed before the request, so a crash from here on is covered by the lease.
        assert Delivery.objects.get().attempt_count == 1
        return httpx.Response(200, content=iter([b"ok"]))

    monkeypatch.setattr(tasks, "send", partial(send, transport=httpx.MockTransport(receive)))

    tasks.deliver(str(delivery.pk))
    tasks.deliver(str(delivery.pk))

    assert in_transaction == [False]
    delivery.refresh_from_db()
    assert delivery.status == Delivery.Status.SUCCEEDED
    assert delivery.attempts.get().response_body == "ok"


def test_soft_time_limit_is_a_failed_attempt(
    make_delivery: Callable[..., Delivery], monkeypatch: pytest.MonkeyPatch
) -> None:
    delivery = make_delivery()

    def time_out(delivery: Delivery) -> SendResult:
        raise SoftTimeLimitExceeded

    monkeypatch.setattr(tasks, "send", time_out)

    tasks.deliver(str(delivery.pk))

    delivery.refresh_from_db()
    assert delivery.status == Delivery.Status.PENDING
    attempt = delivery.attempts.get()
    assert attempt.response_status is None
    assert "30 s" in attempt.error


def test_soft_time_limit_while_recording_leaves_the_lease_in_charge(
    make_delivery: Callable[..., Delivery], monkeypatch: pytest.MonkeyPatch
) -> None:
    delivery = make_delivery()

    def interrupt(delivery: Delivery, result: SendResult) -> None:
        raise SoftTimeLimitExceeded

    transport = httpx.MockTransport(lambda request: httpx.Response(200, content=iter([])))
    monkeypatch.setattr(tasks, "send", partial(send, transport=transport))
    monkeypatch.setattr(tasks, "record", interrupt)

    with pytest.raises(SoftTimeLimitExceeded):
        tasks.deliver(str(delivery.pk))

    delivery.refresh_from_db()
    assert delivery.status == Delivery.Status.PENDING
    assert not delivery.attempts.exists()


@pytest.mark.django_db(transaction=True)
def test_sweep_enqueues_due_deliveries_longest_overdue_first(
    make_delivery: Callable[..., Delivery],
    make_endpoint: Callable[..., Endpoint],
    published: list[tuple[str, list[str]]],
) -> None:
    now = timezone.now()
    late = make_delivery(next_attempt_at=now - timedelta(minutes=1))
    latest = make_delivery(next_attempt_at=now - timedelta(minutes=2))
    # Out of attempts: enqueued too, because only a claim can fail it.
    exhausted = make_delivery(next_attempt_at=now - timedelta(minutes=3), attempt_count=8)
    make_delivery(next_attempt_at=now + timedelta(minutes=1))
    make_delivery(status="failed", next_attempt_at=None, completed_at=now)
    make_delivery(endpoint=make_endpoint(is_active=False))

    assert tasks.sweep() == 3

    assert published == [(DELIVER_TASK, [str(d.pk)]) for d in (exhausted, latest, late)]


@pytest.mark.django_db(transaction=True)
def test_sweep_takes_one_batch(
    make_delivery: Callable[..., Delivery],
    published: list[tuple[str, list[str]]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert tasks.SWEEP_BATCH == 500
    monkeypatch.setattr(tasks, "SWEEP_BATCH", 2)
    deliveries = [make_delivery() for _ in range(3)]

    assert tasks.sweep() == 2

    assert [args for _, args in published] == [[str(d.pk)] for d in deliveries[:2]]


@pytest.mark.django_db(transaction=True)
def test_sweep_picks_up_deliveries_of_a_reactivated_endpoint(
    make_delivery: Callable[..., Delivery],
    make_endpoint: Callable[..., Endpoint],
    published: list[tuple[str, list[str]]],
) -> None:
    endpoint = make_endpoint(is_active=False)
    delivery = make_delivery(endpoint=endpoint)
    assert tasks.sweep() == 0

    endpoint.is_active = True
    endpoint.save()

    assert tasks.sweep() == 1
    assert published == [(DELIVER_TASK, [str(delivery.pk)])]


def test_beat_runs_the_sweep_and_lets_a_late_one_expire() -> None:
    [entry] = celery_app.conf.beat_schedule.values()

    assert entry["task"] == tasks.sweep.name
    assert entry["schedule"] == entry["options"]["expires"] == 10
