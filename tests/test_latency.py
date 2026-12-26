"""Latency tracker: round trips from ping and pong, with a fake clock for exact values."""

from app.gateway.latency import MAX_PENDING_PINGS, LatencyTracker


class FakeClock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


def _round_trip(tracker: LatencyTracker, clock: FakeClock, delay_ms: int) -> None:
    token = tracker.ping_sent()
    clock.t += delay_ms / 1000
    assert tracker.pong_received(token)


def test_no_median_before_the_first_pong() -> None:
    assert LatencyTracker().median_ms is None


def test_median_of_the_last_five_round_trips() -> None:
    clock = FakeClock()
    tracker = LatencyTracker(now=clock)
    for delay in [10, 20, 30, 40, 50, 60]:
        _round_trip(tracker, clock, delay)
    assert tracker.samples == [20, 30, 40, 50, 60]
    assert tracker.median_ms == 40


def test_unknown_or_repeated_pong_is_ignored() -> None:
    clock = FakeClock()
    tracker = LatencyTracker(now=clock)
    assert tracker.pong_received(999) is False
    token = tracker.ping_sent()
    clock.t += 0.05
    assert tracker.pong_received(token) is True
    assert tracker.pong_received(token) is False
    assert tracker.samples == [50]


def test_pong_for_a_forgotten_ping_is_ignored() -> None:
    clock = FakeClock()
    tracker = LatencyTracker(now=clock)
    first = tracker.ping_sent()
    for _ in range(MAX_PENDING_PINGS):
        tracker.ping_sent()
    assert tracker.pong_received(first) is False
