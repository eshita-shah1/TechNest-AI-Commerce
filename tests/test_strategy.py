"""WS4 pure strategy tests (seller/tn_strategy.py): schedule, planned total, signals, rules A3-A5 and F1-F4.

Run from the project root:  python -B -m unittest discover -s tests -v
"""
import ast
import dataclasses
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[1]
SELLER = ROOT / "seller"
if str(SELLER) not in sys.path:
    sys.path.insert(0, str(SELLER))

import tn_strategy as ts               # noqa: E402

P = ts.DEFAULT_PARAMS
R = 10
F, L = 4837, 6447          # 2 x S012 + 1 x S004


def bid(valid=False, compliant=False, total=None):
    return ts.BidView(valid=valid, compliant=compliant, total=total)


class Hygiene(unittest.TestCase):

    def test_python39_grammar_and_stdlib_imports(self):
        source = (SELLER / "tn_strategy.py").read_text(encoding="utf-8")
        tree = ast.parse(source, feature_version=(3, 9))
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom):
                imported.add(node.module.split(".")[0])
        self.assertTrue(imported <= {"math", "dataclasses", "typing"}, imported)

    def test_frozen_ws7_defaults(self):
        """WS7 freeze: candidate B (fa444969dbe0). WS4 v1 had beta 1.5 and hedge_level 0.5; all else unchanged."""
        self.assertEqual(dataclasses.asdict(P), {
            "open_level": 1.0, "end_level": 0.0, "beta": 2.0, "reciprocity_weight": 0.0, "accept_tolerance": 0.0,
            "final_offer_gap": 0.90, "hedge_round": 5, "hedge_level": 0.40, "projection_window": 3,
            "match_bid_enabled": True, "partial_basket_enabled": False, "redistribution_max_states": 2048})
        with self.assertRaises(dataclasses.FrozenInstanceError):
            P.beta = 1.5


class Schedule(unittest.TestCase):

    def test_position_shape_and_hedge(self):
        self.assertEqual(ts.position(1, R), 1.0)
        self.assertAlmostEqual(ts.position(4, R), 1 - (3 / 9) ** 2.0)    # before the hedge round
        self.assertEqual(ts.position(5, R), 0.40)                      # hedge: 1-(4/9)^2 = 0.80 -> 0.40
        self.assertEqual(ts.position(6, R), 0.40)
        self.assertAlmostEqual(ts.position(9, R), 1 - (8 / 9) ** 2.0)    # 0.21, already below the hedge level
        self.assertEqual(ts.position(10, R), 0.0)
        values = [ts.position(r, R) for r in range(1, 11)]
        self.assertEqual(values, sorted(values, reverse=True))
        no_hedge = dataclasses.replace(P, hedge_round=None)
        self.assertAlmostEqual(ts.position(5, R, no_hedge), 1 - (4 / 9) ** 2.0)
        self.assertEqual(ts.position(1, 1), 0.0)
        self.assertEqual(ts.position(99, R), 0.0)

    def test_planned_total_bounds(self):
        for r in range(1, 12):
            for cap in (L, 6000, F):
                plan = ts.planned_total(F, L, cap, r, R)
                self.assertLessEqual(plan, cap)
                self.assertGreaterEqual(plan, F)
        self.assertEqual(ts.planned_total(F, L, L, 1, R), L)
        self.assertEqual(ts.planned_total(F, L, 5000, 1, R), 5000)
        self.assertEqual(ts.planned_total(F, F, F, 3, R), F)

    def test_reciprocity_is_off_by_default_and_bounded_when_on(self):
        self.assertEqual(ts.planned_total(F, L, L, 2, R, P, 0.2), ts.planned_total(F, L, L, 2, R, P, 0.0))
        on = dataclasses.replace(P, reciprocity_weight=0.5)
        self.assertLess(ts.planned_total(F, L, L, 2, R, on, 0.05), ts.planned_total(F, L, L, 2, R, on, 0.0))
        self.assertGreaterEqual(ts.planned_total(F, L, L, 2, R, on, 10.0), F)


