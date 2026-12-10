"""틱 기록(11/09~12/04)으로 진입 시각별 손익: 1분봉 백테스트(entry_grid.csv)와 같은 규칙.
보통 날: 진입 시각 t 직전 체결가로 r = p/전일 종가 − 1 (종가 = 그날 마지막 체결 = 종가 단일가. 11/19 수능일은 16:45), 0 < |r| < 3% 면 sign(r) 방향, t 의 체결가로 진입 → 15:45 종가.
큰 날: |r| ≥ 3% 면 sign(r) 방향, t 체결가 → 15:00:00 직후 체결가.
비용 = 수수료 0.0098%×(진입+청산) + 0.1pt.
"""
import csv
import gzip
import json
import os
from datetime import datetime

import numpy as np

R = os.path.expanduser("~/quant-team")
FEE = 0.000098


def sod(s):
    t = datetime.fromisoformat(s)
    return t.hour * 3600 + t.minute * 60 + t.second + t.microsecond / 1e6


days = sorted(d for d in os.listdir(f"{R}/data/ticks") if os.path.exists(f"{R}/data/ticks/{d}/A066C000.jsonl.gz"))
data = {}
for day in days:
    ts, px, close = [], [], None
    with gzip.open(f"{R}/data/ticks/{day}/A066C000.jsonl.gz", "rt", encoding="utf-8") as f:
        for ln in f:
            if '"KA"' not in ln:
                continue
            r = json.loads(ln)
            try:
                q = float(r.get("exec_qty") or 0); p = float(r["last_pric"])
            except (KeyError, ValueError):
                continue
            if q <= 0:
                continue
            s = sod(r["t"])
            ts.append(s); px.append(p)
            close = p                      # 그날 마지막 체결 = 종가 단일가
    data[day] = (np.array(ts), np.array(px), close)


def at(day, t, after=False):
    ts, px, _ = data[day]
    if after:
        i = np.searchsorted(ts, t, side="left")
        return px[i] if i < len(px) else None
    i = np.searchsorted(ts, t, side="right") - 1
    return px[i] if i >= 0 else None


H = lambda hm: int(hm[:2]) * 3600 + int(hm[2:]) * 60
SPECIAL = {"20261119"}   # 수능일: 개장·마감 1시간 늦음 → 고정 시각 비교에서 뺌(다음 날 전일 종가로만 씀)
out = []
for kind, entries, exit_rule in (("small", ["1400", "1430", "1500", "1510", "1515", "1519", "1525", "1530"], "1545"),
                                 ("big", ["1330", "1400", "1415", "1430", "1445"], "1500")):
    for e in entries:
        rows = []
        for i in range(1, len(days)):
            d0, d = days[i - 1], days[i]
            pc = data[d0][2]
            if pc is None or data[d][2] is None or d in SPECIAL:
                continue
            p0 = at(d, H(e) - 5)
            if p0 is None:
                continue
            r = p0 / pc - 1
            if kind == "small" and not (0 < abs(r) < 0.03):
                continue
            if kind == "big" and abs(r) < 0.03:
                continue
            s = 1 if r > 0 else -1
            ein = at(d, H(e), after=True)
            ex = data[d][2] if exit_rule == "1545" else at(d, H("1500"), after=True)
            if ein is None or ex is None:
                continue
            rows.append((d, s * (ex - ein) - FEE * (ein + ex) - 0.1))
        x = np.array([p for _, p in rows])
        out.append(dict(kind=kind, entry=f"{e[:2]}:{e[2:]}", exit=f"{exit_rule[:2]}:{exit_rule[2:]}", n=len(x),
                        mean_pt=round(float(x.mean()), 2) if len(x) else None, win_pct=round(float((x > 0).mean() * 100), 1) if len(x) else None,
                        sum_pt=round(float(x.sum()), 1), days=" ".join(d[4:] for d, _ in rows)))
with open("/tmp/w07/entry_grid_ticks.csv", "w", newline="", encoding="utf-8") as f:
    w = csv.DictWriter(f, fieldnames=list(out[0].keys()))
    w.writeheader()
    for r in out:
        w.writerow(r)
for r in out:
    print({k: v for k, v in r.items() if k != "days"})

# 날짜별 판단 등락률(14:29:55, 15:18:55)
with open("/tmp/w07/tick_days.csv", "w", newline="", encoding="utf-8") as f:
    w = csv.writer(f)
    w.writerow(["day", "r1429_pct", "r1518_pct", "group"])
    for i in range(1, len(days)):
        d0, d = days[i - 1], days[i]
        pc = data[d0][2]
        a29, a18 = at(d, H("1430") - 5), at(d, H("1519") - 5)
        r29, r18 = a29 / pc - 1, a18 / pc - 1
        g = "특별 일정(수능일)" if d in SPECIAL else "큰 날(14:30 전략)" if abs(r29) >= 0.03 else ("보통 날(15:19 전략)" if 0 < abs(r18) < 0.03 else "둘 다 아님")
        w.writerow([d, round(r29 * 100, 2), round(r18 * 100, 2), g])
