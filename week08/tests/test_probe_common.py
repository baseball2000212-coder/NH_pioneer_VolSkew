"""C 실행 틀(nh_exec.Probe) — 청산 재시도·runs.csv 쓰기·시계 오차 읽기 (2026-12-08 중복 정리 때 추가)."""
import csv
import importlib.util
import tempfile
import types
import unittest
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal as D
from pathlib import Path

_P = Path(__file__).resolve().parents[1] / "nh_exec.py"
_spec = importlib.util.spec_from_file_location("nh_exec_common", _P)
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


class Gw:
    """첫 주문은 접수만 되고 체결 안 됨(미체결로 남음), 그 뒤 주문은 바로 체결."""
    def __init__(self, clock, fill_first=False):
        self.clock, self.pos, self.recs, self.sent, self.cancels = clock, 1, [], [], 0
        self.fill_first = fill_first

    def place(self, req):
        n = str(len(self.sent) + 1)
        self.sent.append((self.clock.now().strftime("%H:%M:%S.%f")[:12], req.side, req.qty))
        if self.fill_first or len(self.sent) > 1:
            self.pos += req.qty if req.side == "buy" else -req.qty
            t = self.clock.now().strftime("%H%M%S")
            self.recs.append(types.SimpleNamespace(order_no=n, org_order_no=n, exec_qty=D(req.qty), exec_price=D("1000"),
                                                   exec_time=t, exec_no=n + "1", status_name="체결", recv_time=t, reject_reason=""))
        return types.SimpleNamespace(status="accepted", order_no=n, code="0", message="ok")

    def resolve_unknown(self, out):
        return out

    def history(self):
        return list(self.recs)

    def positions(self, **kw):
        return [] if self.pos == 0 else [types.SimpleNamespace(sym="KQ", side="buy" if self.pos > 0 else "sell", qty=D(abs(self.pos)))]

    def open_orders(self, **kw):
        return [types.SimpleNamespace(sym="KQ", side="sell", qty=1, remaining_qty=1, order_no="1")] if len(self.sent) == 1 and not self.fill_first else []

    def cancel(self, *a):
        self.cancels += 1
        return types.SimpleNamespace(status="ok", code="0")


class J:
    def event(self, *a, **k):
        pass

    def error(self, *a, **k):
        pass


def probe(clock, gw):
    op.now_kst = clock.now
    op._time = types.SimpleNamespace(sleep=clock.sleep)
    p = op.Probe(types.SimpleNamespace(dry=False, confirm_orders=True))
    p.sym, p.j, p.gw = "KQ", J(), gw
    return p


class TestMarketExit(unittest.TestCase):
    def test_retry_at_clock_times(self):            # 시각으로 준 경우
        clock = Clock(datetime(2026, 12, 8, 14, 45, 0, tzinfo=KST))
        gw = Gw(clock)
        p = probe(clock, gw)
        tries, last, w = p.market_exit(1, "stop_cut", "stop_cut_retry", time(14, 45, 10), time(14, 45, 0), time(14, 45, 15), time(14, 45, 30))
        self.assertEqual([t["purpose"] for t in tries], ["stop_cut", "stop_cut_retry"])
        self.assertEqual(last["purpose"], "stop_cut_retry")
        self.assertEqual(gw.cancels, 1)
        self.assertEqual(gw.sent[1][0][:8], "14:45:15")
        self.assertEqual(w["filled"], 1)
        self.assertEqual(p.net_position(), 0)

    def test_retry_after_seconds(self):             # C 10pt 손절처럼 '보낸 뒤 몇 초'로 준 경우
        clock = Clock(datetime(2026, 12, 8, 14, 40, 0, tzinfo=KST))
        gw = Gw(clock)
        p = probe(clock, gw)
        tries, _, w = p.market_exit(1, "stop10", "stop10_retry", 10.0, clock.now().time(), 5.0, 15.0)
        self.assertEqual(len(tries), 2)
        sent0 = datetime.strptime(gw.sent[0][0][:8], "%H:%M:%S")
        sent1 = datetime.strptime(gw.sent[1][0][:8], "%H:%M:%S")
        self.assertGreaterEqual((sent1 - sent0).total_seconds(), 15)      # 10초 보고 + 5초 쉼
        self.assertEqual(w["filled"], 1)

    def test_no_retry_when_filled(self):
        clock = Clock(datetime(2026, 12, 8, 14, 55, 0, tzinfo=KST))
        gw = Gw(clock, fill_first=True)
        p = probe(clock, gw)
        tries, last, w = p.market_exit(1, "exit", "exit_retry", time(14, 57), None, time(14, 57, 30), time(15, 0))
        self.assertEqual(len(tries), 1)
        self.assertEqual(gw.cancels, 0)
        self.assertEqual(w["filled"], 1)


