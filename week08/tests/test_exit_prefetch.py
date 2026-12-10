"""정각 청산 앞 잔고 조회 빼기 (2026-11-27, 사용자 "왜 3시에 청산잔고를 조회하지").

11/27 C 15:00 청산은 15:00:00.000 잔고 조회(0.10초) 뒤에 주문이 나갔다(15:00:00.101). 이제 청산 수량은 정각 1초 전에 읽고
정각에는 주문만 낸다. B 09:45 청산·B14 09:05 자르기도 같은 구조. 잔고·미체결 조회가 0.1초씩 걸리는 가짜 창구로 확인한다.
"""
import importlib.util
import sys
import types
import unittest
from datetime import timedelta
from pathlib import Path

_T = Path(__file__).resolve().parent


def _load(name):
    spec = importlib.util.spec_from_file_location(f"{name}_pf", _T / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


tb = _load("test_open_probe_b14")      # B 하루 흐름 틀
tc = _load("test_big1430_stop")        # C 하루 흐름 틀
LAG = 0.1


def slow_gw(base):
    class SlowGw(base):
        """잔고·미체결 조회가 LAG 초 걸리고, 주문 보낸 시각(마이크로초)과 조회 시각을 남긴다."""
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            self.sent, self.queries, self.fail_pos = [], [], 0

        def positions(self):
            self.queries.append(("pos", self.clock.now()))
            self.clock.sleep(LAG)
            if self.fail_pos > 0:
                self.fail_pos -= 1
                raise RuntimeError("timeout")
            return super().positions()

        def open_orders(self):
            self.queries.append(("open", self.clock.now()))
            self.clock.sleep(LAG)
            return super().open_orders()

        def place(self, req):
            self.sent.append(self.clock.now())
            return super().place(req)
    return SlowGw


class _Patched(unittest.TestCase):
    mod = None

    def setUp(self):
        self._orig = self.mod.Gw
        self.made = []
        cls = slow_gw(self._orig)
        made = self.made

        def factory(*a, **k):
            g = cls(*a, **k)
            if getattr(self, "fail_pos", 0):
                g.fail_pos = self.fail_pos
            made.append(g)
            return g
        self.mod.Gw = factory

    def tearDown(self):
        self.mod.Gw = self._orig

    def gw(self):
        return self.made[-1]


class TestC1500(_Patched):
    mod = tc

    def test_exit_order_on_the_bell(self):
        rc, r, orders = tc.run_day([1040] * 30)                       # 손절 안 닿는 날
        self.assertEqual(rc, 0)
        g = self.gw()
        day = g.sent[0].replace(hour=15, minute=0, second=0, microsecond=0)
        self.assertEqual([o[1] for o in orders], ["buy", "sell"])
        late = (g.sent[1] - day).total_seconds()
        self.assertGreaterEqual(late, 0.0)
        self.assertLess(late, 0.005)                                   # 정각에 주문만 (11/27 은 0.101초)
        pre = [t for k, t in g.queries if k == "pos" and day - timedelta(seconds=1.0) <= t < day]
        self.assertTrue(pre, "정각 1초 전 잔고 조회가 없다")
        self.assertFalse([t for k, t in g.queries if day <= t < g.sent[1]], "정각과 주문 사이에 조회가 끼었다")
        self.assertEqual(r["exit_reason"], "1500")
        self.assertEqual(r["final_position"], 0)
        self.assertTrue(r["exit_pos_checked_local"].startswith(f"{day:%Y-%m-%d}T14:59:59"))

    def test_stop_day_sends_no_1500_order(self):
        rc, r, orders = tc.run_day([1040, 1036, 1032, 1029] + [1025] * 26)
        self.assertEqual(rc, 0)
        self.assertEqual([o[1] for o in orders], ["buy", "sell"])
        self.assertEqual(orders[1][0][:5], "14:33")
        self.assertEqual(r["exit_reason"], "stop10")
        self.assertEqual(r["final_position"], 0)
        self.assertNotIn("alarms", r)


class TestB(_Patched):
    mod = tb

    def test_0945_exit_on_the_bell(self):
        rc, r, orders = tb.run_day(999.0, side_yday_up=True)          # 매도 진입, 09:05 이익 → 보유
        g = self.gw()
        bell = g.sent[0].replace(hour=9, minute=45, second=0, microsecond=0)
        late = (g.sent[-1] - bell).total_seconds()
        self.assertGreaterEqual(late, 0.0)
        self.assertLess(late, 0.005)
        self.assertFalse([t for k, t in g.queries if bell <= t < g.sent[-1]])
        self.assertEqual(r["exit_rule"], "0945")
        self.assertEqual(r["final_position"], 0)

    def test_b14_cut_on_the_bell(self):
        rc, r, orders = tb.run_day(999.0, side_yday_up=False)         # 매수 진입, 09:05 손해 → 자름
        g = self.gw()
        bell = g.sent[0].replace(hour=9, minute=5, second=0, microsecond=0)
        self.assertEqual([o[1] for o in orders], ["buy", "sell"])
        late = (g.sent[1] - bell).total_seconds()
        self.assertGreaterEqual(late, 0.0)
        self.assertLess(late, 0.005)                                   # 전에는 잔고·미체결 0.2초 뒤
        pre = [k for k, t in g.queries if bell - timedelta(seconds=1.0) <= t < bell]
        self.assertIn("pos", pre)
        self.assertIn("open", pre)
        self.assertFalse([t for k, t in g.queries if bell <= t < g.sent[1]])
        self.assertEqual(r["b14_status"], "ok")
        self.assertEqual(r["exit_rule"], "b14_cut")

    def test_b14_precheck_failure_falls_back(self):
        # 09:04:59 미리 읽기 실패는 기록만, 자를 때 예전처럼 다시 읽는다
        orig_wait = tb.op.Probe.wait_until

        def wait_until(p, t, **k):
            out = orig_wait(p, t, **k)
            if t == tb.op.B14_PRE_AT:
                p.gw.fail_pos = 1                                      # 바로 다음 잔고 조회만 실패
            return out
        tb.op.Probe.wait_until = wait_until
        try:
            rc, r, orders = tb.run_day(999.0, side_yday_up=False)
        finally:
            tb.op.Probe.wait_until = orig_wait
        self.assertEqual(rc, 0)
        self.assertEqual([o[1] for o in orders], ["buy", "sell"])
        self.assertEqual(orders[1][0], "09:05:00")
        self.assertEqual(r["b14_status"], "ok")
        self.assertEqual(r["final_position"], 0)
        late = [t for k, t in self.gw().queries if k == "pos" and t.hour == 9 and t.minute == 5 and t.second == 0]
        self.assertTrue(late, "미리 읽기 실패 뒤 다시 읽지 않았다")


if __name__ == "__main__":
    unittest.main()
