"""장중 틱·호가 기록기 — NH 웹소켓 KA(체결)·KB(호가)를 받아 그대로 저장한다. 주문은 내지 않는다.

  python recorder.py                 # week08 폴더에서. 오늘 근월물만 15:50 까지 (다음 월물은 2026-11-08부터 안 받음)
  python recorder.py --until 15:50 --kospi200
설정: 환경변수 NHFUTURES_CONFIG (키 파일 경로). 키 값은 출력하지 않는다.

저장: 이 폴더 data/ticks/YYYYMMDD/<종목코드>.jsonl → 끝나면 .jsonl.gz
  한 줄 = 받은 메시지 하나 {"t": 받은 시각(KST, ms), "api": "KA"|"KB"|..., "sym": 코드, ...본문 그대로}
쓰임: 15:20 진입·15:34:30 청산의 실제 호가·체결로 슬리피지 추정, KIS 1분봉과 대조, 다른 장중 전략 연구.

동시호가(15:35~15:45) 예상체결가:
  - 웹소켓 KB 의 est_exec_pric 에 이미 온다(2026-11-06 기록 확인, 장중엔 ""). 예상체결수량 필드는 없다.
  - 그래서 15:34:30~15:45:30 동안 REST domestic/price-expect-fill(국내_종목예상체결가)을 1.5초마다 조회해
    같은 파일에 api="EXP" 줄로 저장한다(조회만, 주문 없음). 실패해도 웹소켓 기록은 계속한다. --no-exp 로 끈다.
  - 읽기: expected_series(rows) → KB·EXP 의 (시각, 출처, 예상가, 예상수량).
"""
from __future__ import annotations

import argparse
import asyncio
import gzip
import json
import shutil
import sys
import threading
from collections import Counter
from datetime import datetime, time, timedelta
from pathlib import Path
from typing import Any, Callable

HERE = Path(__file__).resolve().parent
ROOT = HERE          # 제출본: 한 폴더. 기본 저장 위치 = 이 폴더 data/ticks
sys.path.insert(0, str(HERE))

from nhapi.timeutil import now_kst  # noqa: E402

FLUSH_EVERY_S = 1.0


class TickWriter:
    """메시지를 종목별 파일에 한 줄씩 쓴다. 1초마다 flush, close() 때 gzip."""

    def __init__(self, out_root: Path, *, clock: Callable[[], datetime] = now_kst) -> None:
        self.out_root, self.clock = Path(out_root), clock
        self.counts: Counter = Counter()
        self._files: dict[Path, Any] = {}
        self._last_flush = clock()
        self._lock = threading.Lock()

    def _path(self, sym: str, now: datetime) -> Path:
        return self.out_root / now.strftime("%Y%m%d") / f"{sym or 'account'}.jsonl"

    def on_message(self, api_id: str, sym: str, body: dict[str, Any]) -> None:
        now = self.clock()
        line = json.dumps({"t": now.isoformat(timespec="milliseconds"), "api": api_id, "sym": sym, **body},
                          ensure_ascii=False, default=str)
        with self._lock:
            p = self._path(sym, now)
            f = self._files.get(p)
            if f is None:
                p.parent.mkdir(parents=True, exist_ok=True)
                f = self._files[p] = p.open("a", encoding="utf-8", newline="\n")
            f.write(line + "\n")
            self.counts[api_id] += 1
            if (now - self._last_flush).total_seconds() >= FLUSH_EVERY_S:
                for h in self._files.values():
                    h.flush()
                self._last_flush = now

    def close(self, compress: bool = True) -> list[Path]:
        """파일을 닫고 gzip 으로 바꾼다. 같은 날 다시 켜서 이어 쓴 경우 기존 .gz 뒤에 붙인다."""
        out = []
        with self._lock:
            for p, f in self._files.items():
                f.close()
                if compress:
                    gz = p.with_suffix(".jsonl.gz")
                    with p.open("rb") as src, gzip.open(gz, "ab") as dst:
                        shutil.copyfileobj(src, dst)
                    p.unlink()
                    out.append(gz)
                else:
                    out.append(p)
            self._files.clear()
        return out


