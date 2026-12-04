"""7주차 그림: 누적 손익(백테스트), 운용사 타이머 주문 줄기. 이 폴더에서 python analysis/charts_w07.py"""
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd

HERE = Path(__file__).resolve().parents[1]
RES, SHOT = HERE / "results", HERE / "screenshots"
plt.rcParams["font.family"] = "Malgun Gothic"
plt.rcParams["axes.unicode_minus"] = False
ORANGE, GRAY, BLUE, INK = "#F28E2B", "#B8BCC2", "#4E79A7", "#333333"


def cum_pnl():
    t = pd.read_csv(RES / "backtest_trades.csv", dtype={"day": str})
    t["date"] = pd.to_datetime(t.day)
    fig, axs = plt.subplots(1, 2, figsize=(14, 4.8))
    for ax, (base, title) in zip(axs, (("A 15:19", "15:19 전략 (보통 날, 15:19 진입 → 15:45 종가)"),
                                       ("C 14:30", "14:30 전략 (큰 날, 14:30 진입 → 15:00)"))):
        for rule, color, lab in ((base + " 손절10", BLUE, "10pt 손절 포함 (실제 운영)"), (base, GRAY, "손절 없음")):
            x = t[t.rule == rule].sort_values("date")
            ax.plot(x.date, x.pnl_pt.cumsum(), color=color, lw=1.6 if color == BLUE else 1.2, label=lab)
        x = t[t.rule == base + " 손절10"]
        ax.set_title(f"{title}\n{len(x)}건, 합계 {x.pnl_pt.sum():+,.0f}pt (1계약, 1pt = 1만 원)", loc="left", fontsize=11.5)
        ax.set_ylabel("누적 손익 (pt)"); ax.grid(alpha=.25); ax.legend(frameon=False, loc="upper left")
    fig.text(0.01, -0.02, "코스닥150 선물 1분봉 2022-01 ~ 2026-12-04. 수수료 편도 0.0098% + 슬리피지 1틱(0.1pt).", fontsize=9.5, color=INK)
    fig.tight_layout()
    fig.savefig(SHOT / "01-backtest_cum_pnl.png", dpi=150, bbox_inches="tight")


def hm(s):
    return f"{int(s // 3600):02d}:{int(s % 3600 // 60):02d}"


