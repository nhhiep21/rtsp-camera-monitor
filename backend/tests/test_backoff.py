import random

import pytest

from app.streaming.backoff import Backoff
from app.streaming.rate import RateMeter


def test_ceiling_doubles_up_to_the_cap():
    backoff = Backoff(base_s=1.0, max_s=30.0, rng=random.Random(42))
    for ceiling in [1, 2, 4, 8, 16, 30, 30]:
        assert 0 <= backoff.next_delay() <= ceiling


def test_full_jitter_uses_the_whole_range():
    delays = [Backoff(1.0, 30.0, rng=random.Random(seed)).next_delay() for seed in range(200)]
    assert min(delays) < 0.1 and max(delays) > 0.9


def test_reset_and_no_overflow_after_days_of_failures():
    backoff = Backoff(1.0, 30.0)
    for _ in range(5000):  # 2.0 ** 1024 would overflow without the exponent cap
        assert backoff.next_delay() <= 30.0
    backoff.reset()
    assert backoff.next_delay() <= 1.0


def test_rate_meter_counts_the_last_window_and_decays():
    meter = RateMeter(window_s=2.0)
    for i in range(30):  # 10 events per second for 3 s
        meter.tick(i * 0.1)
    assert meter.rate(3.0) == pytest.approx(10.0, abs=0.5)
    assert meter.rate(10.0) == 0.0
