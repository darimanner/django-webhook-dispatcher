import logging

from django.apps import AppConfig

logger = logging.getLogger(__name__)


class DemoConfig(AppConfig):
    name = "demo"

    def ready(self) -> None:
        logger.warning(
            "Demo mode is on: /demo/receiver/ answers without authentication. "
            "Do not use this instance for real traffic."
        )
