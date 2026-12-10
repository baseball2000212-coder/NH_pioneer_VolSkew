"""A(15:19) 진입 판단 직전 '오늘 이미 실현된 손익' — 같은 모의계좌의 C(14:30 큰 날 매매) 기록에서 읽는다.

15:19 전에 같은 계좌에서 실현되는 손익은
C(14:30 진입 → 15:00 청산, 10pt 손절) 하나뿐이다. 그래서 NH 주문내역을 짝지어 다시 계산하지 않고(week08 daily_pnl.py 의
판단 뒤 조회 지연·이월 포지션 짝맞춤 문제를 피함) C 가 15:01 무렵 runs.csv 에 남긴 손익을 그대로 읽는다. 파일 읽기라 수 ms.

규칙 (돌려주는 값: (원, 근거). 손실이면 음수)
  - 오늘 C 줄(source=paper)이 있고 진입 주문을 안 냈으면(쉼·오류) → 0
  - 진입했고 끝까지 갔으면(outcome=done) → 체결가 손익(pnl_fill_pt 와 비용을 더 뺀 pnl_fill_team_pt 중 작은 쪽) × 계약 × 1만 원
  - 진입했는데 손익을 모르면(체결 미확인·잔고 남음·중간 오류) → 모름: 손절 10pt + 미끄러짐 10pt 를 잃었다고 본다(UNKNOWN_LOSS_PT)
  - 오늘 줄이 없음: C 로그도 없으면 안 돈 날 → 0, 로그는 있는데 줄이 없으면(중간에 죽음) → 모름과 같게
  - 파일을 못 읽으면 → 모름과 같게
한도와 묶어 보면 (strategy.json risk.daily_loss_limit 220만 = A 손절 1번 200만 + C 20pt × 1계약 20만):
  C 손실이 20pt(1계약) 이하면 A 는 막히지 않고, 그보다 크게 잃은 날(손절선을 크게 넘는 급변)만 A 를 쉰다.
"""
from __future__ import annotations

import csv
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Callable

HERE = Path(__file__).resolve().parent
ROOT = HERE
C_DIR = HERE  # 제출본: 14:30 전략 runs.csv·logs 도 이 폴더(서버 원본은 research/desks/kq150/regime1430/)
C_RUNS = C_DIR / "runs.csv"
C_LOGS = C_DIR / "logs"
MULT = Decimal(10000)                 # 코스닥150 선물 1pt = 1만 원
C_QTY = 1                             # C 는 1계약 고정(live_1430.py, 주문 qty 기본값). runs.csv 에 qty 칸이 생기면 그 값을 쓴다
UNKNOWN_LOSS_PT = Decimal(20)         # 손익을 모를 때 잃었다고 보는 크기(손절 10pt + 미끄러짐 10pt)


def _dec(x: str | None) -> Decimal | None:
    if x is None or str(x).strip() == "":
        return None
    try:
        return Decimal(str(x).strip())
    except InvalidOperation:
        return None


def c_realized(day: str, runs: Path = C_RUNS, logs: Path = C_LOGS) -> tuple[Decimal, str]:
    """오늘(day=YYYYMMDD) C 의 실현 손익(원)과 근거."""
    unknown = -UNKNOWN_LOSS_PT * C_QTY * MULT
    try:
        with runs.open(encoding="utf-8", newline="") as f:
            rows = [r for r in csv.DictReader(f) if r.get("day") == day and r.get("source") == "paper"]
    except FileNotFoundError:
        rows = []
    except Exception as exc:  # noqa: BLE001 — 읽기 실패는 모름으로
        return unknown, f"C runs.csv 읽기 실패({type(exc).__name__}) → 모름, {UNKNOWN_LOSS_PT}pt 손실로 봄"
    if not rows:
        if any(logs.glob(f"big1430-{day}*.jsonl")):
            return unknown, f"C 로그는 있는데 오늘 줄이 없음(중간에 멈춤?) → 모름, {UNKNOWN_LOSS_PT}pt 손실로 봄"
        return Decimal(0), "C 오늘 기록 없음(안 돈 날)"
    r = rows[-1]
    outcome = r.get("outcome", "")
    if not (r.get("entry_sent_local") or "").strip():
        return Decimal(0), f"C 진입 안 함({outcome})"
    qty = int(_dec(r.get("qty")) or C_QTY)
    pts = [p for p in (_dec(r.get("pnl_fill_pt")), _dec(r.get("pnl_fill_team_pt"))) if p is not None]
    if outcome == "done" and pts:
        pt = min(pts)
        return pt * qty * MULT, f"C 체결 손익 {pt}pt × {qty}계약"
    return -UNKNOWN_LOSS_PT * qty * MULT, f"C 진입했는데 손익 모름({outcome}) → {UNKNOWN_LOSS_PT}pt 손실로 봄"


def realized_today_fn(day: str) -> Callable[[], tuple[Decimal, str]]:
    """Trader(realized_fn=...) 에 넘길 함수. 판단 직전에 불린다."""
    return lambda: c_realized(day)
