import logging
import socket
import time
import uuid

import pytest
from celery import Celery
from django.db import transaction
from kombu.exceptions import OperationalError

from config import celery_app
from webhooks.services.queue import DELIVER_TASK, enqueue

IDS = [uuid.uuid4() for _ in range(20)]


@pytest.mark.django_db(transaction=True)
def test_messages_leave_only_after_the_commit(published: list[tuple[str, list[str]]]) -> None:
    with transaction.atomic():
        enqueue(pk for pk in IDS)
        assert published == []

    assert published == [(DELIVER_TASK, [str(pk)]) for pk in IDS]


@pytest.mark.django_db(transaction=True)
def test_rollback_publishes_nothing(published: list[tuple[str, list[str]]]) -> None:
    with pytest.raises(RuntimeError), transaction.atomic():
        enqueue(IDS)
        raise RuntimeError

    assert published == []


@pytest.mark.django_db(transaction=True)
def test_first_failed_publish_stops_the_rest_and_is_logged_once(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    tried: list[str] = []

    def fail_on_third(name: str, args: list[str]) -> None:
        tried.extend(args)
        if len(tried) == 3:
            raise OperationalError("no broker")

    monkeypatch.setattr(celery_app, "send_task", fail_on_third)

    enqueue(IDS)

    assert tried == [str(pk) for pk in IDS[:3]]
    [entry] = caplog.records
    assert entry.levelno == logging.WARNING
    assert "18 of 20" in entry.getMessage()


@pytest.mark.django_db(transaction=True)
def test_broker_that_never_answers_costs_one_short_timeout(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    with socket.create_server(("127.0.0.1", 0)) as silent:
        app = Celery(broker=f"redis://127.0.0.1:{silent.getsockname()[1]}/0", set_as_current=False)
        app.config_from_object("django.conf:settings", namespace="CELERY")
        monkeypatch.setattr(celery_app, "send_task", app.send_task)
        started = time.monotonic()

        enqueue(IDS)

        elapsed = time.monotonic() - started
    assert elapsed < 4
    [entry] = caplog.records
    assert "20 of 20" in entry.getMessage()
