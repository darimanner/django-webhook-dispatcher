import json
from typing import Any

from rest_framework import serializers

from webhooks import targets
from webhooks.models import (
    EVENT_TYPE_MAX_LENGTH,
    Delivery,
    DeliveryAttempt,
    Endpoint,
    Event,
    check_distinct_event_types,
    validate_event_type,
)

PAYLOAD_MAX_BYTES = 256 * 1024
PAYLOAD_MAX_DEPTH = 100


class EndpointSerializer(serializers.ModelSerializer[Endpoint]):
    event_types = serializers.ListField(
        child=serializers.CharField(
            max_length=EVENT_TYPE_MAX_LENGTH, validators=[validate_event_type]
        ),
        allow_empty=False,
        validators=[check_distinct_event_types],
    )

    class Meta:
        model = Endpoint
        fields = [
            "id",
            "url",
            "description",
            "event_types",
            "is_active",
            "created_at",
            "updated_at",
        ]

    def validate_url(self, value: str) -> str:
        try:
            targets.validate_url(value)
        except targets.UnsafeTarget as error:
            raise serializers.ValidationError(str(error)) from error
        return value

    def update(self, instance: Endpoint, validated_data: dict[str, Any]) -> Endpoint:
        for field, value in validated_data.items():
            setattr(instance, field, value)
        # Only what was sent: writing every column could undo a concurrent switch-off.
        instance.save(update_fields=[*validated_data, "updated_at"])
        return instance


class EndpointCreatedSerializer(EndpointSerializer):
    """The only representation that carries the signing secret."""

    class Meta(EndpointSerializer.Meta):
        fields = [*EndpointSerializer.Meta.fields, "secret"]
        read_only_fields = ["secret"]


class EventSerializer(serializers.ModelSerializer[Event]):
    type = serializers.CharField(max_length=EVENT_TYPE_MAX_LENGTH, validators=[validate_event_type])
    payload = serializers.DictField()

    class Meta:
        model = Event
        fields = ["id", "type", "payload", "created_at"]

    def validate_payload(self, value: dict[str, Any]) -> dict[str, Any]:
        _check_storable(value)
        try:
            # Encoding refuses lone surrogates, allow_nan=False numbers such as 1e400.
            size = len(
                json.dumps(
                    value, ensure_ascii=False, allow_nan=False, separators=(",", ":")
                ).encode()
            )
        except ValueError as error:
            raise serializers.ValidationError(
                "Contains a lone surrogate or a number that is not finite."
            ) from error
        if size > PAYLOAD_MAX_BYTES:
            raise serializers.ValidationError(f"Larger than {PAYLOAD_MAX_BYTES} bytes.")
        return value


class IdempotencyKeySerializer(serializers.Serializer[None]):
    idempotency_key = serializers.CharField(max_length=255, required=False)


class DeliveryAttemptSerializer(serializers.ModelSerializer[DeliveryAttempt]):
    class Meta:
        model = DeliveryAttempt
        fields = [
            "number",
            "started_at",
            "duration_ms",
            "response_status",
            "response_body",
            "error",
        ]


class DeliverySerializer(serializers.ModelSerializer[Delivery]):
    class Meta:
        model = Delivery
        fields = [
            "id",
            "event",
            "endpoint",
            "status",
            "attempt_count",
            "max_attempts",
            "next_attempt_at",
            "completed_at",
            "created_at",
        ]


class DeliveryDetailSerializer(DeliverySerializer):
    attempts = DeliveryAttemptSerializer(many=True, read_only=True)

    class Meta(DeliverySerializer.Meta):
        fields = [*DeliverySerializer.Meta.fields, "attempts"]


def _check_storable(payload: dict[str, Any]) -> None:
    """Refuse what JSONB cannot hold: NUL, and nesting deep enough to exhaust a stack."""
    stack: list[tuple[Any, int]] = [(payload, 1)]
    while stack:
        value, depth = stack.pop()
        if isinstance(value, str) and "\x00" in value:
            raise serializers.ValidationError("Null characters are not allowed.")
        if isinstance(value, dict | list):
            if depth > PAYLOAD_MAX_DEPTH:
                raise serializers.ValidationError(f"Nested deeper than {PAYLOAD_MAX_DEPTH} levels.")
            children = [*value, *value.values()] if isinstance(value, dict) else value
            stack.extend((child, depth + 1) for child in children)
