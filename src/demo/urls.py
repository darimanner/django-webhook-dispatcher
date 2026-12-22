from django.urls import path

from demo.views import STATUSES, receiver

urlpatterns = [path(f"{mode}/", receiver, {"mode": mode}) for mode in STATUSES]