def read_ticks(path: Path) -> list[dict]:
    """기록 파일(.jsonl 또는 .jsonl.gz) 읽기."""
    opener = gzip.open if str(path).endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


# ---------------------------------------------------------------- 동시호가 예상체결가 (REST 조회만)

EXP_API = "domestic_price-expect-fill"
#: 요청 본문 후보. 명세가 없어 domestic_price 와 같은 {"sym"} 를 먼저 쓰고, 거부되면 호가 API 처럼 exch_cd 를 붙여 본다.
EXP_PAYLOADS: tuple[Callable[[str], dict], ...] = (
    lambda s: {"sym": s},
    lambda s: {"sym": s, "exch_cd": "KSP"},
)
EXP_WINDOW = ("15:34:30", "15:45:30")
EXP_INTERVAL_S = 1.5
EXP_SLOW_S = 10.0          # 연속 실패가 쌓이면 이 간격으로 늦춘다
EXP_SLOW_AFTER = 5
_RESERVED = ("t", "api", "sym")


class ExpectPoller:
    """start~end 동안 종목마다 예상체결가 REST 를 interval 초 간격으로 조회해 writer 에 api="EXP" 로 넘긴다.

    query(api_id, payload) → 응답 본문(dict). 예외는 모두 삼키고 센다(기록기 본업을 막지 않는다).
    주문 API 는 부르지 않는다(EXP_API 고정, Client.query 는 주문 API 를 거부한다).
    """

    def __init__(self, query: Callable[[str, dict], Any], write: Callable[[str, str, dict], None], syms: list[str],
                 start: datetime, end: datetime, *, interval: float = EXP_INTERVAL_S,
                 clock: Callable[[], datetime] = now_kst, journal: Any = None) -> None:
        self.query, self.write, self.syms = query, write, list(syms)
        self.start, self.end, self.interval, self.clock, self.journal = start, end, interval, clock, journal
        self.variant = 0               # EXP_PAYLOADS 중 지금 쓰는 것
        self.confirmed = False         # 한 번이라도 성공했으면 variant 를 고정
        self.ok = 0
        self.fail = 0
        self.fail_streak = 0

    def _log(self, name: str, **kw: Any) -> None:
        if self.journal is not None:
            try:
                self.journal.event(name, **kw)
            except Exception:  # noqa: BLE001
                pass

    def poll_once(self) -> int:
        """종목마다 한 번씩 조회. 성공 건수를 돌려준다."""
        n = 0
        for sym in self.syms:
            req_t = self.clock()
            try:
                body = self.query(EXP_API, EXP_PAYLOADS[self.variant](sym))
            except Exception as exc:  # noqa: BLE001
                self.fail += 1
                self.fail_streak += 1
                msg = f"{type(exc).__name__}: {exc}"
                try:
                    from nhapi.masking import mask_text
                    msg = mask_text(msg)
                except Exception:  # noqa: BLE001
                    pass
                if self.fail <= 3 or self.fail % 50 == 0:
                    self._log("exp_error", text=msg[:300], variant=self.variant, n_fail=self.fail)
                if not self.confirmed and self.variant + 1 < len(EXP_PAYLOADS):
                    self.variant += 1
                    self._log("exp_variant", text="요청 본문 후보를 바꿉니다", variant=self.variant)
                continue
            flat: dict[str, Any] = {}
            if isinstance(body, dict):
                for k, v in body.items():
                    flat[f"rsp_{k}" if k in _RESERVED else k] = v
            else:
                flat["raw"] = body
            flat["req_t"] = req_t.isoformat(timespec="milliseconds")
            self.write("EXP", sym, flat)
            if not self.confirmed:
                self.confirmed = True
                self._log("exp_ok", text="예상체결가 조회 성공", variant=self.variant, keys=sorted(flat)[:80])
            self.ok += 1
            self.fail_streak = 0
            n += 1
        return n

    def run(self, wait: Callable[[float], bool]) -> None:
        """wait(초) 는 멈추라는 신호가 오면 True (threading.Event.wait 와 같다)."""
        while True:
            now = self.clock()
            if now > self.end:
                break
            if now < self.start:
                if wait(min(30.0, (self.start - now).total_seconds())):
                    break
                continue
            t0 = self.clock()
            self.poll_once()
            gap = EXP_SLOW_S if self.fail_streak >= EXP_SLOW_AFTER * max(1, len(self.syms)) else self.interval
            if wait(max(0.05, gap - (self.clock() - t0).total_seconds())):
                break
        self._log("exp_end", text="예상체결가 조회 끝", ok=self.ok, fail=self.fail, variant=self.variant)


