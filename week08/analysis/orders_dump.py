"""틱(KA)을 공격 주문으로 묶기: 같은 방향 체결이 3ms 안에 이어지면 한 주문. 방향 = 체결가 ≥ 매도1호가 매수, ≤ 매수1호가 매도.

    python orders_dump.py YYYYMMDD > 결과.csv
서버(~/quant-team) 자료가 있어야 돈다. 결과 사본은 results/orders_YYYYMMDD_1400_1545.csv
"""
import gzip, json, sys, csv
from datetime import datetime
day = sys.argv[1]
rows = []
with gzip.open(f"/home/ubuntu/quant-team/data/ticks/{day}/A066C000.jsonl.gz", "rt", encoding="utf-8") as f:
    for ln in f:
        if '"KA"' not in ln or not ("T14:" in ln or "T15:" in ln): continue
        r = json.loads(ln)
        try:
            q = int(float(r.get("exec_qty") or 0)); p = float(r["last_pric"]); a = float(r["ask_best_pric"]); b = float(r["bid_best_pric"])
        except (KeyError, ValueError): continue
        if q <= 0: continue
        t = datetime.fromisoformat(r["t"]); s = t.hour*3600+t.minute*60+t.second+t.microsecond/1e6
        sg = 1 if p >= a else (-1 if p <= b else 0)
        if sg == 0: continue
        rows.append((s, sg, q))
orders = []
for s, sg, q in rows:
    if orders and orders[-1][1] == sg and s - orders[-1][3] <= 0.003:
        orders[-1][2] += q; orders[-1][3] = s
    else:
        orders.append([s, sg, q, s])
w = csv.writer(sys.stdout); w.writerow(["sod", "side", "qty"])
for s, sg, q, _ in orders: w.writerow([round(s, 4), sg, q])
