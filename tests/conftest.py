from collections.abc import Callable
from typing import Any

import pytest

from webhooks.models import Endpoint, Event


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
