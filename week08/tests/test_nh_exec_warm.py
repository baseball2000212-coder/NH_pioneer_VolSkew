"""C(nh_exec.Probe.wait_until) 연결 데우기 (2026-11-27) — 주문 시각 전 5초 안에 조회가 있고, 1초 안쪽엔 없고, 제시각에 돌아온다."""
import importlib.util
import types
import unittest
from datetime import datetime, time, timedelta, timezone
from pathlib import Path

_P = Path(__file__).resolve().parents[1] / "nh_exec.py"
_spec = importlib.util.spec_from_file_location("nh_exec_warm", _P)
op = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(op)
KST = timezone(timedelta(hours=9))


class Clock:
    def __init__(self, t):
        self.t = t

    def now(self):
        return self.t

    def sleep(self, s):
        self.t += timedelta(seconds=max(s, 0.001))


class Client:
    def __init__(self, clock, fail=False):
        self.clock, self.fail, self.calls = clock, fail, []

    def call(self, api_id, payload, timeout=None):
        assert timeout == 0.5, timeout              # 2026-12-08: 데우기는 0.5초에 포기(매달린 조회가 주문을 붙잡지 않게)
        self.calls.append((self.clock.now(), api_id, payload))
        self.clock.sleep(0.06)
        if self.fail:
            raise RuntimeError("down")


class J:
    def __init__(self):
        self.errors = []

    def event(self, *a, **k):
        pass

    def error(self, category, **k):
        self.errors.append(category)


def probe(clock, fail=False, client=True):
    op.now_kst = clock.now
    op._time = types.SimpleNamespace(sleep=clock.sleep)
    op.killed = lambda: ""
    p = op.Probe(types.SimpleNamespace(dry=False, confirm_orders=True))
    p.sym, p.j = "KQ", J()
    if client:
        p.client = Client(clock, fail)
    return p


class TestWarm(unittest.TestCase):
    def setUp(self):
        self.day = datetime(2026, 11, 30, 14, 29, 40, tzinfo=KST)

    def test_warms_before_order_time_and_returns_on_time(self):
        clock = Clock(self.day)
        p = probe(clock)
        target = self.day.replace(minute=30, second=0)
        self.assertEqual(p.wait_until(time(14, 30, 0), watch_kill=True), "")
        self.assertGreaterEqual(clock.now(), target)
        self.assertLess((clock.now() - target).total_seconds(), 0.01)        # 늦지 않게 돌아온다
        times = [c[0] for c in p.client.calls]
        self.assertTrue(times, "데우기 조회가 없다")
        self.assertTrue(all(target - timedelta(seconds=op.WARM_LEAD_S) <= t for t in times))
        last_gap = (target - times[-1]).total_seconds()
        self.assertGreaterEqual(last_gap, op.WARM_QUIET_S)                   # 1초 안쪽엔 안 부른다
        self.assertLess(last_gap, 4.0)                                       # 연결(5초)은 살아 있다
        gaps = [(b - a).total_seconds() for a, b in zip(times, times[1:])]
        self.assertTrue(all(g >= op.WARM_EVERY_S - 1e-9 for g in gaps))
        self.assertEqual({c[1] for c in p.client.calls}, {"domestic_price"})
        self.assertEqual(p.client.calls[0][2], {"sym": "KQ"})

    def test_failure_only_logged(self):
        clock = Clock(self.day)
        p = probe(clock, fail=True)
        self.assertEqual(p.wait_until(time(14, 30, 0)), "")
        self.assertTrue(p.j.errors and set(p.j.errors) == {"warm_connection"})

    def test_no_client_is_noop(self):
        clock = Clock(self.day)
        p = probe(clock, client=False)
        self.assertEqual(p.wait_until(time(14, 30, 0)), "")

    def test_far_wait_does_not_warm_early(self):
        clock = Clock(self.day.replace(minute=20))
        p = probe(clock)
        p.wait_until(time(14, 29, 0))
        first = p.client.calls[0][0]
        self.assertGreaterEqual(first, self.day.replace(minute=28, second=50))


if __name__ == "__main__":
    unittest.main()
