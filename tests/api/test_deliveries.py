import uuid
from collections.abc import Callable
from typing import Any

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from pytest_django import DjangoAssertNumQueries
from rest_framework.test import APIClient

from webhooks.api.pagination import NewestFirstPagination
from webhooks.models import Delivery, DeliveryAttempt

LIST_URL = "/api/v1/deliveries/"


def detail_url(pk: object) -> str:
    return f"{LIST_URL}{pk}/"


def redeliver_url(pk: object) -> str:
    return f"{detail_url(pk)}redeliver/"


def ids(response: Any) -> set[str]:
    assert response.status_code == 200
    return {item["id"] for item in response.data["results"]}


def add_attempt(delivery: Delivery, number: int) -> None:
    DeliveryAttempt.objects.create(
        delivery=delivery,
        number=number,
        started_at=timezone.now(),
        duration_ms=12,
        response_status=500,
        response_body="boom",
    )


@pytest.mark.parametrize("url", [LIST_URL, detail_url(uuid.uuid4())])
def test_requests_without_a_token_get_401(url: str) -> None:
    assert APIClient().get(url).status_code == 401


def test_list_filters_by_status_endpoint_and_event(
    api: APIClient, make_delivery: Callable[..., Delivery]
) -> None:
    pending = make_delivery()
    failed = make_delivery(
        status=Delivery.Status.FAILED, next_attempt_at=None, completed_at=timezone.now()
    )

    assert ids(api.get(LIST_URL)) == {str(pending.pk), str(failed.pk)}
    assert ids(api.get(LIST_URL, {"status": "failed"})) == {str(failed.pk)}
    endpoint_id, event_id = str(pending.endpoint_id), str(failed.event_id)
    assert ids(api.get(LIST_URL, {"endpoint": endpoint_id})) == {str(pending.pk)}
    assert ids(api.get(LIST_URL, {"event": event_id})) == {str(failed.pk)}
    assert ids(api.get(LIST_URL, {"event": event_id, "status": "pending"})) == set()


@pytest.mark.parametrize("field", ["status", "endpoint", "event"])
@pytest.mark.parametrize("value", ["nonsense", "a\x00b"])
def test_invalid_filter_value_is_400(api: APIClient, field: str, value: str) -> None:
    response = api.get(LIST_URL, {field: value})

    assert response.status_code == 400
    assert field in response.data


def test_list_is_cursor_paginated_newest_first(
    api: APIClient, make_delivery: Callable[..., Delivery]
) -> None:
    older, newer = make_delivery(), make_delivery()

    response = api.get(LIST_URL)

    assert [item["id"] for item in response.data["results"]] == [str(newer.pk), str(older.pk)]
    assert set(response.data) == {"next", "previous", "results"}
    assert "attempts" not in response.data["results"][0]


def test_list_runs_a_constant_number_of_queries(
    api: APIClient,
    make_delivery: Callable[..., Delivery],
    django_assert_num_queries: DjangoAssertNumQueries,
) -> None:
    for number in range(5):
        add_attempt(make_delivery(), number)

    # The token with its user, then the deliveries.
    with django_assert_num_queries(2):
        assert len(api.get(LIST_URL).data["results"]) == 5


def test_every_page_of_the_list_is_read_in_index_order(
    api: APIClient, make_delivery: Callable[..., Delivery], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(NewestFirstPagination, "page_size", 1)
    for _ in range(3):
        make_delivery()

    with CaptureQueriesContext(connection) as queries:
        second_page = api.get(LIST_URL).data["next"]
        api.get(second_page)

    pages = [q["sql"] for q in queries if 'FROM "webhooks_delivery"' in q["sql"]]
    assert len(pages) == 2
    with connection.cursor() as cursor:
        # A table this small is always scanned, unless scans are made expensive.
        cursor.execute("SET LOCAL enable_seqscan = off")
        for sql in pages:
            cursor.execute(f"EXPLAIN {sql}")
            plan = "\n".join(line for (line,) in cursor.fetchall())
            assert "delivery_newest_idx" in plan
            assert "Sort" not in plan


def test_retrieve_includes_the_attempts_in_order(
    api: APIClient,
    make_delivery: Callable[..., Delivery],
    django_assert_num_queries: DjangoAssertNumQueries,
) -> None:
    delivery = make_delivery(attempt_count=2)
    add_attempt(delivery, 2)
    add_attempt(delivery, 1)

    with django_assert_num_queries(3):
        response = api.get(detail_url(delivery.pk))

    assert response.status_code == 200
    assert response.data["event"] == delivery.event_id
    assert response.data["endpoint"] == delivery.endpoint_id
    assert response.data["status"] == "pending"
    assert [attempt["number"] for attempt in response.data["attempts"]] == [1, 2]
    assert response.data["attempts"][0]["response_body"] == "boom"


@pytest.mark.parametrize("method", ["post", "put", "patch", "delete"])
def test_the_delivery_log_is_read_only(
    api: APIClient, make_delivery: Callable[..., Delivery], method: str
) -> None:
    url = LIST_URL if method == "post" else detail_url(make_delivery().pk)

    assert getattr(api, method)(url).status_code == 405


def test_redeliver_answers_202_and_queues_the_delivery(
    api: APIClient,
    make_delivery: Callable[..., Delivery],
    django_capture_on_commit_callbacks: Any,
    published: list[tuple[str, list[str]]],
) -> None:
    pk = make_delivery(
        status=Delivery.Status.FAILED,
        attempt_count=8,
        next_attempt_at=None,
        completed_at=timezone.now(),
    ).pk

    with django_capture_on_commit_callbacks(execute=True):
        response = api.post(redeliver_url(pk))

    assert response.status_code == 202
    assert response.data["id"] == str(pk)
    assert response.data["status"] == "pending"
    assert response.data["max_attempts"] == 9
    assert published == [("webhooks.deliver", [str(pk)])]


def test_redeliver_answers_409_while_pending(
    api: APIClient, make_delivery: Callable[..., Delivery]
) -> None:
    response = api.post(redeliver_url(make_delivery().pk))

    assert response.status_code == 409
    assert response.data["detail"] == "The delivery is still pending."


@pytest.mark.parametrize("pk", [uuid.uuid4(), "nonsense"])
def test_redeliver_answers_404_for_an_unknown_id(api: APIClient, pk: object) -> None:
    assert api.post(redeliver_url(pk)).status_code == 404


def test_redeliver_without_a_token_gets_401(make_delivery: Callable[..., Delivery]) -> None:
    assert APIClient().post(redeliver_url(make_delivery().pk)).status_code == 401
