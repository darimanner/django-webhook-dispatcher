import time
from uuid import UUID

from celery import shared_task
from celery.exceptions import SoftTimeLimitExceeded
from django.utils import timezone

from webhooks.sender import SendResult, send
from webhooks.services.delivery import claim, record
from webhooks.services.queue import DELIVER_TASK

# Seconds. Must stay below the lease, or a second worker could send while this one still does.
SOFT_TIME_LIMIT = 30
# Kills the process when the soft limit cannot interrupt it, as in a DNS lookup that hangs.
HARD_TIME_LIMIT = 45


@shared_task(
    name=DELIVER_TASK,
    ignore_result=True,
    soft_time_limit=SOFT_TIME_LIMIT,
    time_limit=HARD_TIME_LIMIT,
)
def deliver(delivery_id: str) -> None:
    delivery = claim(UUID(delivery_id))
    if delivery is None:
        return
    started_at = timezone.now()
    started = time.monotonic()
    try:
        result = send(delivery)
    except SoftTimeLimitExceeded:
        result = SendResult(
            started_at=started_at,
            duration_ms=round((time.monotonic() - started) * 1000),
            error=f"Gave up at the task time limit of {SOFT_TIME_LIMIT} s",
        )
    # If the limit hits here instead, nothing is stored and the lease brings the row back.
    record(delivery, result)
