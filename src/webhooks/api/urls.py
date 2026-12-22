from rest_framework.routers import SimpleRouter

from webhooks.api.views import DeliveryViewSet, EndpointViewSet, EventViewSet

router = SimpleRouter()
router.register("endpoints", EndpointViewSet)
router.register("events", EventViewSet)
router.register("deliveries", DeliveryViewSet)

urlpatterns = router.urls
