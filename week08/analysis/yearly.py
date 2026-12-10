"""연도별 1분봉 백테스트: A(15:19)·C(14:30), 손절 없음·10pt 손절. 결과는 화면에 찍는다.
서버(~/quant-team) 자료가 있어야 돈다. 결과 사본은 results/backtest_yearly.txt
"""
import csv, glob, os, math
import numpy as np
R = os.path.expanduser("~/quant-team"); FEE = 0.000098
bars = {}
for p in sorted(glob.glob(f"{R}/data/ext/nh_kq150_1m/2*.csv")):
    m = {}
    for r in csv.DictReader(open(p, encoding="utf-8")):
        try: m[r["ts"][-5:].replace(":", "")] = (float(r["o"]), float(r["h"]), float(r["l"]), float(r["c"]))
        except (KeyError, ValueError): pass
    if "1545" in m: bars[os.path.basename(p)[:8]] = m
dl = sorted(bars)
def run(kind, e, pre, exit_hm, stop=None):
    rows = []
    for i in range(1, len(dl)):
        b = bars[dl[i]]; pc = bars[dl[i-1]]["1545"][3]
        if pre not in b or e not in b or exit_hm not in b: continue
        r = b[pre][3] / pc - 1
        if abs(r) > 0.15: continue
        if kind == "small" and not (0 < abs(r) < 0.03): continue
        if kind == "big" and abs(r) < 0.03: continue
        s = 1 if r > 0 else -1; ein = b[e][0]
        ex = b[exit_hm][3] if exit_hm == "1545" else b[exit_hm][0]
        if stop:
            hm_list = sorted(k for k in b if e <= k < exit_hm)
            for k in hm_list:
                worst = b[k][2] if s > 0 else b[k][1]
                if s * (worst - ein) <= -stop:
                    ex = ein - s * (stop + 0.1); break
        rows.append((dl[i][:4], s * (ex - ein) - FEE * (ein + ex) - 0.1))
    return rows
def summ(rows, label):
    x = np.array([p for _, p in rows]); eq = np.cumsum(x); mdd = (eq - np.maximum.accumulate(eq)).min()
    print(label, "n", len(x), "mean", round(x.mean(),2), "t", round(x.mean()/(x.std(ddof=1)/math.sqrt(len(x))),2), "win", round((x>0).mean()*100,1), "sum", round(x.sum(),1), "mdd", round(mdd,1), "worst", round(x.min(),1))
    for y in sorted({y for y,_ in rows}):
        z = np.array([p for yy,p in rows if yy==y]); print("   ", y, len(z), round(z.mean(),2), round(z.sum(),1))
summ(run("small","1519","1518","1545"), "A 15:19")
summ(run("small","1519","1518","1545", stop=10), "A 15:19 손절10")
summ(run("big","1430","1429","1500"), "C 14:30")
summ(run("big","1430","1429","1500", stop=10), "C 14:30 손절10")
