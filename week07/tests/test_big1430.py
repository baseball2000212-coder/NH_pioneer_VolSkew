"""14:30 큰 날 매매(research/desks/kq150/regime1430/live_1430.py)의 판단."""
import importlib.util
import unittest
from decimal import Decimal as D
from pathlib import Path

_P = Path(__file__).resolve().parents[1] / "live_1430.py"
_spec = importlib.util.spec_from_file_location("live_1430", _P)
m = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(m)


class TestBig1430(unittest.TestCase):
    def test_decide(self):
        self.assertEqual(m.decide(D("1000"), D("1030"))[0], 1)        # 정확히 +3% → 매매
        self.assertEqual(m.decide(D("1000"), D("1029.9"))[0], 0)
        self.assertEqual(m.decide(D("1000"), D("969"))[0], -1)
        self.assertEqual(m.decide(None, D("1000")), (0, None))
        self.assertEqual(m.decide(D("1092.4"), D("1162.0"))[0], 1)    # 11/11 형태: +6.4%


if __name__ == "__main__":
    unittest.main()
