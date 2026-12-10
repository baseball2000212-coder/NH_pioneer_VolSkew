"""C(14:30 큰 날 매매) 실행 틀: 시계·연결 데우기·주문·주문내역 확인·청산 재시도·기록. live_1430.Big1430 이 물려받는다.

2026-12-10 이전 공용 틀(Probe)에서 14:30 전략이 쓰는 부분만 여기로 옮겼다(옮긴 코드는 한 줄도 바꾸지 않음).

안전
  - 모의(paper) 전용(OrderGateway 가 paper 가 아니면 주문을 막는다).
  - kq150/live/STOP 또는 state/KILL 이 있으면 진입하지 않고, 보유 중이면 바로 청산한다(killed()).
"""
from __future__ import annotations

import argparse
import csv
import json
import subprocess
import sys
import time as _time
from dataclasses import replace
from datetime import datetime, time, timedelta
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
ROOT = HERE  # 제출본: 한 폴더(서버 원본은 research/desks/kq150/regime1430/, 15:19 코드는 kq150/live/)
LIVE = HERE
sys.path.insert(0, str(LIVE))
from nhapi.client import FAST_TIMEOUT  # noqa: E402  (조회만 짧게 끊는 한도, 0.5초)
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")

TICK = Decimal("0.1")
FEE = Decimal("0.000098")
# 연결 데우기(2026-11-27 사용자 "BC도 넣고", kq150/live/runner.py WARM_* 와 같은 값): HTTP 연결은 5초 넘게 안 쓰면 닫혀
# 그 뒤 첫 요청이 연결을 새로 맺느라 0.1~0.3초 늦다(서버 시험: 6.5초 쉰 뒤 시세 조회 0.16~0.18초, 2.5초 안 0.05~0.06초).
# 기다리는 시각 10초 전부터 2.5초마다 현재가 조회, 그 시각 1초 안쪽에선 안 한다(조회가 주문을 늦추지 않게).
WARM_EVERY_S = 2.5
WARM_QUIET_S = 1.0
WARM_LEAD_S = 10.0



# ---------------------------------------------------------------- 순수 계산 











def net_pt(side: int, entry: Decimal, exit_: Decimal, extra_cost_pt: Decimal = Decimal("0.1")) -> Decimal:
    """팀 규약 손익(pt): 방향×(청산−진입) − 0.0098%×(진입+청산) − 0.1pt. 실제 체결 손익은 extra_cost_pt=0."""
    return side * (exit_ - entry) - FEE * (entry + exit_) - extra_cost_pt


def adverse_ticks(side_of_order: int, fill: Decimal | None, ref: Decimal | None) -> Decimal | None:
    """기준가(봉 시가) 대비 이 주문이 불리하게 체결된 틱 수. +면 불리. side_of_order: 매수 +1, 매도 −1."""
    if fill is None or ref is None:
        return None
    return (side_of_order * (fill - ref) / TICK).quantize(Decimal("0.1"))








# ---------------------------------------------------------------- 실행 보조

def b14_quote_ok(bid: Decimal | None, ask: Decimal | None, last: Decimal | None) -> bool:
    """판단 가격 검사: 매수1 > 0, 매도1 > 매수1, 매수1 − 0.5pt ≤ last ≤ 매도1 + 0.5pt."""
    if bid is None or ask is None or last is None:
        return False
    return bid > 0 and ask > bid and bid - Decimal("0.5") <= last <= ask + Decimal("0.5")


def now_kst() -> datetime:
    from nhapi.timeutil import now_kst as _n
    return _n()


def at(t: time) -> datetime:
    n = now_kst()
    return datetime.combine(n.date(), t, tzinfo=n.tzinfo)


def iso(dt: datetime | None) -> str:
    return dt.isoformat(timespec="milliseconds") if dt else ""


def killed() -> str:
    for p in (LIVE / "STOP", ROOT / "state" / "KILL"):
        if p.exists():
            return str(p.relative_to(ROOT))
    return ""






