import logging
from collections.abc import Iterable
from uuid import UUID

from celery import current_app
from django.db import transaction
from kombu.exceptions import OperationalError

# Published by name, because services must not import tasks.
DELIVER_TASK = "webhooks.deliver"

logger = logging.getLogger(__name__)


def enqueue(delivery_ids: Iterable[UUID]) -> None:
    """Publish a deliver task per id once the current transaction commits.

    Never fails the caller: a delivery that was not published stays pending and due.
    """
    ids = [str(delivery_id) for delivery_id in delivery_ids]

    def publish() -> None:
        for done, delivery_id in enumerate(ids):
            try:
                current_app.send_task(DELIVER_TASK, args=[delivery_id])
            except OperationalError as error:
                # Stop here: with the broker down every further id would cost a timeout.
                logger.warning(
                    "Broker unavailable, %d of %d deliveries not enqueued: %s",
                    len(ids) - done,
                    len(ids),
                    error,
                )
                return

    transaction.on_commit(publish, robust=True)
