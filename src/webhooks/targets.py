"""Which URLs a webhook may be sent to."""

from urllib.parse import urlsplit

from django.conf import settings


class UnsafeTarget(Exception):
    """The URL must not be called."""


def validate_url(url: str) -> None:
    """Check the shape of a target URL, without resolving the host.

    Raises:
        UnsafeTarget: Not https (http is allowed for trusted hosts), no host, or has credentials.
    """
    # urlsplit drops tabs and newlines silently, so refuse them before parsing.
    if any(char.isspace() or not char.isprintable() for char in url):
        raise UnsafeTarget("The URL must not contain spaces or control characters.")
    try:
        parts = urlsplit(url)
        _ = parts.port  # raises on a port that is not a number or out of range
    except ValueError as error:
        raise UnsafeTarget("Not a valid URL.") from error
    if not parts.hostname:
        raise UnsafeTarget("The URL needs a host.")
    if "@" in parts.netloc:
        raise UnsafeTarget("Credentials in the URL are not allowed.")
    trusted = {host.lower() for host in settings.WEBHOOKS_TRUSTED_HOSTS}
    if parts.scheme != "https" and not (parts.scheme == "http" and parts.hostname in trusted):
        raise UnsafeTarget("The URL must use https.")
