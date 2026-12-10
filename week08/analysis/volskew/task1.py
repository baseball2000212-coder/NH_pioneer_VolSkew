"""과제 1: 14:30 전략 근거 보충. 결과는 results/volskew/out1/ 에 표(csv)·그림(png)·요약(txt)로 남긴다.

1) 큰 날 vs 보통 날 15분 칸별 방향 수익 (1분봉 5년)
2) 리밸런싱 물량 |R| 구간별 14:30→15:00 수익, 거래량 (ETF 5년)
3) 틱(11/6~12/4) 큰 날 5분 칸별 방향 순매수
4) 2025년 큰 날 17건
"""
from __future__ import annotations

import gzip
import io
import sys

import numpy as np
import pandas as pd

from common import D1, HERE, FEE, daily_table, load_bars, setup_font, strategy_trades, summarize, tstat

OUT = HERE.parents[1] / "results" / "volskew" / "out1"   # week08/results/volskew/out1
OUT.mkdir(parents=True, exist_ok=True)
LOG = io.StringIO()


def say(*a):
    s = " ".join(str(x) for x in a)
    print(s)
    LOG.write(s + "\n")


plt = setup_font()
bars = load_bars()
dt = daily_table(bars)
dt = dt[(dt.r29.abs() <= 0.15) & dt.r29.notna() & (dt.r29 != 0)].copy()
dt["grp"] = np.where(dt.r29.abs() >= 0.03, "큰 날", "보통 날")
dt["s"] = np.sign(dt.r29).astype(int)
say(f"분석 날짜 {len(dt)}일: 큰 날 {int((dt.grp=='큰 날').sum())}, 보통 날 {int((dt.grp=='보통 날').sum())}")

# ------------------------------------------------------------------ 1) 15분 칸
edges = ["1300", "1315", "1330", "1345", "1400", "1415", "1430", "1445", "1500", "1515", "1530", "1545"]


def pxa(b, hm):
    if hm == "1545":
        return float(b.loc["1545", "close"])
    return float(b.loc[hm, "open"]) if hm in b.index else np.nan


rows = []
for r in dt.itertuples():
    b = bars[r.day]
    p = [pxa(b, e) for e in edges]
    for i in range(len(edges) - 1):
        a, c = edges[i], edges[i + 1]
        rows.append(dict(day=r.day, year=r.year, grp=r.grp, bin=f"{a[:2]}:{a[2:]}", start=a,
                         ret_pt=r.s * (p[i + 1] - p[i]), ret_bp=r.s * (p[i + 1] / p[i] - 1) * 1e4))
bins = pd.DataFrame(rows).dropna()
agg = bins.groupby(["grp", "bin"]).ret_pt.agg(["count", "mean", "std"]).reset_index()
agg["t"] = agg["mean"] / (agg["std"] / np.sqrt(agg["count"]))
agg["se"] = agg["std"] / np.sqrt(agg["count"])
agg.to_csv(OUT / "t1_bins_15min.csv", index=False, encoding="utf-8-sig")
say("\n[1-a] 15분 칸별 방향 수익(pt, 14:29 r 방향으로 부호 맞춤)")
for g in ("큰 날", "보통 날"):
    a = agg[agg.grp == g]
    say(g, "n =", int(a["count"].iloc[0]))
    say(a[["bin", "mean", "t"]].round(2).to_string(index=False))

# 거래량 비중 (13:00~15:45 거래량 대비)
vrows = []
for r in dt.itertuples():
    b = bars[r.day]
    tot = b[(b.index >= "1300") & (b.index <= "1545")].volume.sum()
    if tot <= 0:
        continue
    for i in range(len(edges) - 1):
        a, c = edges[i], edges[i + 1]
        v = b[(b.index >= a) & (b.index < c)].volume.sum() if c != "1545" else b[(b.index >= a) & (b.index <= "1545")].volume.sum()
        vrows.append(dict(day=r.day, grp=r.grp, bin=f"{a[:2]}:{a[2:]}", share=v / tot * 100))
