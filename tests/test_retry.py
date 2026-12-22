import random
from datetime import timedelta

import pytest
from pytest_django import Settings

from webhooks.retry import next_delay

CAP = 12 * 60 * 60


@pytest.fixture
def no_jitter(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(random, "uniform", lambda low, high: 1.0)


@pytest.mark.usefixtures("no_jitter")
@pytest.mark.parametrize(
    ("attempt", "seconds"),
    [(1, 30), (2, 120), (3, 480), (4, 1920), (5, 7680), (6, 30720), (7, CAP)],
)
def test_delay_grows_fourfold_up_to_the_cap(attempt: int, seconds: int) -> None:
    assert next_delay(attempt) == timedelta(seconds=seconds)


@pytest.mark.usefixtures("no_jitter")
@pytest.mark.parametrize("attempt", [8, 9, 32767])
def test_redelivered_attempts_stay_at_the_cap(attempt: int) -> None:
    assert next_delay(attempt) == timedelta(seconds=CAP)


@pytest.mark.usefixtures("no_jitter")
def test_base_delay_is_a_setting(settings: Settings) -> None:
    settings.WEBHOOKS_RETRY_BASE_SECONDS = 1

    assert [next_delay(n).total_seconds() for n in (1, 2, 3)] == [1, 4, 16]


@pytest.mark.parametrize(("attempt", "seconds"), [(1, 30), (7, CAP)])
def test_jitter_spreads_the_delay_both_ways(attempt: int, seconds: int) -> None:
    factors = [next_delay(attempt).total_seconds() / seconds for _ in range(500)]

    assert 0.8 <= min(factors) < 0.9
    assert 1.1 < max(factors) <= 1.2
