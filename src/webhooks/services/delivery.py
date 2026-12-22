from datetime import timedelta
from uuid import UUID

from django.db import transaction
from django.utils import timezone

from webhooks.models import Delivery, DeliveryAttempt
from webhooks.sender import SendResult

# How long a worker owns a claimed delivery. Must outlast the task's soft time limit.
LEASE = timedelta(seconds=60)


@transaction.atomic
def claim(delivery_id: UUID) -> Delivery | None:
    """Take a due delivery for one attempt, or return None if there is nothing to do.

    A worker that dies needs no cleanup: the lease runs out and the row is due again.
    """
    now = timezone.now()
    delivery = (
        # of: locking the endpoint too would make workers skip its other deliveries.
        Delivery.objects.select_for_update(skip_locked=True, of=("self",))
        .select_related("event", "endpoint")
        .filter(
            pk=delivery_id,
            status=Delivery.Status.PENDING,
            next_attempt_at__lte=now,
            endpoint__is_active=True,
        )
        .first()
    )
    if delivery is None:
        return None
    delivery.attempt_count += 1
    delivery.next_attempt_at = now + LEASE
    delivery.save(update_fields=["attempt_count", "next_attempt_at"])
    return delivery


@transaction.atomic
def record(delivery: Delivery, result: SendResult) -> None:
    """Log the attempt of a claimed delivery and settle the delivery.

    If the delivery was claimed again in the meantime, only the attempt is logged.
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
    current.status = Delivery.Status.SUCCEEDED if result.ok else Delivery.Status.FAILED
    current.next_attempt_at = None
    current.completed_at = timezone.now()
    current.save(update_fields=["status", "next_attempt_at", "completed_at"])
