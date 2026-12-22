from typing import Any

from django.db import IntegrityError, transaction
from django.utils import timezone

from webhooks.models import Delivery, Endpoint, Event
from webhooks.services.queue import enqueue


class IdempotencyConflict(Exception):
    """The idempotency key already belongs to an event with another type or payload."""


@transaction.atomic
def ingest_event(
    *, event_type: str, payload: dict[str, Any], idempotency_key: str | None = None
) -> tuple[Event, bool]:
    """Store an event with one pending delivery per subscribed endpoint and enqueue them.

    Returns:
        The event and whether this call created it; False means the key was replayed.

    Raises:
        IdempotencyConflict: The key was used before for other content.
    """
    try:
        # A savepoint: a failed insert must not abort the surrounding transaction.
        with transaction.atomic():
            event = Event.objects.create(
                type=event_type, payload=payload, idempotency_key=idempotency_key
            )
    except IntegrityError:
        if idempotency_key is None:
            raise
        existing = Event.objects.get(idempotency_key=idempotency_key)
        # Compared as JSONB: Python says True == 1, and JSONB hands 1e20 back as an int.
        if not Event.objects.filter(pk=existing.pk, type=event_type, payload=payload).exists():
            raise IdempotencyConflict(idempotency_key) from None
        return existing, False

    endpoints = Endpoint.objects.filter(is_active=True, event_types__contains=[event_type])
    now = timezone.now()
    deliveries = Delivery.objects.bulk_create(
        Delivery(event=event, endpoint_id=endpoint_id, next_attempt_at=now)
        for endpoint_id in endpoints.values_list("pk", flat=True)
    )
    enqueue(delivery.pk for delivery in deliveries)
    return event, True
