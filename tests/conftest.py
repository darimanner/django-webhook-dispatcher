from collections.abc import Callable
from typing import Any

import pytest
from django.utils import timezone

from webhooks.models import Delivery, Endpoint, Event


@pytest.fixture
def make_endpoint(db: None) -> Callable[..., Endpoint]:
    def make(**kwargs: Any) -> Endpoint:
        defaults = {"url": "https://example.com/hook", "event_types": ["order.created"]}
        return Endpoint.objects.create(**(defaults | kwargs))

    return make


@pytest.fixture
def make_event(db: None) -> Callable[..., Event]:
    def make(**kwargs: Any) -> Event:
        defaults = {"type": "order.created", "payload": {"order": 1}}
        return Event.objects.create(**(defaults | kwargs))

    return make


@pytest.fixture
def make_delivery(
    make_endpoint: Callable[..., Endpoint], make_event: Callable[..., Event]
) -> Callable[..., Delivery]:
    def make(**kwargs: Any) -> Delivery:
        if "endpoint" not in kwargs:
            kwargs["endpoint"] = make_endpoint()
        if "event" not in kwargs:
            kwargs["event"] = make_event()
        defaults = {"next_attempt_at": timezone.now()}
        return Delivery.objects.create(**(defaults | kwargs))

    return make
