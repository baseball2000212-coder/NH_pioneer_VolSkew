"""2026-11-11 변경: 15:18:55 판단 → 15:19:00 진입, 그리고 15:45 종가 기준 다시 계산(auction_shadow)."""
import json
from datetime import datetime, timedelta
from decimal import Decimal as D
from pathlib import Path

import backtest as bt
import run as runmod
from nhapi import Journal, read_journal
from nhapi.timeutil import KST
from strategy_core import StrategyConfig

ROOT = Path(__file__).resolve().parents[1]
CFG = StrategyConfig.from_dict(json.loads((ROOT / "strategy.json").read_text(encoding="utf-8")))


def test_strategy_json_is_1518_decision_1519_entry():
    assert bt.bars_of(CFG) == ("1518", "1519")


def row1519(prev="1000.0", p1518="1010.0", o1519="1010.0", c1545="1013.0", lo="1009.0", hi="1011.0"):
    r = {"date": "20261112", "code": "CONT", "prev_close": prev, "p1518": p1518, "o1519": o1519, "c1545": c1545,
         "p1519": "1040.0", "o1520": "999.0"}            # week02 칸은 일부러 다른 값: 새 칸을 읽는지 본다
    for k in bt.CONT_BARS:
        r.update({f"c{k}": c1545, f"hi1519_{k}": hi, f"lo1519_{k}": lo, f"hi_{k}": "2000", f"lo_{k}": "0"})
    return r


KW = dict(threshold=D("3.0"), cost=D("0.2"), exit_bar="1545", stop_pt=D("10"), decision="1518", entry_bar="1519")


def test_new_bars_are_used_for_decision_entry_and_stop_window():
    t = bt.simulate_day(row1519(), **KW)
    assert (t.side, t.entry, t.gross_pt, t.exit_reason) == ("buy", D("1010.0"), D("3.0"), "scheduled")
    t = bt.simulate_day(row1519(lo="999.5"), **KW)              # 손절 감시는 hi1519_/lo1519_ 칸
    assert t.exit_reason == "stop" and t.exit == D("1000.0")
    assert bt.simulate_day({**row1519(), "p1518": ""}, **KW) is None   # 봉 없는 날은 쉼


def test_run_backtest_refuses_input_without_new_columns():
    rows = [{k: r[k] for k in bt.INPUT_FIELDS}                            # week02 칸만 남긴 입력표: p1518 없음
            for r in bt.read_input(ROOT / "results" / "backtest_input_daily.csv")]
    try:
        bt.run_backtest(rows, CFG)
    except ValueError as exc:
        assert "p1518" in str(exc)
    else:
        raise AssertionError("p1518 없는 입력표를 받아들이면 안 된다")


class _Feed:
    def __init__(self, close):
        self.close = close

    def ref_bars(self):
        return {"1519": {"open": D("1010.0")}, "1545": {"close": self.close}} if self.close else {"1519": {}}


class _Trader:
    def __init__(self, result, side="sell", entry=D("1036.8")):
        self.result, self.side, self.entry_price = result, side, entry


def _clock():
    t = [datetime(2026, 11, 9, 15, 35, 31, tzinfo=KST)]
    return (lambda: t[0]), (lambda s: t.__setitem__(0, t[0] + timedelta(seconds=s)))


def test_auction_shadow_recomputes_with_1545_close_after_waiting(tmp_path):
    j = Journal(tmp_path / "j.jsonl", "t", mode="paper-order")
    clock, sleep = _clock()
    res = {"outcome": "traded", "exit_reason": "scheduled", "gross_pt": "2.1"}     # 11/9: 모의 1036.8 → 1034.7
    out = runmod.auction_shadow(_Trader(res), _Feed(D("1034.4")), j, CFG, clock=clock, sleep=sleep)
    assert clock() >= datetime(2026, 11, 9, 15, 46, 5, tzinfo=KST)
    assert D(out["gross_pt"]) == D("2.4") and D(out["paper_minus_auction_pt"]) == D("-0.3")
    assert D(out["net_pt_team"]) == D("2.4") - D("0.000098") * D("2071.2") - D("0.1")
    ev = [r for r in read_journal(tmp_path / "j.jsonl") if r.get("name") == "auction_shadow"]
    assert len(ev) == 1 and ev[0]["close_1545"] == "1034.4"


def test_auction_shadow_skips_stop_exits_and_non_trades(tmp_path):
    j = Journal(tmp_path / "j.jsonl", "t", mode="paper-order")
    clock, sleep = _clock()
    assert runmod.auction_shadow(_Trader({"outcome": "traded", "exit_reason": "stop"}), _Feed(D("1")), j, CFG, clock=clock, sleep=sleep) is None
    assert runmod.auction_shadow(_Trader({"outcome": "skip"}), _Feed(D("1")), j, CFG, clock=clock, sleep=sleep) is None
    assert clock() == datetime(2026, 11, 9, 15, 35, 31, tzinfo=KST)          # 기다리지 않았다
    res = {"outcome": "traded", "exit_reason": "scheduled", "gross_pt": "1"}
    assert runmod.auction_shadow(_Trader(res), _Feed(None), j, CFG, clock=clock, sleep=sleep) is None   # 15:45 봉 없음 → 기록만
    assert any(r.get("category") == "auction_shadow" for r in read_journal(tmp_path / "j.jsonl"))