vs = pd.DataFrame(vrows).groupby(["grp", "bin"]).share.mean().unstack(0)
vs.to_csv(OUT / "t1_volume_share.csv", encoding="utf-8-sig")

fig, ax = plt.subplots(2, 1, figsize=(11, 8), sharex=True, gridspec_kw={"height_ratios": [3, 1.4]})
labels = [f"{e[:2]}:{e[2:]}" for e in edges[:-1]]
x = np.arange(len(labels))
w = 0.38
for k, (g, col) in enumerate((("큰 날", "#c0392b"), ("보통 날", "#2c7fb8"))):
    a = agg[agg.grp == g].set_index("bin").reindex(labels)
    ax[0].bar(x + (k - 0.5) * w, a["mean"], w, yerr=1.96 * a["se"], color=col, label=f"{g} (n={int(a['count'].iloc[0])})",
              capsize=2, error_kw=dict(lw=0.8))
    ax[1].bar(x + (k - 0.5) * w, vs[g].reindex(labels), w, color=col)
ax[0].axvline(6 - 0.5, color="k", ls="--", lw=1)
ax[0].text(0.01, 0.80, "점선 앞: 14:29 r 로 날을 가르므로 정의상 방향이 맞는 칸\n점선 뒤: 실제로 쓸 수 있는 구간", fontsize=8, va="top", transform=ax[0].transAxes)
ax[0].axhline(0, color="gray", lw=0.6)
ax[0].set_ylabel("그날 방향 수익 (pt/계약, 비용 전)\n막대=평균, 선=95% 구간")
ax[0].set_title("15분 칸별 그날 방향 움직임: 큰 날 vs 보통 날 (1분봉 2022-01~2026-12, 14:29 등락률 기준)")
ax[0].legend(loc="upper left")
ax[1].set_ylabel("13:00~15:45 거래량 중\n칸별 비중 (%)")
ax[1].set_xticks(x)
ax[1].set_xticklabels(labels)
fig.text(0.01, 0.005, "[백테스트] 근거: week07/results 와 같은 1분봉(kq150_1m_2022_2026.csv.gz), 마지막 칸 15:30~15:45 는 15:45 종가 단일가 포함. 화면 캡처 아님.", fontsize=7)
fig.tight_layout(rect=(0, 0.02, 1, 1))
fig.savefig(OUT / "t1_fig1_bins_big_vs_normal.png", dpi=150)
plt.close(fig)

# 핵심 구간
wins = [("13:00→14:30 (r29 에 이미 들어간 움직임)", "1300", "1430"), ("14:30→15:00 (14:30 전략 보유)", "1430", "1500"),
        ("15:00→15:19", "1500", "1519"), ("15:19→15:45 (15:19 전략 보유)", "1519", "1545"), ("14:30→15:45", "1430", "1545")]
rows = []
for g in ("큰 날", "보통 날"):
    for name, a, c in wins:
        v = []
        for r in dt[dt.grp == g].itertuples():
            b = bars[r.day]
            pa, pc_ = pxa(b, a), pxa(b, c)
            if not np.isnan(pa) and not np.isnan(pc_):
                v.append(r.s * (pc_ - pa))
        v = np.array(v)
        rows.append(dict(grp=g, window=name, n=len(v), mean_pt=v.mean(), t=tstat(v), win_pct=(v > 0).mean() * 100))
kw = pd.DataFrame(rows)
kw.to_csv(OUT / "t1_key_windows.csv", index=False, encoding="utf-8-sig")
say("\n[1-b] 핵심 구간(비용 전, 그날 방향 부호)")
say(kw.round(2).to_string(index=False))

# 큰 날 14:30→15:00 연도별
yr = []
for r in dt[dt.grp == "큰 날"].itertuples():
    b = bars[r.day]
    yr.append(dict(year=r.year, v=r.s * (pxa(b, "1500") - pxa(b, "1430"))))
