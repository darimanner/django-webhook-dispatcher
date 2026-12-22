"""The outgoing HTTP request of one delivery attempt."""

import json
import time
from dataclasses import dataclass
from datetime import datetime

import httpx
from django.utils import timezone

from webhooks.models import Delivery
from webhooks.signing import sign
from webhooks.targets import UnsafeTarget, is_trusted, resolve, validate_url

REQUEST_TIMEOUT = 10.0  # seconds, for each connect, write and read
RESPONSE_BODY_LIMIT = 1024
ERROR_LIMIT = 1024


@dataclass(frozen=True, kw_only=True)
class SendResult:
    started_at: datetime
    duration_ms: int
    response_status: int | None = None
    response_body: str = ""
    error: str = ""

    @property
    def ok(self) -> bool:
        return self.response_status is not None and 200 <= self.response_status < 300


def send(delivery: Delivery, *, transport: httpx.BaseTransport | None = None) -> SendResult:
    """Post the event once. A delivery failure is a result, not an exception."""
    event = delivery.event
    endpoint = delivery.endpoint
    # Serialized once: the signature must cover exactly the bytes that are sent.
    body = json.dumps(
        {"type": event.type, "timestamp": event.created_at.isoformat(), "data": event.payload},
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode()
    message_id = str(event.pk)
    started_at = timezone.now()
    timestamp = int(started_at.timestamp())
    headers = {
        "content-type": "application/json",
        "user-agent": "django-webhook-dispatcher",
        "accept-encoding": "identity",
        "webhook-id": message_id,
        "webhook-timestamp": str(timestamp),
        "webhook-signature": sign(endpoint.secret, message_id, timestamp, body),
    }

    status: int | None = None
    prefix = bytearray()
    error = ""
    started = time.monotonic()
    try:
        # Again: the row may predate a settings change or come from the shell.
        validate_url(endpoint.url)
        url = httpx.URL(endpoint.url)
        extensions = {}
        if not is_trusted(url.host):
            # The encoded name, so that what is checked is exactly what httpx would have called.
            host = url.raw_host.decode()
            headers["host"] = url.netloc.decode()
            # Certificates name a host without the trailing dot of its absolute form.
            extensions["sni_hostname"] = host.rstrip(".")
            # Connecting by name would look it up again, and DNS could answer differently.
            url = url.copy_with(host=resolve(host, url.port or 443))
        with (
            httpx.Client(
                transport=transport,
                timeout=REQUEST_TIMEOUT,
                trust_env=False,
                follow_redirects=False,
            ) as client,
            client.stream(
                "POST", url, content=body, headers=headers, extensions=extensions
            ) as response,
        ):
            status = response.status_code
            # Each byte of a dripping body restarts the read timeout, so the whole body has its own.
            deadline = time.monotonic() + REQUEST_TIMEOUT
            # Raw: a small compressed body could expand to gigabytes.
            for chunk in response.iter_raw():
                prefix += chunk
                if len(prefix) >= RESPONSE_BODY_LIMIT or time.monotonic() >= deadline:
                    break
    except Exception as exc:
        # OSError is a failed lookup, UnicodeError a host label that is empty or too long.
        expected = isinstance(
            exc, UnsafeTarget | OSError | UnicodeError | httpx.HTTPError | httpx.InvalidURL
        )
        # The receiver has answered once the status is known, so then not even the caller's
        # time limit, which can interrupt a read, may turn the answer into a failure.
        if status is None and not expected:
            raise
        # Bounded, because a protocol error quotes the receiver's invalid line in full.
        error = f"{type(exc).__name__}: {exc}"[:ERROR_LIMIT]

    text = prefix[:RESPONSE_BODY_LIMIT].decode(errors="replace")
    return SendResult(
        started_at=started_at,
        duration_ms=round((time.monotonic() - started) * 1000),
        response_status=status,
        # PostgreSQL text cannot hold NUL.
        response_body=text.replace("\x00", "\ufffd"),
        error=error,
    )
