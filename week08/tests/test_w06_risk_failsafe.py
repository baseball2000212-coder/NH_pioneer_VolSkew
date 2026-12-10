"""w06_risk 가 고장 나면 크게가 아니라 안 하게(2026-11-27)."""
from decimal import Decimal as D

import w06_risk as wr


def test_broken_state_is_halted(tmp_path):
    p = tmp_path / "state.json"
    p.write_text("{broken", encoding="utf-8")
    st = wr.load_state(p)
    assert st["halted"] is True and st["created"].startswith("broken_state_halted")


def test_missing_state_starts_empty(tmp_path):
    st = wr.load_state(tmp_path / "none.json")
    assert st["halted"] is False and st["trades"] == []


def test_missing_params_means_no_entry(tmp_path):
    params = wr.load_params(tmp_path / "none.json")
    n, stop, mode, info = wr.size_and_stop(params, {"trades": []}, [], {}, "buy", cap=20, fallback_stop=D("10"), drill=False)
    assert n == 0 and info["fallback"] in ("no_module", "no_params")


def _with_ar(fake, fn):
    old = wr.ar
    wr.ar = fake
    try:
        return fn()
    finally:
        wr.ar = old


def test_missing_module_means_no_entry():
    n, _, _, info = _with_ar(None, lambda: wr.size_and_stop({"stop": {}}, {"trades": []}, [], {}, "buy", cap=20, fallback_stop=D("10"), drill=False))
    assert n == 0 and info["fallback"] == "no_module"


def test_no_sigma_means_no_entry():
    class Fake:
        @staticmethod
        def entry_plan(params, bars, recent, halted):
            return {"sigma": None, "n0": 0, "n": 20, "reason": "no_bars"}
    n, _, _, info = _with_ar(Fake, lambda: wr.size_and_stop({"stop": {"k_sigma": 2.5}}, {"trades": []}, [], {}, "buy", cap=20, fallback_stop=D("10"), drill=False))
    assert n == 0 and info["fallback"] == "no_sigma"