def _num(x: Any) -> float | None:
    try:
        v = float(str(x).replace(",", ""))
    except (TypeError, ValueError):
        return None
    return v if v > 0 else None


def _pick(row: dict, exact: tuple[str, ...], must: tuple[str, ...], any_of: tuple[str, ...]) -> float | None:
    for k in exact:
        if k in row and _num(row[k]) is not None:
            return _num(row[k])
    for k in sorted(row):
        lk = k.lower()
        if any(lk.endswith(x) for x in ("_clr", "_rt", "_chg", "_diff", "_pre")):
            continue                              # 색·등락률·대비는 값이 아니다
        if all(m in lk for m in must) and any(a in lk for a in any_of) and _num(row[k]) is not None:
            return _num(row[k])
    return None


def expected_series(rows: list[dict]) -> list[dict]:
    """기록에서 동시호가 예상체결가 줄만 뽑는다 → [{"t", "src": "KB"|"EXP", "price", "qty"}].

    KB: est_exec_pric(장중엔 "", 동시호가 중 값). 수량 필드는 없다(qty None).
    EXP: REST 응답 필드명이 아직 확인 전이라 est/expt/expect + pric·qty 가 든 이름을 찾는다(월요일 확인 뒤 고정할 것).
    """
    out = []
    for r in rows:
        api = r.get("api")
        if api == "KB":
            p = _num(r.get("est_exec_pric"))
            if p is not None:
                out.append({"t": r["t"], "src": "KB", "price": p, "qty": None})
        elif api == "EXP":
            body = {k: v for k, v in r.items() if k not in ("t", "api", "sym", "req_t")}
            occ = body.get("Occurs1")             # 국내 조회 응답은 줄 목록이 Occurs1(occurs1_*)에 오기도 한다
            if isinstance(occ, list) and occ and isinstance(occ[0], dict):
                body = {**occ[0], **{k: v for k, v in body.items() if k != "Occurs1"}}
            p = _pick(body, ("est_exec_pric", "expt_exec_pric"), ("pric",), ("est", "expt", "expect", "antc"))
            q = _pick(body, ("est_exec_qty", "expt_exec_qty"), ("qty",), ("est", "expt", "expect", "antc"))
            if p is not None or q is not None:
                out.append({"t": r["t"], "src": "EXP", "price": p, "qty": q})
    return out


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--until", default="15:50", help="이 시각(KST)에 멈춘다")
    ap.add_argument("--kospi200", action="store_true", help="코스피200 근월물도 기록")
    ap.add_argument("--mini", action="store_true", help="미니 코스피200 근월물도 기록")
    ap.add_argument("--out", default=str(ROOT / "data" / "ticks"))
    ap.add_argument("--no-exp", action="store_true", help="동시호가 예상체결가 REST 조회를 끈다")
    ap.add_argument("--exp-from", default=EXP_WINDOW[0])
    ap.add_argument("--exp-to", default=EXP_WINDOW[1])
    ap.add_argument("--exp-interval", type=float, default=EXP_INTERVAL_S, help="종목마다 조회 간격(초)")
    a = ap.parse_args(argv)

    from nhapi import Client, Journal, load_config
    from nhapi.instruments import MasterStore
    from nhapi.ws import Feed, StreamClient
    from contract import KOSDAQ150, KOSPI200, futures_by_expiry, plan_day
    MINI_KOSPI200 = "05"

    def pd_bday(d, n):
        x = d
        while n > 0:
            x += timedelta(days=1)
            if x.weekday() < 5:
                n -= 1
        return x

    cfg = load_config()
    store = MasterStore(HERE / ".nhapi_cache")
    store.download()
    index = store.load()
    today = now_kst().date()
    plan = plan_day(index, today, product_key=KOSDAQ150)
    # 2026-12-09 사용자 "지금부터 3월물도 받아": 근월물 + 다음 월물 + 둘 사이 캘린더 스프레드 종목(롤 매매 연구).
    # (2026-11-08 '다음 월물은 받지 않는다'를 대체.) 스프레드 종목 구독이 거절되면 ws 가 기록만 남기고 건너뛴다.
    syms = list(plan.record[:2])
    if len(syms) == 2:
        sp = f"D06{syms[0][3:5]}{syms[1][3:5]}S"
        if index.by_code(sp) is not None:
            syms.append(sp)
    if a.kospi200:
        k2 = [i for i in futures_by_expiry(index, KOSPI200) if i.exp_ym[:8] >= today.strftime("%Y%m%d")]
        syms += [k2[0].code] if k2 else []
    if a.mini:
        # 미니 코스피200(상품 05)은 매월 만기. 만기 2영업일 전부터는 다음 월물로 (구독 한도 20건 안에 들도록 1종목만)
        cut = (pd_bday(today, 2)).strftime("%Y%m%d")
        mk = [i for i in futures_by_expiry(index, MINI_KOSPI200) if i.exp_ym[:8] > cut]
        syms += [mk[0].code] if mk else []
    if not syms:
        print("기록할 종목이 없습니다:", plan.reason)
        return 1
    stop_at = datetime.combine(today, time.fromisoformat(a.until), tzinfo=now_kst().tzinfo)
    journal = Journal(Path(a.out) / today.strftime("%Y%m%d") / "recorder_journal.jsonl", f"rec-{today:%Y%m%d}", mode="record", sym=",".join(syms))
    writer = TickWriter(Path(a.out))
    print(f"기록 시작: {syms} → {a.out} (멈춤 {a.until}), 오늘 매매 판단: {plan.trade} ({plan.reason})")

    stop_exp = threading.Event()

    async def run() -> None:
        with Client(cfg) as client:
            stream = StreamClient(cfg, client.tokens, "domestic", on_message=writer.on_message,
                                  on_state=lambda s, d: journal.event("ws_state", d, state=s), journal=journal)
            for s in syms:
                await stream.subscribe(Feed("KA", s))
                await stream.subscribe(Feed("KB", s))
            task = asyncio.create_task(stream.run())
            exp_thread = None
            if not a.no_exp:
                tz = now_kst().tzinfo
                poller = ExpectPoller(lambda api, payload: client.query(api, payload, retries=0).body, writer.on_message,
                                      list(plan.record), datetime.combine(today, time.fromisoformat(a.exp_from), tzinfo=tz),
                                      min(stop_at, datetime.combine(today, time.fromisoformat(a.exp_to), tzinfo=tz)),
                                      interval=a.exp_interval, journal=journal)
                exp_thread = threading.Thread(target=poller.run, args=(stop_exp.wait,), name="exp-poller", daemon=True)
                exp_thread.start()
            last_report = now_kst()
            while now_kst() < stop_at and not task.done():
                await asyncio.sleep(1.0)
                if now_kst() - last_report >= timedelta(minutes=5):
                    last_report = now_kst()
                    journal.event("recorder_status", "기록 중", counts=dict(writer.counts), state=stream.state,
                                  frames=dict(stream.frames))
                    print(now_kst().strftime("%H:%M:%S"), dict(writer.counts), stream.state)
            journal.event("ws_frames", "받은 프레임 분류", frames=dict(stream.frames), drop_samples=stream.drop_samples)
            stop_exp.set()
            if exp_thread is not None:
                exp_thread.join(timeout=15)        # 진행 중인 조회 하나(최대 10초 시간 초과)는 끝내고 닫는다
            await stream.stop()
            if not task.done():
                task.cancel()

    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        print("Ctrl+C — 멈춥니다")
    finally:
        stop_exp.set()
        files = writer.close()
        journal.event("recorder_end", "기록 끝", counts=dict(writer.counts), files=[str(f) for f in files])
        print("저장:", *files, sep="\n  ")
    return 0


if __name__ == "__main__":
    sys.exit(main())
