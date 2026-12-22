import uuid
from collections.abc import Callable
from typing import Any

import pytest
from django.contrib.auth.models import Permission, User
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from webhooks import admin
from webhooks.models import Delivery, DeliveryAttempt, Endpoint, Event

FINISHED: dict[str, Any] = {
    "status": "failed",
    "attempt_count": 8,
    "next_attempt_at": None,
    "completed_at": timezone.now(),
}


def url(model: str, view: str, *args: object) -> str:
    return reverse(f"admin:webhooks_{model}_{view}", args=args)


def listed(client: Client, model: str, **params: str) -> set[uuid.UUID]:
    response = client.get(url(model, "changelist"), params)
    assert response.status_code == 200
    return {row.pk for row in response.context["cl"].result_list}


def queries_of(client: Client, path: str) -> list[str]:
    with CaptureQueriesContext(connection) as queries:
        assert client.get(path).status_code == 200
    return [query["sql"] for query in queries]


def add_attempt(delivery: Delivery, number: int) -> None:
    DeliveryAttempt.objects.create(
        delivery=delivery,
        number=number,
        started_at=timezone.now(),
        duration_ms=12,
        response_status=500,
        response_body=f"boom {number}",
    )


def endpoint_form(**kwargs: str) -> dict[str, str]:
    defaults = {
        "url": "https://example.com/hook",
        "description": "",
        "event_types": "order.created, order.paid",
        "is_active": "on",
    }
    return defaults | kwargs


def redeliver_form(*deliveries: Delivery, select_across: int = 0) -> dict[str, Any]:
    return {
        "action": "redeliver",
        "_selected_action": [str(delivery.pk) for delivery in deliveries],
        "select_across": select_across,
        "index": 0,
    }


def messages_of(response: Any) -> list[str]:
    return [str(message) for message in response.context["messages"]]


def test_secret_is_shown_once_after_creating_an_endpoint(admin_client: Client) -> None:
    response = admin_client.post(url("endpoint", "add"), endpoint_form(), follow=True)

    endpoint = Endpoint.objects.get()
    assert endpoint.event_types == ["order.created", "order.paid"]
    assert response.content.decode().count(endpoint.secret) == 1
    # The default storage may put a message, and the secret with it, into a cookie.
    assert "messages" not in admin_client.cookies
    for page in [
        url("endpoint", "changelist"),
        url("endpoint", "add"),
        url("endpoint", "change", endpoint.pk),
        url("endpoint", "history", endpoint.pk),
    ]:
        reply = admin_client.get(page)
        assert reply.status_code == 200
        assert endpoint.secret not in reply.content.decode()


@pytest.fixture
def viewer_client(client: Client, db: None) -> Client:
    user = User.objects.create_user("viewer", is_staff=True)
    user.user_permissions.set(Permission.objects.filter(codename__startswith="view_"))
    client.force_login(user)
    return client


@pytest.mark.parametrize(
    ("model", "lookup"),
    [
        ("endpoint", "secret"),
        ("endpoint", "secret__exact"),
        ("endpoint", "secret__startswith"),
        ("endpoint", "secret__gt"),
        ("endpoint", "secret__regex"),
        ("endpoint", "deliveries__endpoint__secret__startswith"),
        ("delivery", "endpoint__secret__startswith"),
        ("delivery", "endpoint_id__secret__startswith"),
        ("delivery", "event__deliveries__endpoint__secret__startswith"),
        ("delivery", "attempts__delivery__endpoint__secret__startswith"),
        ("event", "deliveries__endpoint__secret__startswith"),
        ("event", "deliveries__attempts__delivery__endpoint__secret__startswith"),
    ],
)
def test_secret_cannot_be_probed_through_a_list_url(
    viewer_client: Client, make_delivery: Callable[..., Delivery], model: str, lookup: str
) -> None:
    make_delivery()

    # An accepted lookup answers by which rows are listed, one guessed character at a time.
    response = viewer_client.get(url(model, "changelist"), {lookup: "whsec_"})

    assert response.status_code == 400


