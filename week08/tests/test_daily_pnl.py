"""오늘 실현손익 계산과 일일 손실 한도 연결 시험 — API 없이."""
import importlib.util
from decimal import Decimal as D
from pathlib import Path
from types import SimpleNamespace

import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from daily_pnl import make_realized_fn, realized_won  # noqa: E402
from test_trader import lines, make, flat  # noqa: E402

_P = Path(__file__).resolve().parents[1] / "live_1430.py"
_spec = importlib.util.spec_from_file_location("live_1430_pnl", _P)
m = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(m)

MULT = D("10000")
SYM = "A066C000"
TODAY = "20261209"
RISK = {"max_position": 1, "daily_loss_limit": "300000", "session_end_flat_minutes": 10}


def rec(side, qty, px, t, no, sym=SYM, date=TODAY):
    return SimpleNamespace(sym=sym, side=side, exec_qty=D(qty), exec_price=D(px), trade_date=date, exec_time=t, exec_no=no)


def test_realized_long_round_trip_loss_with_fee():
    recs = [rec("buy", 1, "1000.0", "143001", "1"), rec("sell", 1, "990.0", "150000", "2")]
    got = realized_won(recs, SYM, TODAY, MULT)
    fee = D("0.000098") * (D("1000.0") + D("990.0")) * MULT
    assert got == D("-10") * MULT - fee


def test_realized_short_round_trip_gain():
    recs = [rec("sell", 2, "1000.0", "151901", "1"), rec("buy", 2, "995.0", "154500", "2")]
    assert realized_won(recs, SYM, TODAY, MULT) > D("90000")


def test_open_position_not_counted():
    assert realized_won([rec("buy", 1, "1000.0", "143001", "1")], SYM, TODAY, MULT) < D("0")  # 수수료만


def test_other_symbol_other_day_and_duplicates_ignored():
    recs = [rec("buy", 1, "1000.0", "1", "1"), rec("buy", 1, "1000.0", "1", "1"),     # 같은 체결번호 중복
            rec("sell", 1, "900.0", "2", "9", sym="A016C000"), rec("sell", 1, "900.0", "2", "8", date="20261208")]
    assert realized_won(recs, SYM, TODAY, MULT) == -D("0.000098") * D("1000.0") * MULT


def test_realized_fn_retries_then_raises():
    calls = []

    class G:
        def history(self):
            calls.append(1)
            raise RuntimeError("timeout")
    fn = make_realized_fn(G(), SYM, MULT, today=lambda: TODAY, tries=3, sleep=lambda s: None)
    try:
        fn()
        raise AssertionError("예외가 나야 한다")
    except RuntimeError:
        pass
    assert len(calls) == 3


def test_trader_blocked_by_daily_loss_limit(tmp_path):
    trader, broker, *_ = make(tmp_path, flat(1010.0), realized=lambda: D("-300000"))
    result = trader.run()
    assert result["outcome"] == "skip" and result["reason"] == "risk_blocked"
    assert not [o for o in broker.orders if o[0] in ("buy", "sell")]


def test_trader_skips_when_realized_query_fails(tmp_path):
    def boom():
        raise RuntimeError("조회 실패")
    trader, broker, *_ = make(tmp_path, flat(1010.0), realized=boom)
    result = trader.run()
    assert result["reason"] == "realized_pnl_unknown"
    assert not [o for o in broker.orders if o[0] in ("buy", "sell")]
    assert any(r.get("category") == "realized_pnl_query" or "realized_pnl_query" in str(r) for r in lines(tmp_path, "error"))


def test_trader_enters_when_loss_small(tmp_path):
    trader, *_ = make(tmp_path, flat(1010.0), realized=lambda: D("-50000"))
    assert trader.run()["outcome"] == "traded"


def test_1430_risk_verdict():
    ok = m.risk_verdict(RISK, 1, 1, 0, D("0"), MULT)
    assert ok.allowed
    assert not m.risk_verdict(RISK, 1, 1, 0, None, MULT).allowed                  # 조회 실패 → 거부
    assert not m.risk_verdict(RISK, 1, 1, 0, D("-250000"), MULT).allowed          # 남은 한도 5만 < 1회 손절 10만
    assert not m.risk_verdict(RISK, 1, 1, 1, D("0"), MULT).allowed                # 이미 1계약 보유(최대 1)
    assert not m.risk_verdict(RISK, 1, 1, 0, D("0"), MULT, killed="STOP").allowed

