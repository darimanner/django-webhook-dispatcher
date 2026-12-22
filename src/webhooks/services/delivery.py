from collections.abc import Iterable
from datetime import datetime, timedelta
from uuid import UUID

from django.db import transaction
from django.db.models import F, QuerySet
from django.utils import timezone

from webhooks.models import Delivery, DeliveryAttempt, DeliveryStatus
from webhooks.retry import next_delay
from webhooks.sender import SendResult
from webhooks.services.queue import enqueue

# How long a worker owns a claimed delivery. Must outlast the task's soft time limit.
LEASE = timedelta(seconds=60)


class DeliveryPending(Exception):
    """The delivery has not finished, so it is still going to be sent."""


def _due(now: datetime) -> QuerySet[Delivery]:
    return Delivery.objects.filter(
        status=Delivery.Status.PENDING, next_attempt_at__lte=now, endpoint__is_active=True
    )


def due_ids(limit: int) -> list[UUID]:
    """Return ids of deliveries waiting for a claim, the longest overdue first.

    Deliveries with no attempts left are included, because only a claim can fail them.
    """
    due = _due(timezone.now()).order_by("next_attempt_at")
    return list(due.values_list("pk", flat=True)[:limit])


@transaction.atomic
def claim(delivery_id: UUID) -> Delivery | None:
    """Take a due delivery for one attempt, or return None if there is nothing to do.

    A worker that dies needs no cleanup: the lease runs out and the row is due again. If that
    was its last attempt, the delivery is failed here.
    """
    now = timezone.now()
    delivery = (
        _due(now)
        # of: locking the endpoint too would make workers skip its other deliveries.
        .select_for_update(skip_locked=True, of=("self",))
        .select_related("event", "endpoint")
        .filter(pk=delivery_id)
        .first()
    )
    if delivery is None:
        return None
    if delivery.attempt_count >= delivery.max_attempts:
        _finish(delivery, Delivery.Status.FAILED)
        return None
    delivery.attempt_count += 1
    delivery.next_attempt_at = now + LEASE
    delivery.save(update_fields=["attempt_count", "next_attempt_at"])
    return delivery


@transaction.atomic
def record(delivery: Delivery, result: SendResult) -> None:
    """Log the attempt of a claimed delivery, then finish the delivery or schedule a retry.

    If the delivery was claimed again in the meantime, only the attempt is logged. So is a
    failure reported after the row was settled or redelivered.
    """
    current = Delivery.objects.select_for_update().get(pk=delivery.pk)
    DeliveryAttempt.objects.create(
        delivery=current,
        number=delivery.attempt_count,
        started_at=result.started_at,
        duration_ms=result.duration_ms,
        response_status=result.response_status,
        response_body=result.response_body,
        error=result.error,
    )
    if current.attempt_count != delivery.attempt_count:
        return
    if result.ok:
        _finish(current, Delivery.Status.SUCCEEDED)
    elif current.next_attempt_at != delivery.next_attempt_at:
        # The lease is gone, so this old failure must not count against a redelivery.
        return
    elif current.attempt_count >= current.max_attempts:
        _finish(current, Delivery.Status.FAILED)
    else:
        current.next_attempt_at = timezone.now() + next_delay(current.attempt_count)
        current.save(update_fields=["next_attempt_at"])


@transaction.atomic
def redeliver(delivery_id: UUID) -> Delivery:
    """Reopen a finished delivery for one more attempt, due now, and queue it.

    Raises:
        Delivery.DoesNotExist: No delivery has this id.
        DeliveryPending: The delivery has not finished.
    """
    reopened = _reopen([delivery_id])
    delivery = Delivery.objects.get(pk=delivery_id)
    if not reopened:
        raise DeliveryPending
    return delivery


@transaction.atomic
def redeliver_finished(delivery_ids: Iterable[UUID]) -> int:
    """Reopen those of the deliveries that have finished, and return how many there were."""
    return len(_reopen(delivery_ids))


def _reopen(delivery_ids: Iterable[UUID]) -> list[UUID]:
    """Give each finished delivery one more attempt, due now, and queue them together.

    Must run inside a transaction.
    """
    finished = (
        Delivery.objects.filter(pk__in=delivery_ids)
        .exclude(status=Delivery.Status.PENDING)
        # The status is checked again after waiting for a lock, so one caller gets the row.
        .select_for_update()
        # One locking order, so overlapping bulk calls cannot deadlock.
        .order_by("pk")
    )
    ids = list(finished.values_list("pk", flat=True))
    Delivery.objects.filter(pk__in=ids).update(
        status=Delivery.Status.PENDING,
        max_attempts=F("attempt_count") + 1,
        next_attempt_at=timezone.now(),
        completed_at=None,
    )
    enqueue(ids)
    return ids


def _finish(delivery: Delivery, status: DeliveryStatus) -> None:
    delivery.status = status
    delivery.next_attempt_at = None
    delivery.completed_at = timezone.now()
    delivery.save(update_fields=["status", "next_attempt_at", "completed_at"])
