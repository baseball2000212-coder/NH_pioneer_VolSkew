"""1분봉 → 백테스트 일별 입력표(results/backtest_input_daily.csv). 표준 라이브러리만 쓴다.

    python analysis/build_backtest_input.py                       # week08 폴더에서
    python analysis/build_backtest_input.py --src <1분봉.csv.gz> --start 20251016 --end 20261026

1분봉 자료:
    - NH 차트 API 코스닥150 연결선물 1분봉(2022-01-03~2026-12-04). 서버 data/ext/nh_kq150_1m/YYYYMMDD.csv 를 한 파일로 묶은 것.
    - 기본 위치는 analysis/volskew/task1_data/data/kq150_1m_2022_2026.csv.gz (volskew 과제와 같은 파일). 용량 때문에 저장소에는 없다.
    - 칸: date, time(HH:MM), open, high, low, close, volume. 봉 이름은 시작 시각이다(15:34 봉 = 마지막 연속매매 봉, 15:45 봉 = 종가 단일가).

만드는 칸은 서버 입력표(data/ext/nh_kq150_1m/daily_input.csv, kq150/history.py build)와 같다.
    - prev_close = 전 거래일 15:45 봉 종가
    - p1519·o1520·hi_/lo_ = week02 규칙(15:19 판단, 15:20 진입, 15:20~ 고저)
    - p1518·o1519·hi1519_/lo1519_ = 2026-11-11 부터 규칙(15:18 판단, 15:19 진입, 15:19~ 고저)
    - code 는 연결선물이라 'CONT'
제외: 첫날, 만기일(3·6·9·12월 둘째 목요일, 휴장이면 그 전 거래일)과 그 다음 날,
      마지막 봉이 15:45 가 아닌 날(수능일 등)과 그 다음 날, 15:19·15:20·15:45 봉이 없는 날.
기본 기간 20251016~20261026 은 예전 KIS 입력표와 같다.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import sys
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

HERE = Path(__file__).resolve().parent
WEEK = HERE.parent
SRC = HERE / "volskew" / "task1_data" / "data" / "kq150_1m_2022_2026.csv.gz"
OUT = WEEK / "results" / "backtest_input_daily.csv"
CONT_BARS = ("1525", "1530", "1534")
COLS = ["date", "code", "prev_close", "p1519", "o1520", "c1525", "c1530", "c1534", "c1545",
        "hi_1525", "lo_1525", "hi_1530", "lo_1530", "hi_1534", "lo_1534",
        "p1518", "o1519", "hi1519_1525", "lo1519_1525", "hi1519_1530", "lo1519_1530", "hi1519_1534", "lo1519_1534"]


def load_bars(src: Path) -> dict[str, dict[str, dict[str, str]]]:
    """날짜 → {HHMM: 봉}. 봉 순서는 파일 순서 그대로."""
    days: dict[str, dict[str, dict[str, str]]] = {}
    opener = gzip.open if src.suffix == ".gz" else open
    with opener(src, "rt", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            days.setdefault(row["date"], {})[row["time"].replace(":", "")] = row
    return dict(sorted(days.items()))


def expiry_days(trading_days: list[str]) -> set[str]:
    """3·6·9·12월 둘째 목요일. 휴장이면 그 달 안의 전 거래일. 자료 끝보다 뒤인 만기는 보지 않는다."""
    out = set()
    for y in sorted({int(d[:4]) for d in trading_days}):
        for m in (3, 6, 9, 12):
            first = date(y, m, 1)
            thu2 = (first + timedelta(days=(3 - first.weekday()) % 7 + 7)).strftime("%Y%m%d")
            if thu2 > trading_days[-1]:
                continue
            cand = [d for d in trading_days if d <= thu2]
            if cand and cand[-1][:6] == f"{y}{m:02d}":
                out.add(cand[-1])
    return out


def _hi_lo(bars: dict[str, dict[str, str]], start: str, end: str) -> tuple[str, str]:
    w = [b for k, b in bars.items() if start <= k <= end]
    if not w:
        return "", ""
    return max((b["high"] for b in w), key=Decimal), min((b["low"] for b in w), key=Decimal)


def build(days: dict[str, dict[str, dict[str, str]]], start: str, end: str) -> tuple[list[dict[str, str]], dict[str, int]]:
    keys = list(days)
    exp = expiry_days(keys)
    regular = {d: bool(b) and list(b)[-1] == "1545" for d, b in days.items()}
    rows: list[dict[str, str]] = []
    skipped = {"first": 0, "missing": 0, "expiry": 0, "after_expiry": 0, "odd_session": 0, "after_odd": 0}
    for i, day in enumerate(keys):
        if not start <= day <= end:
            continue
        if i == 0:
            skipped["first"] += 1
            continue
        b, prev_day = days[day], keys[i - 1]
        prev = days[prev_day]
        if day in exp:
            skipped["expiry"] += 1
            continue
        if prev_day in exp:
            skipped["after_expiry"] += 1
            continue
        if not regular[day]:
            skipped["odd_session"] += 1
            continue
        if not regular[prev_day]:
            skipped["after_odd"] += 1
            continue
        if not {"1519", "1520", "1545"} <= b.keys() or "1545" not in prev:
            skipped["missing"] += 1
            continue
        r = {"date": day, "code": "CONT", "prev_close": prev["1545"]["close"], "p1519": b["1519"]["close"],
             "o1520": b["1520"]["open"], "c1545": b["1545"]["close"],
             "p1518": b["1518"]["close"] if "1518" in b else "", "o1519": b["1519"]["open"]}
        for k in CONT_BARS:
            r[f"c{k}"] = b[k]["close"] if k in b else ""
            r[f"hi_{k}"], r[f"lo_{k}"] = _hi_lo(b, "1520", k)
            r[f"hi1519_{k}"], r[f"lo1519_{k}"] = _hi_lo(b, "1519", k)
        rows.append(r)
    return rows, skipped


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--src", type=Path, default=SRC, help="1분봉 csv(.gz)")
    ap.add_argument("--out", type=Path, default=OUT)
    ap.add_argument("--start", default="20251016")
    ap.add_argument("--end", default="20261026")
    args = ap.parse_args(argv)
    if not args.src.exists():
        print(f"1분봉 파일이 없습니다: {args.src}", file=sys.stderr)
        return 1
    rows, skipped = build(load_bars(args.src), args.start, args.end)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", encoding="utf-8", newline="") as handle:
        w = csv.DictWriter(handle, fieldnames=COLS, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    first, last = (rows[0]["date"], rows[-1]["date"]) if rows else ("-", "-")
    print(f"입력표 {len(rows)}일 ({first}~{last}) → {args.out}, 제외 {skipped}")
    return 0


if __name__ == "__main__":
    for _stream in (sys.stdout, sys.stderr):
        if hasattr(_stream, "reconfigure"):
            _stream.reconfigure(encoding="utf-8")
    sys.exit(main())
