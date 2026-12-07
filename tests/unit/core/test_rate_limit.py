"""core/rate_limit.py: the fixed window used when Redis is not configured.

InMemoryRateLimiter reads ``time.monotonic``, which time-machine does not
patch (it only moves the wall clock), so the clock is replaced here instead.

Catálogo: U-19 a U-22.
"""

from __future__ import annotations

import time

import pytest

from fastapi_base.core.exceptions import BusinessLogicError, ErrorCode
from fastapi_base.core.rate_limit import InMemoryRateLimiter, enforce

KEY = "rl:login:ip:203.0.113.7"
OTHER_KEY = "rl:login:ip:203.0.113.8"
LIMIT = 3
WINDOW_S = 60


class FakeClock:
    """Stand-in for ``time.monotonic`` that only moves when told to."""

    def __init__(self, start: float = 1_000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> FakeClock:
    fake = FakeClock()
    monkeypatch.setattr(time, "monotonic", fake)
    return fake


async def _exhaust(limiter: InMemoryRateLimiter) -> list[bool]:
    """Spend the whole budget for KEY and report what each hit answered."""
    return [await limiter.hit(KEY, LIMIT, WINDOW_S) for _ in range(LIMIT)]


async def test_every_hit_within_the_limit_is_allowed(clock: FakeClock) -> None:
    limiter = InMemoryRateLimiter()

    assert await _exhaust(limiter) == [True] * LIMIT


async def test_the_hit_just_past_the_limit_is_rejected(clock: FakeClock) -> None:
    limiter = InMemoryRateLimiter()
    await _exhaust(limiter)

    assert await limiter.hit(KEY, LIMIT, WINDOW_S) is False


async def test_the_limit_holds_for_the_rest_of_the_window(clock: FakeClock) -> None:
    limiter = InMemoryRateLimiter()
    await _exhaust(limiter)

    clock.advance(WINDOW_S - 1)

    assert await limiter.hit(KEY, LIMIT, WINDOW_S) is False


async def test_a_new_window_starts_the_count_again(clock: FakeClock) -> None:
    limiter = InMemoryRateLimiter()
    await _exhaust(limiter)
    assert await limiter.hit(KEY, LIMIT, WINDOW_S) is False

    clock.advance(WINDOW_S)

    assert await limiter.hit(KEY, LIMIT, WINDOW_S) is True


async def test_the_window_is_measured_from_its_first_hit_not_the_last(
    clock: FakeClock,
) -> None:
    """A fixed window: steady traffic must not keep pushing the reset away."""
    limiter = InMemoryRateLimiter()
    await limiter.hit(KEY, LIMIT, WINDOW_S)
    clock.advance(WINDOW_S - 1)
    await limiter.hit(KEY, LIMIT, WINDOW_S)

    clock.advance(1)

    assert await limiter.hit(KEY, LIMIT, WINDOW_S) is True


async def test_each_key_has_its_own_budget(clock: FakeClock) -> None:
    limiter = InMemoryRateLimiter()
    await _exhaust(limiter)

    assert await limiter.hit(OTHER_KEY, LIMIT, WINDOW_S) is True


async def test_enforce_is_silent_while_the_limiter_allows(clock: FakeClock) -> None:
    await enforce(InMemoryRateLimiter(), KEY, LIMIT, WINDOW_S)


async def test_enforce_raises_rate_limited_once_the_budget_is_spent(
    clock: FakeClock,
) -> None:
    limiter = InMemoryRateLimiter()
    await _exhaust(limiter)

    with pytest.raises(BusinessLogicError) as error:
        await enforce(limiter, KEY, LIMIT, WINDOW_S)

    assert error.value.error_code == ErrorCode.RATE_LIMITED
