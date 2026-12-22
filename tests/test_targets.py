import pytest
from pytest_django import Settings

from webhooks.targets import UnsafeTarget, validate_url


@pytest.mark.parametrize(
    "url",
    ["https://example.com/hook", "HTTPS://example.com", "https://web:8443/hook?a=1"],
)
def test_https_url_with_a_host_is_valid(url: str) -> None:
    validate_url(url)


@pytest.mark.parametrize(
    "url",
    [
        "",
        "example.com/hook",
        "https://",
        "https:///hook",
        "https://:443",
        "ftp://example.com",
        "http://example.com",
        "https://user@example.com",
        "https://:password@example.com",
        "https://@example.com",
        "https://example.com:99999",
        "https://example.com:port",
        "https://[not-an-address]",
        "https://exa mple.com",
        "https://example.com/a\nb",
    ],
)
def test_other_shapes_are_unsafe(url: str) -> None:
    with pytest.raises(UnsafeTarget):
        validate_url(url)


@pytest.mark.parametrize("url", ["http://web:8000/hook", "http://WEB/hook", "https://web/hook"])
def test_trusted_host_is_matched_case_insensitively(url: str, settings: Settings) -> None:
    settings.WEBHOOKS_TRUSTED_HOSTS = ["Web"]

    validate_url(url)


@pytest.mark.parametrize(
    "url", ["http://web.example.com", "http://notweb", "http://user@web", "ftp://web"]
)
def test_trust_covers_only_http_to_the_exact_host(url: str, settings: Settings) -> None:
    settings.WEBHOOKS_TRUSTED_HOSTS = ["web"]

    with pytest.raises(UnsafeTarget):
        validate_url(url)
