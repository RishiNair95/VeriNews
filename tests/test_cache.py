import threading
import time
from datetime import datetime, timedelta, timezone

import pytest

from news_compare.cache import SWRCache


class Clock:
    def __init__(self):
        self.t = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)

    def __call__(self):
        return self.t

    def advance(self, s):
        self.t += timedelta(seconds=s)


def wait_until(cond, timeout=3.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


def test_fresh_value_is_reused():
    clock, calls = Clock(), []
    c = SWRCache(ttl=60, max_stale=600, clock=clock)
    loader = lambda: calls.append(1) or len(calls)  # noqa: E731
    assert c.get("k", loader).value == 1
    clock.advance(30)
    assert c.get("k", loader).value == 1 and len(calls) == 1


def test_stale_value_served_at_once_and_refreshed_in_background():
    clock, gate, calls = Clock(), threading.Event(), []

    def loader():
        calls.append(1)
        if len(calls) > 1:
            gate.wait(2)  # a slow refresh
        return len(calls)

    c = SWRCache(ttl=60, max_stale=600, clock=clock)
    c.get("k", loader)
    clock.advance(120)
    e = c.get("k", loader)
    assert e.value == 1 and e.refreshing           # old value now, no waiting
    assert c.get("k", loader).value == 1           # still one refresh in flight, not two
    gate.set()
    assert wait_until(lambda: c.peek("k").value == 2)
    assert len(calls) == 2


def test_failed_refresh_keeps_stale_value_and_records_error():
    clock, n = Clock(), {"calls": 0}

    def loader():
        n["calls"] += 1
        if n["calls"] > 1:
            raise RuntimeError("feed down")
        return "ok"

    c = SWRCache(ttl=60, max_stale=600, clock=clock)
    c.get("k", loader)
    clock.advance(120)
    assert c.get("k", loader).value == "ok"
    assert wait_until(lambda: "k" in c.last_error)
    assert c.peek("k").value == "ok" and "feed down" in c.last_error["k"]


def test_too_old_or_missing_loads_in_foreground_and_errors_raise():
    clock = Clock()
    c = SWRCache(ttl=60, max_stale=600, clock=clock)
    with pytest.raises(RuntimeError):
        c.get("k", lambda: (_ for _ in ()).throw(RuntimeError("boom")))
    assert c.peek("k") is None                     # failures aren't cached
    c.get("k", lambda: "v1")
    clock.advance(1000)                            # past max_stale: wait for a fresh load
    e = c.get("k", lambda: "v2")
    assert e.value == "v2" and not e.refreshing


def test_concurrent_first_loads_share_one_call():
    calls, start = [], threading.Event()

    def loader():
        calls.append(1)
        start.wait(2)
        return "v"

    c = SWRCache(ttl=60, max_stale=600)
    out = []
    threads = [threading.Thread(target=lambda: out.append(c.get("k", loader).value)) for _ in range(5)]
    for t in threads:
        t.start()
    time.sleep(0.1)
    start.set()
    for t in threads:
        t.join(3)
    assert out == ["v"] * 5 and len(calls) == 1


def test_warm_loads_once_in_background():
    c = SWRCache()
    assert c.warm("k", lambda: 7) is True
    assert wait_until(lambda: c.peek("k") is not None)
    assert c.warm("k", lambda: 8) is False and c.peek("k").value == 7
