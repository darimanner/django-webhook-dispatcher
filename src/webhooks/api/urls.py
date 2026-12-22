from rest_framework.routers import SimpleRouter

from webhooks.api.views import EndpointViewSet, EventViewSet

router = SimpleRouter()
router.register("endpoints", EndpointViewSet)
router.register("events", EventViewSet)

urlpatterns = router.urls
