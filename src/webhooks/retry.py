"""When a failed delivery is tried again."""

import random
from datetime import timedelta

from django.conf import settings

MAX_DELAY_SECONDS = 12 * 60 * 60


def next_delay(attempt: int) -> timedelta:
    """Return how long to wait after failed attempt number `attempt`, counted from 1."""
    seconds = min(settings.WEBHOOKS_RETRY_BASE_SECONDS * 4 ** (attempt - 1), MAX_DELAY_SECONDS)
    # Jitter also at the cap, so that deliveries that failed together do not return together.
    return timedelta(seconds=seconds * random.uniform(0.8, 1.2))
