"""아침 되돌림 시험(research/desks/kq_alpha/open_probe/open_probe.py)의 순수 계산."""
import importlib.util
import unittest
from decimal import Decimal as D
from pathlib import Path

_P = Path(__file__).resolve().parents[1] / "open_probe.py"
_spec = importlib.util.spec_from_file_location("open_probe", _P)
op = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(op)


class TestOpenProbe(unittest.TestCase):
    def test_direction_is_opposite_of_late_move(self):
        self.assertEqual(op.direction(D("1169.3"), D("1170.8")), -1)   # 11/11: 올랐으니 11/12 매도
        self.assertEqual(op.direction(D("1170.8"), D("1169.3")), 1)
        self.assertEqual(op.direction(D("1170.0"), D("1170.0")), 0)
        self.assertEqual(op.direction(None, D("1170.0")), 0)

    def test_net_pt_matches_team_convention(self):
        # 매도 1170.0 → 1168.0 되사기: +2.0 − 0.0098%×2338 − 0.1
        self.assertEqual(op.net_pt(-1, D("1170.0"), D("1168.0")), D("2.0") - D("0.000098") * D("2338.0") - D("0.1"))
        self.assertEqual(op.net_pt(1, D("100"), D("100"), D(0)), -D("0.000098") * D("200"))

    def test_adverse_ticks(self):
        self.assertEqual(op.adverse_ticks(1, D("1169.4"), D("1169.3")), D("1.0"))    # 매수가 1틱 비쌈 = 불리 +1
        self.assertEqual(op.adverse_ticks(-1, D("1169.2"), D("1169.3")), D("1.0"))   # 매도가 1틱 쌈 = 불리 +1
        self.assertEqual(op.adverse_ticks(-1, D("1169.5"), D("1169.3")), D("-2.0"))
        self.assertIsNone(op.adverse_ticks(1, None, D("1")))

    def test_late_keys_shift_on_late_close_day(self):
        # 평소: 마지막 봉 15:45 → 15:19·15:18·15:45
        self.assertEqual(op.late_keys(["0845", "1518", "1519", "1545"]), ("1519", "1518", "1545"))
        # 수능일(장 1시간 늦게 끝남): 마지막 봉 16:45 → 16:19·16:18·16:45 (15:45 장중 봉을 쓰지 않음)
        self.assertEqual(op.late_keys(["0945", "1545", "1618", "1619", "1645"]), ("1619", "1618", "1645"))
        self.assertIsNone(op.late_keys([]))

    def test_regime_filter_3pct(self):
        self.assertEqual(op.regime_ok(D("1000"), D("1020")), (True, D("2.000")))
        ok, r = op.regime_ok(D("1084.8"), D("1170.1"))          # 11/11 같은 +7% 날 → 다음 아침 쉼
        self.assertFalse(ok)
        self.assertGreater(r, 7)
        self.assertFalse(op.regime_ok(D("1000"), D("1030"))[0])  # 정확히 3% 는 쉼(백테스트와 같음)
        self.assertTrue(op.regime_ok(D("1000"), D("971"))[0])
        self.assertEqual(op.regime_ok(None, D("1000")), (False, None))

    def test_limit_price_on_tick_and_marketable(self):
        self.assertEqual(op.limit_price(-1, D("1170.8")), D("1088.8"))   # 1170.8×0.93 = 1088.844 → 내림 (±7%, 2026-11-24)
        self.assertEqual(op.limit_price(1, D("1170.8")), D("1252.8"))    # 1170.8×1.07 = 1252.756 → 올림
        self.assertEqual(op.limit_price(1, D("1041.8")), D("1114.8"))    # 11/24: 시가 1109.0 에 닿음


if __name__ == "__main__":
    unittest.main()
