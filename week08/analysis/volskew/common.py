"""과제 1·2 공통: 1분봉 읽기, 일별 표 만들기, 14:30·15:19 전략 백테스트 재현.

week07 참고코드(yearly.py)와 같은 정의:
  - 전일 종가 = 전 거래일 15:45 봉 close (15:45 봉이 있는 날만 거래일로 침 → 수능일 같은 특별 일정 날 제외)
  - r29 = 14:29 봉 close / 전일 종가 − 1, r18 = 15:18 봉 close / 전일 종가 − 1, |r| > 15% 는 뺌(월물 교체)
  - 14:30 전략: |r29| ≥ 3% → r29 방향, 진입 14:30 봉 open, 청산 15:00 봉 open
  - 15:19 전략: 0 < |r18| < 3% → r18 방향, 진입 15:19 봉 open, 청산 15:45 봉 close
  - 비용 = 0.0098% × (진입 + 청산) + 0.1pt, 손절 10pt 는 손절선 − 0.1pt 에 체결

입력 자료(용량 때문에 저장소에는 없다. 이 폴더 아래에 둔다):
  - analysis/volskew/task1_data/data/ : kq150_1m_2022_2026.csv.gz(NH 1분봉), etf/kodex233740_rebal_daily.csv,
    backtest/tick_days.csv, ticks/YYYYMMDD_trades.csv.gz
  - analysis/volskew/task2_data/data/ : ticks/YYYYMMDD_book5.csv.gz, impact_w06/book_1519.csv·impact_perm_sqrt.csv
결과: week08/results/volskew/out1, out2
"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
D1 = HERE / "task1_data" / "data"
D2 = HERE / "task2_data" / "data"
FEE = 0.000098
TICK = 0.1

plt_font_done = False


def setup_font():
    global plt_font_done
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    if not plt_font_done:
        plt.rcParams["font.family"] = "Malgun Gothic"
        plt.rcParams["axes.unicode_minus"] = False
        plt_font_done = True
    return plt


def load_bars() -> dict[str, pd.DataFrame]:
    m = pd.read_csv(D1 / "kq150_1m_2022_2026.csv.gz", dtype={"date": str, "time": str})
    m["hm"] = m["time"].str.replace(":", "", regex=False)
    out = {}
    for day, g in m.groupby("date", sort=True):
        out[day] = g.set_index("hm")[["open", "high", "low", "close", "volume"]]
    return out


def daily_table(bars: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """15:45 봉이 있는 날만 거래일. 전일 종가·r29·r18 를 붙인다."""
    days = [d for d in sorted(bars) if "1545" in bars[d].index]
    rows = []
    for i in range(1, len(days)):
        d, p = days[i], days[i - 1]
        b = bars[d]
        pc = float(bars[p].loc["1545", "close"])
        r29 = float(b.loc["1429", "close"]) / pc - 1 if "1429" in b.index else np.nan
        r18 = float(b.loc["1518", "close"]) / pc - 1 if "1518" in b.index else np.nan
        rows.append(dict(day=d, year=d[:4], prev_close=pc, r29=r29, r18=r18))
    t = pd.DataFrame(rows)
    return t


def px(b: pd.DataFrame, hm: str, which: str = "open") -> float:
    if hm == "1545":
        which = "close"
    return float(b.loc[hm, which]) if hm in b.index else np.nan


def trade_pnl(b: pd.DataFrame, s: int, entry_hm: str, exit_hm: str, stop: float | None) -> tuple[float, bool]:
    ein = px(b, entry_hm)
    ex = px(b, exit_hm)
    hit = False
    if stop:
        for k in sorted(x for x in b.index if entry_hm <= x < exit_hm):
            worst = float(b.loc[k, "low"]) if s > 0 else float(b.loc[k, "high"])
            if s * (worst - ein) <= -stop:
                ex = ein - s * (stop + 0.1)
                hit = True
                break
    return s * (ex - ein) - FEE * (ein + ex) - 0.1, hit


def strategy_trades(bars, dt, kind: str, stop: float | None = None) -> pd.DataFrame:
    """kind: 'C' = 14:30 큰 날, 'A' = 15:19 보통 날. 거래 하나당 한 줄(계약당 pnl_pt)."""
    rows = []
    for r in dt.itertuples():
        b = bars[r.day]
        if kind == "C":
            rr, e, x = r.r29, "1430", "1500"
            ok = abs(rr) >= 0.03
        else:
            rr, e, x = r.r18, "1519", "1545"
            ok = 0 < abs(rr) < 0.03
        if np.isnan(rr) or abs(rr) > 0.15 or not ok or e not in b.index or x not in b.index:
            continue
        s = 1 if rr > 0 else -1
        pnl, hit = trade_pnl(b, s, e, x, stop)
        rows.append(dict(day=r.day, year=r.year, side=s, r=rr, entry=px(b, e), pnl_pt=pnl, stop_hit=hit))
    return pd.DataFrame(rows)


def tstat(x) -> float:
    x = np.asarray(x, float)
    x = x[~np.isnan(x)]
    if len(x) < 2 or x.std(ddof=1) == 0:
        return float("nan")
    return float(x.mean() / (x.std(ddof=1) / math.sqrt(len(x))))


def summarize(x) -> dict:
    x = np.asarray(x, float)
    eq = np.cumsum(x)
    mdd = float((eq - np.maximum.accumulate(eq)).min()) if len(x) else float("nan")
    return dict(n=len(x), mean=float(x.mean()) if len(x) else float("nan"), t=tstat(x),
                win=float((x > 0).mean() * 100) if len(x) else float("nan"), sum=float(x.sum()),
                mdd=mdd, worst=float(x.min()) if len(x) else float("nan"))
