from app.security.rate_limit import RateLimiter


class _Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


def test_limit_triggers_after_configured_attempts() -> None:
    limiter = RateLimiter(limit=3, window_s=60, clock=_Clock())
    assert [limiter.allow("ip-1") for _ in range(4)] == [True, True, True, False]


def test_limit_resets_after_window() -> None:
    clock = _Clock()
    limiter = RateLimiter(limit=2, window_s=60, clock=clock)
    assert limiter.allow("ip-1") and limiter.allow("ip-1")
    assert not limiter.allow("ip-1")
    clock.t = 60.0
    assert limiter.allow("ip-1")


def test_keys_are_counted_separately() -> None:
    limiter = RateLimiter(limit=1, window_s=60, clock=_Clock())
    assert limiter.allow("ip-1")
    assert not limiter.allow("ip-1")
    assert limiter.allow("ip-2")


def test_refused_attempts_do_not_extend_the_block() -> None:
    clock = _Clock()
    limiter = RateLimiter(limit=1, window_s=60, clock=clock)
    assert limiter.allow("ip-1")
    clock.t = 30.0
    assert not limiter.allow("ip-1")
    clock.t = 60.0
    assert limiter.allow("ip-1")
