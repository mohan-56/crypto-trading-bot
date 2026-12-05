import unittest

from src.backtester import PreparedData, grid_for, run_grid, walk_forward
from tests.test_backtest_equivalence import random_walk_frame


def data():
    return {"A": PreparedData(random_walk_frame(11, n=2500)), "B": PreparedData(random_walk_frame(12, n=2500))}


class WalkForwardTests(unittest.TestCase):
    def test_window_layout(self):
        res = walk_forward(data(), "pullback", train_frac=0.5, test_frac=0.1, min_trades=0)
        self.assertEqual(len(res), 5)
        for r in res:
            self.assertAlmostEqual(r.train[1], r.test[0])               # test starts where train ends
            self.assertAlmostEqual(r.train[1] - r.train[0], 0.5)
            self.assertAlmostEqual(r.test[1] - r.test[0], 0.1)
        for a, b in zip(res, res[1:], strict=False):
            self.assertAlmostEqual(a.test[1], b.test[0])                # test windows are contiguous
            self.assertLessEqual(a.test[1], b.test[0] + 1e-9)           # ... and never overlap

    def test_params_come_from_the_grid(self):
        res = walk_forward(data(), "pullback", min_trades=0)
        self.assertTrue(all(r.params in grid_for("pullback") for r in res))

    def test_test_stats_match_applying_the_params_to_the_test_slice(self):
        d = data()
        r = walk_forward(d, "pullback", min_trades=0)[0]
        (_, expected), = run_grid(d, r.test[0], r.test[1], [r.params], "pullback")
        self.assertEqual(r.test_stats, expected)

    def test_chosen_params_were_best_on_the_train_slice(self):
        d = data()
        r = walk_forward(d, "pullback", min_trades=0)[0]
        train = run_grid(d, r.train[0], r.train[1], grid_for("pullback"), "pullback")
        best = max(m["return_pct"] for _, m in train)
        self.assertAlmostEqual(r.train_return_pct, best)

    def test_min_trades_excludes_thin_parameter_sets(self):
        d = data()
        res = walk_forward(d, "pullback", min_trades=10_000)            # impossible: nothing qualifies
        self.assertEqual(res, [])


if __name__ == "__main__":
    unittest.main()
