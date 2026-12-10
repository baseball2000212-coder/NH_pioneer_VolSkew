"""14:30 큰 날 매매 10pt 손절 — 판단식과 가짜 시계·가짜 주문창구로 하루 흐름 (2026-11-23)."""
import importlib.util
import types
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from pathlib import Path

_P = Path(__file__).resolve().parents[1] / "live_1430.py"
_spec = importlib.util.spec_from_file_location("live_1430_stop", _P)
m = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(m)
op = m.op
KST = timezone(timedelta(hours=9))


class Clock:
    def __init__(self, t):
        self.t = t

    def now(self):
        return self.t

    def sleep(self, s):
        self.t += timedelta(seconds=max(s, 0.001))


class Bar:
    def __init__(self, ts, o, h=None, l=None, c=None):
        self.ts = ts
        self.open = D(str(o))
        self.high = D(str(h if h is not None else o))
        self.low = D(str(l if l is not None else o))
        self.close = D(str(c if c is not None else o))


class Rec:
    def __init__(self, n, qty, px, t):
        self.order_no = self.org_order_no = n
        self.exec_qty, self.exec_price, self.exec_time = D(qty), px, t
        self.exec_no, self.status_name, self.recv_time, self.reject_reason = n + "1", "체결", t, ""


class Gw:
    def __init__(self, clock, price_fn):
        self.clock, self.price_fn, self.pos, self.recs, self.orders = clock, price_fn, 0, [], []

    def place(self, req):
        n = str(len(self.orders) + 1)
        self.orders.append((self.clock.now().strftime("%H:%M:%S"), req.side, req.qty))
        self.pos += req.qty if req.side == "buy" else -req.qty
        self.recs.append(Rec(n, req.qty, self.price_fn(self.clock.now()), self.clock.now().strftime("%H%M%S")))
        return types.SimpleNamespace(status="accepted", order_no=n, code="0", message="ok")

    def resolve_unknown(self, out):
        return out

    def history(self):
        return list(self.recs)

    def positions(self, **kw):
        if self.pos == 0:
            return []
        return [types.SimpleNamespace(sym="KQ", side="buy" if self.pos > 0 else "sell", qty=D(abs(self.pos)))]

    def open_orders(self, **kw):
        return []

    def cancel(self, *a):
        return types.SimpleNamespace(status="ok", code="0")


class J:
    def event(self, *a, **k):
        pass

    def error(self, *a, **k):
        pass


def run_day(path, off=False, ws=False):
    """전일 1000.0, 14:29 1040.0(+4% → 매수). path = 14:30 부터 분마다 가격 목록(30개, 그 분 내내 그 값)."""
    day = datetime(2026, 11, 24, tzinfo=KST)
    clock = Clock(day.replace(hour=14, minute=20, second=1))

    def price(now):
        hm = now.hour * 60 + now.minute - (14 * 60 + 30)
        if hm < 0:
            return D("1040.0")
        if hm >= len(path):
            return D(str(path[-1]))
        return D(str(path[hm]))

    bars = [Bar(day.replace(hour=14, minute=29), 1040.0)]
    for i, p in enumerate(path):
        bars.append(Bar(day.replace(hour=14, minute=30) + timedelta(minutes=i), p))
    bars.append(Bar(day.replace(hour=15, minute=0), path[-1]))

    op.now_kst = clock.now
    op._time = types.SimpleNamespace(sleep=clock.sleep)
    op.killed = lambda: ""
    p = m.Big1430(types.SimpleNamespace(dry=False, confirm_orders=True))
    p.row = {"day": "20261124", "started_local": op.iso(clock.now())}
    p.sym, p.j = "KQ", J()
    p.gw = Gw(clock, price)
    p.feed = types.SimpleNamespace(prev_close=lambda: D("1000.0"),
                                   _minute_bars=lambda a, b: [x for x in bars if x.ts <= clock.now() - timedelta(minutes=1)])

    def quote():
        px = price(clock.now())
        q = {"local": op.iso(clock.now()), "bid": str(px - D("0.1")), "ask": str(px + D("0.1")), "last": str(px)}
        if ws:
            q["src"] = "ws"
        return q
    p.quote = quote
    p.alarm = lambda text: p.row.setdefault("alarms", []).append(text)
    orig = m.STOP_OFF
    m.STOP_OFF = types.SimpleNamespace(exists=lambda: off)
    try:
        rc = p._run()
    finally:
        m.STOP_OFF = orig
    return rc, p.row, p.gw.orders


