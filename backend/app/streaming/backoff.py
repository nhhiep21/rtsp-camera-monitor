"""Reconnect delays: exponential backoff with "full jitter".

AWS Architecture Blog, "Exponential Backoff And Jitter": a random delay in
[0, min(cap, base * 2^n)] spreads out clients that failed at the same moment, so
32 cameras do not hit a recovering RTSP server in lockstep.
"""

import random

MAX_EXPONENT = 30  # 2**30 s is far beyond any cap; also avoids float overflow after ~1000 failures


class Backoff:
    def __init__(self, base_s: float, max_s: float, rng: random.Random | None = None) -> None:
        self.base_s = base_s
        self.max_s = max_s
        self.failures = 0
        self._rng = rng or random.Random()

    def next_delay(self) -> float:
        ceiling = min(self.max_s, self.base_s * 2 ** min(self.failures, MAX_EXPONENT))
        self.failures += 1
        return self._rng.uniform(0, ceiling)

    def reset(self) -> None:
        self.failures = 0
