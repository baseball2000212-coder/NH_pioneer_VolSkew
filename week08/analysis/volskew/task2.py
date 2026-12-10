"""과제 2: 최적 계약 수. 입력은 results/volskew/out2/impact_measured.csv (task2_impact.py 가 만든 호가창 충격) 와 1분봉 백테스트 재현.

순서: 충격 함수 피팅(3가지 꼴) → n 별 거래당 이익 → 최적 n·손익분기 n → 나눠 내기 → 위험 상한(Kelly·낙폭·증거금) → 두 전략 합산.
시험한 것의 개수는 summary 맨 아래 "시험 횟수"에 적는다.
"""
from __future__ import annotations

import io
import math

import numpy as np
import pandas as pd
from scipy.optimize import curve_fit

from common import FEE, HERE, TICK, daily_table, load_bars, setup_font, strategy_trades, tstat

OUT = HERE.parents[1] / "results" / "volskew" / "out2"   # week08/results/volskew/out2
OUT.mkdir(parents=True, exist_ok=True)
LOG = io.StringIO()
W = 1e8                # 모의계좌 1억 원 (가이드 기준)
PT_WON = 1e4           # 1pt = 계약당 1만 원
MARGIN_CAP = 43        # 11/25 모의계좌 주문 가능 수량 (가이드)
NGRID = np.arange(1, 101)
plt = setup_font()


def say(*a):
    s = " ".join(str(x) for x in a)
    print(s)
    LOG.write(s + "\n")


# ------------------------------------------------------------------ 1) 충격 함수
imp = pd.read_csv(OUT / "impact_measured.csv", dtype={"day": str, "t": str})
FIT_NS = [1, 2, 3, 5, 8, 10, 15, 20]


def long_pairs(t):
    s = imp[imp.t == t]
    rows = []
    for _, r in s.iterrows():
        for n in FIT_NS:
            v = r[f"c{n}"]
            if not np.isnan(v):
                rows.append((n, v))
    a = np.array(rows)
    return a[:, 0], a[:, 1]


def f_free(n, a, b, g):
    return a + b * n ** g


def f_sqrt(n, a, b):
    return a + b * np.sqrt(n)


def f_lin(n, a, b):
    return a + b * n


FORMS = {"자유 γ": (f_free, ([0, 0, 0.1], [3, 3, 1.5]), [0.8, 0.2, 0.7]),
         "γ=0.5": (f_sqrt, ([0, 0], [3, 3]), [0.8, 0.3]),
         "γ=1 (선형)": (f_lin, ([0, 0], [3, 3]), [0.8, 0.05])}
fits: dict[tuple[str, str], tuple] = {}
rows = []
for t in ("1430", "1500", "1519"):
    n_, c_ = long_pairs(t)
    for nm, (f, bnd, p0) in FORMS.items():
        p, _ = curve_fit(f, n_, c_, p0=p0, bounds=bnd)
        sse = float(((c_ - f(n_, *p)) ** 2).sum())
        aic = len(n_) * math.log(sse / len(n_)) + 2 * len(p)
        fits[(t, nm)] = (f, p)
        rows.append(dict(시각=t, 꼴=nm, a=round(p[0], 3), b=round(p[1], 4), gamma=round(p[2], 3) if len(p) == 3 else (0.5 if "0.5" in nm else 1.0),
                         SSE=round(sse, 1), AIC=round(aic, 1), **{f"c{n}": round(float(f(n, *p)), 2) for n in (1, 5, 10, 20, 40, 100)}))