class Signals(unittest.TestCase):

    def test_bid_record_ratio_and_concession(self):
        bids = [ts.BidRecord(2, 3000, 6000), ts.BidRecord(3, 3600, 6000)]
        self.assertEqual(bids[0].ratio, 0.5)
        self.assertAlmostEqual(ts.buyer_concession(bids), 0.1)
        self.assertEqual(ts.buyer_concession(bids[:1]), 0.0)

    def test_projection(self):
        self.assertIsNone(ts.projected_ratio([], R, 3))
        self.assertEqual(ts.projected_ratio([ts.BidRecord(4, 3000, 6000)], R, 3), 0.5)
        line = [ts.BidRecord(r, 6000 * (0.4 + 0.05 * r), 6000) for r in (5, 6, 7, 8)]
        self.assertAlmostEqual(ts.projected_ratio(line, R, 3), 0.9)          # 0.4 + 0.05 * 10
        same_round = [ts.BidRecord(5, 3000, 6000), ts.BidRecord(5, 3300, 6000)]
        self.assertAlmostEqual(ts.projected_ratio(same_round, R, 3), 0.55)

    def test_f3_plausibility_is_share_of_list_after_a_shrink(self):
        """A bid recorded on an older, larger basket is compared by its ratio, never by its raw total (decision 5)."""
        old_big_basket_bid = ts.BidRecord(9, 5800, 6447)                  # ratio 0.90 on the 3-line basket
        f_new, l_new = 4050, 5398                                          # basket shrank to 2 x S012
        self.assertTrue(ts.final_offer_plausible(f_new, l_new, [old_big_basket_bid], R))
        low = ts.BidRecord(9, 3000, 6447)                                  # raw 3000 < F_new but ratio 0.465
        self.assertFalse(ts.final_offer_plausible(f_new, l_new, [low], R))
        self.assertFalse(ts.final_offer_plausible(f_new, l_new, [], R))


class Rules(unittest.TestCase):

    def decide(self, r, b, cap=6000, plan=5600, history=(), has_offered=True, params=P):
        return ts.decide(r, R, F, L, cap, plan, b, list(history), has_offered, params)

    def test_a3_accept_any_compliant_bid_at_or_above_plan_even_above_cap(self):
        self.assertEqual(self.decide(4, bid(True, True, 5600)), ts.Decision("accept", ts.ACCEPT_BID_GE_PLAN))
        self.assertEqual(self.decide(4, bid(True, True, 6300)).action, "accept")
        self.assertEqual(self.decide(4, bid(True, True, 5599)).action, "offer")

    def test_a3_tolerance(self):
        tol = dataclasses.replace(P, accept_tolerance=0.05)
        self.assertEqual(self.decide(4, bid(True, True, 5600 - 80), params=tol).action, "accept")

    def test_a4_match_and_capped(self):
        self.assertEqual(self.decide(4, bid(True, False, 5700)), ts.Decision("offer", ts.MATCH_BID_REDISTRIBUTED, 5700))
        self.assertEqual(self.decide(4, bid(True, False, 5700.2)).target, 5701)
        self.assertEqual(self.decide(4, bid(True, False, 6300)), ts.Decision("offer", ts.MATCH_CAPPED, 6000))
        off = dataclasses.replace(P, match_bid_enabled=False)
        self.assertEqual(self.decide(4, bid(True, False, 5700), params=off).reason, ts.CONCEDE)

    def test_a5_plan_offer(self):
        self.assertEqual(self.decide(4, bid(True, False, 5200)), ts.Decision("offer", ts.CONCEDE, 5600))
        self.assertEqual(self.decide(1, bid(), plan=6447, has_offered=False), ts.Decision("offer", ts.OPEN, 6447))
        self.assertEqual(self.decide(4, bid(), plan=5600.3).target, 5601)
        self.assertEqual(self.decide(4, bid(False, False, None)).reason, ts.CONCEDE)   # invalid bids ignored

    def test_final_round_rules(self):
        self.assertEqual(self.decide(10, bid(True, True, 4837)), ts.Decision("accept", ts.FINAL_ACCEPT))
        self.assertEqual(self.decide(10, bid(True, False, 5100)), ts.Decision("offer", ts.FINAL_MATCH, 5100))
        self.assertEqual(self.decide(10, bid(True, False, 6500)).target, 6000)          # capped
        plausible = [ts.BidRecord(10, 4500, 6447)]                                   # 4500 >= 0.9 * 4837
        self.assertEqual(self.decide(10, bid(True, False, 4500), history=plausible),
                         ts.Decision("offer", ts.FINAL_OFFER, F))
        hopeless = [ts.BidRecord(9, 3000, 6447), ts.BidRecord(10, 3050, 6447)]
        self.assertEqual(self.decide(10, bid(True, False, 3050), history=hopeless),
                         ts.Decision("walk_away", ts.WALK_INFEASIBLE))
        self.assertEqual(self.decide(10, bid(), history=()).action, "walk_away")
        # last bid 4340 < 0.9 * F = 4353.3, but the projection (about 5020) reaches F
        rising = [ts.BidRecord(r, t, 6447) for r, t in ((7, 3000), (8, 3700), (9, 4340))]
        self.assertLess(rising[-1].ratio * L, 0.9 * F)
        self.assertEqual(self.decide(10, bid(), history=rising).reason, ts.FINAL_OFFER)
        self.assertEqual(self.decide(11, bid(True, True, 5000)).reason, ts.FINAL_ACCEPT)  # r > R is still final


if __name__ == "__main__":
    unittest.main()
