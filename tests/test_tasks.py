from collections.abc import Callable
from functools import partial

import httpx
import pytest
from celery.exceptions import SoftTimeLimitExceeded
from django.db import connection

from webhooks import tasks
from webhooks.models import Delivery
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
    assert delivery.status == Delivery.Status.FAILED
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