fit_df = pd.DataFrame(rows)
fit_df.to_csv(OUT / "t2_impact_fits.csv", index=False, encoding="utf-8-sig")
say("[1] 충격 함수 c(n) = a + b·n^γ (틱/계약), 호가창 실측 n≤20 에서 피팅. 시각별·꼴별")
say(fit_df.to_string(index=False))
# γ 의 불확실성: 날짜 묶음 부트스트랩
rng = np.random.default_rng(1)
say("\nγ(자유 꼴) 날짜 부트스트랩 95% 구간 (1000회):")
boot = {}
for t in ("1430", "1500", "1519"):
    s = imp[imp.t == t]
    days = sorted(s.day.unique())
    gs = []
    for _ in range(1000):
        pick = rng.choice(days, len(days))
        ss = pd.concat([s[s.day == d] for d in pick])
        n_l, c_l = [], []
        for _, r in ss.iterrows():
            for n in FIT_NS:
                if not np.isnan(r[f"c{n}"]):
                    n_l.append(n); c_l.append(r[f"c{n}"])
        try:
            p, _ = curve_fit(f_free, np.array(n_l), np.array(c_l), p0=[0.8, 0.2, 0.7], bounds=([0, 0, 0.1], [3, 3, 1.5]))
            gs.append(p[2])
        except Exception:
            pass
    boot[t] = np.percentile(gs, [2.5, 50, 97.5])
    say(f"  {t}: γ 중앙 {boot[t][1]:.2f}, 95% [{boot[t][0]:.2f}, {boot[t][2]:.2f}]  (n_일 = {len(days)})")

# 스트레스: 상위 10% 비율 (n=20 충격의 p90 / 평균)
stress = {}
for t in ("1430", "1500", "1519"):
    v = imp[imp.t == t].c20.dropna()
    stress[t] = float(np.percentile(v, 90) / v.mean())
    say(f"  {t}: c20 평균 {v.mean():.2f}틱, p90 {np.percentile(v, 90):.2f}틱 → 스트레스 배율 {stress[t]:.2f}")

# 단일가(15:45) 충격: 6주차 측정값(20계약 0.5~0.7틱)에서 가정 — 이번 자료로는 단일가 호가 충격을 다시 잴 수 없다
AUC20 = 0.6


def c_auc(n, k=1.0):
    return k * AUC20 * np.sqrt(np.asarray(n, float) / 20)


# ------------------------------------------------------------------ 2) 전략 기대이익
bars = load_bars()
dt = daily_table(bars)
trA = strategy_trades(bars, dt, "A", 10)
trC = strategy_trades(bars, dt, "C", 10)
for tr in (trA, trC):
    tr["fee"] = FEE * 2 * tr.entry
    tr["gross"] = tr.pnl_pt + 0.1 + tr.fee            # 백테스트가 뺀 비용(0.1pt+수수료)을 되돌린 값
info = {}
for nm, tr in (("A 15:19", trA), ("C 14:30", trC)):
    g = tr.gross.values
    info[nm] = dict(n=len(tr), gross=g.mean(), se=g.std(ddof=1) / math.sqrt(len(g)), fee=tr.fee.mean(), t=tstat(tr.pnl_pt), sd=tr.pnl_pt.std(ddof=1))
    say(f"\n[2] {nm}: 거래 {len(tr)}건, 비용 전 평균 {g.mean():.3f}pt (표준오차 {info[nm]['se']:.3f}), 수수료(왕복) 평균 {tr.fee.mean():.3f}pt, 백테스트 순이익 {tr.pnl_pt.mean():.3f}pt")

# 알파가 1분 안에 얼마나 도는가: 진입 후 첫 1분 방향 움직임 (나눠 낼 때 늦게 들어가는 조각의 손실 추정)
dec = {}
for nm, e0, e1, tr in (("A 15:19", "1519", "1520", trA), ("C 14:30", "1430", "1431", trC)):
    v = []
    for r in tr.itertuples():
        b = bars[r.day]
        if e0 in b.index and e1 in b.index:
            v.append(r.side * (float(b.loc[e1, "open"]) - float(b.loc[e0, "open"])))
    dec[nm] = max(0.0, float(np.mean(v))) / 60.0
    say(f"  {nm}: 진입 후 첫 1분 방향 움직임 평균 {np.mean(v):+.3f}pt → 늦게 들어가는 비용 {dec[nm]*1000:.2f} mpt/초 (음수면 0 으로 둠)")


def cost_curve(strat, form, ns=NGRID, impact_mult=1.0, auc_mult=1.0):
    """계약당 비용(pt) = 수수료 + 0.1pt×[진입 충격(틱) + 청산 충격(틱)]."""
    fee = info[strat]["fee"]
    tin, tout = ("1519", None) if strat == "A 15:19" else ("1430", "1500")
    f, p = fits[(tin, form)]
    cin = np.array([f(n, *p) for n in ns]) * impact_mult
    if tout is None:
        cout = c_auc(ns, auc_mult)
    else:
        f2, p2 = fits[(tout, form)]
        cout = np.array([f2(n, *p2) for n in ns]) * impact_mult
    return fee + TICK * (cin + cout)


