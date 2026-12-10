"""과제 2-1: 호가창(book5)으로 n 계약 시장가의 계약당 충격(틱)을 14:30·15:00·15:19 에서 직접 잰다.

정의(6주차 book_1519.csv 와 같음): 보내는 순간 직전 호가 줄에서 n 계약을 좋은 가격부터 쓸어 평균 체결가를 구하고,
  c(n) = 매수 (평균가 − 중간가)/틱, 매도 (중간가 − 평균가)/틱.  c(1) 은 반스프레드와 같다.
5호가에 n 계약이 다 안 들어 있으면 full=False 로 두고 값은 비운다(외삽은 피팅 단계에서).
수능일 2026-11-19 은 장이 1시간 늦어 시각을 +1시간 한다.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from common import D2, HERE, TICK

OUT = HERE.parents[1] / "results" / "volskew" / "out2"   # week08/results/volskew/out2
OUT.mkdir(parents=True, exist_ok=True)
NS = [1, 2, 3, 5, 8, 10, 15, 20, 30, 40, 50, 75, 100]
TIMES = {"1430": 14 * 3600 + 30 * 60, "1500": 15 * 3600, "1519": 15 * 3600 + 19 * 60}


def sweep(prices, qtys, n):
    got, cost = 0, 0.0
    for p, q in zip(prices, qtys):
        if p <= 0 or q <= 0:
            continue
        t = min(q, n - got)
        cost += p * t
        got += t
        if got >= n:
            break
    return (cost / got if got else np.nan), got


def main():
    days = sorted({f.name[:8] for f in (D2 / "ticks").glob("*_book5.csv.gz")})
    rows = []
    for day in days:
        d = pd.read_csv(D2 / "ticks" / f"{day}_book5.csv.gz")
        sod = pd.to_timedelta(d.time).dt.total_seconds().values
        shift = 3600 if day == "20261119" else 0
        for tn, t0 in TIMES.items():
            i = np.searchsorted(sod, t0 + shift, side="right") - 1
            if i < 0:
                continue
            r = d.iloc[i]
            if r.ask1 <= 0 or r.bid1 <= 0:
                continue
            mid = (r.ask1 + r.bid1) / 2
            asks = [r[f"ask{k}"] for k in range(1, 6)]
            askq = [r[f"askq{k}"] for k in range(1, 6)]
            bids = [r[f"bid{k}"] for k in range(1, 6)]
            bidq = [r[f"bidq{k}"] for k in range(1, 6)]
            for side, (pp, qq) in ((1, (asks, askq)), (-1, (bids, bidq))):
                rec = dict(day=day, t=tn, side=side, snap_s=float(sod[i] - (t0 + shift)), spread_tk=(r.ask1 - r.bid1) / TICK,
                           mid=mid, depth5=float(sum(qq)), d1=float(qq[0]))
                for n in NS:
                    avg, got = sweep(pp, qq, n)
                    full = got >= n
                    rec[f"c{n}"] = side * (avg - mid) / TICK if full else np.nan
                rows.append(rec)
    res = pd.DataFrame(rows)
    res.to_csv(OUT / "impact_measured.csv", index=False, encoding="utf-8-sig")

    # 검증: 6주차 book_1519.csv 와 15:19 의 c1/c5/c10/c20 비교
    ref = pd.read_csv(D2 / "impact_w06" / "book_1519.csv", dtype={"day": str})
    mine = res[res.t == "1519"].rename(columns={"c1": "m1", "c5": "m5", "c10": "m10", "c20": "m20"})
    j = ref.merge(mine[["day", "side", "m1", "m5", "m10", "m20"]], on=["day", "side"])
    print("검증 (6주차 book_1519.csv vs 이번 계산, 15:19):", len(j), "행")
    for a, b in (("c1_tk", "m1"), ("c5_tk", "m5"), ("c10_tk", "m10"), ("c20_tk", "m20")):
        diff = (j[a] - j[b]).abs()
        print(f"  {a}: 최대차 {diff.max():.2f}틱, 평균차 {diff.mean():.3f}틱, 같은 행 {int((diff < 0.051).sum())}/{len(j)}")

    print("\n시각·n 별 평균 충격(틱) — full 인 행만; 괄호는 5호가 안에 다 들어 있는 비율")
    out = []
    for tn in TIMES:
        s = res[res.t == tn]
        line = {"t": tn}
        for n in NS:
            line[f"c{n}"] = f"{s[f'c{n}'].mean():.2f} ({s[f'c{n}'].notna().mean()*100:.0f}%)"
        out.append(line)
    print(pd.DataFrame(out).to_string(index=False))
    print("\n시각별 스프레드(틱) 평균 / 5호가 잔량 합 평균 / 1호가 잔량 평균")
    print(res.groupby("t").agg(spread=("spread_tk", "mean"), depth5=("depth5", "mean"), d1=("d1", "mean"), nsnap=("day", "count")).round(2))


if __name__ == "__main__":
    main()
