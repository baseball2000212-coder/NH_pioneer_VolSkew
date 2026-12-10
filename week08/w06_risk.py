"""6주차 매매기 ↔ 위험 규칙 연결부. 계산식 자체는 research/desks/kq150/risk_w06/a20_risk.py(순수 함수, 백테스트와 같은 코드).

여기서 하는 일
  - 값 파일(a20_params.json)·상태 파일(state/w06_a20_state.json: 최근 거래 손익·CUSUM 누적값·정지 여부) 읽고 쓰기
  - 15:18:40 오늘 분봉 받기(REST, 300봉씩 두 번)
  - 오늘 계약 수·손절폭 정하기 = a20_risk 계산 + 상태(CUSUM 정지·손실 한도 축소) + 상한
  - 거래 뒤 상태 갱신(15:45 종가 기준 계약당 손익) · results/w06_runs.csv 한 줄
상태 파일이 없으면 빈 상태로 시작한다. 깨졌으면 매매 정지(halted=True)로 읽는다.
a20_risk 모듈·값 파일·σ̂ 중 하나라도 없으면 진입하지 않는다(0계약, fallback 기록). 고장 나면 크게가 아니라 안 하게.
(2026-11-26 부터 run_w06 는 이 파일을 쓰지 않는다. 다시 쓸 때를 위해 안전하게 둔다.)
"""
from __future__ import annotations

import json
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

# a20_risk 모듈은 제출본에 없다. 이 파일은 2026-11-26 부터 쓰지 않아 ar=None(진입 안 함)으로 둔다.
try:
    import a20_risk as ar   # research/desks/kq150/risk_w06 (run_w06 가 경로를 넣는다)
except Exception:  # noqa: BLE001
    ar = None

FEE = Decimal("0.000098")


def load_params(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"_missing": str(path)}
    return json.loads(path.read_text(encoding="utf-8"))


def load_state(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"trades": [], "cusum": 0.0, "halted": False, "created": "new"}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        return {"trades": [], "cusum": 0.0, "halted": True, "created": f"broken_state_halted:{type(exc).__name__}"}