def profit_curve(strat, form, edge=None, **kw):
    e = info[strat]["gross"] if edge is None else edge
    return NGRID * (e - cost_curve(strat, form, **kw))


def best(strat, form, **kw):
    p = profit_curve(strat, form, **kw)
    i = int(np.argmax(p))
    per = p / NGRID
    pos = np.where(per > 0)[0]
    n0 = int(NGRID[pos[-1]]) if len(pos) else 0
    return int(NGRID[i]), float(p[i]), n0, float(per[i])


say("\n[3] 거래당 총이익 n×(비용 전 기대이익 − 수수료 − 충격 비용), n=1~100. 최대가 되는 n*, 계약당 이익이 0 이 되는 n0(100 이상이면 100+)")
res3 = []
for strat in ("A 15:19", "C 14:30"):
    for form in FORMS:
        for sc, kw in (("기본", {}), ("충격 상위10% 날", {"impact_mult": stress["1519" if strat == "A 15:19" else "1430"]}), ("단일가 충격 2배", {"auc_mult": 2.0})):
            if strat == "C 14:30" and sc == "단일가 충격 2배":
                continue
            for ename, e in (("기대이익 평균", None), ("평균 −1 표준오차", info[strat]["gross"] - info[strat]["se"]),
                             ("평균 −2 표준오차", info[strat]["gross"] - 2 * info[strat]["se"])):
                n_star, p_star, n0, per = best(strat, form, edge=e, **kw)
                res3.append(dict(전략=strat, 꼴=form, 충격=sc, 기대이익=ename, n_star=n_star, 총이익_만원=round(p_star * PT_WON / 1e4, 1),
                                 계약당_pt=round(per, 3), n0=("100+" if n0 >= 100 else n0)))
r3 = pd.DataFrame(res3)
r3.to_csv(OUT / "t2_optimal_n.csv", index=False, encoding="utf-8-sig")
say(r3[(r3.충격 == "기본")].to_string(index=False))
say("\n(충격 상위 10% 날 · 단일가 2배 시나리오는 out2/t2_optimal_n.csv)")

# ------------------------------------------------------------------ 3) 나눠 내기
HL, GAP = 2.78, 5.0