yr = pd.DataFrame(yr).groupby("year").v.agg(["count", "mean", lambda s: tstat(s)])
yr.columns = ["n", "mean_pt", "t"]
say("\n[1-c] 큰 날 14:30→15:00 방향 수익(비용 전) 연도별")
say(yr.round(2).to_string())

# ------------------------------------------------------------------ 2) ETF R
e = pd.read_csv(D1 / "etf" / "kodex233740_rebal_daily.csv", dtype={"day": str})
e = e[~e.roll.astype(str).str.lower().eq("true")]
m2 = dt.merge(e[["day", "R", "absR", "v_pre", "v_1400", "v_1500", "v_1515", "v_auc", "vol"]], on="day")
m2["ret3015"] = [r.s * (pxa(bars[r.day], "1500") - pxa(bars[r.day], "1430")) for r in m2.itertuples()]
m2["ret1519_1545"] = [r.s * (pxa(bars[r.day], "1545") - pxa(bars[r.day], "1519")) for r in m2.itertuples()]
m2["absr29"] = m2.r29.abs() * 100
m2["R_same"] = (np.sign(m2.R) == m2.s)
say(f"\n[2] ETF 자료와 합친 날 {len(m2)}일 (월물 교체 주간 제외). R 이 r29 와 같은 방향인 날 {m2.R_same.mean()*100:.1f}%")
m2["q"] = pd.qcut(m2.absR, 5, labels=["Q1(작음)", "Q2", "Q3", "Q4", "Q5(큼)"])
m2["vr1400"] = m2.v_1400 / m2.v_pre
m2["vr1500"] = m2.v_1500 / m2.v_pre
m2["vr1515"] = m2.v_1515 / m2.v_pre
qt = m2.groupby("q", observed=True).agg(n=("day", "count"), absR_med=("absR", "median"), absr29_mean=("absr29", "mean"),
                                       ret3015=("ret3015", "mean"), ret3015_t=("ret3015", tstat),
                                       big_share=("grp", lambda s: (s == "큰 날").mean() * 100),
                                       vr1400=("vr1400", "mean"), vr1500=("vr1500", "mean"), vr1515=("vr1515", "mean"))
qt.to_csv(OUT / "t2_quintile_absR.csv", encoding="utf-8-sig")
say("\n[2-a] |R| 5분위별 (전체 날)")
say(qt.round(2).to_string())

# 큰 날만, 보통 날만
for g in ("큰 날", "보통 날"):
    s = m2[m2.grp == g].copy()
    s["q"] = pd.qcut(s.absR, 3 if g == "큰 날" else 5, duplicates="drop")
    z = s.groupby("q", observed=True).agg(n=("day", "count"), absR_med=("absR", "median"), absr29=("absr29", "mean"),
                                         ret3015=("ret3015", "mean"), t=("ret3015", tstat))
    say(f"\n[2-b] {g}만 |R| 구간별 14:30→15:00 방향 수익(비용 전)")
    say(z.round(2).to_string())


m2 = m2.dropna(subset=["R", "absR", "ret3015"]).copy()
say(f"(결측 제외 후 {len(m2)}일)")


def ols(y, X, names):
    X = np.column_stack([np.ones(len(y))] + X)
    beta = np.linalg.lstsq(X, y, rcond=None)[0]
    res = y - X @ beta
    XtXi = np.linalg.inv(X.T @ X)
    h = np.einsum("ij,jk,ik->i", X, XtXi, X)
    meat = (X * (res / (1 - h))[:, None]).T @ (X * (res / (1 - h))[:, None])  # HC3
    cov = XtXi @ meat @ XtXi
    se = np.sqrt(np.diag(cov))
    r2 = 1 - res.var() / y.var()
    return pd.DataFrame(dict(coef=beta, se=se, t=beta / se), index=["const"] + names), r2


