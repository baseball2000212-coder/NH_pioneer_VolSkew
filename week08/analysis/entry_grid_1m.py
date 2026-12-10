"""진입 시각별 1분봉 백테스트(data/ext/nh_kq150_1m, 2022-01 ~ 2026-12-04) -> results/entry_grid.csv.
보통 날(0 < |r| < 3%, r = 진입 직전 분 종가 / 전 거래일 15:45 종가 - 1): 진입 분 시가 -> 15:45 종가.
큰 날(|r| >= 3%): 진입 분 시가 -> 15:00 분 시가. 비용 = 수수료 0.0098% x (진입가 + 청산가) + 0.1pt. 손절 없음. 1계약.
서버(~/quant-team)에서 실행.
"""
import csv
import glob
import math
import os

import numpy as np

R = os.path.expanduser("~/quant-team")
OUT = "/tmp/w07"
os.makedirs(OUT, exist_ok=True)
# ---------------- 2) 1분봉 백테스트
files = sorted(glob.glob(f"{R}/data/ext/nh_kq150_1m/2*.csv"))
bars = {}
for p in files:
    d = os.path.basename(p)[:8]
    m = {}
    with open(p, encoding="utf-8") as f:
        for r in csv.DictReader(f):
            hm = r["ts"][-5:].replace(":", "")
            try:
                m[hm] = (float(r["o"]), float(r["c"]))
            except (KeyError, ValueError):
                pass
    if "1545" in m:
        bars[d] = m
dl = sorted(bars)
FEE = 0.000098


def pre_min(hm):
    h, mi = int(hm[:2]), int(hm[2:])
    t = h * 60 + mi - 1
    return f"{t // 60:02d}{t % 60:02d}"


def grid(entry_list, big, exit_hm):
    out = []
    for e in entry_list:
        rows = []
        for i in range(1, len(dl)):
            d0, d = dl[i - 1], dl[i]
            pc = bars[d0]["1545"][1]
            b = bars[d]
            pm = pre_min(e)
            if pm not in b or e not in b or exit_hm not in b:
                continue
            r = b[pm][1] / pc - 1
            if abs(r) > 0.15:
                continue  # 월물 교체 등 이상값
            if big and abs(r) < 0.03:
                continue
            if not big and not (0 < abs(r) < 0.03):
                continue
            s = 1 if r > 0 else -1
            ein = b[e][0]
            ex = b[exit_hm][1] if exit_hm == "1545" else b[exit_hm][0]
            pnl = s * (ex - ein) - FEE * (ein + ex) - 0.1
            rows.append((d, pnl))
        x = np.array([p for _, p in rows])
        x25 = np.array([p for d, p in rows if d >= "20250101"])
        out.append(dict(kind="big" if big else "small", entry=f"{e[:2]}:{e[2:]}", exit=f"{exit_hm[:2]}:{exit_hm[2:]}", n=len(x),
                        mean_pt=round(x.mean(), 2), t=round(x.mean() / (x.std(ddof=1) / math.sqrt(len(x))), 2),
                        win_pct=round((x > 0).mean() * 100, 1), sum_pt=round(x.sum(), 1),
                        n_2025=len(x25), mean_2025=round(x25.mean(), 2) if len(x25) else None))
    return out


res = grid(["1400", "1430", "1500", "1510", "1515", "1519", "1525", "1530"], False, "1545")
res += grid(["1330", "1400", "1415", "1430", "1445"], True, "1500")
with open(f"{OUT}/entry_grid.csv", "w", newline="", encoding="utf-8") as f:
    w = csv.DictWriter(f, fieldnames=list(res[0].keys()))
    w.writeheader()
    for r in res:
        w.writerow(r)
print("1m days", len(dl), dl[0], dl[-1])
for r in res:
    print(r)