def write_runs(path: Path, row: dict[str, Any], key: tuple[str, ...] = ()) -> dict[str, str]:
    """runs.csv 에 한 줄 더하기. key 가 있으면 같은 key 의 옛 줄을 바꾸고 (day, source) 순으로 정렬,
    없으면 뒤에 붙인다(예전 방식). 새 칸은 뒤에 붙는다. 돌려줌: 문자열로 바꾼 줄."""
    row = {k: ("" if v is None else str(v)) for k, v in row.items()}
    old: list[dict[str, str]] = []
    if path.exists():
        with path.open(encoding="utf-8", newline="") as f:
            old = list(csv.DictReader(f))
    if key:
        old = [r for r in old if tuple(r.get(k) for k in key) != tuple(row.get(k) for k in key)]
        rows = sorted(old + [row], key=lambda r: (r.get("day", ""), r.get("source", "")))
    else:
        rows = old + [row]
    write_csv(path, rows)
    return row


def write_csv(path: Path, rows: list[dict[str, str]]) -> None:
    cols: list[str] = []
    for d in rows:
        cols += [c for c in d if c not in cols]
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(rows)


class Probe:
    """C(14:30 큰 날, live_1430.Big1430 가 물려받음) 실행 틀: 시계·데우기·주문·주문내역·청산 재시도·기록."""
    ALARM_TAG = "14:30 큰 날 매매"
    LOG_DIR = HERE / "logs"
    LOG_NAME = "open-probe"
    RUNS_DIR = HERE
    RUNS_KEY: tuple[str, ...] = ()         # 비면 뒤에 붙이기, C 는 (day, source) 로 바꾸기

    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.row: dict[str, Any] = {}
        self.j = None

    # ------------------------------------------------------------ 공통
    def wait_until(self, t: time, *, watch_kill: bool = False) -> str:
        """t 까지 기다린다. 마지막 1초는 촘촘히. watch_kill 이면 킬 스위치가 켜질 때 바로 돌아온다.
        t 10초 전부터는 주문 연결을 데운다(WARM_* 설명) — t 뒤에 주문이 나가는 자리가 모두 이 함수를 거친다."""
        target = at(t)
        while True:
            left = (target - now_kst()).total_seconds()
            if left <= 0:
                return ""
            if watch_kill and killed():
                return killed()
            if left <= WARM_LEAD_S:
                self._keep_warm(target)
                left = (target - now_kst()).total_seconds()
                if left <= 0:
                    return ""
            _time.sleep(min(1.0, max(0.002, left - 0.002)) if left > 1.0 else max(0.0, left))

    def _keep_warm(self, target: datetime) -> None:
        """현재가 조회 한 번으로 주문 경로의 HTTP 연결을 살려 둔다. 다시 시도하지 않고, 실패해도 기록만 한다."""
        client = getattr(self, "client", None)
        if client is None:                    # 시험용 가짜 객체·접속 전
            return
        now = now_kst()
        if (target - now).total_seconds() < WARM_QUIET_S:
            return
        last = getattr(self, "_last_warm", None)
        if last is not None and (now - last).total_seconds() < WARM_EVERY_S:
            return
        self._last_warm = now
        try:
            client.call("domestic_price", {"sym": self.sym}, timeout=FAST_TIMEOUT)   # 매달리면 0.5초에 포기(2026-12-08)
        except Exception as exc:  # noqa: BLE001 — 데우기는 보조 경로
            if self.j is not None:
                self.j.error("warm_connection", msg=f"{type(exc).__name__}: {exc}", action="none")

    def history_rows(self, order_no: str) -> list:
        return [r for r in self.gw.history() if r.order_no == order_no or r.org_order_no == order_no]

    @staticmethod
    def fills(records: list) -> tuple[int, Decimal | None, str]:
        seen: dict[str, tuple[Decimal, Decimal, str]] = {}
        for i, r in enumerate(records):
            if r.exec_qty and r.exec_qty > 0 and r.exec_price and r.exec_price > 0:
                seen[r.exec_no.strip("0") and r.exec_no or f"row{i}"] = (r.exec_qty, r.exec_price, r.exec_time)
        if not seen:
            return 0, None, ""
        total = sum(q for q, _, _ in seen.values())
        avg = sum(q * p for q, p, _ in seen.values()) / total
        return int(total), avg, min(t for _, _, t in seen.values() if t) if any(t for _, _, t in seen.values()) else ""

    def send(self, side: str, ord_type: str, price: Decimal | None, purpose: str, qty: int = 1) -> dict[str, Any]:
        """주문 한 건. 보낸 시각·응답 시각·왕복 ms 를 남긴다. 결과 모름은 주문내역으로 3번까지 확인하고 다시 내지 않는다."""
        from nhapi.orders import OrderRequest
        req = OrderRequest(sym=self.sym, side=side, qty=qty, ord_type=ord_type, price=price, exec_cond="FAS",
                           session="day", tick=TICK)
        t0 = now_kst()
        out = self.gw.place(req)
        t1 = now_kst()
        tries = 0
        while out.status == "unknown" and tries < 3:
            _time.sleep(1.0)
            out = self.gw.resolve_unknown(out)
            tries += 1
        rec = {"purpose": purpose, "side": side, "ord_type": ord_type, "price": str(price) if price else "",
               "sent_local": iso(t0), "ack_local": iso(t1), "rtt_ms": round((t1 - t0).total_seconds() * 1000),
               "status": out.status, "order_no": out.order_no, "code": out.code, "msg": out.message}
        self.j.event("order_sent", purpose, **rec)
        print(f"{iso(t0)} 주문 {purpose} {side} {ord_type} {price or ''} → {out.status} {out.code} {out.message} (왕복 {rec['rtt_ms']}ms)", flush=True)
        return rec

    def watch(self, order_no: str, until: time, fast_from: time | None) -> dict[str, Any]:
        """until 까지 주문내역을 본다(fast_from 전 5초, 뒤 0.5초 간격). 체결이 처음 보인 로컬 시각과 줄 변화만 남긴다."""
        last_sig, first_seen = None, None
        done, avg, exec_time, recs = 0, None, "", []
        while True:
            now = now_kst()
            try:
                recs = self.history_rows(order_no)
                sig = [(r.status_name, str(r.exec_qty), str(r.exec_price), r.recv_time, r.exec_time, r.reject_reason) for r in recs]
                if sig != last_sig:
                    self.j.event("history", order_no, local=iso(now), rows=[dict(zip(
                        ("status", "exec_qty", "exec_price", "recv_time", "exec_time", "reject"), s)) for s in sig])
                    last_sig = sig
                done, avg, exec_time = self.fills(recs)
                if done >= 1 and first_seen is None:
                    first_seen = now
                    print(f"{iso(now)} 체결 확인 {order_no}: {avg} (주문내역 체결시각 {exec_time})", flush=True)
                if done >= 1 or any(r.reject_reason for r in recs):
                    break
            except Exception as exc:  # noqa: BLE001 — 조회 한 번 실패로 끝내지 않는다
                self.j.error("history", msg=f"{type(exc).__name__}: {exc}", action="retry")
            if now >= at(until):
                break
            fast = fast_from is not None and now >= at(fast_from) - timedelta(seconds=2)
            _time.sleep(0.5 if fast else 5.0)
        recv = next((r.recv_time for r in recs if r.order_no == r.org_order_no and r.recv_time), "")
        reject = next((r.reject_reason for r in recs if r.reject_reason), "")
        return {"filled": done, "fill": avg, "exec_time": exec_time, "recv_time": recv, "reject": reject,
                "first_seen_local": iso(first_seen)}

    def start_ws(self) -> None:
        """실시간 체결(웹소켓 KA)을 켠다(2026-12-08 사용자 "웹소켓으로 받아서 손절"). A(LiveFeed)와 같은 방식.
        켜지면 quote() 가 조회 대신 웹소켓 가격을 쓰고, 끊기거나 오래되면 조회로 돌아간다. 실패해도 매매는 조회로 계속."""
        if self.args.dry or getattr(self, "_ws_on", False) or not hasattr(self.feed, "start"):
            return
        t0 = now_kst()
        try:
            self.feed.start()
            self._ws_on = True
        except Exception as exc:  # noqa: BLE001
            self.j.error("ws_start", msg=f"{type(exc).__name__}: {exc}", action="rest_fallback")
        self.row.update(ws_started_local=iso(t0), ws_on=getattr(self, "_ws_on", False))

    def stop_ws(self) -> None:
        if getattr(self, "_ws_on", False):
            self.row["ws_ticks"] = getattr(self.feed, "tick_count", "")
            try:
                self.feed.stop()
            except Exception:  # noqa: BLE001
                pass
            self._ws_on = False

    def _ws_quote(self) -> dict[str, Any] | None:
        """웹소켓 마지막 체결이 신선하면(A 와 같은 price_max_age_s, 5초) 그 값. 아니면 None."""
        if not getattr(self, "_ws_on", False):
            return None
        snap = self.feed.snapshot()
        if snap.last is None or snap.last_ts is None:
            return None
        age = (snap.ts - snap.last_ts).total_seconds()
        if age > self.feed.cfg.price_max_age_s:
            return None
        return {"local": iso(snap.ts), "bid": str(snap.bid), "ask": str(snap.ask), "last": str(snap.last),
                "src": "ws", "age_ms": round(age * 1000)}

    def tick_event(self):
        """웹소켓이 켜져 있으면 '새 체결 들어옴' 신호(threading.Event), 아니면 None."""
        return getattr(self.feed, "tick_event", None) if getattr(self, "_ws_on", False) else None

    def quote(self) -> dict[str, Any]:
        """현재가. 웹소켓이 신선하면 그것(조회 없음), 아니면 REST 조회 — 한 번 0.5초, 한 번만 다시(최악 약 1.5초).
        2026-12-08 전에는 REST 만, 한 번 10초 × 재시도 3번이라 NH 가 응답을 안 주면 손절 판단이 수십 초 멈출 수 있었다."""
        from nhapi.parsers import parse_price
        q = self._ws_quote()
        if q is not None:
            return q
        t0 = now_kst()
        try:
            r = parse_price(self.client.query("domestic_price", {"sym": self.sym}, retries=1, timeout=FAST_TIMEOUT).body)
            return {"local": iso(t0), "bid": str(r.bid), "ask": str(r.ask), "last": str(r.last), "src": "rest"}
        except Exception as exc:  # noqa: BLE001
            return {"local": iso(t0), "error": f"{type(exc).__name__}: {exc}", "src": "rest"}


    def alarm(self, text: str) -> None:
        line = f"{now_kst():%Y-%m-%d %H:%M:%S} [{self.ALARM_TAG}] {text}"
        (LIVE / "logs").mkdir(exist_ok=True)
        with (LIVE / "logs" / f"ALERTS-{now_kst():%Y%m%d}.txt").open("a", encoding="utf-8") as f:
            f.write(line + "\n")
        if self.j is not None:
            self.j.error("alarm", msg=text, action="person")
        print(line, flush=True)

    def open_orders_mine(self, fast: int | None = None) -> list:
        """이 종목의 남은 미체결. fast 는 net_position 과 같음."""
        rows = self.gw.open_orders() if fast is None else self.gw.open_orders(timeout=FAST_TIMEOUT, retries=fast)
        return [o for o in rows if o.sym == self.sym and int(o.remaining_qty or 0) > 0]

    def position_or_assume(self, side: int, already_out: bool = False) -> int:
        """청산 직전 미리 읽는 잔고. 조회 실패면 진입 방향 1계약으로 본다 — 단 이미 손절로 나간 날(already_out)은 0 으로 본다
        (2026-12-08: 조회 한도를 0.5초로 줄여 실패가 조금 늘 수 있어, 빈 잔고에 청산 주문을 내 반대 포지션이 생기지 않게).
        어느 쪽이든 뒤 잔고 0 확인이 잡는다."""
        try:
            return self.net_position(fast=0)       # 정각 1초 전이라 한 번 0.5초만(매달리면 진입 방향으로 보고 정각에 청산)
        except Exception as exc:  # noqa: BLE001
            self.j.error("net_position", msg=f"{type(exc).__name__}: {exc}", action="assume_flat" if already_out else "assume_side")
            return 0 if already_out else side

    def market_exit(self, pos: int, purpose: str, retry_purpose: str, watch_end: time | float, fast_from: time | None,
                    resend_at: time | float, give_up: time | float) -> tuple[list[dict[str, Any]], dict[str, Any], dict[str, Any]]:
        """잔고 pos 를 시장가로 청산하고, watch_end 까지 체결이 안 보이면 미체결 취소 → resend_at(시각 또는 쉬는 초) →
        아직 잔고가 있으면 한 번 더(retry_purpose), give_up 까지 본다. watch_end·give_up 이 숫자면 '보낸 뒤 몇 초'.
        C 10pt 손절 청산이 이 순서를 쓴다. 돌려줌: (보낸 주문들, 마지막 주문, 마지막 체결 확인)."""
        def _until(x: time | float) -> time:
            return x if isinstance(x, time) else (now_kst() + timedelta(seconds=x)).time()
        ex = self.send("sell" if pos > 0 else "buy", "market", None, purpose, qty=abs(pos))
        tries = [ex]
        w = self.watch(ex["order_no"], _until(watch_end), fast_from) if ex["order_no"] else {"filled": 0}
        if w.get("filled", 0) < 1:
            pos = self.net_position()
            if pos != 0:
                self.cleanup()
                if isinstance(resend_at, time):
                    self.wait_until(resend_at)
                else:
                    _time.sleep(resend_at)
                pos = self.net_position()
                if pos != 0:
                    ex = self.send("sell" if pos > 0 else "buy", "market", None, retry_purpose, qty=abs(pos))
                    tries.append(ex)
                    w = self.watch(ex["order_no"], _until(give_up), fast_from) if ex["order_no"] else w
        return tries, ex, w

    # ------------------------------------------------------------ 본 흐름
    def connect(self, started: datetime) -> bool:
        """종목 마스터 → 오늘 계획 → 기록·접속. 매매일이 아니면 outcome 을 채우고 False."""
        from nhapi import Client, Journal, load_config
        from nhapi.instruments import MasterStore
        from nhapi.orders import OrderGateway
        from contract import plan_day
        from live import LiveFeed
        from run import load_strategy

        store = MasterStore(LIVE / ".nhapi_cache")
        store.download()
        plan = plan_day(store.load(), started.date())
        self.row.update(plan=plan.reason, sym=plan.front or "")
        if not plan.trade:
            print("오늘은 매매일이 아님:", plan.reason)
            self.row["outcome"] = f"skip:{plan.reason}"
            return False
        self.sym = plan.front
        cfg = replace(load_strategy(LIVE / "strategy.json"), sym=self.sym)
        day = started.strftime("%Y%m%d")
        self.LOG_DIR.mkdir(exist_ok=True)
        self.j = Journal(self.LOG_DIR / f"{self.LOG_NAME}-{day}{'-dry' if self.args.dry else ''}.jsonl",
                         f"{self.LOG_NAME}-{day}", mode="smoke", sym=self.sym)
        self.j.event("start", "시작", **{k: v for k, v in self.row.items() if k != "sym"})
        self.client = Client(load_config(), journal=self.j)
        self.gw = OrderGateway(self.client, journal=self.j)
        self.feed = LiveFeed(self.client, cfg, self.j)       # 분봉 조회만 쓴다(웹소켓 안 켬)
        return True






    def net_position(self, fast: int | None = None) -> int:
        """이 종목 순잔고. fast=n 이면 한 번 0.5초·n 번 다시(주문 직전 미리 읽기용, 2026-12-08) — 전에는 10초 × 4번."""
        total = Decimal(0)
        for p in (self.gw.positions() if fast is None else self.gw.positions(timeout=FAST_TIMEOUT, retries=fast)):
            if p.sym == self.sym:
                total += p.qty if p.side == "buy" else -p.qty
        return int(total)

    def cleanup(self) -> None:
        try:
            for o in self.gw.open_orders():
                q = int(o.remaining_qty or o.qty or 0)
                if o.sym == self.sym and q > 0:
                    out = self.gw.cancel(o.sym, o.side, q, o.order_no)
                    self.j.event("cancel", "미체결 취소", order_no=o.order_no, status=out.status, code=out.code)
        except Exception as exc:  # noqa: BLE001
            self.j.error("cleanup", msg=f"{type(exc).__name__}: {exc}", action="person")


    def save(self) -> None:
        row = write_runs(self.RUNS_DIR / ("runs_dry.csv" if self.args.dry else "runs.csv"), self.row, self.RUNS_KEY)
        if self.j is not None:
            self.j.event("summary", "요약", **{k: v for k, v in row.items() if k != "sym"})
        print("요약:", json.dumps(row, ensure_ascii=False))




