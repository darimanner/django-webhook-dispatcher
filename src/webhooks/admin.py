from itertools import chain
from typing import TYPE_CHECKING, Any, cast

from django import forms
from django.contrib import admin, messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db.models import QuerySet
from django.db.models.constants import LOOKUP_SEP
from django.http import HttpRequest
from django.utils.functional import cached_property

from webhooks.models import (
    Delivery,
    DeliveryAttempt,
    Endpoint,
    Event,
    check_distinct_event_types,
    validate_event_type,
)
from webhooks.services.delivery import redeliver_finished
from webhooks.targets import UnsafeTarget, validate_url

# How many rows of the log a list counts, pages through and hands to an action.
LIST_LIMIT = 10_000

# The stubs want type arguments, which these classes do not accept at runtime.
if TYPE_CHECKING:
    _ModelAdmin = admin.ModelAdmin[Any]
    _ModelForm = forms.ModelForm[Endpoint]
    _Inline = admin.TabularInline[DeliveryAttempt, Delivery]
    _Paginator = Paginator[Any]
else:
    _ModelAdmin, _ModelForm = admin.ModelAdmin, forms.ModelForm
    _Inline, _Paginator = admin.TabularInline, Paginator


class EndpointForm(_ModelForm):
    class Meta:
        model = Endpoint
        # The secret is left out: it is shown once, when the endpoint is created.
        fields = ["url", "description", "event_types", "is_active"]
        help_texts = {"event_types": "Comma separated, for example: order.created, order.paid"}

    def clean_url(self) -> str:
        url: str = self.cleaned_data["url"]
        try:
            validate_url(url)
        except UnsafeTarget as error:
            raise ValidationError(str(error)) from error
        return url

    def clean_event_types(self) -> list[str]:
        event_types: list[str] = self.cleaned_data["event_types"]
        for name in event_types:
            validate_event_type(name)
        check_distinct_event_types(event_types)
        return event_types


class GuardedAdmin(_ModelAdmin):
    """Refuses list URL filters that go through any of `hidden_lookups`.

    Django lets a list be filtered by its own columns and a related primary key, so someone who
    may only view it could guess a secret held there, one prefix at a time.
    """

    hidden_lookups: frozenset[str]

    def lookup_allowed(self, lookup: str, value: str, request: HttpRequest) -> bool:
        if not self.hidden_lookups.isdisjoint(lookup.split(LOOKUP_SEP)):
            return False
        return super().lookup_allowed(lookup, value, request)


@admin.register(Endpoint)
class EndpointAdmin(GuardedAdmin):
    hidden_lookups = frozenset({"secret"})
    form = EndpointForm
    list_display = ["url", "description", "event_types", "is_active", "created_at"]
    ordering = ["-created_at", "-pk"]

    def has_delete_permission(self, request: HttpRequest, obj: object = None) -> bool:
        return False

    def save_model(self, request: HttpRequest, obj: Endpoint, form: Any, change: bool) -> None:
        super().save_model(request, obj, form, change)
        if not change:
            self.message_user(
                request, f"Signing secret, shown only this once: {obj.secret}", messages.WARNING
            )


class ReadOnly:
    def has_add_permission(self, request: HttpRequest, obj: object = None) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: object = None) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj: object = None) -> bool:
        return False


class CappedPaginator(_Paginator):
    """Counts at most LIST_LIMIT rows: an exact count reads the whole log on every visit."""

    # shortcut: older rows are reached by filter or search; keyset pages if operators need more.
    @cached_property
    def count(self) -> int:
        return cast(QuerySet[Any], self.object_list)[:LIST_LIMIT].count()


class LogAdmin(ReadOnly, _ModelAdmin):
    """A part of the delivery log: nothing in it is added, edited or removed by hand."""

    # The order of an index, and no sorting by other columns: the log is never pruned.
    ordering = ["-created_at", "-pk"]
    sortable_by = ()
    paginator = CappedPaginator
    show_full_result_count = False
    show_facets = admin.ShowFacets.NEVER


@admin.register(Event)
class EventAdmin(LogAdmin):
    list_display = ["id", "type", "idempotency_key", "created_at"]


class EventTypeFilter(admin.SimpleListFilter):
    title = "event type"
    parameter_name = "type"

    def lookups(self, request: HttpRequest, model_admin: Any) -> list[tuple[str, str]]:
        # Not the types found in the log: that reads all of it on every visit.
        # shortcut: a type no endpoint subscribes to any more is not offered, ?type= still works.
        subscribed = Endpoint.objects.values_list("event_types", flat=True)
        return [(name, name) for name in sorted(set(chain.from_iterable(subscribed)))]

    def queryset(self, request: HttpRequest, queryset: QuerySet[Any]) -> QuerySet[Any]:
        value = self.value()
        return queryset.filter(event__type=value) if value else queryset


class DeliveryAttemptInline(ReadOnly, _Inline):
    model = DeliveryAttempt
    fields = [
        "number",
        "started_at",
        "duration_ms",
        "response_status",
        "response_body",
        "error",
    ]
    ordering = ["number"]


@admin.register(Delivery)
class DeliveryAdmin(LogAdmin):
    list_display = [
        "id",
        "event",
        "endpoint",
        "status",
        "attempt_count",
        "next_attempt_at",
        "created_at",
    ]
    list_select_related = ["event", "endpoint"]
    list_filter = ["status", "endpoint", EventTypeFilter]
    search_fields = ["event__id__exact"]
    search_help_text = "Event id"
    inlines = [DeliveryAttemptInline]
    actions = ["redeliver"]

    def has_redeliver_permission(self, request: HttpRequest) -> bool:
        # has_change_permission is False to keep the pages read-only, so ask for the permission.
        return request.user.has_perm("webhooks.change_delivery")

    @admin.action(description="Redeliver selected deliveries", permissions=["redeliver"])
    def redeliver(self, request: HttpRequest, queryset: QuerySet[Delivery]) -> None:
        # "Select all" passes every matching row, so stop where the list stops counting.
        ids = list(queryset.values_list("pk", flat=True)[:LIST_LIMIT])
        reopened = redeliver_finished(ids)
        self.message_user(
            request,
            f"Queued for redelivery: {reopened}. Skipped as still pending: {len(ids) - reopened}.",
        )
