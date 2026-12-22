from typing import Any

from rest_framework import mixins, status
from rest_framework.exceptions import APIException, ValidationError
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.viewsets import GenericViewSet

from webhooks.api.pagination import NewestFirstPagination
from webhooks.api.serializers import (
    EndpointCreatedSerializer,
    EndpointSerializer,
    EventSerializer,
    IdempotencyKeySerializer,
)
from webhooks.models import Endpoint, Event
from webhooks.services.ingest import IdempotencyConflict, ingest_event


class Conflict(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_detail = "This Idempotency-Key was already used with another type or payload."


class EndpointViewSet(
    mixins.CreateModelMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.UpdateModelMixin,
    GenericViewSet[Endpoint],
):
    queryset = Endpoint.objects.all()
    pagination_class = NewestFirstPagination
    http_method_names = ["get", "post", "patch", "head", "options"]

    def get_serializer_class(self) -> type[EndpointSerializer]:
        return EndpointCreatedSerializer if self.action == "create" else EndpointSerializer


class EventViewSet(mixins.RetrieveModelMixin, GenericViewSet[Event]):
    queryset = Event.objects.all()
    serializer_class = EventSerializer

    def create(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        key = _idempotency_key(request)
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            event, created = ingest_event(
                event_type=serializer.validated_data["type"],
                payload=serializer.validated_data["payload"],
                idempotency_key=key,
            )
        except IdempotencyConflict as error:
            raise Conflict from error
        return Response(
            self.get_serializer(event).data,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )


def _idempotency_key(request: Request) -> str | None:
    header = request.headers.get("Idempotency-Key")
    serializer = IdempotencyKeySerializer(
        data={} if header is None else {"idempotency_key": header}
    )
    if not serializer.is_valid():
        raise ValidationError({"Idempotency-Key": serializer.errors["idempotency_key"]})
    key: str | None = serializer.validated_data.get("idempotency_key")
    return key
