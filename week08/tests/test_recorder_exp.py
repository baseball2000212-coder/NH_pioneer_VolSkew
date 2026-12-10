"""동시호가 예상체결가 REST 조회(ExpectPoller)·expected_series 검사 (API 없이, 가짜 시계)."""
from datetime import datetime, timedelta

from nhapi.timeutil import KST
from recorder import EXP_API, EXP_SLOW_S, ExpectPoller, TickWriter, expected_series, read_ticks


def at(hms):
    h, m, s = (int(x) for x in hms.split(":"))
    return datetime(2026, 11, 9, h, m, s, tzinfo=KST)


class FakeTime:
    def __init__(self, start):
        self.now = start
        self.waits = []

    def clock(self):
        return self.now

    def wait(self, sec):
        self.waits.append(sec)
        self.now += timedelta(seconds=sec)
        return False


def test_poller_queries_only_inside_window_and_writes_exp_rows(tmp_path):
    ft = FakeTime(at("15:30:00"))
    calls = []

    def query(api, payload):
        calls.append((ft.now, api, dict(payload)))
        return {"sym": payload["sym"], "est_exec_pric": "1054.30", "est_exec_qty": "10340", "msg_cd": ""}

    w = TickWriter(tmp_path, clock=ft.clock)
    p = ExpectPoller(query, w.on_message, ["A066C000", "A0673000"], at("15:34:30"), at("15:45:30"),
                     interval=1.5, clock=ft.clock)
    p.run(ft.wait)
    files = w.close()
    assert calls and all(api == EXP_API for _, api, _ in calls)
    assert min(t for t, _, _ in calls) >= at("15:34:30") and max(t for t, _, _ in calls) <= at("15:45:30")
    assert 860 <= p.ok <= 885 and p.fail == 0            # 660초 / 1.5초 ≈ 441회 × 2종목
    rows = read_ticks(next(f for f in files if f.name == "A066C000.jsonl.gz"))
    assert rows[0]["api"] == "EXP" and rows[0]["sym"] == "A066C000" and rows[0]["rsp_sym"] == "A066C000"
    assert rows[0]["est_exec_pric"] == "1054.30" and rows[0]["req_t"].startswith("2026-11-09T15:34:30")
    assert w.counts["EXP"] == p.ok


def test_poller_switches_payload_once_then_sticks(tmp_path):
    ft = FakeTime(at("15:34:30"))
    payloads = []

    def query(api, payload):
        payloads.append(dict(payload))
        if "exch_cd" not in payload:
            raise RuntimeError("BusinessError: 필수 항목 누락")
        return {"est_exec_pric": "1060.00"}

    got = []
    p = ExpectPoller(query, lambda *a: got.append(a), ["A066C000"], at("15:34:30"), at("15:35:00"), clock=ft.clock)
    p.run(ft.wait)
    assert payloads[0] == {"sym": "A066C000"} and payloads[1] == {"sym": "A066C000", "exch_cd": "KSP"}
    assert all("exch_cd" in x for x in payloads[1:]) and p.confirmed and p.variant == 1
    assert p.fail == 1 and len(got) == p.ok >= 15


def test_poller_never_raises_and_slows_down_when_api_keeps_failing():
    ft = FakeTime(at("15:34:30"))
    journal_events = []

    class J:
        def event(self, name, **kw):
            journal_events.append(name)

    def query(api, payload):
        raise ConnectionError("down")

    p = ExpectPoller(query, lambda *a: None, ["A066C000"], at("15:34:30"), at("15:45:30"), clock=ft.clock, journal=J())
    p.run(ft.wait)                                       # 예외가 밖으로 나오지 않는다
    assert p.ok == 0 and 60 <= p.fail <= 80              # 처음 5번은 1.5초, 그 뒤 10초 간격
    assert EXP_SLOW_S in ft.waits
    assert journal_events.count("exp_error") <= 5 and journal_events[-1] == "exp_end"


def test_poller_stops_when_signalled():
    ft = FakeTime(at("15:34:30"))
    n = []
    p = ExpectPoller(lambda a, b: n.append(1) or {}, lambda *a: None, ["A066C000"], at("15:34:30"), at("15:45:30"),
                     clock=ft.clock)
    p.run(lambda s: True)
    assert len(n) == 1


def test_expected_series_reads_kb_and_exp_rows():
    rows = [
        {"t": "T1", "api": "KB", "sym": "A", "est_exec_pric": ""},                  # 장중: 빈 값
        {"t": "T2", "api": "KB", "sym": "A", "est_exec_pric": "1061.70", "est_exec_pric_clr": "2"},
        {"t": "T3", "api": "KA", "sym": "A", "est_exec_pric": "0.00", "last_pric": "1054.3"},
        {"t": "T4", "api": "EXP", "sym": "A", "req_t": "T4", "est_exec_pric_clr": "5", "est_exec_pric": "1054.30",
         "est_exec_qty": "10340"},
        {"t": "T5", "api": "EXP", "sym": "A", "rsp_sym": "A", "Occurs1": [{"occurs1_expt_cntr_pric": "1054.20",
                                                                          "occurs1_expt_cntr_qty": "9000"}]},
        {"t": "T6", "api": "EXP", "sym": "A", "msg_cd": ""},
    ]
    s = expected_series(rows)
    assert [x["t"] for x in s] == ["T2", "T4", "T5"]
    assert s[0] == {"t": "T2", "src": "KB", "price": 1061.7, "qty": None}
    assert s[1]["price"] == 1054.3 and s[1]["qty"] == 10340.0
    assert s[2]["price"] == 1054.2 and s[2]["qty"] == 9000.0
