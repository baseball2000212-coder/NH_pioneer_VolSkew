"""A·C 모의 주문 시각표: 정해진 시각 대비 보낸 시각, 왕복, NH 접수, 직전 통신 뒤 쉰 시간, 주문 직전 10초 안 연결 유지 조회 수.
A: kq150/live/logs/paper-order-*.jsonl, w06-a20-paper-order-*.jsonl / C: research/desks/kq150/regime1430/logs/big1430-YYYYMMDD.jsonl
서버(~/quant-team) 자료가 있어야 돈다. 결과는 화면(csv)에 찍는다. 결과 사본은 results/order_timing.csv
"""
import csv
import glob
import json
import os
import sys
from datetime import datetime

R = os.path.expanduser("~/quant-team")


def sod(s):
    t = datetime.fromisoformat(s)
    return t.hour * 3600 + t.minute * 60 + t.second + t.microsecond / 1e6


def hms(s):
    s = s.ljust(9, "0")
    return int(s[:2]) * 3600 + int(s[2:4]) * 60 + int(s[4:6]) + int(s[6:9]) / 1000


SCHED = {"15:19": 15 * 3600 + 19 * 60, "15:20": 15 * 3600 + 20 * 60, "15:35": 15 * 3600 + 35 * 60 + 30,
         "14:30": 14 * 3600 + 30 * 60, "15:00": 15 * 3600}
rows = []
files = [("A", f) for f in sorted(glob.glob(f"{R}/kq150/live/logs/paper-order-2026*.jsonl")) + sorted(glob.glob(f"{R}/kq150/live/logs/w06-a20-paper-order-*.jsonl"))]
files += [("C", f) for f in sorted(glob.glob(f"{R}/research/desks/kq150/regime1430/logs/big1430-2026????.jsonl"))]
for g, f in files:
    recs = [json.loads(l) for l in open(f, encoding="utf-8") if l.strip()]
    day = os.path.basename(f).split("-")[-2] if g == "A" else os.path.basename(f)[8:16]
    if g == "A":
        day = recs[0]["ts"][:10].replace("-", "")
    hist = {}
    for r in recs:
        if r.get("name") in ("order_history_rows", "history"):
            for x in r.get("rows") or []:
                if x.get("recv_time"):
                    hist.setdefault(r.get("order_no") or r.get("text"), x)
    calls = [(sod(r["ts"]) - float(r.get("latency_ms") or 0) / 1000, sod(r["ts"]), r.get("api_id")) for r in recs if r.get("name") == "api_call"]
    for i, r in enumerate(recs):
        if not (r.get("kind") == "order" and r.get("stage") == "sent"):
            continue
        t = sod(r["ts"])
        hm = r["ts"][11:16]
        key = hm if hm in SCHED else None
        if key is None:
            continue
        sched = SCHED[key]
        if t - sched > 3 or t < sched - 1:
            continue  # 분할 다음 조각·손절 등은 제외(정각 주문만)
        api = next((x for x in recs[i + 1:] if x.get("name") == "api_call" and x.get("api_id") == "domestic_order"), {})
        ack = next((x for x in recs[i + 1:] if x.get("kind") == "order" and x.get("stage") == "ack"), {})
        h = hist.get(ack.get("order_no"), {})
        prev = [c for c in calls if c[1] <= t - 1e-4]
        idle = t - prev[-1][1] if prev else None
        warm = sum(1 for c in calls if t - 10 <= c[0] < t and c[2] == "domestic_price")
        purpose = {"15:19": "A 진입", "15:20": "A 진입", "15:35": "A 단일가 청산", "14:30": "C 진입", "15:00": "C 청산"}[key]
        rows.append(dict(day=day, strategy=g, order=purpose, qty=r.get("qty"), side=r.get("side"),
                         sched=f"{key}:30" if key == "15:35" else f"{key}:00", sent=r["ts"][11:23],
                         send_lag_ms=round((t - sched) * 1000), idle_s=round(idle, 1) if idle is not None else "",
                         warm_queries_10s=warm, rtt_ms=round(float(api.get("latency_ms") or 0)),
                         nh_recv=h.get("recv_time", ""), sched_to_nh_ms=round((hms(h["recv_time"]) - sched) * 1000) if h.get("recv_time") else "",
                         fill=h.get("exec_price", "")[:7]))
w = csv.DictWriter(sys.stdout, fieldnames=list(rows[0].keys()))
w.writeheader()
for r in rows:
    w.writerow(r)
