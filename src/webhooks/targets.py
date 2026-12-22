"""Which URLs a webhook may be sent to."""

from ipaddress import IPv4Address, IPv6Address, IPv6Network, ip_address
from socket import SOCK_STREAM, getaddrinfo
from urllib.parse import urlsplit

from django.conf import settings

# All public IPv6 hosts are in here. Outside it are the forms that wrap an IPv4 address, such as
# mapped and NAT64 ones, and is_global accepts some of those.
PUBLIC_IPV6 = IPv6Network("2000::/3")


class UnsafeTarget(Exception):
    """The URL must not be called."""


def is_trusted(host: str) -> bool:
    """Whether the https and address checks are waived for this exact hostname."""
    return host.lower() in {trusted.lower() for trusted in settings.WEBHOOKS_TRUSTED_HOSTS}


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
    if parts.scheme != "https" and not (parts.scheme == "http" and is_trusted(parts.hostname)):
        raise UnsafeTarget("The URL must use https.")


def resolve(host: str, port: int) -> str:
    """Look the host up once and return the address to connect to.

    Raises:
        UnsafeTarget: At least one address of the host is outside the public internet.
        OSError: The lookup failed.
        UnicodeError: The host cannot be a DNS name.
    """
    found = getaddrinfo(host, port, type=SOCK_STREAM)
    addresses = [ip_address(sockaddr[0]) for *_, sockaddr in found]
    if not all(_is_public(address) for address in addresses):
        raise UnsafeTarget(f"{host} has an address outside the public internet.")
    # A single address has no fallback, and a container often has no IPv6 route.
    return str(min(addresses, key=lambda address: address.version))


def _is_public(address: IPv4Address | IPv6Address) -> bool:
    if isinstance(address, IPv6Address) and (address.scope_id or address not in PUBLIC_IPV6):
        return False
    return address.is_global and not address.is_multicast
