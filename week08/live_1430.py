"""14:30 큰 날 매매 모의계좌 자동 기록 (코스닥150 선물 근월물 1계약). 2026-11-12 사용자 지시.

규칙 (regime1430.py 의 S+(X3.0, E1500) 중 큰 날 조각, 가설 장부 kq_alpha/ledger.md C)
  14:29 봉 종가 ÷ 전 거래일 15:45 종가 − 1 = r29. |r29| ≥ 3% 면 14:30:00 에 r29 방향 시장가 진입 → 15:00:00 시장가 청산.
  15:19 장 막판 규칙(kq150 매매기)은 따로 그대로 돈다(15:00 청산 뒤라 안 겹침. 매매기는 판단 직전 잔고를 다시 읽는다).
  백테스트(1분봉, 수수료 + 1틱 뒤): 2022~26 147회 +2.23pt (t 2.6), 2026-10-02 ~ 11-11 13회 +45.0pt.
실행: cron 평일 14:20 (scripts/cloud/run_job.sh kq150_big1430). 시각은 스크립트가 시계로 잰다.
  14:29:58 현재가 조회로 판단(백테스트는 14:29 봉 종가 — 차이를 기록), 14:30:00 진입, 14:59:59 청산 수량(잔고) 확인,
  15:00:00 청산 주문만, 15:00:20 잔고 0 확인(아니면 경보).
  시작 때 보유·미체결이 있거나 킬 스위치면 안 함. 1계약 고정, 모의(paper) 전용.
  10pt 손절(2026-11-23 사용자 "C도 10pt 손절 켜기", 근거 research/desks/kq150/risk_w06/결과_20261123.md):
    진입 체결가에서 10pt 불리하게 현재가(1초마다 REST, 호가 검사 통과한 last)가 닿으면 바로 시장가 청산, 15:00 주문은 안 냄.
    백테스트(1분봉 고저, 손절선 −1틱 체결) 137건 거래당 +2.18 → +1.74pt, 최대 낙폭 −81.8 → −57.3pt. 끄기: 이 폴더 STOP10_OFF 파일(판단·기록만).
    pnl_bt_pt 는 손절 없는 기준선 그대로, 손절 판은 pnl_bt_stop_pt.
기록: 이 폴더 runs.csv (날마다 한 줄 — 매매 안 한 날도 r29 와 함께), logs/big1430-<날짜>.jsonl
  2026-10-02 ~ 11-11 은 1분봉으로 채운 줄(source=backfill_1m). 그 뒤는 모의계좌(source=paper) + 같은 날 1분봉 손익(pnl_bt_pt).
  모의계좌는 연속매매에서는 시장가를 그 자리에서 체결한다(단일가 문제 없음). 손익 비교는 pnl_bt_pt(봉 시가 기준)와 pnl_fill_pt(체결가) 둘 다.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import time, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
# 7주차 제출본: 모든 파일이 이 폴더 하나에 있다(원본은 서버 research/desks/kq150/regime1430/).
ROOT = HERE
sys.path.insert(0, str(HERE))
import open_probe as op  # noqa: E402  (시계·주문·주문내역 확인 도우미를 그대로 쓴다)

THRESH = Decimal("3")
CRON_SCHEDULED = time(14, 20)
DECIDE_AT = time(14, 29, 58)
ENTRY_AT = time(14, 30, 0)
EXIT_AT = time(15, 0, 0)
# 2026-11-27 사용자 "왜 3시에 청산잔고를 조회하지": 11/27 15:00:00.000 잔고 조회(0.10초) 뒤에야 청산 주문이 나가
# 15:00:00.101 송신 → 정각 몰림에 1호가가 내려가 5틱 손해. 청산 수량은 손절 감시가 끝나는 14:59:59 에 미리 읽고
# 15:00:00 에는 주문만 낸다(그 1초 사이 잔고를 바꿀 수 있는 건 사람 손뿐 — 15:00:20 잔고 0 확인이 그대로 잡는다).
PRE_EXIT_AT = time(14, 59, 59)
FLAT_CHECK = time(15, 0, 20)
BARS_AT = time(15, 1, 30)
STOP_PT = Decimal("10")
STOP_POLL_S = 1.0
STOP_OFF = HERE / "STOP10_OFF"


def stop_hit(side: int, entry: Decimal, last: Decimal, stop_pt: Decimal = STOP_PT) -> bool:
    """진입가 대비 불리한 움직임이 stop_pt 이상이면 True."""
    return side * (entry - last) >= stop_pt


def bt_stop_exit(side: int, entry: Decimal, bars: list[tuple[Decimal, Decimal, Decimal]], stop_pt: Decimal = STOP_PT):
    """백테스트 손절(a_c_risk.py 와 같음): 14:30~14:59 봉 (시가, 고가, 저가) 순서로 불리 폭 ≥ stop_pt 면
    손절선(봉 시가가 이미 넘었으면 시가)에서 청산. 안 닿으면 None."""
    for o, h, l in bars:
        adverse = (entry - l) if side > 0 else (h - entry)
        if adverse >= stop_pt:
            sp = entry - side * stop_pt
            return o if side * (o - sp) < 0 else sp
    return None


def risk_verdict(risk_cfg: dict[str, Any], side: int, qty: int, position: int, realized_won: Decimal | None,
                 multiplier: Decimal, killed: str = ""):
    """진입 전 위험 검사(15:19 전략의 Trader 와 같은 RiskManager 규칙): 최대 보유 수량, 일일 손실 한도, 남은 한도 < 1회 손절 금액이면 금지.
    realized_won 이 None(조회 실패)이면 한도를 확인할 수 없어 막는다. 반환은 nhapi.risk.Decision."""
    from nhapi.risk import Decision, KillSwitch, RiskLimits, RiskManager
    if realized_won is None:
        return Decision(False, "오늘 실현손익을 조회하지 못해 일일 손실 한도를 확인할 수 없음")
    kill = KillSwitch()
    if killed:
        kill.trigger(killed)
    rm = RiskManager(RiskLimits.from_dict(risk_cfg), kill)
    return rm.can_enter("buy" if side > 0 else "sell", qty, position=position, realized_pnl=realized_won,
                        one_stop_loss=STOP_PT * multiplier * qty)


def decide(prev_close: Decimal | None, price: Decimal | None) -> tuple[int, Decimal | None]:
    """r29 (%) 와 방향. |r| ≥ 3% 면 ±1, 아니면 0."""
    if prev_close is None or price is None or prev_close <= 0:
        return 0, None
    r = (price / prev_close - 1) * 100
    if abs(r) < THRESH:
        return 0, r
    return (1 if r > 0 else -1), r


class Big1430(op.Probe):
    def alarm(self, text: str) -> None:
        line = f"{op.now_kst():%Y-%m-%d %H:%M:%S} [14:30 큰 날 매매] {text}"
        (op.LIVE / "logs").mkdir(exist_ok=True)
        with (op.LIVE / "logs" / f"ALERTS-{op.now_kst():%Y%m%d}.txt").open("a", encoding="utf-8") as f:
            f.write(line + "\n")
        if self.j is not None:
            self.j.error("alarm", msg=text, action="person")
        print(line, flush=True)

    def save(self) -> None:
        path = HERE / ("runs_dry.csv" if self.args.dry else "runs.csv")
        row = {k: ("" if v is None else str(v)) for k, v in self.row.items()}
        old: list[dict[str, str]] = []
        if path.exists():
            with path.open(encoding="utf-8", newline="") as f:
                old = [r for r in csv.DictReader(f) if r.get("day") != row.get("day") or r.get("source") != row.get("source")]
        cols: list[str] = []
        for d in old + [row]:
            cols += [c for c in d if c not in cols]
        with path.open("w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=cols)
            w.writeheader()
            w.writerows(sorted(old + [row], key=lambda r: (r.get("day", ""), r.get("source", ""))))
        if self.j is not None:
            self.j.event("summary", "요약", **{k: v for k, v in row.items() if k != "sym"})
        print("요약:", json.dumps(row, ensure_ascii=False))

    def bars(self) -> dict[str, Any]:
        n = op.now_kst()
        out: dict[str, Any] = {}
        path = []
        try:
            for b in self.feed._minute_bars(n, n):
                if b.ts and b.ts.date() == n.date():
                    k = b.ts.strftime("%H%M")
                    if k == "1429":
                        out["c1429"] = b.close
                    elif k in ("1430", "1500"):
                        out[f"o{k}"] = b.open
                    if "1430" <= k <= "1459":
                        path.append((k, b.open, b.high, b.low))
            self._path = [x[1:] for x in sorted(path)]
        except Exception as exc:  # noqa: BLE001
            self.j.error("bars", msg=f"{type(exc).__name__}: {exc}", action="skip")
        return out

    def run(self) -> int:
        from nhapi import Client, Journal, load_config
        from nhapi.instruments import MasterStore
        from nhapi.orders import OrderGateway
        from contract import plan_day
        from live import LiveFeed
        from run import load_strategy
        from dataclasses import replace

        started = op.now_kst()
        day = started.strftime("%Y%m%d")
        self.row.update(day=day, source="dry" if self.args.dry else "paper", started_local=op.iso(started),
                        cron_delay_s=round((started - op.at(CRON_SCHEDULED)).total_seconds(), 1) if not self.args.dry else "")
        store = MasterStore(op.LIVE / ".nhapi_cache")
        store.download()
        plan = plan_day(store.load(), started.date())
        self.row.update(plan=plan.reason, sym=plan.front or "")
        if not plan.trade:
            self.row["outcome"] = f"skip:{plan.reason}"
            return 0
        self.sym = plan.front
        cfg = replace(load_strategy(op.LIVE / "strategy.json"), sym=self.sym)
        self.cfg = cfg
        (HERE / "logs").mkdir(exist_ok=True)
        self.j = Journal(HERE / "logs" / f"big1430-{day}{'-dry' if self.args.dry else ''}.jsonl", f"big1430-{day}", mode="smoke", sym=self.sym)
        self.j.event("start", "시작", **{k: v for k, v in self.row.items() if k != "sym"})
        self.client = Client(load_config(), journal=self.j)
        self.gw = OrderGateway(self.client, journal=self.j)
        self.feed = LiveFeed(self.client, cfg, self.j)
        try:
            return self._run()
        finally:
            self.client.close()

    def _run(self) -> int:
        r = self.row
        pc = self.feed.prev_close()                       # 전 거래일 15:45 봉 종가 (매매기와 같은 정의)
        r["prev_close"] = pc
        if self.args.dry:
            q = self.quote()
            side, r29 = decide(pc, Decimal(q["last"]) if q.get("last") not in (None, "None", "") else None)
            r.update(outcome="dry_ok", dry_quote=json.dumps(q, ensure_ascii=False), r_now_pct=round(r29, 3) if r29 is not None else "")
            print(f"[dry] 전일 종가 {pc}, 지금 {q} → r {r29}, 방향 {side}. 실제 판단은 {DECIDE_AT}")
            return 0
        if op.now_kst() >= op.at(ENTRY_AT):
            self.alarm(f"늦게 켜짐 {r['started_local']} — 14:30 진입 시각 지남, 안 함")
            r["outcome"] = "late_start"
            return 1
        from daily_pnl import make_realized_fn
        from nhapi.timeutil import yyyymmdd
        try:                                              # 일일 손실 한도용 오늘 실현손익: 판단 전에 미리 읽는다(실패하면 None → 진입 거부)
            realized: Decimal | None = make_realized_fn(self.gw, self.sym, self.cfg.multiplier, today=lambda: yyyymmdd(op.now_kst()))()
        except Exception as exc:  # noqa: BLE001
            self.j.error("realized_pnl_query", msg=f"{type(exc).__name__}: {exc}", action="skip_entry")
            realized = None
        if self.wait_until(DECIDE_AT, watch_kill=True):
            r["outcome"] = f"skip:kill({op.killed()})"
            return 0
        q = self.quote()
        price = Decimal(q["last"]) if q.get("last") not in (None, "None", "") else None
        side, r29 = decide(pc, price)
        r.update(decide_quote=json.dumps(q, ensure_ascii=False), r29_live_pct=round(r29, 3) if r29 is not None else "", side=side)
        self.j.event("decide", "14:29:58 판단", prev_close=pc, price=price, r29=r29, side=side)
        print(f"14:29:58 전일 종가 {pc}, 현재가 {price} → r {r29}% → {'매수' if side > 0 else '매도' if side < 0 else '쉼'}", flush=True)
        if side == 0:
            r["outcome"] = "skip:below_3pct" if r29 is not None else "skip:no_price"
            self.wait_until(BARS_AT)
            r.update(self.bars())
            self.score(side)
            return 0
        pos = self.net_position()
        opens = [o for o in self.gw.open_orders() if o.sym == self.sym and int(o.remaining_qty or 0) > 0]
        if pos != 0 or opens or op.killed():
            r["outcome"] = "skip:existing_position" if (pos or opens) else f"skip:kill({op.killed()})"
            return 0
        # 일일 손실 한도·최대 보유 수량(15:19 전략과 같은 RiskManager 규칙). 오늘 실현손익은 NH 체결내역에서 읽는다.
        # (실현손익은 시작 직후 14:20 대에 미리 읽어 둔다 — 14:29:58~14:30:00 사이에 조회를 더 끼우면 진입이 늦어진다)
        verdict = risk_verdict(self.cfg.risk, side, 1, pos, realized, self.cfg.multiplier, op.killed())
        r.update(realized_pnl_won=realized, risk_allowed=verdict.allowed)
        self.j.event("risk_check", "진입 전 위험 검사", allowed=verdict.allowed, reason=verdict.reason, realized_pnl_won=realized)
        if not verdict.allowed:
            self.alarm(f"위험 검사로 진입 안 함: {verdict.reason}")
            r["outcome"] = "skip:risk"
            return 0
        self.wait_until(ENTRY_AT)
        order_side = "buy" if side > 0 else "sell"
        ent = self.send(order_side, "market", None, "entry")
        r.update(entry_sent_local=ent["sent_local"], entry_rtt_ms=ent["rtt_ms"], entry_status=ent["status"])
        we = self.watch(ent["order_no"], time(14, 30, 30), time(14, 30, 0)) if ent["order_no"] else {"filled": 0}
        r.update(entry_fill=we.get("fill"), entry_exec_time=we.get("exec_time", ""), entry_recv_time=we.get("recv_time", ""))
        if we.get("filled", 0) < 1:
            pos = self.net_position()
            if pos == 0:
                self.cleanup()
                self.alarm(f"14:30 진입 체결 안 됨 {ent['status']} {ent['code']} {ent['msg']}")
                r["outcome"] = "entry_unfilled"
                return 1
        ref = we.get("fill") if we.get("fill") is not None else price
        stopped = self.watch_stop(side, Decimal(str(ref)))
        k = self.wait_until(PRE_EXIT_AT, watch_kill=True)
        try:
            pos = self.net_position()                     # 이중 청산 막기: 남은 수량만 — 정각 1초 전에 미리(PRE_EXIT_AT 설명)
        except Exception as exc:  # noqa: BLE001
            self.j.error("net_position", msg=f"{type(exc).__name__}: {exc}", action="assume_side")
            pos = side
        r["exit_pos_checked_local"] = op.iso(op.now_kst())
        self.j.event("exit_position", "15:00 청산 수량 미리 확인", position=pos, local=r["exit_pos_checked_local"])
        if not k and pos != 0:
            k = self.wait_until(EXIT_AT, watch_kill=True)
        if pos == 0:
            r.update(exit_reason="stop10" if stopped else "flat_before_1500")
            if not stopped:
                self.alarm("15:00 청산 직전 잔고 0 인데 손절 기록 없음 — 확인할 것")
        else:
            if pos != side:
                self.alarm(f"15:00 잔고 {pos} 가 진입 방향 {side} 와 다름 — 남은 수량만 청산")
            ex = self.send("sell" if pos > 0 else "buy", "market", None, "exit_kill" if k else "exit", qty=abs(pos))
            r.update(exit_reason=f"kill({k})" if k else "1500", exit_sent_local=ex["sent_local"], exit_rtt_ms=ex["rtt_ms"], exit_status=ex["status"])
            wx = self.watch(ex["order_no"], time(15, 0, 15), time(15, 0, 0)) if ex["order_no"] else {"filled": 0}
            r.update(exit_fill=wx.get("fill"), exit_exec_time=wx.get("exec_time", ""))
        self.wait_until(FLAT_CHECK)
        pos = self.net_position()
        r["final_position"] = pos
        if pos != 0:
            self.cleanup()
            self.alarm(f"15:00:20 잔고 {pos} — 큰 날 매매 청산 안 됨. 15:19 매매기 판단 전에 사람이 확인할 것")
        self.wait_until(BARS_AT)
        r.update(self.bars())
        self.score(side)
        r["outcome"] = "done" if pos == 0 else "not_flat"
        return 0 if pos == 0 else 2

    def watch_stop(self, side: int, entry: Decimal) -> bool:
        """14:30 체결 뒤 15:00 전까지 1초마다 현재가 → 진입가에서 10pt 불리하면 시장가 청산. 잘라서 잔고 0 이면 True."""
        r = self.row
        off = STOP_OFF.exists()
        r.update(stop_pt=STOP_PT, stop_ref=entry, stop_level=entry - side * STOP_PT, stop_off=off)
        n_q = n_bad = 0
        worst = Decimal(0)
        end = op.at(PRE_EXIT_AT)
        while op.now_kst() < end:
            if op.killed():
                r.update(stop_status="kill", stop_quotes=n_q, stop_bad_quotes=n_bad, stop_worst_pt=worst)
                return False
            t0 = op.now_kst()
            q = self.quote()
            n_q += 1
            try:
                bid, ask, last = (Decimal(q[k]) for k in ("bid", "ask", "last"))
                ok = op.b14_quote_ok(bid, ask, last)
            except Exception:  # noqa: BLE001 — 조회 실패·빈 값
                ok = False
            if not ok:
                n_bad += 1
            else:
                worst = max(worst, side * (entry - last))
                if stop_hit(side, entry, last):
                    r.update(stop_hit_local=q.get("local", ""), stop_hit_last=last, stop_hit_bid=bid, stop_hit_ask=ask,
                             stop_quotes=n_q, stop_bad_quotes=n_bad, stop_worst_pt=worst)
                    self.j.event("stop10", "10pt 손절선 닿음", entry=entry, last=last, bid=bid, ask=ask, off=off)
                    print(f"{op.iso(op.now_kst())} 10pt 손절: 진입 {entry} → 현재 {last} (방향 {side:+d})", flush=True)
                    if off:
                        r["stop_status"] = "off_hit"
                        print("STOP10_OFF 있음 → 주문 안 냄(기록만)", flush=True)
                        return False
                    return self._stop_exit(side)
            now = op.now_kst()                            # 마지막 대기는 end 에서 끊는다(15:00 청산 수량 확인이 늦지 않게)
            op._time.sleep(max(0.0, min(STOP_POLL_S - (now - t0).total_seconds(), (end - now).total_seconds())))
        r.update(stop_status="not_hit", stop_quotes=n_q, stop_bad_quotes=n_bad, stop_worst_pt=worst)
        return False

    def _stop_exit(self, side: int) -> bool:
        r = self.row
        pos = self.net_position()
        if pos == 0:
            r["stop_status"] = "flat"
            return False
        tries = []
        ex = self.send("sell" if pos > 0 else "buy", "market", None, "stop10", qty=abs(pos))
        tries.append(ex)
        t_fast = op.now_kst().time()
        w = self.watch(ex["order_no"], (op.now_kst() + timedelta(seconds=10)).time(), t_fast) if ex["order_no"] else {"filled": 0}
        if w.get("filled", 0) < 1:
            pos = self.net_position()
            if pos != 0:
                self.cleanup()
                op._time.sleep(5.0)
                pos = self.net_position()
                if pos != 0:
                    ex = self.send("sell" if pos > 0 else "buy", "market", None, "stop10_retry", qty=abs(pos))
                    tries.append(ex)
                    w = self.watch(ex["order_no"], (op.now_kst() + timedelta(seconds=15)).time(), t_fast) if ex["order_no"] else w
        r.update(stop_exit_sent_local=tries[0]["sent_local"], stop_exit_rtt_ms=tries[0]["rtt_ms"], stop_exit_order_no=ex["order_no"],
                 stop_exit_status=ex["status"], stop_exit_fill=w.get("fill"), stop_exit_exec_time=w.get("exec_time", ""),
                 stop_exit_tries=len(tries))
        if w.get("fill") is not None:
            r["exit_fill"], r["exit_exec_time"] = w.get("fill"), w.get("exec_time", "")
        pos = self.net_position()
        if pos != 0:
            self.alarm(f"10pt 손절 청산 실패(잔고 {pos}) — 15:00 경로로 넘김")
            r["stop_status"] = "exit_failed"
            return False
        r["stop_status"] = "stopped"
        return True

    def score(self, side: int) -> None:
        r = self.row
        pc, c29, o30, o15 = r.get("prev_close"), r.get("c1429"), r.get("o1430"), r.get("o1500")
        if pc and c29:
            bside, r29b = decide(pc, c29)
            r.update(r29_bar_pct=round(r29b, 3), bt_side=bside, decision_matches_bar=(bside == side))
            if bside and o30 is not None and o15 is not None:
                r["pnl_bt_pt"] = op.net_pt(bside, o30, o15).quantize(Decimal("0.01"))      # 기준선(손절 없음)
                sp = bt_stop_exit(bside, o30, getattr(self, "_path", []))
                r["stop_bt_hit"] = sp is not None
                r["pnl_bt_stop_pt"] = (op.net_pt(bside, o30, sp, Decimal("0.2")) if sp is not None
                                       else op.net_pt(bside, o30, o15)).quantize(Decimal("0.01"))
                if "stop_status" in r:
                    r["stop_match"] = (r["stop_status"] in ("stopped", "off_hit", "exit_failed")) == (sp is not None)
        ef, xf = r.get("entry_fill"), r.get("exit_fill")
        if side and ef is not None and xf is not None:
            r["pnl_fill_pt"] = op.net_pt(side, ef, xf, Decimal(0)).quantize(Decimal("0.01"))
            r["pnl_fill_team_pt"] = op.net_pt(side, ef, xf).quantize(Decimal("0.01"))
            r["entry_slip_ticks"] = op.adverse_ticks(side, ef, o30)
            r["exit_slip_ticks"] = op.adverse_ticks(-side, xf, o15)


def backfill(start: str = "20261002") -> None:
    """1분봉으로 start ~ 어제 줄 채우기 (source=backfill_1m). regime1430.py 와 같은 정의."""
    import pandas as pd
    sys.path.insert(0, str(HERE))
    from regime1430 import panel
    p = panel()
    p = p[p.day >= start]
    path = HERE / "runs.csv"
    old = list(csv.DictReader(path.open(encoding="utf-8", newline=""))) if path.exists() else []
    keep = [r for r in old if r.get("source") != "backfill_1m"]
    new = []
    for _, x in p.iterrows():
        side, r29 = decide(Decimal(str(x.pc)), Decimal(str(x.c1429)))
        row = dict(day=x.day, source="backfill_1m", prev_close=x.pc, c1429=x.c1429, o1430=x.o1430, o1500=x.o1500,
                   r29_bar_pct=round(float(r29), 3), bt_side=side, outcome="trade" if side else "skip:below_3pct")
        if side:
            row["pnl_bt_pt"] = round(float(op.net_pt(side, Decimal(str(x.o1430)), Decimal(str(x.o1500)))), 2)
        new.append({k: str(v) for k, v in row.items()})
    rows = sorted(keep + new, key=lambda r: (r["day"], r.get("source", "")))
    cols: list[str] = []
    for d in rows:
        cols += [c for c in d if c not in cols]
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(rows)
    t = [float(r["pnl_bt_pt"]) for r in new if r.get("pnl_bt_pt")]
    print(f"채움 {len(new)}일, 매매 {len(t)}번, 합 {sum(t):+.1f}pt")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="14:30 큰 날 매매 모의계좌")
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--confirm-orders", action="store_true")
    ap.add_argument("--backfill", metavar="YYYYMMDD", help="1분봉으로 그날부터 어제까지 runs.csv 채우기(주문 없음)")
    args = ap.parse_args(argv)
    if args.backfill:
        backfill(args.backfill)
        return 0
    if not args.dry and not args.confirm_orders:
        print("모의계좌 주문을 내려면 --confirm-orders, 확인만 하려면 --dry", file=sys.stderr)
        return 2
    p = Big1430(args)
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
