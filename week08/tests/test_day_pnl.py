"""2026-12-10: A 하루 손실 한도에 같은 계좌 C(14:30) 손익을 넣는다 (day_pnl.py)."""
import csv
from decimal import Decimal as D

import importlib.util
import sys
from pathlib import Path

import day_pnl

_spec = importlib.util.spec_from_file_location("_tt_for_day_pnl", Path(__file__).resolve().parent / "test_trader.py")
_tt = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = _tt
_spec.loader.exec_module(_tt)
flat, lines, make = _tt.flat, _tt.lines, _tt.make

COLS = ["day", "source", "outcome", "entry_sent_local", "pnl_fill_pt", "pnl_fill_team_pt"]


def _runs(tmp_path, *rows):
    p = tmp_path / "runs.csv"
    with p.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLS)
        w.writeheader()
        for r in rows:
            w.writerow(dict(zip(COLS, r)))
    logs = tmp_path / "logs"
    logs.mkdir(exist_ok=True)
    return p, logs


def test_done_uses_smaller_fill_pnl(tmp_path):
    p, logs = _runs(tmp_path, ("20261208", "paper", "done", "2026-12-08T14:30:00", "0.87", "0.77"))
    v, why = day_pnl.c_realized("20261208", p, logs)
    assert v == D("7700.00") and "0.77" in why


def test_loss_and_other_days_ignored(tmp_path):
    p, logs = _runs(tmp_path, ("20261203", "paper", "done", "x", "-6.55", "-6.75"),
                    ("20261204", "backfill_1m", "done", "x", "9", "9"))
    assert day_pnl.c_realized("20261203", p, logs)[0] == D("-67500.00")
    assert day_pnl.c_realized("20261204", p, logs)[0] == 0          # 1분봉으로 채운 줄은 계좌 손익이 아님


def test_skip_and_error_before_entry_are_zero(tmp_path):
    p, logs = _runs(tmp_path, ("20261209", "paper", "skip:below_3pct", "", "", ""),
                    ("20261207", "paper", "error:MasterError", "", "", ""))
    assert day_pnl.c_realized("20261209", p, logs)[0] == 0
    assert day_pnl.c_realized("20261207", p, logs)[0] == 0


def test_unknown_after_entry_is_20pt_loss(tmp_path):
    p, logs = _runs(tmp_path, ("20261210", "paper", "not_flat", "2026-12-10T14:30:00", "", ""))
    assert day_pnl.c_realized("20261210", p, logs)[0] == D("-200000")


def test_no_row(tmp_path):
    p, logs = _runs(tmp_path)
    assert day_pnl.c_realized("20261211", p, logs)[0] == 0                 # 안 돈 날
    (logs / "big1430-20261211.jsonl").write_text("{}", encoding="utf-8")
    assert day_pnl.c_realized("20261211", p, logs)[0] == D("-200000")      # 돌다가 줄 없이 멈춤
    assert day_pnl.c_realized("20261211", tmp_path / "none.csv", logs)[0] == D("-200000")


def test_trader_reads_c_pnl_before_entry(tmp_path):
    # strategy.json: 한도 220만, A 1회 손절 200만(20계약 × 10pt) → C 가 20만 잃은 날은 들어가고, 30만 잃은 날은 막힌다
    for loss, allowed in (("-200000", True), ("-300000", False)):
        d = tmp_path / loss
        d.mkdir()
        trader, broker, *_ = make(d, flat(1010.0))
        trader.realized_fn = lambda v=loss: (D(v), "시험")
        result = trader.run()
        ev = [r for r in lines(d, "event") if r.get("name") == "realized_today" or r.get("event") == "realized_today" or "realized_today" in str(r)]
        assert ev, "판단 직전 손익 기록이 없다"
        if allowed:
            assert broker.orders, loss
        else:
            assert result["reason"] == "risk_blocked" and broker.orders == []


def test_trader_survives_reader_failure(tmp_path):
    trader, broker, *_ = make(tmp_path, flat(1010.0))
    def boom():
        raise RuntimeError("x")
    trader.realized_fn = boom
    trader.run()
    assert broker.orders                                                    # 읽기 실패로 매매가 멈추지 않는다(그 전 값 0)