class TestWriteRuns(unittest.TestCase):
    def test_append_and_replace(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "runs.csv"
            op.write_runs(path, {"day": "20261208", "a": 1})
            op.write_runs(path, {"day": "20261208", "a": 2, "b": None})               # 키 없음 → 뒤에 붙임
            rows = list(csv.DictReader(path.open(encoding="utf-8")))
            self.assertEqual([r["a"] for r in rows], ["1", "2"])
            self.assertEqual(rows[1]["b"], "")
            key = ("day", "source")
            op.write_runs(path, {"day": "20261209", "source": "paper", "a": 3}, key)
            op.write_runs(path, {"day": "20261207", "source": "paper", "a": 4}, key)
            op.write_runs(path, {"day": "20261209", "source": "paper", "a": 5}, key)   # 같은 키 → 바꿈(C)
            rows = list(csv.DictReader(path.open(encoding="utf-8")))
            self.assertEqual([(r["day"], r["a"]) for r in rows if r["source"] == "paper"], [("20261207", "4"), ("20261209", "5")])
            self.assertEqual(len(rows), 4)


class TestFastTimeout(unittest.TestCase):
    """nhapi Client: 조회에만 짧은 시간 한도, 주문은 거부(2026-12-08)."""
    def _client(self, seen):
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        import httpx
        from nhapi.client import Client

        def handler(request):
            seen.append(request.extensions.get("timeout"))
            return httpx.Response(200, json={"rsp_cd": "00000", "rsp_msg": "ok"})
        cfg = types.SimpleNamespace(market=lambda *a: None, base_url="https://example.invalid", secrets_dir=Path(tempfile.gettempdir()))
        return Client(cfg, tokens=types.SimpleNamespace(headers=lambda m: {}), limiter=types.SimpleNamespace(wait=lambda *a: None),
                      http=httpx.Client(transport=httpx.MockTransport(handler), timeout=10.0), use_token_cache=False)

    def test_query_timeout_passed(self):
        seen = []
        c = self._client(seen)
        c.query("domestic_price", {"sym": "X"}, retries=1, timeout=0.5)
        c.call("domestic_price", {"sym": "X"})
        self.assertEqual(seen[0]["read"], 0.5)
        self.assertEqual(seen[1]["read"], 10.0)          # 한도를 안 주면 예전 그대로

    def test_order_rejects_short_timeout(self):
        c = self._client([])
        with self.assertRaises(ValueError):
            c.call("domestic_order", {}, timeout=0.5)


class TestWsQuote(unittest.TestCase):
    def _probe(self, last_age_s, ws_on=True):
        clock = Clock(datetime(2026, 12, 8, 14, 29, 58, tzinfo=KST))
        op.now_kst = clock.now
        p = op.Probe(types.SimpleNamespace(dry=False, confirm_orders=True))
        p.sym, p.j = "KQ", J()
        p._ws_on = ws_on
        now = clock.now()
        p.feed = types.SimpleNamespace(
            cfg=types.SimpleNamespace(price_max_age_s=5.0),
            snapshot=lambda: types.SimpleNamespace(ts=now, last=D("1000.1"), last_ts=now - timedelta(seconds=last_age_s),
                                                   bid=D("1000.0"), ask=D("1000.1")))
        calls = []

        def query(api, payload, retries=None, timeout=None):
            calls.append((api, retries, timeout))
            return types.SimpleNamespace(body={})
        p.client = types.SimpleNamespace(query=query)
        return p, calls

    def test_fresh_ws_no_rest(self):
        p, calls = self._probe(0.3)
        q = p.quote()
        self.assertEqual((q["src"], q["last"], q["age_ms"]), ("ws", "1000.1", 300))
        self.assertEqual(calls, [])

    def test_stale_ws_falls_back_to_fast_rest(self):
        p, calls = self._probe(6.0)
        q = p.quote()
        self.assertEqual(q["src"], "rest")
        self.assertEqual(calls, [("domestic_price", 1, 0.5)])

    def test_ws_off_uses_rest(self):
        p, calls = self._probe(0.1, ws_on=False)
        self.assertEqual(p.quote()["src"], "rest")


class TestTickWake(unittest.TestCase):
    """C 10pt 손절: 웹소켓 체결이 들어오는 즉시 깨서 손절 주문(2026-12-08). 실제 스레드·실제 시간으로 잰다."""
    def test_wakes_on_tick(self):
        import threading
        import time as rt
        _p = Path(__file__).resolve().parents[1] / "live_1430.py"
        spec = importlib.util.spec_from_file_location("live_1430_wake", _p)
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        base_real, base = rt.monotonic(), datetime(2026, 12, 8, 14, 59, 57, tzinfo=KST)   # 손절 감시 끝(14:59:59)까지 2초
        m.op.now_kst = lambda: base + timedelta(seconds=rt.monotonic() - base_real)
        m.op.killed = lambda: ""
        m.STOP_OFF = types.SimpleNamespace(exists=lambda: False)
        feed = types.SimpleNamespace(cfg=types.SimpleNamespace(price_max_age_s=5.0), tick_event=threading.Event())
        state = {"last": D("1040.0"), "ts": m.op.now_kst()}
        feed.snapshot = lambda: types.SimpleNamespace(ts=m.op.now_kst(), last=state["last"], last_ts=state["ts"],
                                                      bid=state["last"] - D("0.1"), ask=state["last"] + D("0.1"))
        p = m.Big1430(types.SimpleNamespace(dry=False, confirm_orders=True))
        p.sym, p.j, p.feed, p._ws_on, p.row = "KQ", J(), feed, True, {}
        sent = []

        class G:
            pos = 1

            def place(self, req):
                sent.append(rt.monotonic())
                self.pos = 0
                n = str(len(sent))
                return types.SimpleNamespace(status="accepted", order_no=n, code="0", message="ok")

            def resolve_unknown(self, o):
                return o

            def history(self):
                return [types.SimpleNamespace(order_no=str(i + 1), org_order_no=str(i + 1), exec_qty=D(1), exec_price=D("1029"),
                                              exec_time="145958", exec_no="x", status_name="체결", recv_time="145958", reject_reason="")
                        for i in range(len(sent))]

            def positions(self, **kw):
                return [types.SimpleNamespace(sym="KQ", side="buy", qty=D(1))] if self.pos else []

            def open_orders(self, **kw):
                return []
        p.gw = G()
        hit = {}

        def push():
            rt.sleep(0.3)
            state["last"], state["ts"] = D("1029.9"), m.op.now_kst()          # −10.1pt 체결
            hit["t"] = rt.monotonic()
            feed.tick_event.set()
        threading.Thread(target=push).start()
        self.assertTrue(p.watch_stop(1, D("1040.0")))
        self.assertLess(sent[0] - hit["t"], 0.02)                              # 체결 → 손절 주문 0.02초 안(전: 최대 1초)


class TestFastBalance(unittest.TestCase):
    """주문 직전 잔고·미체결 미리 읽기는 0.5초 한도로(2026-12-08). 실패면 C 는 진입 방향으로 본다."""
    def _probe(self, fail=False):
        seen = []

        class G:
            def positions(self, **kw):
                seen.append(("pos", kw))
                if fail:
                    raise TimeoutError("hang")
                return [types.SimpleNamespace(sym="KQ", side="buy", qty=D(1))]

            def open_orders(self, **kw):
                seen.append(("open", kw))
                return []
        p = op.Probe(types.SimpleNamespace(dry=False, confirm_orders=True))
        p.sym, p.j, p.gw = "KQ", J(), G()
        return p, seen

    def test_pre_reads_are_fast(self):
        p, seen = self._probe()
        self.assertEqual(p.position_or_assume(-1), 1)
        self.assertEqual(seen, [("pos", {"timeout": 0.5, "retries": 0})])
        seen.clear()
        p.net_position()                                         # 다른 자리(시작·마무리 대사)는 예전 그대로
        self.assertEqual(seen, [("pos", {})])

    def test_failure_paths(self):
        p, _ = self._probe(fail=True)
        self.assertEqual(p.position_or_assume(-1), -1)
        self.assertEqual(p.position_or_assume(-1, already_out=True), 0)        # 이미 손절로 나간 날은 청산 주문 안 냄