class TestStop(unittest.TestCase):
    def test_rules(self):
        self.assertTrue(m.stop_hit(1, D("1040"), D("1030")))
        self.assertFalse(m.stop_hit(1, D("1040"), D("1030.1")))
        self.assertTrue(m.stop_hit(-1, D("1040"), D("1050")))
        bars = [(D("1040"), D("1041"), D("1035")), (D("1034"), D("1035"), D("1028"))]
        self.assertEqual(m.bt_stop_exit(1, D("1040"), bars), D("1030"))
        gap = [(D("1025"), D("1026"), D("1020"))]                        # 시가가 이미 손절선 아래
        self.assertEqual(m.bt_stop_exit(1, D("1040"), gap), D("1025"))
        self.assertIsNone(m.bt_stop_exit(1, D("1040"), bars[:1]))

    def test_stop_day(self):
        path = [1040, 1036, 1032, 1029] + [1025] * 26                  # 14:33 에 −11pt
        rc, r, orders = run_day(path)
        self.assertEqual(rc, 0)
        self.assertEqual([o[1] for o in orders], ["buy", "sell"])
        self.assertEqual(orders[1][0][:5], "14:33")
        self.assertEqual(r["stop_status"], "stopped")
        self.assertEqual(r["exit_reason"], "stop10")
        self.assertEqual(r["final_position"], 0)
        self.assertTrue(r["stop_bt_hit"])
        self.assertTrue(r["stop_match"])
        # 14:33 봉 시가 1029 가 이미 손절선 1030 아래 → 백테스트는 그 시가에서 청산
        self.assertEqual(r["pnl_bt_stop_pt"], op.net_pt(1, D("1040"), D("1029"), D("0.2")).quantize(D("0.01")))
        self.assertEqual(r["pnl_bt_pt"], op.net_pt(1, D("1040"), D("1025")).quantize(D("0.01")))
        self.assertNotIn("alarms", r)

    def test_no_stop_day(self):
        path = [1040, 1035, 1045] + [1050] * 27
        rc, r, orders = run_day(path)
        self.assertEqual(r["stop_status"], "not_hit")
        self.assertEqual([(o[0], o[1]) for o in orders][1], ("15:00:00", "sell"))
        self.assertEqual(r["exit_reason"], "1500")
        self.assertFalse(r["stop_bt_hit"])
        self.assertEqual(r["final_position"], 0)
        self.assertEqual(r["stop_worst_pt"], D("5.0"))

    def test_stop_day_ws_reacts_fast(self):
        """2026-12-08: 웹소켓 가격이면 0.05초마다 보므로 14:33:00 에 닿은 손절을 0.1초 안에 낸다(조회 방식은 최대 1초)."""
        path = [1040, 1036, 1032, 1029] + [1025] * 26
        rc, r, orders = run_day(path, ws=True)
        self.assertEqual(r["stop_status"], "stopped")
        self.assertEqual(orders[1][0], "14:33:00")
        self.assertLess(float(r["stop_hit_local"][17:23]), 0.1)        # 14:33:00.0xx

    def test_off_switch(self):
        path = [1040, 1029] + [1025] * 28
        rc, r, orders = run_day(path, off=True)
        self.assertEqual(r["stop_status"], "off_hit")
        self.assertEqual(orders[1][0], "15:00:00")
        self.assertEqual(r["final_position"], 0)


if __name__ == "__main__":
    unittest.main()
