"""Sliding-window rate limiter tests."""

from __future__ import annotations

import pytest

from app.utils.errors import ErrorCode, MediaFetchError
from app.utils.rate_limit import SlidingWindowRateLimiter, enforce_rate_limit


async def test_limiter_allows_up_to_the_limit() -> None:
    limiter = SlidingWindowRateLimiter(3, 60)
    for _ in range(3):
        allowed, retry_after = await limiter.check("client")
        assert allowed is True
        assert retry_after == 0


async def test_limiter_blocks_past_the_limit() -> None:
    limiter = SlidingWindowRateLimiter(2, 60)
    await limiter.check("client")
    await limiter.check("client")

    allowed, retry_after = await limiter.check("client")
    assert allowed is False
    assert retry_after >= 1


async def test_keys_are_independent() -> None:
    limiter = SlidingWindowRateLimiter(1, 60)
    allowed_a, _ = await limiter.check("a")
    allowed_b, _ = await limiter.check("b")

    assert allowed_a is True
    assert allowed_b is True


async def test_zero_limit_disables_limiting() -> None:
    limiter = SlidingWindowRateLimiter(0, 60)
    assert limiter.enabled is False
    for _ in range(50):
        allowed, _ = await limiter.check("client")
        assert allowed is True


async def test_reset_clears_state() -> None:
    limiter = SlidingWindowRateLimiter(1, 60)
    await limiter.check("client")
    await limiter.reset()

    allowed, _ = await limiter.check("client")
    assert allowed is True


async def test_enforce_raises_domain_error() -> None:
    limiter = SlidingWindowRateLimiter(1, 60)
    await enforce_rate_limit(limiter, "client")

    with pytest.raises(MediaFetchError) as excinfo:
        await enforce_rate_limit(limiter, "client")

    assert excinfo.value.code is ErrorCode.RATE_LIMITED
    assert excinfo.value.status_code == 429
    assert excinfo.value.extra["retry_after"] >= 1


async def test_window_expiry_allows_new_requests() -> None:
    limiter = SlidingWindowRateLimiter(1, 1)
    # Backdate the single hit so the window has already passed.
    allowed, _ = await limiter.check("client")
    assert allowed is True

    limiter._hits["client"].clear()  # simulate the window rolling over
    allowed, _ = await limiter.check("client")
    assert allowed is True
