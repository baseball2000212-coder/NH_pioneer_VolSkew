"""[7주차 제출본 안내] 이 제출에서는 14:30 전략(live_1430.py)이 이 파일의 공용 기능(정각 대기·연결 유지·주문·주문내역 확인·멈춤 스위치·경보)만 씁니다.
아래 아침 되돌림 규칙은 이번 보고서 대상이 아닙니다.

아침 되돌림 모의계좌 시험 (코스닥150 선물 근월물 1계약). 2026-11-11 사용자 지시로 만듦.

규칙(kq_alpha/ledger.md, 아침 되돌림 후보)
  방향 = 어제 (15:19 봉 시가 → 15:45 종가 단일가) 움직임의 반대. 0 이면 쉼.
  진입 = 오늘 첫 봉 시가 = 08:45 시가 단일가 (주문은 08:30~08:45 장 전 단일가 접수 시간에 낸다).
  청산 = 60분 뒤 봉(09:45) 시가 → 09:45:00 에 시장가.
  거름망(2026-11-11 사용자 지시) = 어제 15:18 봉 종가 / 그제 15:45 종가 − 1 이 3% 미만인 날만. 3% 이상이면 쉼.
    백테스트: 963거래 +1.90pt, 거래당 샤프 0.137, 최대 낙폭 −222pt (open/sharpe_margin.py rev_band).
  백테스트 손익 = 방향 × (09:45 시가 − 08:45 시가) − [0.0098% × (진입가 + 청산가) + 0.1pt].
  B14 손절(2026-11-23 사용자 "B 손절 켜기"): 09:05:00 현재가가 08:45 시가보다 B 방향으로 안 갔으면(같음 포함) 바로 시장가 청산.
    설계 research/team/server/replicate/2026-11-20/B_dev_execution.md 2·4절. B14_OFF 파일이 있으면 판단·기록만.
    pnl_bt_pt 는 기준선 B 그대로, B14 성과는 pnl_bt_b14_pt·pnl_shadow_b14_pt.

이 시험이 확인하는 것
  1. 장 전 단일가 시간에 모의계좌가 시장가(안 되면 지정가) 주문을 받는가, 받으면 언제 어떤 값으로 체결하는가.
     11/6 종가 단일가 시험에서 모의계좌는 15:35:30 주문을 15:45 를 기다리지 않고 바로 체결했다
     (kq150/live/logs/auction-probe-20261106.jsonl). 그래서 모의 체결가와 실제 시가(분봉 08:45 시가)를 따로 적는다.
  2. 늦게 도착: cron 이 늦게 켜거나 주문이 늦게 닿는 경우를 숫자로 남긴다.
     - cron 예정 시각 대비 시작 지연, 서버 시계 NTP 동기 여부와 오차(timedatectl timesync-status).
     - 주문마다: 보내기 직전 로컬 시각, 응답 받은 로컬 시각(왕복 ms), 주문내역의 접수 시각(recv_time, 증권사 서버),
       체결 시각(exec_time), 주문내역에 체결이 처음 보인 로컬 시각.
     - 08:44:00 이 지나서 켜졌으면 진입하지 않는다(시가 단일가를 놓침 → 이 규칙의 진입이 아님). 'late_start' 로 남긴다.
     - 청산은 09:45:00.000 에 보낸다. 직전 호가(09:44:59 무렵)와 09:45 봉 시가를 같이 적어 늦게 닿은 값(틱)을 잰다.
  3. 실패해도 남는 것: 거부 코드·메시지, 미체결, 잔고.

안전
  - 모의(paper) 전용(OrderGateway 가 paper 가 아니면 주문을 막는다). 1계약 고정.
  - 시작 때 이 종목 보유나 미체결이 있으면 아무것도 하지 않는다(남의 포지션을 건드리지 않음).
  - kq150/live/STOP 또는 state/KILL 이 있으면 진입하지 않고, 보유 중이면 바로 청산한다.
  - 09:52 에 잔고가 0 이 아니면 경보(kq150/live/logs/ALERTS-<날짜>.txt). 14:55 장 막판 매매기와 겹치지 않게 끝낸다.

실행
  python research/desks/kq_alpha/open_probe/open_probe.py --confirm-orders     # cron 08:15 (scripts/cloud/run_job.sh kq150_open)
  python research/desks/kq_alpha/open_probe/open_probe.py --dry                # 주문 없이: 계획·방향·잔고·조회만 확인
기록: 이 폴더 logs/open-probe-<날짜>.jsonl (사건 전부), runs.csv (날마다 한 줄)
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
# 7주차 제출본: 모든 파일이 이 폴더 하나에 있다(원본은 서버 research/desks/kq_alpha/open_probe/).
ROOT = HERE
LIVE = HERE
sys.path.insert(0, str(LIVE))
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")

TICK = Decimal("0.1")
FEE = Decimal("0.000098")
CRON_SCHEDULED = time(8, 15)
ENTRY_TRIES = [  # (보낼 시각, 주문유형) — 앞이 거부되면 다음. 접수됐거나 결과 모름이면 더 내지 않는다
    (time(8, 30, 20), "market"),
    (time(8, 32, 0), "market"),
    (time(8, 34, 0), "limit"),
    (time(8, 44, 0), "limit"),
]
LATE_START = time(8, 44, 0)
OPEN_AUCTION = time(8, 45, 0)
ENTRY_WATCH_END = time(8, 47, 0)
# B14 09:05 손절(2026-11-23 사용자 "B 손절 켜기", 설계 research/team/server/replicate/2026-11-20/B_dev_execution.md 2절)
#   기준가 = 오늘 08:45 1분봉 시가(모의 체결가 아님), 09:05:00 현재가 last 로 side×(last−기준가) ≤ 0 이면 시장가 청산.
#   끄기: 이 폴더에 B14_OFF 파일이 있으면 판단·기록만 하고 주문은 안 냄.
B14_REF_TRIES = [time(8, 46, 30), time(8, 50, 0), time(9, 0, 0)]
B14_PRE_AT = time(9, 4, 59)                 # 자를 때 쓸 잔고·미체결을 미리 읽는 시각(2026-11-27)
B14_AT = time(9, 5, 0)
B14_RETRY_QUOTE = time(9, 5, 0, 500000)
B14_WATCH_END = time(9, 5, 10)
B14_RESEND_AT = time(9, 5, 15)
B14_GIVE_UP = time(9, 5, 30)
B14_OFF = HERE / "B14_OFF"
EXIT_AT = time(9, 45, 0)
EXIT_WATCH_END = time(9, 47, 0)
EXIT_RETRY_AT = time(9, 47, 30)
FINAL_CHECK = time(9, 52, 0)
# 연결 데우기(2026-11-27 사용자 "BC도 넣고", kq150/live/runner.py WARM_* 와 같은 값): HTTP 연결은 5초 넘게 안 쓰면 닫혀
# 그 뒤 첫 요청이 연결을 새로 맺느라 0.1~0.3초 늦다(서버 시험: 6.5초 쉰 뒤 시세 조회 0.16~0.18초, 2.5초 안 0.05~0.06초).
# 기다리는 시각 10초 전부터 2.5초마다 현재가 조회, 그 시각 1초 안쪽에선 안 한다(조회가 주문을 늦추지 않게).
WARM_EVERY_S = 2.5
WARM_QUIET_S = 1.0
WARM_LEAD_S = 10.0
LIMIT_BAND = Decimal("0.07")      # 지정가 대체 주문: 전일 종가 ±7% (단일가에서는 체결가 = 단일가, 그보다 크게 벌어지면 미체결)
# 2026-11-24 사용자 "지정가 범위를 넓혀": ±3% 였을 때 11/24 시가 +6.45% 갭(1109.0)에 지정가 1073.1 이 못 닿아 미체결.
#   ±7% = 1단계 가격제한폭(±8%로 알고 있음, 기준가가 15:45 종가와 조금 달라도 안쪽에 남도록 1%p 여유) 안쪽.


# ---------------------------------------------------------------- 순수 계산 (tests/test_open_probe.py)

def direction(y_open1519: Decimal | None, y_close1545: Decimal | None) -> int:
    """어제 15:19 시가 → 15:45 종가 움직임의 반대. 자료가 없거나 0 이면 0(쉼)."""
    if y_open1519 is None or y_close1545 is None:
        return 0
    move = y_close1545 - y_open1519
    return 0 if move == 0 else (-1 if move > 0 else 1)


def late_keys(hhmm_keys) -> tuple[str, str, str] | None:
    """그날 장 막판 봉 이름 (진입 기준 봉 15:19, 판단 봉 15:18, 종가 단일가 봉 15:45) — 장 마감 시각에 맞춰 옮긴다.
    마감 = 그날 마지막 봉. 수능일처럼 16:45 에 끝나면 16:19·16:18·16:45 (2026-11-16 사용자 지시: 11/20 이 11/19 장중 봉을 쓰던 문제).
    봉이 없으면 None."""
    keys = sorted(hhmm_keys)
    if not keys:
        return None
    close = keys[-1]
    shift = (int(close[:2]) * 60 + int(close[2:])) - (15 * 60 + 45)
    def mv(k: str) -> str:
        m = int(k[:2]) * 60 + int(k[2:]) + shift
        return f"{m // 60:02d}{m % 60:02d}"
    return mv("1519"), mv("1518"), close


REGIME_PCT = Decimal("3")   # 2026-11-11 사용자 지시: 어제 15:18 등락률 0~3% 인 날 다음 아침만 (장 막판 규칙과 같은 기준)


def regime_ok(prev2_close1545: Decimal | None, y_close1518: Decimal | None) -> tuple[bool, Decimal | None]:
    """어제 r18 = 어제 15:18 봉 종가 / 그제 15:45 종가 − 1 (%). |r18| < 3% 이면 매매. 자료가 없으면 쉼(보수적).
    백테스트(open/sharpe_margin.py rev_band)와 같은 정의: 경계 3% 는 쉼, 0 은 매매."""
    if prev2_close1545 is None or y_close1518 is None or prev2_close1545 <= 0:
        return False, None
    r = (y_close1518 / prev2_close1545 - 1) * 100
    return abs(r) < REGIME_PCT, r


def mechanism_test_days() -> set[str]:
    """test_days.txt 의 YYYYMMDD 줄: 거름망이 '쉼'이어도 주문 흐름 시험으로 주문을 내는 날(# 뒤는 설명). 사람이 고친다."""
    p = HERE / "test_days.txt"
    if not p.exists():
        return set()
    return {ln.split("#")[0].strip() for ln in p.read_text(encoding="utf-8").splitlines() if ln.split("#")[0].strip()}


def net_pt(side: int, entry: Decimal, exit_: Decimal, extra_cost_pt: Decimal = Decimal("0.1")) -> Decimal:
    """팀 규약 손익(pt): 방향×(청산−진입) − 0.0098%×(진입+청산) − 0.1pt. 실제 체결 손익은 extra_cost_pt=0."""
    return side * (exit_ - entry) - FEE * (entry + exit_) - extra_cost_pt


def adverse_ticks(side_of_order: int, fill: Decimal | None, ref: Decimal | None) -> Decimal | None:
    """기준가(봉 시가) 대비 이 주문이 불리하게 체결된 틱 수. +면 불리. side_of_order: 매수 +1, 매도 −1."""
    if fill is None or ref is None:
        return None
    return (side_of_order * (fill - ref) / TICK).quantize(Decimal("0.1"))


def b14_quote_ok(bid: Decimal | None, ask: Decimal | None, last: Decimal | None) -> bool:
    """판단 가격 검사: 매수1 > 0, 매도1 > 매수1, 매수1 − 0.5pt ≤ last ≤ 매도1 + 0.5pt."""
    if bid is None or ask is None or last is None:
        return False
    return bid > 0 and ask > bid and bid - Decimal("0.5") <= last <= ask + Decimal("0.5")


def b14_cut(side: int, last: Decimal, ref0845: Decimal) -> bool:
    """side×(last − 08:45 시가) ≤ 0 (같음 포함)이면 자른다."""
    return side * (last - ref0845) <= 0


def limit_price(side_of_order: int, ref: Decimal) -> Decimal:
    """체결될 만한 지정가: 매수는 ref×(1+LIMIT_BAND) 올림, 매도는 ref×(1−LIMIT_BAND) 내림 (호가 단위로)."""
    raw = ref * (1 + side_of_order * LIMIT_BAND)
    rounding = ROUND_CEILING if side_of_order > 0 else ROUND_FLOOR
    return (raw / TICK).to_integral_value(rounding=rounding) * TICK


# ---------------------------------------------------------------- 실행 보조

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


def clock_status() -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, cmd in (("ntp_synced", ["timedatectl", "show", "-p", "NTPSynchronized", "--value"]),
                     ("ntp_offset", ["timedatectl", "timesync-status"])):       # 서버는 systemd-timesyncd (chrony 없음)
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
            text = r.stdout.strip()
            if key == "ntp_offset":
                text = next((ln.split(":", 1)[1].strip() for ln in text.splitlines() if ln.strip().startswith("Offset")), "")
            out[key] = text
        except Exception as exc:  # noqa: BLE001 — 윈도에는 없다
            out[key] = f"n/a ({type(exc).__name__})"
    return out


class Probe:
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
            client.call("domestic_price", {"sym": self.sym})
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

    def quote(self) -> dict[str, Any]:
        from nhapi.parsers import parse_price
        t0 = now_kst()
        try:
            q = parse_price(self.client.query("domestic_price", {"sym": self.sym}).body)
            return {"local": iso(t0), "bid": str(q.bid), "ask": str(q.ask), "last": str(q.last)}
        except Exception as exc:  # noqa: BLE001
            return {"local": iso(t0), "error": f"{type(exc).__name__}: {exc}"}

    def bars_today(self) -> dict[str, Any]:
        n = now_kst()
        try:
            bars = [b for b in self.feed._minute_bars(n, n) if b.ts and b.ts.date() == n.date()]
        except Exception as exc:  # noqa: BLE001
            self.j.error("bars_today", msg=f"{type(exc).__name__}: {exc}", action="skip")
            return {}
        out: dict[str, Any] = {}
        day = [b for b in bars if b.ts.time() >= time(8, 0)]
        if day:
            out["first_bar"] = day[0].ts.strftime("%H:%M")
            out["first_open"] = day[0].open
        for b in day:
            k = b.ts.strftime("%H%M")
            if k in ("0845", "0900", "0905", "0906", "0945"):
                out[k] = b.open
        return out

    def alarm(self, text: str) -> None:
        line = f"{now_kst():%Y-%m-%d %H:%M:%S} [아침 되돌림 시험] {text}"
        (LIVE / "logs").mkdir(exist_ok=True)
        with (LIVE / "logs" / f"ALERTS-{now_kst():%Y%m%d}.txt").open("a", encoding="utf-8") as f:
            f.write(line + "\n")
        self.j.error("alarm", msg=text, action="person")
        print(line, flush=True)

    # ------------------------------------------------------------ 본 흐름
    def run(self) -> int:
        from nhapi import Client, Journal, load_config
        from nhapi.instruments import MasterStore
        from nhapi.orders import OrderGateway
        from contract import plan_day
        from live import LiveFeed
        from run import load_strategy

        started = now_kst()
        day = started.strftime("%Y%m%d")
        delay = (started - at(CRON_SCHEDULED)).total_seconds()
        self.row.update(day=day, probe_mode="dry" if self.args.dry else "paper-order", started_local=iso(started),
                        cron_delay_s=round(delay, 1) if not self.args.dry else "", **clock_status())
        store = MasterStore(LIVE / ".nhapi_cache")
        store.download()
        plan = plan_day(store.load(), started.date())
        self.row.update(plan=plan.reason, sym=plan.front or "")
        if not plan.trade:
            print("오늘은 매매일이 아님:", plan.reason)
            self.row["outcome"] = f"skip:{plan.reason}"
            return 0
        self.sym = plan.front
        cfg = replace(load_strategy(LIVE / "strategy.json"), sym=self.sym)
        (HERE / "logs").mkdir(exist_ok=True)
        self.j = Journal(HERE / "logs" / f"open-probe-{day}{'-dry' if self.args.dry else ''}.jsonl", f"open-probe-{day}",
                         mode="smoke", sym=self.sym)
        self.j.event("start", "시작", **{k: v for k, v in self.row.items() if k != "sym"})
        self.client = Client(load_config(), journal=self.j)
        self.gw = OrderGateway(self.client, journal=self.j)
        self.feed = LiveFeed(self.client, cfg, self.j)       # 분봉 조회만 쓴다(웹소켓 안 켬)
        try:
            return self._run(started)
        finally:
            self.client.close()

    def _run(self, started: datetime) -> int:
        r = self.row
        # 1) 어제 기준 봉 → 방향
        n = now_kst()
        bars = [b for b in self.feed._minute_bars(n - timedelta(days=10), n) if b.ts and b.ts.date() < n.date()]
        yday = max((b.ts.date() for b in bars), default=None)
        yb = {b.ts.strftime("%H%M"): b for b in bars if yday and b.ts.date() == yday}
        k19, k18, kc = late_keys(yb.keys()) or ("1519", "1518", "1545")   # 평소 15:19·15:18·15:45, 수능일은 1시간 뒤
        r["y_late_keys"] = f"{k19}/{k18}/{kc}"
        y_open, y_close = (yb[k19].open if k19 in yb else None), (yb[kc].close if kc in yb else None)
        side = direction(y_open, y_close)
        r.update(y_day=yday.isoformat() if yday else "", y_open1519=y_open, y_close1545=y_close,
                 y_move=(y_close - y_open) if side else "", side=side)
        self.j.event("direction", "어제 15:19 시가 → 15:45 종가의 반대", y_day=r["y_day"], y_open1519=y_open,
                     y_close1545=y_close, side=side)
        print(f"어제 {r['y_day']}: 15:19 시가 {y_open} → 15:45 종가 {y_close} → 오늘 방향 {side:+d} ({'매수' if side > 0 else '매도' if side < 0 else '쉼'})")
        if side == 0:
            r["outcome"] = "skip:no_direction"
            return 0
        # 거름망: 어제 15:18 등락률(그제 15:45 종가 대비)이 0~3% 일 때만. 3% 이상이면 쉼
        prior = sorted({b.ts.date() for b in bars if yday and b.ts.date() < yday})
        p2_bars = [b for b in bars if prior and b.ts.date() == prior[-1]]
        p2 = max(p2_bars, key=lambda b: b.ts).close if p2_bars else None   # 그제 종가 단일가 = 그제 마지막 봉
        y1518 = yb[k18].close if k18 in yb else None
        ok, r18 = regime_ok(p2, y1518)
        r.update(prev2_day=prior[-1].isoformat() if prior else "", prev2_close1545=p2, y_close1518=y1518,
                 y_r18_pct=round(r18, 3) if r18 is not None else "", regime_ok=ok)
        self.j.event("regime", "어제 15:18 등락률 0~3% 거름망", prev2_close1545=p2, y_close1518=y1518, r18_pct=r18, ok=ok)
        print(f"어제 15:18 등락률 {r18 if r18 is None else round(r18, 2)}% (그제 {r['prev2_day']} 15:45 {p2} → 어제 15:18 {y1518}) → "
              f"{'매매' if ok else '쉼 (3% 이상 또는 자료 없음)'}")
        test_day = r["day"] in mechanism_test_days()
        r["mechanism_test"] = test_day
        if not ok and test_day:
            # 사용자 지시(2026-11-11): 11/12 아침 주문 흐름을 한 번 시험. 거름망은 '쉼'이지만 주문을 낸다. 전략 성과에는 넣지 않는다
            self.j.event("mechanism_test", "거름망은 쉼이지만 시험일이라 주문을 낸다(전략 성과 제외)", day=r["day"])
            print("거름망은 쉼 — 그러나 시험일(test_days.txt)이라 주문 흐름 시험으로 진행 (전략 성과에서 뺄 것)")
        elif not ok:
            r["outcome"] = "skip:regime_3pct" if r18 is not None else "skip:regime_no_data"
            return 0

        # 2) 잔고·미체결: 있으면 손대지 않는다
        pos = self.net_position()
        opens = [o for o in self.gw.open_orders() if o.sym == self.sym and int(o.remaining_qty or 0) > 0]
        r.update(start_position=pos, start_open_orders=len(opens))
        if pos != 0 or opens:
            self.j.event("skip", "시작 때 보유·미체결 있음 → 시험 안 함", position=pos, open_orders=len(opens))
            r["outcome"] = "skip:existing_position"
            return 0
        if self.args.dry:
            q = self.quote()
            r.update(outcome="dry_ok", dry_quote=json.dumps(q, ensure_ascii=False))
            print("[dry] 계획: ", [f"{t:%H:%M:%S} {k}" for t, k in ENTRY_TRIES], "→ 08:45 시가 단일가 →",
                  f"{B14_AT:%H:%M:%S} B14 손해면 청산{'(B14_OFF: 기록만)' if B14_OFF.exists() else ''} →",
                  f"{EXIT_AT:%H:%M:%S} 시장가 청산. 현재가 {q}")
            return 0
        if now_kst() >= at(LATE_START):
            self.alarm(f"늦게 켜짐 {iso(started)} — 시가 단일가 놓침, 진입 안 함")
            r["outcome"] = "late_start"
            return 1
        if killed():
            r["outcome"] = f"skip:kill({killed()})"
            return 0

        # 3) 진입: 장 전 단일가
        order_side = "buy" if side > 0 else "sell"
        entry: dict[str, Any] | None = None
        tries = []
        # 2026-11-13: 08:30:20 주문이 API 로는 '접수'였지만 주문내역에서 "호가접수 개시 전" 거부(모의서버 접수 시작이 날마다
        # 몇 초씩 다름 — 실제 거래소 호가는 08:30:00 부터 있었음). → 접수 뒤 주문내역에 거부가 보이면 5초 뒤 다시 낸다.
        # 첫 시도 08:30:20, 08:34 전은 시장가·그 뒤는 지정가, 마지막 시도 08:44:00 (사용자 지시 2026-11-13 "응, 고쳐").
        first_t, last_t = ENTRY_TRIES[0][0], ENTRY_TRIES[-1][0]
        if now_kst() < at(first_t) and self.wait_until(first_t, watch_kill=True):
            r["outcome"] = f"skip:kill({killed()})"
            return 0
        while True:
            if killed():
                r["outcome"] = f"skip:kill({killed()})"
                self.cleanup()
                return 0
            kind = "market" if now_kst() < at(ENTRY_TRIES[2][0]) else "limit"
            price = limit_price(side, Decimal(str(r["y_close1545"]))) if kind == "limit" else None
            rec = self.send(order_side, kind, price, f"entry_{kind}")
            if rec["status"] == "accepted":
                rej = ""
                for _ in range(6):                    # 접수 직후 주문내역에서 거부 여부 확인(최대 약 3초)
                    _time.sleep(0.5)
                    try:
                        rej = next((x.reject_reason for x in self.history_rows(rec["order_no"]) if x.reject_reason), "")
                    except Exception as exc:  # noqa: BLE001
                        self.j.error("history", msg=f"{type(exc).__name__}: {exc}", action="retry")
                    if rej:
                        break
                rec["reject"] = rej
                if rej:
                    rec["status"] = "rejected_after_ack"
                    print(f"{iso(now_kst())} 접수 뒤 거부: {rej} → 5초 뒤 다시", flush=True)
            tries.append(rec)
            if rec["status"] in ("accepted", "unknown"):
                entry = rec
                break
            if now_kst() >= at(last_t):
                break
            _time.sleep(5.0)
        r["entry_tries"] = json.dumps([{k: x[k] for k in ("sent_local", "ord_type", "rtt_ms", "status", "code", "msg")} for x in tries], ensure_ascii=False)
        if entry is None or entry["status"] != "accepted":
            self.alarm(f"진입 주문 접수 안 됨: {[(x['ord_type'], x['status'], x['code'], x['msg']) for x in tries]}")
            r["outcome"] = "entry_not_accepted" if entry is None else "entry_unknown"
            self.cleanup()
            return 1
        r.update(entry_ord_type=entry["ord_type"], entry_sent_local=entry["sent_local"], entry_rtt_ms=entry["rtt_ms"],
                 entry_order_no=entry["order_no"])
        w = self.watch(entry["order_no"], ENTRY_WATCH_END, OPEN_AUCTION)
        r.update(entry_recv_time=w["recv_time"], entry_exec_time=w["exec_time"], entry_fill=w["fill"],
                 entry_first_seen_local=w["first_seen_local"], entry_reject=w["reject"],
                 paper_fill_before_open=bool(w["exec_time"]) and w["exec_time"][:6] < "084500")
        if w["filled"] < 1:
            self.alarm(f"진입 미체결(08:47) {w}")
            self.cleanup()
            r["outcome"] = "entry_unfilled"
            r.update(self.bars_today())
            return 1

        # 4) B14: 09:05 에 손해면 시장가 청산
        cut_done = self.b14(side)

        # 5) 보유: 09:45:00 까지 (킬 스위치면 바로 청산). 09:44:59 호가는 자른 날에도 적는다(그림자 손익용)
        k = self.wait_until(time(9, 44, 59), watch_kill=True)
        q = self.quote()                           # 청산 직전 호가
        r["quote_before_exit"] = json.dumps(q, ensure_ascii=False)
        # 2026-11-27: 잔고(청산 수량)는 09:44:59 에 미리 읽고 09:45:00 에는 주문만 낸다 — 정각 뒤 조회 0.1초만큼 주문이 늦던 것
        # (C 11/27 15:00 사례, live_1430.PRE_EXIT_AT 설명). 그 1초 사이 잔고를 바꿀 수 있는 건 사람 손뿐 → 09:52 잔고 0 확인이 잡는다.
        try:
            pos = self.net_position()              # 이중 청산 막기: 남은 수량만 낸다
        except Exception as exc:  # noqa: BLE001 — 조회 실패면 기존처럼 1계약 청산
            self.j.error("net_position", msg=f"{type(exc).__name__}: {exc}", action="assume_side")
            pos = side
        r["exit_pos_checked_local"] = iso(now_kst())
        if not k:
            self.wait_until(EXIT_AT)
        if pos == 0:
            r.update(exit_reason="b14_cut" if cut_done else "flat_before_0945", exit_rule="b14_cut" if cut_done else "none")
            if not cut_done:
                self.alarm("09:45 청산 직전 잔고 0 인데 B14 로 자른 기록이 없음 — 확인할 것")
        else:
            if pos != side:
                self.alarm(f"09:45 잔고 {pos} 가 진입 방향 {side} 와 다름 — 남은 수량만 청산")
            exit_side = "sell" if pos > 0 else "buy"
            ex = self.send(exit_side, "market", None, "exit_kill" if k else "exit", qty=abs(pos))
            r.update(exit_reason=f"kill({k})" if k else "0945", exit_rule="kill" if k else "0945",
                     exit_sent_local=ex["sent_local"], exit_rtt_ms=ex["rtt_ms"],
                     exit_order_no=ex["order_no"], exit_status=ex["status"])
            wx = self.watch(ex["order_no"], EXIT_WATCH_END, None) if ex["order_no"] else {"filled": 0}
            if wx.get("filled", 0) < 1:
                pos = self.net_position()
                if pos != 0:
                    self.cleanup()
                    self.wait_until(EXIT_RETRY_AT)
                    pos = self.net_position()
                    if pos != 0:
                        ex2 = self.send("sell" if pos > 0 else "buy", "market", None, "exit_retry", qty=abs(pos))
                        r["exit_rule"] = "retry"
                        wx = self.watch(ex2["order_no"], time(9, 50, 0), None) if ex2["order_no"] else wx
            r.update(exit_recv_time=wx.get("recv_time", ""), exit_exec_time=wx.get("exec_time", ""), exit_fill=wx.get("fill"),
                     exit_first_seen_local=wx.get("first_seen_local", ""))

        # 6) 마무리: 잔고 0 확인, 실제 봉과 비교
        self.wait_until(FINAL_CHECK)
        pos = self.net_position()
        r["final_position"] = pos
        if pos != 0:
            self.alarm(f"09:52 잔고 {pos} — 청산 안 됨. 사람이 확인할 것 (14:55 장 막판 매매기 시작 전)")
        r.update(self.bars_today())
        self.score()
        r["outcome"] = "done" if pos == 0 else "not_flat"
        return 0 if pos == 0 else 2

    def _b14_quote(self) -> dict[str, Any] | None:
        """09:05 판단용 현재가. 검사를 통과하면 Decimal 값 dict, 아니면 None."""
        q = self.quote()
        q["recv_local"] = iso(now_kst())
        self.j.event("b14_quote", "09:05 판단 현재가", **q)
        try:
            bid, ask, last = (Decimal(q[k]) for k in ("bid", "ask", "last"))
        except Exception:  # noqa: BLE001 — 조회 실패·빈 값
            return None
        if not b14_quote_ok(bid, ask, last):
            return None
        return {"sent": q["local"], "recv": q["recv_local"], "bid": bid, "ask": ask, "last": last}

    def _b14_pos_opens(self, *, pre: bool):
        """B14 자를 때 쓸 (잔고, 미체결 목록). pre=True(09:04:59 미리 읽기)는 실패해도 (None, None) — 매일 도는 자리라
        조회 한 번 실패로 09:45 청산까지 멈추면 안 된다. pre=False 는 예전과 같이 예외를 그대로 올린다."""
        try:
            pos = self.net_position()
            opens = [o for o in self.gw.open_orders() if o.sym == self.sym and int(o.remaining_qty or 0) > 0]
            return pos, opens
        except Exception as exc:  # noqa: BLE001
            if not pre:
                raise
            self.j.error("b14_pre_position", msg=f"{type(exc).__name__}: {exc}", action="recheck_at_cut")
            return None, None

    def b14(self, side: int) -> bool:
        """B14 09:05 손절. 잘라서 잔고 0 이 되면 True. 설계: B_dev_execution.md 2절."""
        r = self.row
        r["b14_off"] = B14_OFF.exists()
        ref = None
        for t in B14_REF_TRIES:                      # 기준가 = 실제 시장 08:45 시가(모의 체결가 아님)
            if now_kst() < at(t) and self.wait_until(t, watch_kill=True):
                r["b14_status"] = "kill"
                return False
            ref = self.bars_today().get("0845")
            if ref is not None:
                break
        r["b14_ref0845"] = ref
        if ref is None:
            r["b14_status"] = "no_ref"
            return False
        ref = Decimal(str(ref))
        # 2026-11-27: 자를 때 필요한 잔고·미체결은 09:04:59 에 미리 읽는다 — 09:05 판단 뒤 조회 두 번(0.2초)이 주문 앞에 끼던 것.
        if self.wait_until(B14_PRE_AT, watch_kill=True):
            r["b14_status"] = "kill"
            return False
        pos, opens = self._b14_pos_opens(pre=True)
        r["b14_pos_checked_local"] = iso(now_kst())
        if self.wait_until(B14_AT, watch_kill=True):
            r["b14_status"] = "kill"
            return False
        q = self._b14_quote()
        if q is None:
            self.wait_until(B14_RETRY_QUOTE)
            q = self._b14_quote()
        if q is None:
            r["b14_status"] = "no_quote"
            return False
        move = side * (q["last"] - ref)
        cut = b14_cut(side, q["last"], ref)
        r.update(b14_dec_sent_local=q["sent"], b14_dec_recv_local=q["recv"], b14_dec_last=q["last"], b14_dec_bid=q["bid"],
                 b14_dec_ask=q["ask"], b14_dec_move_pt=move, b14_cut_rt=cut)
        print(f"{iso(now_kst())} B14 판단: 08:45 시가 {ref} → 09:05 {q['last']} (방향 {side:+d}, 움직임 {move:+}) → "
              f"{'자름' if cut else '보유'}", flush=True)
        self.j.event("b14_decision", "09:05 손해면 자름", ref0845=ref, last=q["last"], move=move, cut=cut)
        if not cut:
            r["b14_status"] = "ok"
            return False
        if pos is None:                              # 미리 읽기 실패 → 예전처럼 지금 읽는다
            pos, opens = self._b14_pos_opens(pre=False)
        if pos == 0:
            r["b14_status"] = "flat"
            return False
        if pos != side:
            self.alarm(f"B14: 잔고 {pos} 가 진입 방향 {side} 와 다름 — 자르지 않음")
            r["b14_status"] = "pos_mismatch"
            return False
        if opens:
            self.alarm(f"B14: 미체결 {len(opens)}건 — 자르지 않음")
            r["b14_status"] = "open_orders"
            return False
        if r["b14_off"]:
            r["b14_status"] = "off"
            print("B14_OFF 있음 → 주문 안 냄(그림자만)", flush=True)
            return False
        tries = []
        ex = self.send("sell" if pos > 0 else "buy", "market", None, "b14_cut", qty=abs(pos))
        tries.append(ex)
        w = self.watch(ex["order_no"], B14_WATCH_END, B14_AT) if ex["order_no"] else {"filled": 0}
        if w.get("filled", 0) < 1:
            pos = self.net_position()
            if pos != 0:
                self.cleanup()
                self.wait_until(B14_RESEND_AT)
                pos = self.net_position()
                if pos != 0:
                    ex = self.send("sell" if pos > 0 else "buy", "market", None, "b14_cut_retry", qty=abs(pos))
                    tries.append(ex)
                    w = self.watch(ex["order_no"], B14_GIVE_UP, B14_AT) if ex["order_no"] else w
        r.update(b14_exit_sent_local=tries[0]["sent_local"], b14_exit_rtt_ms=tries[0]["rtt_ms"],
                 b14_exit_order_no=ex["order_no"], b14_exit_status=ex["status"], b14_exit_exec_time=w.get("exec_time", ""),
                 b14_exit_fill=w.get("fill"), b14_exit_tries=len(tries))
        pos = self.net_position()
        if pos != 0:
            self.alarm(f"B14 청산 실패(09:05:30 잔고 {pos}) — 09:45 경로로 넘김")
            r["b14_status"] = "exit_failed"
            return False
        r["b14_status"] = "ok"
        return True

    def net_position(self) -> int:
        total = Decimal(0)
        for p in self.gw.positions():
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

    def score(self) -> None:
        r = self.row
        side = r["side"]
        o845, o945 = r.get("0845"), r.get("0945")
        ef, xf = r.get("entry_fill"), r.get("exit_fill")
        if o845 is not None and o945 is not None:
            r["pnl_bt_pt"] = net_pt(side, o845, o945).quantize(Decimal("0.01"))
        if ef is not None and xf is not None:
            r["pnl_fill_pt"] = net_pt(side, ef, xf, Decimal(0)).quantize(Decimal("0.01"))
        r["entry_slip_ticks"] = adverse_ticks(side, ef, o845)
        r["exit_slip_ticks"] = adverse_ticks(-side, xf, o945)
        # B14 (B_dev_execution.md 4.1). pnl_bt_pt 는 기준선 B 그대로 둔다
        o905 = r.get("0905")
        if o845 is not None and o905 is not None and o945 is not None:
            cut_bt = side * (o905 - o845) <= 0
            r["b14_cut_bt"] = cut_bt
            r["pnl_bt_b14_pt"] = net_pt(side, o845, o905 if cut_bt else o945).quantize(Decimal("0.01"))
            if "b14_cut_rt" in r:
                r["b14_match"] = r["b14_cut_rt"] == cut_bt
        try:
            qx = json.loads(r.get("quote_before_exit") or "{}")
            x45 = Decimal(qx["bid"] if side > 0 else qx["ask"])
        except Exception:  # noqa: BLE001
            x45 = None
        if o845 is not None and x45 is not None:
            base = side * (x45 - o845) - FEE * (o845 + x45)
            r["pnl_shadow_base_pt"] = base.quantize(Decimal("0.01"))
            if r.get("b14_cut_rt"):
                x05 = r["b14_dec_bid"] if side > 0 else r["b14_dec_ask"]
                r["pnl_shadow_b14_pt"] = (side * (x05 - o845) - FEE * (o845 + x05)).quantize(Decimal("0.01"))
            else:
                r["pnl_shadow_b14_pt"] = r["pnl_shadow_base_pt"]
        if r.get("b14_cut_rt") and o905 is not None:
            r["b14_book_slip_ticks"] = ((o905 - r["b14_dec_bid"]) if side > 0 else (r["b14_dec_ask"] - o905)) / TICK
            r["exit_slip0905_ticks"] = adverse_ticks(-side, r.get("b14_exit_fill"), o905)

    def save(self) -> None:
        path = HERE / ("runs_dry.csv" if self.args.dry else "runs.csv")
        row = {k: ("" if v is None else str(v)) for k, v in self.row.items()}
        old: list[dict[str, str]] = []
        if path.exists():
            with path.open(encoding="utf-8", newline="") as f:
                old = list(csv.DictReader(f))
        cols: list[str] = []
        for d in old + [row]:
            cols += [c for c in d if c not in cols]
        with path.open("w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=cols)
            w.writeheader()
            for d in old + [row]:
                w.writerow(d)
        if self.j is not None:
            self.j.event("summary", "요약", **{k: v for k, v in row.items() if k != "sym"})
        print("요약:", json.dumps(row, ensure_ascii=False))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="아침 되돌림 모의계좌 시험")
    ap.add_argument("--dry", action="store_true", help="주문 없이 계획·방향·잔고·조회만")
    ap.add_argument("--confirm-orders", action="store_true", help="모의계좌에 실제 주문을 낸다")
    args = ap.parse_args(argv)
    if not args.dry and not args.confirm_orders:
        print("모의계좌 주문을 내려면 --confirm-orders, 확인만 하려면 --dry", file=sys.stderr)
        return 2
    p = Probe(args)
    rc = 1
    try:
        rc = p.run()
    except Exception as exc:  # noqa: BLE001
        p.row["outcome"] = f"error:{type(exc).__name__}: {exc}"
        if p.j is not None:
            p.alarm(f"예외로 멈춤 {type(exc).__name__}: {exc} — 잔고 확인할 것")
        raise
    finally:
        p.save()
    return rc


if __name__ == "__main__":
    sys.exit(main())
