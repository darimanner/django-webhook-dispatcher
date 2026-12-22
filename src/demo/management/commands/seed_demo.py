"""Create what it takes to watch deliveries: demo endpoints, an API token and an admin."""

import secrets
from typing import Any

from django.contrib.auth.models import User
from django.core.management.base import BaseCommand, CommandParser
from django.db import transaction
from rest_framework.authtoken.models import Token

from demo.views import STATUSES
from webhooks.models import Endpoint

USERNAME = "demo"
EVENT_TYPE = "demo.ping"
# The web service of the Compose app profile, as the worker reaches it.
RECEIVER_URL = "http://web:8000/demo/receiver"
MANAGE = "docker compose --profile app exec web python manage.py"

CURL = """\
curl -i {base_url}/api/v1/events/ \\
  -H "Authorization: Token {token}" \\
  -H "Content-Type: application/json" \\
  -d '{{"type": "{event_type}", "payload": {{"hello": "world"}}}}'"""


class Command(BaseCommand):
    help = "Create demo endpoints, an API token and an admin. Safe to run again."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--base-url",
            default="http://127.0.0.1:8000",
            help="Address of the web server as you reach it, for the printed commands.",
        )

    def handle(self, *args: Any, base_url: str, **options: Any) -> None:
        password = ""
        with transaction.atomic():
            for mode in STATUSES:
                url = f"{RECEIVER_URL}/{mode}/"
                if not Endpoint.objects.filter(url=url).exists():
                    Endpoint.objects.create(
                        url=url, description=f"Demo receiver: {mode}", event_types=[EVENT_TYPE]
                    )
            user, new_user = User.objects.get_or_create(
                username=USERNAME, defaults={"is_staff": True, "is_superuser": True}
            )
            if new_user:
                password = secrets.token_urlsafe(16)
                user.set_password(password)
                user.save(update_fields=["password"])
            token, new_token = Token.objects.get_or_create(user=user)

        lines = [
            f"Endpoints for {EVENT_TYPE} events: {RECEIVER_URL}/{{{','.join(STATUSES)}}}/",
            "",
            f"Admin:     {base_url}/admin/",
            f"User:      {USERNAME}",
            f"Password:  {password}"
            if new_user
            else f"The user already exists. New password: {MANAGE} changepassword {USERNAME}",
            f"API token: {token.key}"
            if new_token
            else f"The API token already exists. New one: {MANAGE} drf_create_token -r {USERNAME}",
            "",
            "Post an event:",
            "",
            CURL.format(
                base_url=base_url,
                token=token.key if new_token else "<token>",
                event_type=EVENT_TYPE,
            ),
            "",
            f"Then watch {base_url}/admin/webhooks/delivery/",
            "ok succeeds at once, down is retried, flaky may fail a few times before it succeeds.",
        ]
        self.stdout.write("\n".join(lines))
