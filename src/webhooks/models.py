import base64
import secrets
import uuid

from django.contrib.postgres.fields import ArrayField
from django.db import models
from django.db.models import Q

EVENT_TYPE_MAX_LENGTH = 100


def generate_secret() -> str:
    return "whsec_" + base64.b64encode(secrets.token_bytes(32)).decode()


class Endpoint(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    url = models.URLField(max_length=2048)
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

    def __str__(self) -> str:
        return f"{self.type} {self.id}"
