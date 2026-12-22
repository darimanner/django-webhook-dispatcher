from typing import Any

from django.db.models import Prefetch, QuerySet
from django_filters.rest_framework import DjangoFilterBackend
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import mixins, status
from rest_framework.decorators import action
from rest_framework.exceptions import APIException, ValidationError
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.viewsets import GenericViewSet, ReadOnlyModelViewSet

from webhooks.api.pagination import NewestFirstPagination
from webhooks.api.serializers import (
    DeliveryDetailSerializer,
    DeliverySerializer,
    EndpointCreatedSerializer,
    EndpointSerializer,
    EventSerializer,
    IdempotencyKeySerializer,
)
from webhooks.models import Delivery, DeliveryAttempt, Endpoint, Event
from webhooks.services.delivery import DeliveryPending, redeliver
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

    @extend_schema(
        parameters=[
            OpenApiParameter(
                "Idempotency-Key",
                {"type": "string", "minLength": 1, "maxLength": 255},
                OpenApiParameter.HEADER,
                description="Repeating a request with the same key creates nothing.",
            )
        ],
        responses={
            200: EventSerializer,
            201: EventSerializer,
            400: OpenApiTypes.OBJECT,
            409: OpenApiTypes.OBJECT,
        },
    )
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


class DeliveryViewSet(ReadOnlyModelViewSet[Delivery]):
    queryset = Delivery.objects.all()
    pagination_class = NewestFirstPagination
    filter_backends = [DjangoFilterBackend]
    filterset_fields = ["status", "endpoint", "event"]

    def get_queryset(self) -> QuerySet[Delivery]:
        queryset = super().get_queryset()
        if self.action != "retrieve":
            return queryset
        attempts = DeliveryAttempt.objects.order_by("number")
        return queryset.prefetch_related(Prefetch("attempts", queryset=attempts))

    def get_serializer_class(self) -> type[DeliverySerializer]:
        return DeliveryDetailSerializer if self.action == "retrieve" else DeliverySerializer

    @extend_schema(
        request=None,
        responses={202: DeliverySerializer, 404: OpenApiTypes.OBJECT, 409: OpenApiTypes.OBJECT},
    )
    @action(detail=True, methods=["post"])
    def redeliver(self, request: Request, pk: str) -> Response:
        """Send a finished delivery once more."""
        # get_object turns an unknown or malformed id into a 404.
        try:
            delivery = redeliver(self.get_object().pk)
        except DeliveryPending as error:
            raise Conflict("The delivery is still pending.") from error
        return Response(self.get_serializer(delivery).data, status=status.HTTP_202_ACCEPTED)


def _idempotency_key(request: Request) -> str | None:
    header = request.headers.get("Idempotency-Key")
    serializer = IdempotencyKeySerializer(
        data={} if header is None else {"idempotency_key": header}
    )
    if not serializer.is_valid():
        raise ValidationError({"Idempotency-Key": serializer.errors["idempotency_key"]})
    key: str | None = serializer.validated_data.get("idempotency_key")
    return key
