"""아침 되돌림 B14(09:05 손절) — 판단식과 가짜 시계·가짜 주문창구로 하루 흐름 전체 (2026-11-23)."""
import importlib.util
import types
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from pathlib import Path

_P = Path(__file__).resolve().parents[1] / "open_probe.py"
_spec = importlib.util.spec_from_file_location("open_probe_b14", _P)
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


class Bar:
    def __init__(self, ts, o, c=None):
        self.ts, self.open, self.close = ts, D(o), D(c if c is not None else o)


class Rec:
    def __init__(self, order_no, qty, price, t):
        self.order_no = self.org_order_no = order_no
        self.exec_qty, self.exec_price, self.exec_time = D(qty), D(price), t
        self.exec_no, self.status_name, self.recv_time, self.reject_reason = order_no + "1", "체결", t, ""


class Gw:
    """시장가는 그때 현재가로 바로 체결. 장 전 주문은 모의서버처럼 즉시 체결."""
    def __init__(self, clock, price_fn):
        self.clock, self.price_fn, self.pos, self.recs, self.orders = clock, price_fn, 0, [], []

    def place(self, req):
        n = str(len(self.orders) + 1)
        px = self.price_fn(self.clock.now())
        self.orders.append((self.clock.now().strftime("%H:%M:%S"), req.side, req.qty))
        self.pos += req.qty if req.side == "buy" else -req.qty
        self.recs.append(Rec(n, req.qty, px, self.clock.now().strftime("%H%M%S")))
        return types.SimpleNamespace(status="accepted", order_no=n, code="0", message="ok")

    def resolve_unknown(self, out):
        return out

    def history(self):
        return list(self.recs)

    def positions(self):
        if self.pos == 0:
            return []
        return [types.SimpleNamespace(sym="KQ", side="buy" if self.pos > 0 else "sell", qty=D(abs(self.pos)))]

    def open_orders(self):
        return []

    def cancel(self, *a):
        return types.SimpleNamespace(status="ok", code="0")


class J:
    def event(self, *a, **k):
        pass

    def error(self, *a, **k):
        pass


def run_day(price_0905, side_yday_up=True, off=False):
    """어제 막판 상승(side=−1, 매도) 또는 하락(side=+1, 매수). 오늘 08:45 시가 1000.0."""
    day = datetime(2026, 11, 24, tzinfo=KST)
    clock = Clock(day.replace(hour=8, minute=15, second=1))
    y, p2 = day - timedelta(days=1), day - timedelta(days=2)
    mv = 2 if side_yday_up else -2
    bars = [Bar(p2.replace(hour=15, minute=45), 990), Bar(y.replace(hour=15, minute=18), 995),
            Bar(y.replace(hour=15, minute=19), 995), Bar(y.replace(hour=15, minute=45), 995 + mv)]
    today = {"0845": 1000.0, "0900": 1000.0, "0905": price_0905, "0906": price_0905, "0945": 1001.0}
    for k, v in today.items():
        bars.append(Bar(day.replace(hour=int(k[:2]), minute=int(k[2:])), v))

    def price(now):
        hm = now.strftime("%H%M")
        if hm < "0845":
            return D("998.0")
        if hm < "0905":
            return D("1000.0")
        if hm < "0945":
            return D(str(price_0905))
        return D("1001.0")

    op.now_kst = clock.now
    op._time = types.SimpleNamespace(sleep=clock.sleep)
    op.killed = lambda: ""
    op.clock_status = lambda: {}
    p = op.Probe(types.SimpleNamespace(dry=False, confirm_orders=True))
    p.row = {"day": day.strftime("%Y%m%d")}
    p.sym, p.j = "KQ", J()
    p.gw = Gw(clock, price)
    p.feed = types.SimpleNamespace(_minute_bars=lambda a, b: [x for x in bars if x.ts <= clock.now() - timedelta(minutes=1)])

    def quote():
        px = price(clock.now())
        return {"local": op.iso(clock.now()), "bid": str(px - D("0.1")), "ask": str(px + D("0.1")), "last": str(px)}
    p.quote = quote
    p.alarm = lambda text: p.row.setdefault("alarms", []).append(text)
    orig = op.B14_OFF
    op.B14_OFF = types.SimpleNamespace(exists=lambda: off)
    try:
        rc = p._run(clock.now())
    finally:
        op.B14_OFF = orig
    return rc, p.row, p.gw.orders


class TestB14(unittest.TestCase):
    def test_rules(self):
        self.assertTrue(op.b14_cut(1, D("999.9"), D("1000.0")))
        self.assertTrue(op.b14_cut(1, D("1000.0"), D("1000.0")))      # 같음도 자름
        self.assertFalse(op.b14_cut(1, D("1000.1"), D("1000.0")))
        self.assertTrue(op.b14_cut(-1, D("1000.1"), D("1000.0")))
        self.assertTrue(op.b14_quote_ok(D("1000.0"), D("1000.2"), D("1000.1")))
        self.assertFalse(op.b14_quote_ok(D("0"), D("1000.2"), D("1000.1")))
        self.assertFalse(op.b14_quote_ok(D("1000.2"), D("1000.2"), D("1000.1")))
        self.assertFalse(op.b14_quote_ok(D("1000.0"), D("1000.2"), D("1001.0")))

    def test_cut_day_sells_at_0905_and_skips_0945(self):
        rc, r, orders = run_day(999.0, side_yday_up=False)            # 매수 진입, 09:05 손해 → 자름
        self.assertEqual(rc, 0)
        self.assertEqual(r["side"], 1)
        self.assertEqual([o[1] for o in orders], ["buy", "sell"])
        self.assertEqual(orders[1][0], "09:05:00")
        self.assertEqual(r["b14_status"], "ok")
        self.assertTrue(r["b14_cut_rt"])
        self.assertEqual(r["exit_rule"], "b14_cut")
        self.assertEqual(r["final_position"], 0)
        self.assertTrue(r["b14_match"])
        self.assertEqual(r["pnl_bt_b14_pt"], op.net_pt(1, D("1000.0"), D("999.0")).quantize(D("0.01")))
        self.assertEqual(r["pnl_bt_pt"], op.net_pt(1, D("1000.0"), D("1001.0")).quantize(D("0.01")))
        self.assertNotIn("alarms", r)

    def test_hold_day_exits_at_0945(self):
        rc, r, orders = run_day(999.0, side_yday_up=True)             # 매도 진입, 09:05 이익 → 보유
        self.assertEqual(r["side"], -1)
        self.assertFalse(r["b14_cut_rt"])
        self.assertEqual([(o[0], o[1]) for o in orders][1], ("09:45:00", "buy"))
        self.assertEqual(len(orders), 2)
        self.assertEqual(r["exit_rule"], "0945")
        self.assertEqual(r["final_position"], 0)

    def test_off_switch_records_only(self):
        rc, r, orders = run_day(999.0, side_yday_up=False, off=True)
        self.assertEqual(r["b14_status"], "off")
        self.assertTrue(r["b14_cut_rt"])
        self.assertEqual(orders[1][0], "09:45:00")
        self.assertEqual(r["final_position"], 0)


if __name__ == "__main__":
    unittest.main()
