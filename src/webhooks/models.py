import base64
import secrets
import uuid

from django.contrib.postgres.fields import ArrayField
from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.db import models
from django.db.models import Q

EVENT_TYPE_MAX_LENGTH = 100
# Not on the model fields: the API and the admin form apply it to what comes in.
validate_event_type = RegexValidator(
    r"\A[A-Za-z0-9_.-]+\Z", "Event type names may use only A-Z a-z 0-9 _ . - characters."
)


def check_distinct_event_types(event_types: list[str]) -> None:
    """Shared by the API and the admin form, which both refuse blank names by themselves."""
    if len(set(event_types)) < len(event_types):
        raise ValidationError("Event types must not repeat.")


def generate_secret() -> str:
    return "whsec_" + base64.b64encode(secrets.token_bytes(32)).decode()


class Endpoint(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    # Not a URLField: its validator refuses internal hosts without a dot, such as http://web:8000.
    url = models.CharField(max_length=2048)
    description = models.TextField(blank=True)
    event_types = ArrayField(models.CharField(max_length=EVENT_TYPE_MAX_LENGTH))
    secret = models.CharField(max_length=64, default=generate_secret)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(event_types__len__gt=0), name="endpoint_event_types_not_empty"
            ),
        ]

    def __str__(self) -> str:
        return self.url


class Event(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    type = models.CharField(max_length=EVENT_TYPE_MAX_LENGTH)
    payload = models.JSONField()
    # NULL, not "", so that events without a key never collide.
    idempotency_key = models.CharField(max_length=255, null=True, blank=True)  # noqa: DJ001
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["idempotency_key"], name="event_idempotency_key_unique"
            ),
        ]
        # The order of the admin list, for the same reason as delivery_newest_idx.
        indexes = [models.Index(fields=["-created_at", "-id"], name="event_newest_idx")]

    def __str__(self) -> str:
        return f"{self.type} {self.id}"


class DeliveryStatus(models.TextChoices):
    PENDING = "pending"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class Delivery(models.Model):
    # Declared at module level because a nested Meta cannot see the class body.
    Status = DeliveryStatus

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    # No own index: the unique constraint below already starts with this column.
    event = models.ForeignKey(
        Event, on_delete=models.CASCADE, related_name="deliveries", db_index=False
    )
    endpoint = models.ForeignKey(Endpoint, on_delete=models.PROTECT, related_name="deliveries")
    status = models.CharField(max_length=9, choices=DeliveryStatus, default=DeliveryStatus.PENDING)
    attempt_count = models.PositiveSmallIntegerField(default=0)
    max_attempts = models.PositiveSmallIntegerField(default=8)
    next_attempt_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name_plural = "deliveries"
        constraints = [
            models.UniqueConstraint(
                fields=["event", "endpoint"], name="delivery_unique_per_event_endpoint"
            ),
            models.CheckConstraint(
                condition=Q(status__in=DeliveryStatus.values), name="delivery_status_valid"
            ),
            models.CheckConstraint(
                condition=Q(status=DeliveryStatus.PENDING, next_attempt_at__isnull=False)
                | ~Q(status=DeliveryStatus.PENDING) & Q(next_attempt_at__isnull=True),
                name="delivery_next_attempt_iff_pending",
            ),
            models.CheckConstraint(
                condition=Q(status=DeliveryStatus.PENDING, completed_at__isnull=True)
                | ~Q(status=DeliveryStatus.PENDING) & Q(completed_at__isnull=False),
                name="delivery_completed_iff_finished",
            ),
        ]
        indexes = [
            models.Index(
                fields=["next_attempt_at"],
                condition=Q(status=DeliveryStatus.PENDING),
                name="delivery_due_idx",
            ),
            # The order of the API list. The log is never pruned, so a sort gets slower forever.
            models.Index(fields=["-created_at", "-id"], name="delivery_newest_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.status} {self.id}"


class DeliveryAttempt(models.Model):
    # No own index, for the same reason as Delivery.event.
    delivery = models.ForeignKey(
        Delivery, on_delete=models.CASCADE, related_name="attempts", db_index=False
    )
    number = models.PositiveSmallIntegerField()
    started_at = models.DateTimeField()
    duration_ms = models.PositiveIntegerField()
    response_status = models.PositiveSmallIntegerField(null=True, blank=True)
    response_body = models.CharField(max_length=1024, blank=True)
    error = models.TextField(blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["delivery", "number"], name="attempt_number_unique_per_delivery"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.delivery_id} #{self.number}"
