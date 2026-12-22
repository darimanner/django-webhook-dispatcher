import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from django.utils import timezone

from config import celery_app
from webhooks import targets
from webhooks.models import Delivery, Endpoint, Event

SRC = Path(__file__).resolve().parent.parent / "src"
# Off by default, so a fresh process must not inherit them from the test run.
OPT_IN_VARIABLES = (
    "CSRF_TRUSTED_ORIGINS",
    "DEMO_ENABLED",
    "SECURE_COOKIES",
    "TRUST_X_FORWARDED_PROTO",
)


@pytest.fixture
def run_django() -> Callable[..., subprocess.CompletedProcess[str]]:
    """Run code in a fresh interpreter, to see what settings and URLs decide at import."""

    def run(code: str, **env: str) -> subprocess.CompletedProcess[str]:
        inherited = {k: v for k, v in os.environ.items() if k not in OPT_IN_VARIABLES}
        result = subprocess.run(
            [sys.executable, "-c", f"import django\ndjango.setup()\n{code}"],
            cwd=SRC,
            env=inherited | {"DJANGO_SETTINGS_MODULE": "config.settings"} | env,
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert result.returncode == 0, result.stderr
        return result

    return run


@pytest.fixture(autouse=True)
def published(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, list[str]]]:
    """Task messages, as (name, args). They are kept here, so no test needs a broker."""
    messages: list[tuple[str, list[str]]] = []

    def send_task(name: str, args: list[str]) -> None:
        messages.append((name, args))

    monkeypatch.setattr(celery_app, "send_task", send_task)
    return messages


@pytest.fixture(autouse=True)
def lookups(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, int]]:
    """Lookups made, as (host, port). Every host gets one public address, so no test needs DNS."""
    made: list[tuple[str, int]] = []

    def getaddrinfo(host: str, port: int, *, type: int) -> list[tuple[object, ...]]:
        made.append((host, port))
        return [(0, type, 0, "", ("8.8.8.8", port))]

    monkeypatch.setattr(targets, "getaddrinfo", getaddrinfo)
    return made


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