y = m2.ret3015.values
a, r2a = ols(y, [m2.absR.values / 1000], ["|R| (천 계약)"])
b_, r2b = ols(y, [m2.absR.values / 1000, m2.absr29.values], ["|R| (천 계약)", "|r29| (%)"])
c_, r2c = ols(y, [m2.absr29.values], ["|r29| (%)"])
say(f"\n[2-c] 회귀 14:30→15:00 방향수익(pt) ~ ... (HC3 표준오차, 전체 {len(y)}일)")
say("(i) |R| 만: R²=%.3f" % r2a); say(a.round(3).to_string())
say("(ii) |r29| 만: R²=%.3f" % r2c); say(c_.round(3).to_string())
say("(iii) |R| + |r29|: R²=%.3f" % r2b); say(b_.round(3).to_string())
corr = np.corrcoef(m2.absR, m2.absr29)[0, 1]
say(f"|R| 과 |r29| 상관계수 {corr:.2f} → |R| 이 큰 날은 대부분 r29 도 큰 날이라 둘을 따로 떼기 어렵다")
pd.concat([a.assign(model="i"), c_.assign(model="ii"), b_.assign(model="iii")]).to_csv(OUT / "t2_regression.csv", encoding="utf-8-sig")

fig, ax = plt.subplots(1, 2, figsize=(12, 4.8))
qq = qt.reset_index()
ax[0].bar(qq.q.astype(str), qq.ret3015, color="#c0392b")
for i, r in qq.iterrows():
    ax[0].text(i, r.ret3015 + (0.1 if r.ret3015 >= 0 else -0.35), f"t={r.ret3015_t:.1f}\nn={int(r.n)}", ha="center", fontsize=8)
ax[0].axhline(0, color="gray", lw=0.6)
ax[0].set_ylabel("14:30→15:00 그날 방향 수익 (pt/계약, 비용 전)")
ax[0].set_title("리밸런싱 계약 수 |R| 5분위별 (전체 %d일)" % len(m2))
ax[0].set_xlabel("|R| 분위 (그날 마감 뒤에 아는 값 → 신호가 아니라 원인 설명용)")
ax[1].plot(qq.q.astype(str), qq.vr1400, "o-", label="14:00~14:59 / 13:59까지")
ax[1].plot(qq.q.astype(str), qq.vr1500, "s-", label="15:00~15:14 / 13:59까지")
ax[1].plot(qq.q.astype(str), qq.vr1515, "^-", label="15:15~15:34 / 13:59까지")
ax[1].set_ylabel("거래량 비율 (13:59까지 누적 대비)")
ax[1].set_title("|R| 분위별 시간대 거래량 (평균)")
ax[1].legend(fontsize=8)
fig.text(0.01, 0.005, "[백테스트] 근거: kodex233740_rebal_daily.csv(R: KODEX 코스닥150레버리지 실제 선물 증감), 1분봉. 월물 교체 주간 제외. 화면 캡처 아님.", fontsize=7)
fig.tight_layout(rect=(0, 0.02, 1, 1))
fig.savefig(OUT / "t1_fig2_absR_quintile.png", dpi=150)
plt.close(fig)

