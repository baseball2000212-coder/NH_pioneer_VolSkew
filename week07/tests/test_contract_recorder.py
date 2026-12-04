"""근월물 선택·특수일·기록기 검사 (API 없이)."""
from datetime import date, datetime, timedelta
from decimal import Decimal

from contract import plan_day
from nhapi.instruments import Instrument, InstrumentIndex
from nhapi.timeutil import KST
from recorder import TickWriter, read_ticks


def inst(code, exp, session="day", key="06"):
    return Instrument(code=code, name=f"코스닥150 F {exp[:6]}", kind="futures", product_key=key, exp_ym=exp,
                      session=session, multiplier=Decimal("10000"), real_code=code, strike="0.00", market_type="4")


INDEX = InstrumentIndex([inst("A066C000", "20261210"), inst("A0673000", "20270311"), inst("A066C000", "20261210", "night"),
                         inst("A016C000", "20261210", key="01")])
CAL = {"skip": {"2026-11-19": "수능일"}}


def test_normal_day_trades_front_and_records_two():
    p = plan_day(INDEX, date(2026, 11, 6), calendar=CAL)
    assert p.trade and p.front == "A066C000" and p.record == ("A066C000", "A0673000")


def test_expiry_day_does_not_trade_and_points_to_next():
    p = plan_day(INDEX, date(2026, 12, 10), calendar=CAL)
    assert not p.trade and p.reason == "expiry_day" and p.front == "A0673000"


def test_day_after_expiry_rolls_to_march():
    p = plan_day(INDEX, date(2026, 12, 11), calendar=CAL)
    assert p.trade and p.front == "A0673000"


def test_calendar_skip_and_weekend():
    assert plan_day(INDEX, date(2026, 11, 19), calendar=CAL).reason.startswith("calendar:")
    assert plan_day(INDEX, date(2026, 11, 7), calendar=CAL).reason == "weekend"


def test_tick_writer_writes_per_symbol_and_gzips(tmp_path):
    t = [datetime(2026, 11, 6, 15, 20, 0, tzinfo=KST)]
    w = TickWriter(tmp_path, clock=lambda: t[0])
    for i in range(5):
        t[0] += timedelta(milliseconds=300)
        w.on_message("KA", "A066C000", {"last_pric": f"{1200 + i}.0", "exec_qty": "1"})
        w.on_message("KB", "A066C000", {"bid_pric1": "1199.9", "ask_pric1": "1200.1"})
    files = w.close()
    assert [f.name for f in files] == ["A066C000.jsonl.gz"]
    rows = read_ticks(files[0])
    assert len(rows) == 10 and rows[0]["api"] == "KA" and rows[0]["t"].startswith("2026-11-06T15:20:00.300")
    assert w.counts == {"KA": 5, "KB": 5}
    # 같은 날 다시 켜서 이어 써도 앞의 기록이 남는다
    w2 = TickWriter(tmp_path, clock=lambda: t[0])
    w2.on_message("KA", "A066C000", {"last_pric": "1300.0"})
    assert len(read_ticks(w2.close()[0])) == 11
