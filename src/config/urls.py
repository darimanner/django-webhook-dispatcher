from django.contrib import admin
from django.http import HttpRequest, JsonResponse
from django.urls import include, path


def live(request: HttpRequest) -> JsonResponse:
    return JsonResponse({"status": "ok"})


urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/v1/", include("webhooks.api.urls")),
    path("health/live", live),
]
