import os

from celery import Celery

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

# Seconds between two sweeps for due deliveries.
SWEEP_INTERVAL = 10

app = Celery("config")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.conf.beat_schedule = {
    "sweep": {
        "task": "webhooks.sweep",
        "schedule": SWEEP_INTERVAL,
        # A sweep still queued when the next one is sent is dropped: it would enqueue the same rows.
        "options": {"expires": SWEEP_INTERVAL},
    },
}
app.autodiscover_tasks()
