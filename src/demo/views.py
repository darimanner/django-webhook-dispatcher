"""A webhook receiver that verifies signatures the way a third-party service would."""

import base64
import hashlib
import hmac
import time
from collections.abc import Mapping
from random import choice

from django.http import HttpRequest, HttpResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from webhooks.models import Endpoint

TOLERANCE_SECONDS = 5 * 60
# What each path answers to a request that verifies.
STATUSES = {"ok": (204,), "flaky": (204, 503), "down": (503,)}


def verify(secret: str, headers: Mapping[str, str], body: bytes) -> bool:
    """Check a Standard Webhooks signature over exactly the bytes that were received."""
    message_id = headers.get("webhook-id", "")
    timestamp = headers.get("webhook-timestamp", "")
    try:
        # A captured request keeps a valid signature, so its age limits a replay.
        if abs(int(time.time()) - int(timestamp)) > TOLERANCE_SECONDS:
            return False
    except ValueError:
        return False
    key = base64.b64decode(secret.removeprefix("whsec_"))
    content = f"{message_id}.{timestamp}.".encode() + body
    expected = b"v1," + base64.b64encode(hmac.new(key, content, hashlib.sha256).digest())
    # The header may list several signatures, as it does while a secret is being rotated.
    return any(
        hmac.compare_digest(expected, signature.encode())
        for signature in headers.get("webhook-signature", "").split()
    )


@csrf_exempt
@require_POST
def receiver(request: HttpRequest, mode: str) -> HttpResponse:
    # A real receiver keeps its secret in its own settings, this one reads the endpoint's row.
    secrets = Endpoint.objects.filter(url__endswith=request.path).values_list("secret", flat=True)
    if not any(verify(secret, request.headers, request.body) for secret in secrets):
        return HttpResponse(status=401)
    return HttpResponse(status=choice(STATUSES[mode]))