@pytest.mark.parametrize("model", ["endpoint", "delivery", "event"])
def test_no_list_ordering_uses_or_shows_the_secret(
    viewer_client: Client, make_delivery: Callable[..., Delivery], model: str
) -> None:
    secret = make_delivery().endpoint.secret

    for column in range(8):
        for order in (f"{column}", f"-{column}"):
            response = viewer_client.get(url(model, "changelist"), {"o": order})
            assert response.status_code == 200
            assert "secret" not in str(response.context["cl"].queryset.query.order_by)
            assert secret not in response.content.decode()


def test_endpoint_list_still_accepts_other_lookups(
    viewer_client: Client, make_endpoint: Callable[..., Endpoint]
) -> None:
    active = make_endpoint(url="https://one.example/hook")
    make_endpoint(url="https://two.example/hook", is_active=False)

    assert listed(viewer_client, "endpoint", is_active__exact="1") == {active.pk}
    assert listed(viewer_client, "endpoint", url__startswith="https://one") == {active.pk}


def test_endpoint_can_be_changed_without_showing_or_replacing_the_secret(
    admin_client: Client, make_endpoint: Callable[..., Endpoint]
) -> None:
    endpoint = make_endpoint()
    form = endpoint_form(event_types="order.paid", secret="whsec_mine")

    response = admin_client.post(url("endpoint", "change", endpoint.pk), form, follow=True)

    stored = Endpoint.objects.get()
    assert stored.event_types == ["order.paid"]
    assert stored.secret == endpoint.secret
    assert endpoint.secret not in response.content.decode()


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("url", "http://example.com/hook", "The URL must use https."),
        ("url", "https://user:pass@example.com/", "Credentials in the URL are not allowed."),
        ("event_types", "", "This field is required."),
        ("event_types", "order.created,,order.paid", "Item 2 in the array did not validate"),
        ("event_types", "order.created, order.created", "Event types must not repeat."),
        ("event_types", "x" * 101, "Item 1 in the array did not validate"),
        ("event_types", "order created", "may use only"),
        ("event_types", "order.paid, order.*", "may use only"),
    ],
)
def test_endpoint_form_refuses_what_the_api_refuses(
    admin_client: Client, field: str, value: str, message: str
) -> None:
    response = admin_client.post(url("endpoint", "add"), endpoint_form(**{field: value}))

    assert response.status_code == 200
    errors = response.context["adminform"].form.errors
    assert list(errors) == [field]
    assert message in errors[field][0]
    assert not Endpoint.objects.exists()


def test_the_delivery_list_is_named_in_plural(admin_client: Client) -> None:
    assert "Deliveries" in admin_client.get(reverse("admin:index")).content.decode()


def test_endpoints_cannot_be_deleted(
    admin_client: Client, make_endpoint: Callable[..., Endpoint]
) -> None:
    endpoint = make_endpoint()

    assert admin_client.get(url("endpoint", "delete", endpoint.pk)).status_code == 403
    changelist = admin_client.get(url("endpoint", "changelist"))
    assert "delete_selected" not in changelist.content.decode()


@pytest.mark.parametrize("model", ["delivery", "event"])
def test_the_log_cannot_be_added_to_changed_or_deleted(
    admin_client: Client, make_delivery: Callable[..., Delivery], model: str
) -> None:
    delivery = make_delivery()
    pk = delivery.pk if model == "delivery" else delivery.event_id

    assert admin_client.get(url(model, "add")).status_code == 403
    assert admin_client.post(url(model, "change", pk), {}).status_code == 403
    assert admin_client.get(url(model, "delete", pk)).status_code == 403
    page = admin_client.get(url(model, "change", pk)).content.decode()
    assert 'name="_save"' not in page
    assert "<select" not in page
    assert "delete_selected" not in admin_client.get(url(model, "changelist")).content.decode()


def test_delivery_page_shows_the_attempts_with_a_constant_number_of_queries(
    admin_client: Client, make_delivery: Callable[..., Delivery]
) -> None:
    delivery = make_delivery(attempt_count=5)
    add_attempt(delivery, 1)
    page = url("delivery", "change", delivery.pk)
    admin_client.get(page)  # fills the content type cache
    with_one = len(queries_of(admin_client, page))
    for number in range(2, 6):
        add_attempt(delivery, number)

    assert len(queries_of(admin_client, page)) == with_one
    content = admin_client.get(page).content.decode()
    assert "boom 1" in content and "boom 5" in content


