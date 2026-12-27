from app.security.rate_limit import RateLimiter


class _Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


def test_expired_keys_are_removed_so_memory_is_bounded() -> None:
    clock = _Clock()
    limiter = RateLimiter(limit=2, window_s=60, clock=clock, max_keys=5)
    for i in range(5):
        limiter.allow(f"ip-{i}")
    clock.t = 120.0  # every window has passed
    assert limiter.allow("new-ip")
    assert len(limiter._hits) == 1


def test_table_never_exceeds_max_keys_under_a_flood() -> None:
    clock = _Clock()
    limiter = RateLimiter(limit=2, window_s=60, clock=clock, max_keys=50)
    for i in range(5_000):
        limiter.allow(f"random-{i}")
        assert len(limiter._hits) <= 50


def test_limited_key_stays_limited_while_the_table_is_not_full() -> None:
    clock = _Clock()
    limiter = RateLimiter(limit=2, window_s=60, clock=clock, max_keys=3)
    assert limiter.allow("busy") and limiter.allow("busy")
    assert not limiter.allow("busy")
    limiter.allow("other-1")
    limiter.allow("other-2")
    assert not limiter.allow("busy")  # still limited while it is the newest key kept
