"""오늘 실현손익(원) 계산 — 일일 손실 한도(RiskManager.can_enter 의 realized_pnl)에 넣는 값.

출처는 NH 주문내역의 체결(`exec_qty`·`exec_price`)이다. 주문 응답이나 자체 시뮬레이션 체결이 아니다(CLAUDE.md §4-3).
같은 날·같은 종목의 체결을 시간순 FIFO 로 짝지어, 짝이 맞는 수량의 손익만 센다(청산이 끝난 왕복만 실현손익).
짝이 없는 체결(전날 이월 포지션의 청산, 아직 들고 있는 포지션)은 세지 않는다. 한도는 "오늘 이미 잃은 돈"을 보는 것이고
들고 있는 포지션의 평가손익은 손절이 막는다.
수수료는 편도 fee_rate 를 모든 체결에 뺀다(보수적: 이익은 덜, 손실은 더 잡힌다).

모의서버는 15:35:30 종가 단일가 청산을 15:45 까지 기다리지 않고 바로 체결한다(오류 제보 R03). 이 모듈이 보는 시각은
그날 진입 판단 직전이라 그 영향은 없다.
"""
from __future__ import annotations

import time as _time
from collections import deque
from collections.abc import Callable, Iterable
from decimal import Decimal
from typing import Any

FEE_RATE = Decimal("0.000098")


def realized_won(records: Iterable[Any], sym: str, today: str, multiplier: Decimal, fee_rate: Decimal = FEE_RATE) -> Decimal:
    """주문내역 줄들에서 오늘 `sym` 의 실현손익(원). 손실이면 음수."""
    seen: dict[str, tuple[str, str, Decimal, Decimal]] = {}
    for i, r in enumerate(records):
        if r.sym != sym or r.trade_date != today or r.side not in ("buy", "sell"):
            continue
        if not r.exec_qty or r.exec_qty <= 0 or not r.exec_price or r.exec_price <= 0:
            continue
        key = r.exec_no if (r.exec_no or "").strip("0") else f"row{i}"
        seen[key] = (r.exec_time or "", r.side, Decimal(r.exec_qty), Decimal(r.exec_price))
    fills = sorted(seen.items(), key=lambda kv: (kv[1][0], kv[0]))

    longs: deque[list[Decimal]] = deque()    # [수량, 가격] 매수 재고
    shorts: deque[list[Decimal]] = deque()   # 매도 재고
    pnl_pt = Decimal(0)
    fee = Decimal(0)
    for _, (_, side, qty, price) in fills:
        fee += fee_rate * price * qty * multiplier
        open_, close = (longs, shorts) if side == "buy" else (shorts, longs)
        left = qty
        while left > 0 and close:                    # 반대 재고와 먼저 짝짓는다
            lot = close[0]
            take = min(left, lot[0])
            pnl_pt += take * ((lot[1] - price) if side == "buy" else (price - lot[1]))
            lot[0] -= take
            left -= take
            if lot[0] == 0:
                close.popleft()
        if left > 0:
            open_.append([left, price])
    return pnl_pt * multiplier - fee


def make_realized_fn(gateway: Any, sym: str, multiplier: Decimal, *, today: Callable[[], str], tries: int = 3,
                     sleep: Callable[[float], None] = _time.sleep) -> Callable[[], Decimal]:
    """Trader 가 진입 판단 직전에 부르는 함수. 조회가 실패하면 tries 번까지 다시 해 보고 예외를 그대로 올린다(→ 진입 안 함)."""
    def fn() -> Decimal:
        last: Exception | None = None
        for i in range(tries):
            try:
                return realized_won(gateway.history(), sym, today(), multiplier)
            except Exception as exc:  # noqa: BLE001 — 조회 실패는 재시도 대상(주문이 아니다)
                last = exc
                if i < tries - 1:
                    sleep(0.5)
        raise last  # type: ignore[misc]
    return fn