def stream():
    o = pd.read_csv(RES / "orders_20261203_1400_1545.csv")
    o["ph"] = o.sod % 1
    st = (o.side == 1) & (o.qty == 7) & (o.ph >= 0.88) & (o.ph <= 0.96)
    fig, axs = plt.subplots(1, 2, figsize=(14, 4.8), gridspec_kw=dict(width_ratios=[1.25, 1]))
    ax = axs[0]
    a, b = 15 * 3600 + 30 * 60, 15 * 3600 + 31 * 60
    w = o[(o.sod >= a) & (o.sod < b) & (o.qty >= 5)]
    ws = w[st.loc[w.index]]
    wo = w[~st.loc[w.index]]
    ax.scatter(wo.sod - a, wo.qty, s=22, color=GRAY, label="다른 공격 주문(5계약 이상)")
    ax.scatter(ws.sod - a, ws.qty, s=70, color=ORANGE, zorder=5, label="같은 7계약 매수, 매 초 0.88~0.96 지점")
    ax.set_xlim(0, 60); ax.set_xticks(range(0, 61, 10)); ax.set_xticklabels(["15:30:00", ":10", ":20", ":30", ":40", ":50", "15:31:00"])
    ax.set_ylabel("주문 크기 (계약)"); ax.grid(alpha=.25); ax.legend(frameon=False, loc="upper right", fontsize=9.5)
    ax.set_title(f"12/03 15:30~15:31 1분 동안의 공격 주문 (주황 {len(ws)}건)", loc="left", fontsize=11.5)
    ax = axs[1]
    s = o[st]
    cnt = s.groupby((s.sod // 60).astype(int)).size()
    mins = range(14 * 60 + 30, 15 * 60 + 36)
    ax.bar([m - (14 * 60 + 30) for m in mins], [cnt.get(m, 0) for m in mins], color=ORANGE, width=0.85)
    ax.axvline(15 * 60 + 19 - (14 * 60 + 30), color=INK, ls="--", lw=1)
    ax.text(15 * 60 + 19 - (14 * 60 + 30) - 0.6, ax.get_ylim()[1] * 0.92, "15:19 진입", ha="right", fontsize=9.5)
    ticks = list(range(0, 66, 10))
    ax.set_xticks(ticks); ax.set_xticklabels([f"{(14 * 60 + 30 + t) // 60}:{(14 * 60 + 30 + t) % 60:02d}" for t in ticks])
    ax.set_ylabel("1분당 건수"); ax.grid(alpha=.25, axis="y")
    ax.set_title(f"같은 주문이 1분에 몇 번 나왔나 (12/03, 모두 {len(s)}건)\n15:26 에 시작, 15:27~15:33 은 1분에 15~23번", loc="left", fontsize=11.5)
    fig.tight_layout()
    fig.savefig(SHOT / "02-algo_stream_20261203.png", dpi=150, bbox_inches="tight")


if __name__ == "__main__":
    cum_pnl()
    stream()
    print("그림 저장:", sorted(p.name for p in SHOT.glob("*.png")))


def server_map():
    """도쿄(지금 Oracle 서버) → 서울(AWS 이전 계획), NH 서버(서울)."""
    import cartopy.crs as ccrs
    import cartopy.feature as cf
    fig = plt.figure(figsize=(10, 6.2))
    ax = plt.axes(projection=ccrs.PlateCarree())
    ax.set_extent([123.5, 142.5, 31.0, 40.5])
    ax.add_feature(cf.LAND.with_scale("50m"), facecolor="#EEF0F2")
    ax.add_feature(cf.OCEAN.with_scale("50m"), facecolor="#DCE8F3")
    ax.add_feature(cf.COASTLINE.with_scale("50m"), lw=0.6, edgecolor="#8A9099")
    tokyo, seoul, nh = (139.69, 35.68), (126.98, 37.57), (126.92, 37.52)
    ax.plot(*tokyo, "o", ms=11, color=GRAY, mec=INK, transform=ccrs.PlateCarree(), zorder=5)
    ax.plot(*seoul, "o", ms=13, color=ORANGE, mec=INK, transform=ccrs.PlateCarree(), zorder=6)
    ax.annotate("", xy=(seoul[0] + 0.5, seoul[1] - 0.15), xytext=(tokyo[0] - 0.5, tokyo[1] + 0.1),
                xycoords=ccrs.PlateCarree()._as_mpl_transform(ax),
                arrowprops=dict(arrowstyle="-|>", lw=2.6, color=ORANGE, connectionstyle="arc3,rad=0.25"), zorder=4)
    ax.text(tokyo[0] - 0.2, tokyo[1] - 0.9, "지금: Oracle 도쿄 서버\nNH 와 왕복 약 0.035초", ha="center", va="top", fontsize=11,
            transform=ccrs.PlateCarree(), bbox=dict(fc="white", ec=GRAY, boxstyle="round,pad=0.4"))
    ax.text(seoul[0] + 0.3, seoul[1] + 1.1, "다음 주: AWS 서울 서버 (6개월 무료)\nNH 서버와 같은 서울\n한국 안에서 잰 왕복 약 0.005초", ha="left", va="bottom",
            fontsize=11, transform=ccrs.PlateCarree(), bbox=dict(fc="white", ec=ORANGE, boxstyle="round,pad=0.4"))
    ax.text(132.8, 36.9, "주문 내는 부분만 옮김\n(시세 기록은 도쿄에 둠)", ha="center", fontsize=10.5, color=INK, transform=ccrs.PlateCarree())
    ax.set_title("주문 서버를 도쿄에서 서울로: NH 서버와의 거리 줄이기", loc="left", fontsize=13)
    ax.text(0, -0.05, "왕복 시간은 11/27 측정(이미 연결된 상태에서 요청 하나). AWS 서울 서버의 실제 값은 다음 주에 같은 방법으로 잽니다.", fontsize=9, color=INK, transform=ax.transAxes, va="top")
    fig.savefig(SHOT / "03-server_tokyo_to_seoul.png", dpi=150, bbox_inches="tight")


if __name__ == "__main__":
    server_map()