def test_delivery_list_filters_by_status_endpoint_and_type(
    admin_client: Client,
    make_delivery: Callable[..., Delivery],
    make_endpoint: Callable[..., Endpoint],
    make_event: Callable[..., Event],
) -> None:
    endpoint = make_endpoint(event_types=["order.created", "order.paid"])
    failed = make_delivery(endpoint=endpoint, **FINISHED)
    paid = make_delivery(event=make_event(type="order.paid"))

    assert listed(admin_client, "delivery") == {failed.pk, paid.pk}
    assert listed(admin_client, "delivery", status__exact="failed") == {failed.pk}
    assert listed(admin_client, "delivery", endpoint__id__exact=str(endpoint.pk)) == {failed.pk}
    assert listed(admin_client, "delivery", type="order.paid") == {paid.pk}
    assert "?type=order.paid" in admin_client.get(url("delivery", "changelist")).content.decode()


def test_delivery_list_is_searched_by_event_id(
    admin_client: Client, make_delivery: Callable[..., Delivery]
) -> None:
    wanted, _ = make_delivery(), make_delivery()

    assert listed(admin_client, "delivery", q=str(wanted.event_id)) == {wanted.pk}
    assert listed(admin_client, "delivery", q="nonsense") == set()


@pytest.mark.parametrize("model", ["delivery", "event"])
def test_lists_stay_cheap_as_the_log_grows(
    admin_client: Client, make_delivery: Callable[..., Delivery], model: str
) -> None:
    make_delivery()
    path = url(model, "changelist")
    admin_client.get(path)
    with_one = len(queries_of(admin_client, path))
    for _ in range(4):
        make_delivery()

    # Facets would count the whole log once per filter value.
    queries = queries_of(admin_client, f"{path}?_facets=True")

    assert len(queries) == with_one
    counts = [sql for sql in queries if "COUNT(" in sql]
    assert counts and all("LIMIT" in sql for sql in counts)
    assert not [sql for sql in queries if "DISTINCT" in sql]


def test_redeliver_action_reports_what_it_skipped(
    admin_client: Client,
    make_delivery: Callable[..., Delivery],
    django_capture_on_commit_callbacks: Any,
    published: list[tuple[str, list[str]]],
) -> None:
    failed, pending = make_delivery(**FINISHED), make_delivery()

    with django_capture_on_commit_callbacks(execute=True):
        response = admin_client.post(
            url("delivery", "changelist"), redeliver_form(failed, pending), follow=True
        )

    assert messages_of(response) == ["Queued for redelivery: 1. Skipped as still pending: 1."]
    failed.refresh_from_db()
    assert failed.status == Delivery.Status.PENDING
    assert failed.max_attempts == 9
    assert published == [("webhooks.deliver", [str(failed.pk)])]


def test_selecting_everything_stops_where_the_list_does(
    admin_client: Client,
    make_delivery: Callable[..., Delivery],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(admin, "LIST_LIMIT", 2)
    oldest, older, newest = (make_delivery(**FINISHED) for _ in range(3))
    changelist = url("delivery", "changelist")

    assert admin_client.get(changelist).context["cl"].result_count == 2
    admin_client.post(changelist, redeliver_form(newest, select_across=1))

    reopened = Delivery.objects.filter(status=Delivery.Status.PENDING)
    assert set(reopened.values_list("pk", flat=True)) == {older.pk, newest.pk}


@pytest.mark.parametrize(
    ("codenames", "allowed"),
    [(["view_delivery"], False), (["view_delivery", "change_delivery"], True)],
    ids=["viewer", "operator"],
)
def test_redelivery_needs_the_change_permission(
    client: Client,
    make_delivery: Callable[..., Delivery],
    codenames: list[str],
    allowed: bool,
) -> None:
    user = User.objects.create_user("operator", is_staff=True)
    user.user_permissions.set(Permission.objects.filter(codename__in=codenames))
    client.force_login(user)
    delivery = make_delivery(**FINISHED)
    changelist = url("delivery", "changelist")

    assert ('value="redeliver"' in client.get(changelist).content.decode()) is allowed
    client.post(changelist, redeliver_form(delivery))

    delivery.refresh_from_db()
    assert (delivery.status == Delivery.Status.PENDING) is allowed
