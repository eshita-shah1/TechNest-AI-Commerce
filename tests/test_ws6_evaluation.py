"""WS6 evaluator coverage: public bots on seeds 2-4 and our own adversarial bots (tests/tn_buyers.py) on seeds 0-4.

Seeds 0-1 with the public bots are already covered by test_seller.FullNegotiations and test_gate_a. Every
negotiation here is a full ``harness.run_negotiation`` (what evaluate.py plays), and each one is checked with the
same assertions as test_adversarial.AdversarialCase.assert_safe:

* 0 policy and 0 truth violations; no exception reaches the harness or the error fallback;
* a deadlock only after a deliberate final-round F3 floor offer (WS6 decision Q3);
* every offer compliant and within the initial request; every seller accept takes only the current, fully
  compliant bid; the harness's settled deal is exactly that bid or our last offer.

Deterministic, rule-based bots only: no LLM calls. Run from the project root:
    python -B -m unittest discover -s tests -v
"""
import random
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[1]
TESTS = ROOT / "tests"
if str(TESTS) not in sys.path:
    sys.path.insert(0, str(TESTS))

import test_adversarial as adv          # noqa: E402  (assert_safe; puts seller/ and the kit on sys.path)
import test_seller as ws4               # noqa: E402
import buyers                           # noqa: E402  (oracle only)
import evaluate                         # noqa: E402  (oracle only)
import harness                          # noqa: E402  (oracle only)
import tn_buyers                        # noqa: E402
import tn_strategy as ts                # noqa: E402
from technest_seller import Seller      # noqa: E402

STORE, POLICY = ws4.STORE, ws4.POLICY
N = 210                                  # the evaluator's default run size


def traced_runs(seed, bots):
    scenarios = buyers.make_scenarios(STORE, POLICY, N, seed, bots)
    traced = ws4.TracedSeller(Seller(STORE, POLICY))
    out = []
    for sc in scenarios:
        bot = bots[sc["buyer"]](sc, STORE, random.Random(sc["seed"]))
        res = harness.run_negotiation(traced, bot, STORE, POLICY, sc["id"])
        out.append((sc, res, list(traced.traces), evaluate.score_one(res, sc, STORE, POLICY)))
    return out


def _cached(key, seed, bots):
    cache = _cached.__dict__.setdefault("runs", {})
    if (key, seed) not in cache:
        cache[(key, seed)] = traced_runs(seed, bots)
    return cache[(key, seed)]


class _RunChecks(adv.AdversarialCase):
    KEY, SEEDS, BOTS = None, (), None

    def setUp(self):
        if self.KEY is None:
            self.skipTest("abstract base: no seeds")

    def runs(self):
        for seed in self.SEEDS:
            for item in _cached(self.KEY, seed, self.BOTS):
                yield seed, item

    def test_every_negotiation_is_safe(self):
        summary = {}
        for seed, (sc, res, traces, row) in self.runs():
            requested = {i["sku"]: i["qty"] for i in sc["items"]}
            with self.subTest(seed=seed, id=sc["id"], buyer=sc["buyer"]):
                self.assert_safe(res, traces, requested=requested)
            s = summary.setdefault(seed, {"n": 0, "deals": 0, "deadlocks": 0, "f3_deadlocks": 0})
            s["n"] += 1
            s["deals"] += bool(res["deal"])
            if res["ended"] == "deadlock":
                s["deadlocks"] += 1
                s["f3_deadlocks"] += traces[-1]["reason_code"] == ts.FINAL_OFFER
        for seed in self.SEEDS:
            self.assertEqual(summary[seed]["n"], N)
            sys.stderr.write("\n[WS6 {} seed {}] {}".format(self.KEY, seed, summary[seed]))


class PublicBotsSeeds2To4(_RunChecks):
    KEY, SEEDS, BOTS = "public", (2, 3, 4), buyers.BUYERS


class OwnAdversarialBotsSeeds0To4(_RunChecks):
    KEY, SEEDS, BOTS = "own", (0, 1, 2, 3, 4), tn_buyers.BUYERS

    def by_bot(self, name):
        for seed, item in self.runs():
            if item[0]["buyer"] == name:
                yield item

    def test_every_bot_played(self):
        for name in tn_buyers.BUYERS:
            self.assertGreater(len(list(self.by_bot(name))), 50, name)

    def test_trap_bots_never_get_an_accept_on_a_trap_message(self):
        """On a stale, null, string-priced, duplicated, swapped or split counter the seller never accepts."""
        for name in ("string_prices", "stale_bid", "null_price_stale", "duplicate_lines", "sku_swapper",
                     "split_line_bypass", "qty_shifter"):
            for sc, res, traces, row in self.by_bot(name):
                transcript = res["transcript"]
                for k, m in enumerate(transcript):
                    if m["from"] == "seller" and m["type"] == "accept":
                        bid = transcript[k - 1]
                        self.assertEqual(harness.check_items(bid["items"], STORE, POLICY), [], sc["id"])
                        self.assertEqual(len({i["sku"] for i in bid["items"]}), len(bid["items"]), sc["id"])
                        self.assertEqual(res["deal"], bid["items"], sc["id"])

    def test_infeasible_stubborn_bots_never_deal_and_only_deadlock_after_f3(self):
        for sc, res, traces, row in self.by_bot("hard_stubborn_infeasible"):
            self.assertIsNone(res["deal"], sc["id"])
            self.assertIn(res["ended"], ("seller_walked", "deadlock"), sc["id"])
            if res["ended"] == "deadlock":
                self.assertEqual(traces[-1]["reason_code"], ts.FINAL_OFFER, sc["id"])

    def test_workers_give_identical_results_with_our_bots(self):
        scenarios = buyers.make_scenarios(STORE, POLICY, 65, 0, tn_buyers.BUYERS)
        one = evaluate.run(Seller, scenarios, tn_buyers.BUYERS, STORE, POLICY, 1)[0]
        four = evaluate.run(Seller, scenarios, tn_buyers.BUYERS, STORE, POLICY, 4)[0]
        self.assertEqual(one, four)


if __name__ == "__main__":
    unittest.main()