def split_cost(strat, form, n, k, impact_mult=1.0):
    """n 을 k 조각(5초 간격)으로 낼 때 진입 비용(pt/계약 평균) + 늦게 들어간 조각의 알파 손실. 청산은 한 번에 낸다.
    각 조각이 먹은 잔량은 반감기 2.78초로 돌아온다 → 다음 조각은 (덜 회복된 우리 몫 + 새 조각) 만큼 먹은 셈."""
    tin = "1519" if strat == "A 15:19" else "1430"
    f, p = fits[(tin, form)]
    T = lambda x: x * float(f(x, *p)) * impact_mult if x > 0 else 0.0   # 총 충격(틱·계약)
    sizes = [n // k + (1 if i < n % k else 0) for i in range(k)]
    sizes = [s for s in sizes if s > 0]
    tot, lost, sent = 0.0, 0.0, []
    for j, q in enumerate(sizes):
        t = j * GAP
        own = sum(s * 0.5 ** ((t - ts) / HL) for ts, s in sent)
        tot += T(own + q) - T(own)
        lost += dec[strat] * t * q
        sent.append((t, q))
    return TICK * tot / n + lost / n


say("\n[4] 나눠 내기: 진입만 k 조각(5초 간격, 반감기 2.78초), 청산은 한 번에. n 별로 가장 좋은 k(1~7, 6주차 30초 창)")
sp_rows = []
for strat in ("A 15:19", "C 14:30"):
    e = info[strat]["gross"]
    fee = info[strat]["fee"]
    tout, form = (None, "자유 γ") if strat == "A 15:19" else ("1500", "자유 γ")
    for n in (5, 10, 20, 30, 40, 60, 80, 100):
        if tout is None:
            cout = TICK * float(c_auc(n))
        else:
            f2, p2 = fits[(tout, form)]
            cout = TICK * float(f2(n, *p2))
        one = fee + cout + split_cost(strat, form, n, 1)
        cand = [(fee + cout + split_cost(strat, form, n, k), k) for k in range(1, 8)]
        c_best, k_best = min(cand)
        sp_rows.append(dict(전략=strat, n=n, 한번에_계약당_pt=round(e - one, 3), 최적조각수=k_best, 나눠낸_계약당_pt=round(e - c_best, 3),
                            총이익차_만원=round(n * (one - c_best) * PT_WON / 1e4, 2)))
sp = pd.DataFrame(sp_rows)
sp.to_csv(OUT / "t2_split.csv", index=False, encoding="utf-8-sig")
say(sp.to_string(index=False))

# n* 를 나눠 내기까지 넣어 다시
for strat in ("A 15:19", "C 14:30"):
    e, fee = info[strat]["gross"], info[strat]["fee"]
    tout, form = (None, "자유 γ") if strat == "A 15:19" else ("1500", "자유 γ")
    tot = []
    for n in NGRID:
        cout = TICK * float(c_auc(n)) if tout is None else TICK * float(fits[(tout, form)][0](n, *fits[(tout, form)][1]))
        c_best = min(fee + cout + split_cost(strat, form, int(n), k) for k in range(1, 8))
        tot.append(n * (e - c_best))
    i = int(np.argmax(tot))
    say(f"  {strat}: 나눠 내기까지 넣은 n* = {NGRID[i]} (총이익 {tot[i]*PT_WON/1e4:.1f}만원, 한 번에 낼 때 n* = {best(strat, form)[0]})")

# ------------------------------------------------------------------ 4) 위험 쪽 상한
say("\n[5] 위험 쪽 상한 (계좌 1억 원, 거래당 손익은 n 계약 비용을 넣은 값)")


def trade_pnl_n(strat, tr, n, form="자유 γ", mult=1.0):
    c = float(cost_curve(strat, form, ns=np.array([n]), impact_mult=mult)[0])
    return (tr.gross - c).values * n            # pt × 계약


def growth(strat, tr, n, form="자유 γ"):
    x = trade_pnl_n(strat, tr, n, form) * PT_WON / W
    if (1 + x <= 0).any():
        return -np.inf
    return float(np.mean(np.log1p(x)))


kelly = {}
for strat, tr in (("A 15:19", trA), ("C 14:30", trC)):
    g = [growth(strat, tr, int(n)) for n in NGRID]
    nk = int(NGRID[int(np.argmax(g))])
    # 비용·충격 없는 Kelly (n=1 비용으로 고정해 두고 n 만 키움) 비교용
    base_c = float(cost_curve(strat, "자유 γ", ns=np.array([1]))[0])
    g0 = [float(np.mean(np.log1p((tr.gross - base_c).values * n * PT_WON / W))) for n in range(1, 2001)]
    nk0 = int(np.argmax(g0)) + 1
    # 기대이익 −1 표준오차 (엣지가 불확실할 때)
    tr_lo = tr.copy(); tr_lo["gross"] = tr.gross - info[strat]["se"]
    glo = [growth(strat, tr_lo, int(n)) for n in NGRID]
    nk_lo = int(NGRID[int(np.argmax(glo))]) if max(glo) > 0 else 0
    kelly[strat] = dict(nk=nk, nk0=nk0, nk_lo=nk_lo, half=max(1, nk // 2))
    say(f"  {strat}: 로그성장 최대 n(충격 포함, 1~100만 탐색) = {nk}, 충격 없이 n=1 비용만 넣은 Kelly n = {nk0}, 반 Kelly = {max(1, nk//2)}, "
        f"기대이익 −1표준오차에서 로그성장 최대 n = {nk_lo}")

# 최근 4년(2022~2025)만으로 본 Kelly: 2026 은 변동이 커서 두 전략 다 평균이 높아, 그 해를 빼면 엣지가 얼마나 줄어드는지
for strat, tr in (("A 15:19", trA), ("C 14:30", trC)):
    old = tr[tr.year != "2026"]
    gs = [growth(strat, old, int(n)) for n in NGRID]
    nk_old = int(NGRID[int(np.argmax(gs))]) if max(gs) > 0 else 0
    kelly[strat]["nk_old"] = nk_old
    say(f"  {strat}: 2026 년 빼고(2022~25, {len(old)}건, 비용 전 평균 {old.gross.mean():.2f}pt) 로그성장 최대 n = {nk_old} → 반 Kelly {max(1, nk_old // 2)}")

# 한 번에 낼 때 호가 5단계 안에 다 들어가는 날의 비율 (한 번에 낼 수 있는 한계)
say("\n  호가 5단계 안에서 n 계약이 한 번에 체결되는 스냅샷 비율(%) — 이 아래만 실측, 그 위는 외삽")
dep = pd.DataFrame({t: {n: imp[imp.t == t][f"c{n}"].notna().mean() * 100 for n in (10, 20, 30, 40, 50)} for t in ("1430", "1500", "1519")}).round(0)
dep.to_csv(OUT / "t2_book_depth_fill.csv", encoding="utf-8-sig")
say(dep.to_string())
# 외삽 구간 폭: n=100 충격(틱) 세 꼴 + 6주차 제곱근 법칙(I20 평균 × sqrt(n/20))
w6 = pd.read_csv(HERE / "task2_data" / "data" / "impact_w06" / "impact_perm_sqrt.csv")
i20 = float(w6["I20_Y0.50"].mean())
say(f"\n  n=100 충격(틱): 1430 {', '.join(f'{float(fits[('1430', k)][0](100, *fits[('1430', k)][1])):.1f}' for k in FORMS)} / "
    f"1500 {', '.join(f'{float(fits[('1500', k)][0](100, *fits[('1500', k)][1])):.1f}' for k in FORMS)} / "
    f"1519 {', '.join(f'{float(fits[('1519', k)][0](100, *fits[('1519', k)][1])):.1f}' for k in FORMS)} (꼴 순서: 자유γ, γ=0.5, 선형)")
say(f"  6주차 제곱근 법칙(Y=0.5): n=20 평균 {i20:.2f}틱 → n=100 이면 {i20 * math.sqrt(100 / 20):.1f}틱 (이번 γ=0.5 꼴과 같은 범위)")
say("  → n=100 에서도 충격 4~8.5틱(0.4~0.85pt)이라 기대이익(비용 전 A 1.59pt·C 2.14pt)을 다 못 먹는다. 충격만으로는 n 상한이 안 걸림.")

# 일일 손실 한도: 5년 거래에서 하루 손익(계약당 pt) 분포
day_pnl = pd.concat([trA.set_index("day").pnl_pt, trC.set_index("day").pnl_pt]).groupby(level=0).sum()
say("\n[7] 일일 손실 한도 근거 (계약당, pt = 만원)")
say(f"  하루 손익 5년: 최악 {day_pnl.min():.1f}pt, 하위 1% {np.percentile(day_pnl, 1):.1f}pt, 하위 5% {np.percentile(day_pnl, 5):.1f}pt, 거래한 날 {len(day_pnl)}일")
say(f"  1회 손절 = 10pt + 비용 ≈ {10 + 0.26:.1f}pt. 현재 한도: 1계약 30만원(약 3회 손절), 20계약 600만원(계약당 30만원).")
ovl = pd.concat([trA.set_index("day").pnl_pt.rename("A"), trC.set_index("day").pnl_pt.rename("C")], axis=1).dropna()
say(f"  겹친 {len(ovl)}일 중 C 가 -5pt 보다 나쁘게 끝난 날 {int((ovl.C < -5).sum())}일, 최악 {ovl.C.min():.1f}pt")
say("  규칙: 남은 한도가 1회 손절 금액(10.3만원/계약)보다 작으면 신규 진입 금지. C 에서 잃은 뒤 같은 날 A 가 막히는 날 수를 한도별로 센다")
for lim in (15, 20, 22, 30):
    hit = int((day_pnl < -lim).sum())
    blk = int((ovl.C < -(lim - 10.3)).sum())
    say(f"  계약당 한도 {lim}만원: 5년 중 한도에 아예 닿는 날 {hit}일, C 손실 뒤 같은 날 A 진입이 막히는 날 {blk}일")

say("\n  n 계약일 때 5년 백테스트 낙폭·가장 나쁜 거래 (충격 포함, 원화와 1억 대비 %)")
risk_rows = []
for strat, tr in (("A 15:19", trA), ("C 14:30", trC)):
    for n in (1, 5, 10, 20, 30, 43):
        x = trade_pnl_n(strat, tr, n) * PT_WON
        eq = np.cumsum(x)
        mdd = float((eq - np.maximum.accumulate(eq)).min())
        worst = float(x.min())
        # 손절 체결 시 n 계약이 한 번에 나가면 1틱+충격이 더 붙는 것: 가장 나쁜 거래에 c(n)−c(1) 틱을 한 번 더
        c1430 = float(fits[("1500", "자유 γ")][0](n, *fits[("1500", "자유 γ")][1])) - float(fits[("1500", "자유 γ")][0](1, *fits[("1500", "자유 γ")][1]))
        risk_rows.append(dict(전략=strat, n=n, 최대낙폭_만원=round(mdd / 1e4), 낙폭_pct=round(mdd / W * 100, 1), 가장나쁜거래_만원=round(worst / 1e4, 1),
                              나쁜거래_pct=round(worst / W * 100, 2), 연평균이익_만원=round(x.sum() / 1e4 / 4.92), 손절때추가충격_만원=round(-n * c1430 * TICK * PT_WON / 1e4, 1)))
rk = pd.DataFrame(risk_rows)
rk.to_csv(OUT / "t2_risk.csv", index=False, encoding="utf-8-sig")
say(rk.to_string(index=False))

# 거래 수·기간
say(f"\n  표본: A {len(trA)}건, C {len(trC)}건 (2022-01~2026-12-04, 약 4.9년)")

# ------------------------------------------------------------------ 5) 두 전략 합산
say("\n[6] 두 전략 같이 (같은 날 겹침, 계좌 합산)")
a = trA.set_index("day").pnl_pt.rename("A")
c = trC.set_index("day").pnl_pt.rename("C")
both = pd.concat([a, c], axis=1)
both["year"] = both.index.str[:4]
ov = both.dropna()
say(f"  두 전략이 같은 날 다 들어간 날 {len(ov)}일 (A {len(a)}건, C {len(c)}건) → {', '.join(ov.index)}")
say(f"  겹친 날 A·C 손익 상관 {ov.A.corr(ov.C):.2f} (표본 {len(ov)}일이라 의미 없음)" if len(ov) > 2 else "  겹친 날이 너무 적어 상관 계산 불가")
say("  보유 시간이 겹치지 않아(14:30~15:00 / 15:19~15:45) 증거금은 동시에 필요하지 않다 → 계좌 제약은 합이 아니라 max(nA, nC)")


def combo(nA, nC):
    xa = trade_pnl_n("A 15:19", trA, nA) * PT_WON if nA else np.zeros(len(trA))
    xc = trade_pnl_n("C 14:30", trC, nC) * PT_WON if nC else np.zeros(len(trC))
    s = pd.concat([pd.Series(xa, index=trA.day), pd.Series(xc, index=trC.day)]).groupby(level=0).sum().sort_index()
    eq = s.cumsum()
    mdd = float((eq - eq.cummax()).min())
    return s, mdd


cb = []
for nA, nC in ((1, 1), (10, 5), (20, 10), (20, 20), (30, 15), (30, 30), (40, 40)):
    s, mdd = combo(nA, nC)
    sA, mA = combo(nA, 0)
    sC, mC = combo(0, nC)
    cb.append(dict(nA=nA, nC=nC, 합산_MDD_만원=round(mdd / 1e4), A만_MDD_만원=round(mA / 1e4), C만_MDD_만원=round(mC / 1e4),
                   두개_MDD_합_만원=round((mA + mC) / 1e4), 합산_가장나쁜날_만원=round(s.min() / 1e4), 합산_MDD_pct=round(mdd / W * 100, 1),
                   연평균이익_만원=round(s.sum() / 1e4 / 4.92)))
cbd = pd.DataFrame(cb)
cbd.to_csv(OUT / "t2_combined.csv", index=False, encoding="utf-8-sig")
say(cbd.to_string(index=False))

# ------------------------------------------------------------------ 그림
setup_font()
fig, ax = plt.subplots(1, 3, figsize=(15, 4.6), sharey=True)
for k, t in enumerate(("1430", "1500", "1519")):
    s = imp[imp.t == t]
    ms, p10, p90, mm = [], [], [], []
    for n in (1, 2, 3, 5, 8, 10, 15, 20, 30):
        v = s[f"c{n}"].dropna()
        ms.append(n); mm.append(v.mean()); p10.append(np.percentile(v, 10)); p90.append(np.percentile(v, 90))
    ax[k].fill_between(ms, p10, p90, color="#bdc3c7", alpha=0.5, label="실측 10~90% (5호가 안에 든 날만)")
    ax[k].plot(ms, mm, "ko-", ms=4, label="실측 평균")
    xs = np.arange(1, 101)
    for nm, st in (("자유 γ", "-"), ("γ=0.5", "--"), ("γ=1 (선형)", ":")):
        f, p = fits[(t, nm)]
        ax[k].plot(xs, f(xs, *p), st, lw=1.6, label=f"{nm}" + (f" (γ={p[2]:.2f})" if len(p) == 3 else ""))
    ax[k].axvline(20, color="gray", lw=0.7)
    ax[k].text(21, 0.2, "n>20 은 외삽", fontsize=8, color="gray")
    ax[k].set_title({"1430": "14:30 진입", "1500": "15:00 청산", "1519": "15:19 진입"}[t] + f" (스냅샷 {len(s)}개)")
    ax[k].set_xlabel("한 번에 낸 계약 수 n")
    ax[k].set_ylim(0, 6)
ax[0].set_ylabel("계약당 충격 c(n) (틱, 중간가 대비)")
ax[0].legend(fontsize=7, loc="upper left")
fig.text(0.01, 0.005, "[틱 기록] 근거: data/ticks/*_book5.csv.gz 호가 5단계 20일×매수·매도, 직전 줄 호가를 쓸어 평균가 계산. 화면 캡처 아님.", fontsize=7)
fig.tight_layout(rect=(0, 0.02, 1, 1))
fig.savefig(OUT / "t2_fig1_impact_fit.png", dpi=150)
plt.close(fig)

fig, ax = plt.subplots(2, 2, figsize=(13, 8.5))
for k, strat in enumerate(("A 15:19", "C 14:30")):
    e = info[strat]["gross"]
    noimp = NGRID * (e - info[strat]["fee"] - TICK * (1.0 if strat == "C 14:30" else 0.5))   # 충격 없는 기준: 백테스트 가정(약 1틱)
    for r_, (title, yscale) in enumerate((("거래당 총이익 (만원)", 1.0), ("계약당 이익 (pt)", None))):
        a_ = ax[r_, k]
        if r_ == 0:
            a_.plot(NGRID, noimp * PT_WON / 1e4, color="gray", ls="--", label="충격 안 넣음(백테스트 가정 1틱)")
            for form, st in (("자유 γ", "-"), ("γ=0.5", "--"), ("γ=1 (선형)", ":")):
                p = profit_curve(strat, form)
                a_.plot(NGRID, p * PT_WON / 1e4, st, lw=1.8, label=f"충격 넣음, {form}")
                i = int(np.argmax(p))
                if form == "자유 γ":
                    a_.plot(NGRID[i], p[i] * PT_WON / 1e4, "r*", ms=13)
                    a_.annotate(f"n*={NGRID[i]}", (NGRID[i], p[i] * PT_WON / 1e4), textcoords="offset points", xytext=(6, -14), color="r")
            p_lo = profit_curve(strat, "자유 γ", edge=e - info[strat]["se"])
            a_.plot(NGRID, p_lo * PT_WON / 1e4, color="#e67e22", lw=1.4, label="충격 넣음(자유 γ), 기대이익 -1표준오차")
        else:
            a_.plot(NGRID, np.full(len(NGRID), e - info[strat]["fee"] - TICK * (1.0 if strat == "C 14:30" else 0.5)), color="gray", ls="--")
            for form, st in (("자유 γ", "-"), ("γ=0.5", "--"), ("γ=1 (선형)", ":")):
                a_.plot(NGRID, profit_curve(strat, form) / NGRID, st, lw=1.8)
            a_.plot(NGRID, profit_curve(strat, "자유 γ", edge=e - info[strat]["se"]) / NGRID, color="#e67e22", lw=1.4)
        a_.axhline(0, color="k", lw=0.6)
        a_.axvline(20, color="gray", lw=0.6, ls=":")
        a_.set_title(f"{strat} — {title}")
        a_.set_xlabel("계약 수 n (20 넘는 곳은 충격 외삽)")
        if r_ == 0 and k == 0:
            a_.legend(fontsize=7)
fig.text(0.01, 0.005, "[백테스트+실측 충격] 근거: 1분봉 백테스트(비용 전 평균 A %.2fpt, C %.2fpt) 에서 수수료와 호가창 실측 충격 피팅. A 청산은 단일가라 6주차 0.5~0.7틱(20계약)을 가정. 화면 캡처 아님." % (info["A 15:19"]["gross"], info["C 14:30"]["gross"]), fontsize=7)
fig.tight_layout(rect=(0, 0.02, 1, 1))
fig.savefig(OUT / "t2_fig2_profit_by_n.png", dpi=150)
plt.close(fig)

fig, ax = plt.subplots(1, 2, figsize=(13, 4.8))
for strat, col in (("A 15:19", "#2c7fb8"), ("C 14:30", "#c0392b")):
    tr = trA if strat.startswith("A") else trC
    ns = np.arange(1, 61)
    mdd, worst = [], []
    for n in ns:
        x = trade_pnl_n(strat, tr, int(n)) * PT_WON
        eq = np.cumsum(x)
        mdd.append((eq - np.maximum.accumulate(eq)).min() / W * 100)
        worst.append(x.min() / W * 100)
    ax[0].plot(ns, mdd, color=col, label=f"{strat} 최대낙폭")
    ax[0].plot(ns, worst, color=col, ls="--", label=f"{strat} 가장 나쁜 거래")
ax[0].axvline(MARGIN_CAP, color="gray", ls=":")
ax[0].text(MARGIN_CAP + 0.5, -1, "주문가능 43", fontsize=8, color="gray")
ax[0].set_xlabel("계약 수 n")
ax[0].set_ylabel("모의계좌 1억 원 대비 (%)")
ax[0].set_title("n 계약일 때 5년 백테스트 낙폭 (충격 포함)")
ax[0].legend(fontsize=8)
nk = {s: [growth(s, trA if s.startswith("A") else trC, int(n)) * 100 for n in range(1, 101)] for s in ("A 15:19", "C 14:30")}
for strat, col in (("A 15:19", "#2c7fb8"), ("C 14:30", "#c0392b")):
    ax[1].plot(range(1, 101), nk[strat], color=col, label=strat)
    i = int(np.nanargmax(nk[strat]))
    ax[1].plot(i + 1, nk[strat][i], "*", color=col, ms=12)
ax[1].set_xlabel("계약 수 n")
ax[1].set_ylabel("거래 1회당 평균 로그성장 (%, 1억 기준)")
ax[1].set_title("Kelly: 평균 log(1+거래손익/자본) 이 최대인 n (★)")
ax[1].legend(fontsize=8)
ax[1].axhline(0, color="gray", lw=0.6)
fig.text(0.01, 0.005, "[백테스트] 근거: 1분봉 재현 거래(A 1,011건·C 156건, 손절10) + 실측 충격 비용. 자본은 가이드의 1억 원 가정. 화면 캡처 아님.", fontsize=7)
fig.tight_layout(rect=(0, 0.02, 1, 1))
fig.savefig(OUT / "t2_fig3_risk_caps.png", dpi=150)
plt.close(fig)

say("\n시험 횟수: 충격 함수 꼴 3개(자유 γ·γ=0.5·선형) × 시각 3곳, 기대이익 3수준(평균·−1SE·−2SE), 충격 3수준(기본·상위10%·단일가2배) 시나리오, n=1~100 전수, 나눠내기 k=1~7(30초 창).")
say("이 중 결과를 보고 고른 것은 없다(모든 조합을 표로 냈다). 다만 충격 함수의 계수는 20일(42~46개 스냅샷)에서 피팅한 것이라 표본이 작고, 모두 11월(변동이 큰 달)이다.")
(OUT / "task2_summary.txt").write_text(LOG.getvalue(), encoding="utf-8")


