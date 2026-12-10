"""7주차 진행 상황용: 서버 모의계좌 기록에서 A(15:19)·C(14:30) 날짜별 표를 만든다.
A: kq150/live/logs/paper-order-*.jsonl(1계약) + w06-a20-paper-order-*.jsonl(20계약). 손익은 실제 규칙대로 15:45 종가(그날 KA 체결 기록의 15:45:00 단일가)로 다시 계산.
C: research/desks/kq150/regime1430/runs.csv(source=paper) 그대로.
비용: 수수료 편도 0.0098%. 1pt = 계약당 1만 원.
서버(~/quant-team) 자료가 있어야 돈다. 결과는 화면(csv)에 찍는다. 결과 사본은 results/mock_runs_A_1519.csv·mock_runs_C_1430.csv
"""
import csv
import glob
import gzip
import json
import os
import sys
from decimal import Decimal

R = os.path.expanduser("~/quant-team")
FEE = Decimal("0.000098")


def close_1545(day):
    p = f"{R}/data/ticks/{day}/A066C000.jsonl.gz"
    if not os.path.exists(p):
        return None
    with gzip.open(p, "rt", encoding="utf-8") as f:
        for ln in f:
            if '"KA"' in ln and "T15:45:" in ln:
                r = json.loads(ln)
                if r.get("exec_qty") not in (None, "", "0"):
                    return Decimal(r["last_pric"])
    return None


out = []
files = sorted(glob.glob(f"{R}/kq150/live/logs/paper-order-2026*.jsonl")) + sorted(glob.glob(f"{R}/kq150/live/logs/w06-a20-paper-order-*.jsonl"))
for f in files:
    recs = [json.loads(l) for l in open(f, encoding="utf-8") if l.strip()]
    start = next((r for r in recs if r.get("kind") == "run" and r.get("phase") == "start"), None)
    end = next((r for r in recs if r.get("kind") == "run" and r.get("phase") == "end"), None)
    sig = next((r for r in recs if r.get("kind") == "signal"), None)
    if not start or not end or not sig:
        continue
    day = recs[0]["ts"][:10].replace("-", "")
    if not ("14:5" in start["ts"][11:16] or "15:0" in start["ts"][11:16] or "14:4" in start["ts"][11:16]):
        continue  # 장 마감 뒤 시험 실행 제외
    qty = int(start.get("qty") or 1)
    row = {"day": day, "contracts": qty, "decision": sig.get("reason"), "ret_1518_pct": round(float(sig.get("ret_pct") or 0), 2),
           "side": sig.get("side"), "outcome": end.get("outcome")}
    if end.get("outcome") == "traded":
        fills = []
        for r in recs:
            if r.get("name") == "order_history_rows":
                for x in r.get("rows") or []:
                    if x.get("exec_qty") and Decimal(x["exec_qty"]) > 0:
                        fills.append((r["ts"], Decimal(x["exec_qty"]), Decimal(x["exec_price"])))
        # 진입 = 15:19~15:20 체결(수량 가중), 청산 = 그 뒤
        ent = [x for x in fills if x[0][11:16] in ("15:19", "15:20")]
        ex = [x for x in fills if x[0][11:16] not in ("15:19", "15:20")]
        q = sum(x[1] for x in ent)
        e = sum(x[1] * x[2] for x in ent) / q
        mx = sum(x[1] * x[2] for x in ex) / sum(x[1] for x in ex) if ex else None
        c = close_1545(day)
        sd = 1 if row["side"] == "buy" else -1
        stop = end.get("exit_reason") not in ("scheduled", None)
        px = mx if stop else c
        pnl = sd * (px - e) - FEE * (e + px)
        row.update(entry=str(round(e, 2)), exit_reason=end.get("exit_reason"), close_1545=str(c), exit_px_rule=str(round(px, 2)),
                   pnl_pt_per_contract=str(round(pnl, 2)), pnl_won=str(int(round(pnl * q * 10000))), mock_exit_px=str(round(mx, 2)) if mx else "")
    out.append(row)

keys = ["day", "contracts", "decision", "ret_1518_pct", "side", "outcome", "entry", "exit_reason", "close_1545", "exit_px_rule",
        "pnl_pt_per_contract", "pnl_won", "mock_exit_px"]
w = csv.DictWriter(sys.stdout, fieldnames=keys)
w.writeheader()
for r in out:
    w.writerow(r)