def save_state(path: Path, state: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    tmp.replace(path)


def state_view(state: dict[str, Any], params: dict[str, Any]) -> dict[str, Any]:
    tr = state.get("trades", [])
    return {"n_trades": len(tr), "cusum": state.get("cusum"), "halted": state.get("halted"),
            "last": tr[-1] if tr else None, "params_ok": "_missing" not in params and ar is not None}


def fetch_today_bars(feed) -> list[dict[str, Any]]:
    """오늘 1분봉(08:45~지금) — 차트 조회가 300봉까지라 앞·뒤 두 번. [{'hm': 'HHMM', 'o','h','l','c','v'}]."""
    now = feed.clock()
    out: dict[str, dict[str, Any]] = {}
    for b in feed._minute_bars(now, now):
        if b.ts and b.ts.date() == now.date():
            out[b.ts.strftime("%H%M")] = {"o": b.open, "h": b.high, "l": b.low, "c": b.close, "v": b.volume}
    if out and min(out) > "0846":
        payload = {
            "sym": feed.cfg.sym, "inq_strt_dt": now.strftime("%Y%m%d"), "inq_ed_dt": now.strftime("%Y%m%d"),
            "strt_tm": "084500", "ed_tm": f"{min(out)}00", "dcnt": "1", "nght_tp": "1", "cidx_yn": "0",
            "fut_cidx_exp_mod": "0", "nxt_key": "99999999", "req_qty": "300",
        }
        try:
            from nhapi.parsers import parse_bars
            for b in parse_bars(feed.client.query("domestic_chart-minute", payload).body):
                if b.ts and b.ts.date() == now.date():
                    out.setdefault(b.ts.strftime("%H%M"), {"o": b.open, "h": b.high, "l": b.low, "c": b.close, "v": b.volume})
        except Exception:  # noqa: BLE001 — 앞쪽 봉이 없으면 a20_risk 가 있는 봉으로만 계산
            pass
    # 아직 안 끝난 지금 분 봉은 뺀다
    cur = now.strftime("%H%M")
    return [dict(hm=k, **v) for k, v in sorted(out.items()) if k < cur]


def recent_pnl_won(state: dict[str, Any], today: str, days: int = 5) -> list[float]:
    """오늘 전 최근 days 거래일의 실현 손익(원). 거래 기록 기준(거래 없는 날은 빠짐 = 0 과 같음)."""
    rows = [r for r in state.get("trades", []) if r.get("day") and r["day"] < today and not r.get("drill")]
    return [float(r.get("pnl_won") or 0.0) for r in rows[-days:]]


def size_and_stop(params: dict[str, Any], state: dict[str, Any], today_bars, values: dict[str, Any], side: str, *,
                  cap: int, fallback_stop: Decimal, drill: bool, today: str = "") -> tuple[int, Decimal, str, dict[str, Any]]:
    """(계약 수, 손절폭 pt, 손절 방식, 근거). 계산은 a20_risk.entry_plan(백테스트와 같은 코드).
    a20_risk·값 파일·σ̂ 중 하나라도 없으면 0계약(진입 안 함)이고 info['fallback'] 에 이유를 남긴다."""
    info: dict[str, Any] = {"cap": cap}
    if ar is None or "_missing" in params:
        info["fallback"] = "no_module" if ar is None else "no_params"
        return 0, fallback_stop, "all", info
    bars = [(b["hm"], float(b["c"])) for b in (today_bars or []) if b.get("c") is not None]
    recent = [] if drill else recent_pnl_won(state, today)
    halted = bool(state.get("halted")) and not drill
    plan = ar.entry_plan(params, bars, recent, halted)
    sig = plan["sigma"]
    info.update(sigma_hat=sig, n0=plan["n0"], recent5_won=sum(recent) if recent else 0.0, cusum_S=state.get("cusum", 0.0),
                halted=halted, bars_used=len(bars), plan_reason=plan["reason"])
    if sig is None:
        info["fallback"] = "no_sigma"
        return 0, fallback_stop, "all", info
    st = params["stop"]
    k = float(st["k_sigma"])
    dist = Decimal(str(ar.stop_price(1, 0.0, sig, k))).copy_abs()          # = ceil_tick(k·σ̂)
    info.update(stop_k=k, stop_dist_pt=str(dist))
    return min(int(plan["n"]), cap), dist, st.get("mode", "all"), info


def pnl_per_contract(trader, close_1545: Decimal | None) -> tuple[float | None, list]:
    """20계약(들어간 수량) 기준 비용으로 계약당 순손익(pt). 손절 다리는 실제 체결가, 나머지는 15:45 종가(모의 즉시 체결 보정)."""
    if ar is None or trader.entry_price is None or not trader.qty_entered:
        return None, []
    side = 1 if trader.side == "buy" else -1
    n = trader.qty_entered
    sq, spx = getattr(trader, "stop_leg", (0, None))
    legs = []
    if sq and spx is not None:
        legs.append((sq, float(spx), sq))
    rest = n - (sq or 0)
    exit_reason = (trader.result or {}).get("exit_reason")
    if rest > 0:
        if exit_reason in ("scheduled", "stop_half") and close_1545 is not None:
            legs.append((rest, None, 0))
        else:                                  # 킬·시세 끊김·전부 손절 = 실제 체결가
            px = (trader.result or {}).get("exit_avg") or None
            legs.append((rest, float(px) if px else None, rest))
    if close_1545 is None and any(px is None for _, px, _ in legs):
        return None, legs
    tot = ar.trade_pnl_pt(side, float(trader.entry_price), float(close_1545 or 0), legs, n)
    return tot / n, legs


def update_state(state: dict[str, Any], params: dict[str, Any], trader, close_1545: Decimal | None) -> dict[str, Any]:
    """거래 하나를 상태에 더하고 CUSUM 한 걸음. x = 계약당 순손익 / σ̂ (결과_risk.md 4절)."""
    ppc, legs = pnl_per_contract(trader, close_1545)
    sig = trader.plan.info.get("sigma_hat") if trader.plan else None
    row = {"day": trader.clock().strftime("%Y%m%d"), "qty": trader.qty_entered, "pnl_pt_per_contract": ppc,
           "pnl_won": (ppc * trader.qty_entered * 10000) if ppc is not None else None, "sigma_hat": sig,
           "exit": (trader.result or {}).get("exit_reason"), "legs": legs}
    state.setdefault("trades", []).append(row)
    if ar is not None and "_missing" not in params and sig and ppc is not None:
        c = params["cusum"]
        S, halted, alarm = ar.cusum_step(float(state.get("cusum") or 0.0), bool(state.get("halted")), ar.x_value(ppc, sig),
                                         c["mu0"], c["h"], c.get("mu1", 0.0))
        state["cusum"], state["halted"] = S, halted
        row.update(x=ar.x_value(ppc, sig), cusum=S, halted=halted, cusum_alarm=alarm)
    return row


def result_row(run_id, mode, drill, trader, result, shadow, state, params) -> dict[str, Any]:
    t = trader
    ch = getattr(t, "children", []) if t else []
    slips = [float(c["slip_ticks"]) for c in ch if c.get("slip_ticks") is not None]
    return {
        "run_id": run_id, "mode": mode, "drill": drill, "outcome": result.get("outcome"), "reason": result.get("reason"),
        "side": getattr(t, "side", None), "planned_qty": t.plan.qty if (t and t.plan) else None,
        "filled_qty": getattr(t, "qty_entered", None), "children": len(ch),
        "slip_ticks_avg": round(sum(slips) / len(slips), 2) if slips else None,
        "entry_vwap": str(getattr(t, "entry_price", "") or ""), "exit_reason": result.get("exit_reason"),
        "gross_pt": result.get("gross_pt"), "pnl_pt_per_contract_1545": (shadow or {}).get("pnl_pt_per_contract"),
        "pnl_won_1545": (shadow or {}).get("pnl_won"), "stop_leg_qty": result.get("stop_leg_qty"),
        "stop_pt": str(t.plan.stop_pt) if (t and t.plan) else None,
        "sigma_hat": (t.plan.info.get("sigma_hat") if (t and t.plan) else None),
        "cusum": state.get("cusum"), "halted": state.get("halted"),
    }