# ------------------------------------------------------------------ 3) 틱
td = pd.read_csv(D1 / "backtest" / "tick_days.csv", dtype={"day": str})
td["g"] = np.where(td.group.str.startswith("큰"), "big", np.where(td.group.str.startswith("보통"), "normal", "special"))
bins5 = [f"{h:02d}:{m:02d}" for h in (14,) for m in range(0, 60, 5)]
tick_rows, big_rows = [], []
for r in td.itertuples():
    if r.g == "special":
        continue
    d = pd.read_csv(D1 / "ticks" / f"{r.day}_trades.csv.gz")
    sod = pd.to_timedelta(d.time).dt.total_seconds()
    d = d[(sod >= 14 * 3600) & (sod < 15 * 3600)].copy()
    sod = sod[d.index]
    dirn = 1 if r.r1429_pct > 0 else -1
    # 기본: 직전 체결 줄의 호가로 분류(호가가 이 체결 뒤 값으로 갱신돼 있을 수 있어서), 못 가르면 직전 가격 변화(틱 규칙)
    # 같은 날 5분 칸 순매수와 가격 변화의 상관: 원래 방식 0.30, 직전 호가 0.33, 틱 규칙 0.28 (600칸, 11/6~12/4 전체)
    pa_, pb_ = d.ask1.shift(1), d.bid1.shift(1)
    sg = np.where(d.price >= pa_, 1, np.where(d.price <= pb_, -1, 0))
    tick = np.sign(d.price.diff()).replace(0, np.nan).ffill().fillna(0).values
    sg = np.where(sg == 0, tick, sg).astype(int)
    sg_orig = np.where(d.price >= d.ask1, 1, np.where(d.price <= d.bid1, -1, 0))
    d["sg_orig"] = sg_orig * dirn
    d["sg"] = sg * dirn
    d["bin"] = ((sod // 300) * 300).astype(int)
    # 공격 주문 묶기(같은 방향 3ms 이내 연속)
    dd = d[sg != 0].copy()
    dd["t"] = sod[dd.index]
    dd["raw_sg"] = sg[sg != 0]
    key = ((dd.raw_sg != dd.raw_sg.shift()) | ((dd.t - dd.t.shift()) > 0.003)).cumsum()
    od = dd.groupby(key).agg(t=("t", "first"), sg=("sg", "first"), q=("qty", "sum"), bin=("bin", "first"))
    for bn, gg in d.groupby("bin"):
        net_all = float((gg.qty * gg.sg).sum())
        o = od[(od.bin == bn) & (od.q >= 5)]
        net_big = float((o.q * o.sg).sum())
        tick_rows.append(dict(day=r.day, g=r.g, bin=f"{int(bn//3600):02d}:{int(bn%3600//60):02d}", net_all=net_all, net_big=net_big,
                              net_orig=float((gg.qty * gg.sg_orig).sum()),
                              vol=float(gg.qty.sum()), n_big=len(o)))
tk = pd.DataFrame(tick_rows)
tk.to_csv(OUT / "t3_tick_netflow_5min.csv", index=False, encoding="utf-8-sig")
say("\n[3] 틱 5분 칸 순매수(그날 방향 +, 계약). 14:00~15:00, 큰 날 %d일 / 보통 날 %d일" % (
    tk[tk.g == "big"].day.nunique(), tk[tk.g == "normal"].day.nunique()))
piv = tk.groupby(["g", "bin"])[["net_all", "net_big"]].mean().unstack(0).round(1)
say(piv.to_string())
# 11/30 14:30 직전 vs 직후 합계
for g in ("big", "normal"):
    a = tk[(tk.g == g)]
    pre = a[a.bin < "14:30"].groupby("day").net_all.sum().mean()
    post = a[a.bin >= "14:30"].groupby("day").net_all.sum().mean()
    say(f"{g}: 14:00~14:30 일평균 순매수 {pre:.0f}계약, 14:30~15:00 {post:.0f}계약")

say("\n[3-b] 날짜별 14:30~15:00 순매수(그날 방향 +, 계약) — 직전호가 방식 / 원래 방식 / 5계약↑ 주문만, 그날 14:30→15:00 가격 방향 수익(pt)")
tdd = td.set_index("day")
px_rows = []
for day, gg in tk[tk.bin >= "14:30"].groupby("day"):
    b = bars.get(day)
    dirn = 1 if tdd.loc[day, "r1429_pct"] > 0 else -1
    mv = np.nan
    if b is not None and "1430" in b.index and "1500" in b.index:
        mv = dirn * (float(b.loc["1500", "open"]) - float(b.loc["1430", "open"]))
    px_rows.append(dict(day=day, g=gg.g.iloc[0], dir=dirn, net_all=gg.net_all.sum(), net_orig=gg.net_orig.sum(), net_big=gg.net_big.sum(),
                        vol=gg.vol.sum(), price_move_pt=mv))
pxd = pd.DataFrame(px_rows)
pxd.to_csv(OUT / "t3_tick_by_day_1430_1500.csv", index=False, encoding="utf-8-sig")
say(pxd.round(1).to_string(index=False))
for g in ("big", "normal"):
    z = pxd[pxd.g == g]
    say(f"{g}: 순매수가 그날 방향이었던 날 {(z.net_all > 0).sum()}/{len(z)}일, 가격이 그날 방향으로 간 날 {(z.price_move_pt > 0).sum()}/{len(z)}일")

fig, ax = plt.subplots(1, 2, figsize=(12, 4.8), sharey=False)
for k, key in enumerate(("net_all", "net_big")):
    for g, col, nm in (("big", "#c0392b", "큰 날"), ("normal", "#2c7fb8", "보통 날")):
        s = tk[tk.g == g].pivot(index="bin", columns="day", values=key)
        for c in s.columns:
            ax[k].plot(s.index, s[c], color=col, alpha=0.18, lw=0.8)
        ax[k].plot(s.index, s.mean(axis=1), color=col, lw=2.2, label=f"{nm} 평균 (n={s.shape[1]}일)")
    ax[k].axhline(0, color="gray", lw=0.6)
    ax[k].axvline("14:30", color="k", ls="--", lw=0.8)
    ax[k].set_title("5분 칸별 그날 방향 순매수 (계약) — " + ("전체 체결" if k == 0 else "5계약 이상 공격 주문만"))
    ax[k].tick_params(axis="x", rotation=45)
    ax[k].legend(fontsize=8)
ax[0].set_ylabel("순매수 계약수(그날 방향 +)")
fig.text(0.01, 0.005, "[틱 기록] 근거: data/ticks (2026-11-06~12-04 NH 체결 틱, 매수/매도는 직전 줄 호가 기준 price≥ask1 / ≤bid1, 못 가르면 틱 규칙). 큰 날 9~10일뿐이라 그림 참고용. 화면 캡처 아님.", fontsize=7)
fig.tight_layout(rect=(0, 0.02, 1, 1))
fig.savefig(OUT / "t1_fig3_tick_netflow.png", dpi=150)
plt.close(fig)

# ------------------------------------------------------------------ 4) 2025
tr = strategy_trades(bars, daily_table(bars), "C", 10)
tr_nostop = strategy_trades(bars, daily_table(bars), "C", None).rename(columns={"pnl_pt": "pnl_nostop"})[["day", "pnl_nostop"]]
tr = tr.merge(tr_nostop, on="day")
pre, mfe, mae, tail = [], [], [], []
for r in tr.itertuples():
    b = bars[r.day]
    pre.append(r.side * (pxa(b, "1430") - pxa(b, "1300")))
    pre_pct = r.side * (pxa(b, "1430") / pxa(b, "1300") - 1) * 100
    seg = b[(b.index >= "1430") & (b.index < "1500")]
    e0 = pxa(b, "1430")
    mfe.append(r.side * ((seg.high.max() if r.side > 0 else seg.low.min()) - e0))
    mae.append(r.side * ((seg.low.min() if r.side > 0 else seg.high.max()) - e0))
    tail.append(r.side * (pxa(b, "1545") - pxa(b, "1500")))
    tr.loc[tr.day == r.day, "pre_pct"] = pre_pct
tr["pre_pt_1300_1430"] = pre
tr["mfe_pt"] = mfe
tr["mae_pt"] = mae
tr["after_1500_pt"] = tail
tr["r29_pct"] = tr.r * 100
tr.to_csv(OUT / "t4_C_trades_all.csv", index=False, encoding="utf-8-sig")
y25 = tr[tr.year == "2025"].copy()
say("\n[4-a] 2025년 큰 날 %d건 (손절10 포함 pnl, 계약당 pt)" % len(y25))
say(y25[["day", "side", "r29_pct", "pre_pct", "mfe_pt", "mae_pt", "pnl_nostop", "pnl_pt", "stop_hit", "after_1500_pt"]].round(2).to_string(index=False))
say("2025 합계 %.1f, 평균 %.2f, 승 %d / 패 %d, 손절 %d건" % (y25.pnl_pt.sum(), y25.pnl_pt.mean(), (y25.pnl_pt > 0).sum(), (y25.pnl_pt <= 0).sum(), y25.stop_hit.sum()))
say("2025 방향별: " + ", ".join(f"{'매수' if s>0 else '매도'} n={len(g)} 평균 {g.pnl_pt.mean():.2f}" for s, g in y25.groupby("side")))
say("연도별 방향(매수 비중) :", tr.groupby("year").side.apply(lambda s: f"{(s>0).mean()*100:.0f}% (n={len(s)})").to_dict())
say("연도별 사전 움직임(13:00→14:30 방향, % 평균):", tr.groupby("year").pre_pct.mean().round(2).to_dict())
say("전 기간 pre_pct 와 pnl 상관 %.2f, 2025 만 %.2f" % (np.corrcoef(tr.pre_pct, tr.pnl_pt)[0, 1], np.corrcoef(y25.pre_pct, y25.pnl_pt)[0, 1]))

# 필터 시험: 시험한 기준은 아래 3개뿐 (0=필터 없음 기준선 제외)
say("\n[4-b] 필터 시험: '13:00→14:30 에 이미 K% 이상 그날 방향으로 움직인 날은 거른다'. 시험한 K = 3개 (1.0, 1.5, 2.0 %), 그 외 시험 없음")
frows = []
for K in (None, 1.0, 1.5, 2.0):
    keep = tr if K is None else tr[tr.pre_pct < K]
    out = {"K": "필터 없음" if K is None else f"pre < {K}%"}
    for nm, s in (("전체", keep), ("2025", keep[keep.year == "2025"]), ("2025 제외", keep[keep.year != "2025"]), ("2026", keep[keep.year == "2026"])):
        out[f"{nm} n"] = len(s)
        out[f"{nm} 평균"] = round(s.pnl_pt.mean(), 2) if len(s) else np.nan
    out["전체 t"] = round(tstat(keep.pnl_pt), 2)
    frows.append(out)
fr = pd.DataFrame(frows)
fr.to_csv(OUT / "t4_filter_tests.csv", index=False, encoding="utf-8-sig")
say(fr.to_string(index=False))

fig, ax = plt.subplots(1, 2, figsize=(12, 4.8))
for yv, g in tr.groupby("year"):
    ax[0].scatter(g.pre_pct, g.pnl_pt, s=22, alpha=0.75, label=f"{yv} (n={len(g)})", edgecolor="none")
ax[0].axhline(0, color="gray", lw=0.6)
ax[0].set_xlabel("13:00→14:30 에 이미 간 거리 (그날 방향, %)")
ax[0].set_ylabel("거래 손익 (pt/계약, 손절10·비용 포함)")
ax[0].set_title("14:30 전에 많이 간 날일수록 나쁜가? (큰 날 156건)")
ax[0].legend(fontsize=8)
yy = tr.groupby("year").pnl_pt.agg(["mean", "count", lambda s: s.std(ddof=1) / np.sqrt(len(s))])
yy.columns = ["mean", "n", "se"]
ax[1].bar(yy.index, yy["mean"], yerr=1.96 * yy.se, color=["#c0392b" if v < 0 else "#2c7fb8" for v in yy["mean"]], capsize=3)
for i, (k, r) in enumerate(yy.iterrows()):
    ax[1].text(i, r["mean"] + (0.3 if r["mean"] >= 0 else -0.9), f"n={int(r.n)}", ha="center", fontsize=8)
ax[1].axhline(0, color="gray", lw=0.6)
ax[1].set_title("14:30 전략 연도별 거래당 평균 (손절10, 95% 구간)")
fig.text(0.01, 0.005, "[백테스트] 근거: 1분봉 재현(week07 backtest_trades.csv 와 거래별 0.0005pt 이내 일치). 화면 캡처 아님.", fontsize=7)
fig.tight_layout(rect=(0, 0.02, 1, 1))
fig.savefig(OUT / "t1_fig4_2025.png", dpi=150)
plt.close(fig)

# ------------------------------------------------------------------ 5) 14:29 에 알 수 있는 필요 물량 추정치 (탐색용)
ee = e.sort_values("day").copy()
ee["cu_lag"] = ee.cu_n.shift(1)          # 전 거래일 값(14:29 에 이미 아는 값)
chk = ee.dropna(subset=["absret"])
say("\n[5] 필요 물량 추정치 proxy = (전 거래일 cu_n) × futq × |r29|  — 그날 마감 뒤에야 아는 |R| 대신 14:29 에 쓸 수 있는 값")
say("    검증: |R| 과 cu_n×futq×|그날 수익률| 상관 %.2f (1,152일)" % np.corrcoef(chk.absR, chk.cu_n * chk.futq * chk.absret)[0, 1])
t5 = tr.merge(ee[["day", "cu_lag", "futq"]], on="day").dropna(subset=["cu_lag"])
t5["proxy"] = t5.cu_lag * t5.futq * t5.r.abs()
t5["pq"] = pd.qcut(t5.proxy, 3, labels=["작음", "중간", "큼"])
pq = t5.groupby("pq", observed=True).agg(n=("pnl_pt", "count"), proxy_mean=("proxy", "mean"), mean_pt=("pnl_pt", "mean"),
                                         t=("pnl_pt", tstat), win=("pnl_pt", lambda s: (s > 0).mean() * 100))
pq.to_csv(OUT / "t5_proxy_terciles.csv", encoding="utf-8-sig")
say(f"큰 날 {len(t5)}건(ETF 자료가 2026-11-11 까지라 그 뒤 큰 날은 빠짐). 손절10·비용 포함, 계약당 pt")
say(pq.round(2).to_string())
say("시험 횟수: 3분위 구분 1번(다른 구간·다른 식은 시험하지 않음). 그래도 결과를 본 뒤 만든 탐색용 분석이므로 표본 밖 검증은 안 됨.")
cuy = t5.groupby("year").agg(cu_lag=("cu_lag", "mean"), proxy=("proxy", "mean"), n=("pnl_pt", "count"), mean_pt=("pnl_pt", "mean"))
say(cuy.round(1).to_string())
fig, ax = plt.subplots(1, 2, figsize=(12, 4.6))
ax[0].bar(pq.index.astype(str), pq.mean_pt, color=["#9ecae1", "#6baed6", "#c0392b"])
for i, (k, r) in enumerate(pq.iterrows()):
    ax[0].text(i, r.mean_pt + 0.15, f"n={int(r.n)}\nt={r.t:.1f}", ha="center", fontsize=9)
ax[0].axhline(0, color="gray", lw=0.6)
ax[0].set_ylabel("14:30 전략 거래당 손익 (pt/계약, 손절10·비용 포함)")
ax[0].set_xlabel("필요 물량 추정치 3분위 (전일 cu_n × futq × |r29|)")
ax[0].set_title("14:29 에 알 수 있는 물량 추정치가 클수록 좋은가")
ax[1].bar(cuy.index, cuy.cu_lag, color="#7f8c8d")
ax[1].set_ylabel("전 거래일 cu_n 평균 (ETF 규모)")
ax[1].set_title("연도별 ETF 규모(막대)와 14:30 전략 평균(숫자, pt)")
for i, (k, r) in enumerate(cuy.iterrows()):
    ax[1].text(i, r.cu_lag + 40, f"{r.mean_pt:+.2f}pt\nn={int(r.n)}", ha="center", fontsize=9)
fig.text(0.01, 0.005, "[백테스트] 근거: kodex233740_rebal_daily.csv(cu_n·futq, 2026-11-11 까지), 1분봉. 탐색용(3분위 1회 시험). 화면 캡처 아님.", fontsize=7)
fig.tight_layout(rect=(0, 0.02, 1, 1))
fig.savefig(OUT / "t1_fig5_proxy.png", dpi=150)
plt.close(fig)

(OUT / "task1_summary.txt").write_text(LOG.getvalue(), encoding="utf-8")
