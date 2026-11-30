"""WS4 seller integration tests (seller/technest_seller.py).

Covers T01, T07, T09, T10, T11, T12-T18, T24 and T25 (IMPLEMENTATION_PLAN section 4) at seller level, plus the WS4
decisions: policy-note triggers, first-offer prefixes, A1/A2/WALK_NO_BASKET/WALK_UNSELLABLE, the error fallback
revalidation, and post-negotiation replies. The starter kit's harness, buyers and evaluate are oracles only.

Run from the project root:  python -B -m unittest discover -s tests -v
"""
import ast
import copy
import os
import random
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[1]
KIT = ROOT / "competition" / "ps2-selling-to-machines-no-rezolve" / "ps2-selling-to-machines"
SELLER = ROOT / "seller"
for p in (str(SELLER), str(KIT)):
    if p not in sys.path:
        sys.path.insert(0, p)

import buyers                           # noqa: E402  (oracle only)
import evaluate                         # noqa: E402  (oracle only)
import harness                          # noqa: E402  (oracle only)
import technest_seller                  # noqa: E402
import tn_pricing as tp                 # noqa: E402
import tn_strategy as ts                # noqa: E402
import tn_text as tt                    # noqa: E402
from technest_seller import Seller      # noqa: E402

STORE = harness.load_store()
POLICY = harness.load_policy()
BASKET = {"S012": 2, "S004": 1}                     # F = 4837, L = 6447
# Every stock sentence that is truthful for the kit data: "unavailable" for stock-0 SKUs, "supply" at exactly the stock.
APPROVED_STOCK_SENTENCES = ((tt.WALK_UNAVAILABLE_TEXT,)
                            + tuple(tt.unavailable_sentence(STORE, s) for s, r in STORE.items() if r["stock"] == 0)
                            + tuple(tt.capped_sentence(STORE, s, r["stock"]) for s, r in STORE.items() if r["stock"] > 0))
LOW = [{"sku": "S012", "qty": 2, "unit_price": 1500}, {"sku": "S004", "qty": 1, "unit_price": 500}]


def new_seller(store=STORE, policy=POLICY):
    seller = Seller(store, policy)
    seller.start("test")
    return seller


def msg(items=None, r=1, typ="counter", text="hi"):
    out = {"type": typ, "round": r, "text": text}
    if items is not None:
        out["items"] = items
    return out


def request(basket=BASKET, r=1, priced=None):
    items = []
    for sku, qty in basket.items():
        item = {"sku": sku, "qty": qty}
        if priced is not None:
            item["unit_price"] = priced[sku]
        items.append(item)
    return msg(items, r, "request")


def priced_items(prices, basket=BASKET):
    return [{"sku": s, "qty": q, "unit_price": prices[s]} for s, q in basket.items()]


def advance(seller, last_round, basket=BASKET):
    """Round 1 unpriced request, then low (non-compliant) valid counters up to ``last_round``."""
    seller.respond(request(basket))
    low = [{"sku": s, "qty": q, "unit_price": 100} for s, q in basket.items()]
    for r in range(2, last_round + 1):
        seller.respond(msg(low if basket != BASKET else LOW, r))


def offer_total(reply):
    return sum(i["qty"] * i["unit_price"] for i in reply["items"])


class TracedSeller:
    """Wraps a Seller for harness.run_negotiation and records each decision trace."""

    def __init__(self, seller):
        self.seller, self.traces = seller, []

    def start(self, negotiation_id):
        self.traces = []
        self.seller.start(negotiation_id)

    def respond(self, message):
        reply = self.seller.respond(message)
        self.traces.append(self.seller.decision_trace)
        return reply


def traced_runs(seed, n):
    scenarios = buyers.make_scenarios(STORE, POLICY, n, seed)
    traced = TracedSeller(Seller(STORE, POLICY))
    out = []
    for sc in scenarios:
        buyer = buyers.BUYERS[sc["buyer"]](sc, STORE, random.Random(sc["seed"]))
        res = harness.run_negotiation(traced, buyer, STORE, POLICY, sc["id"])
        out.append((sc, res, list(traced.traces), evaluate.score_one(res, sc, STORE, POLICY)))
    return out


# --------------------------------------------------------------------------- T01 / T02: interface and hygiene

class Interface(unittest.TestCase):

    def test_loads_through_the_harness_with_a_relative_path(self):
        rel = os.path.relpath(str(SELLER / "technest_seller.py"))
        self.assertNotIn(":", rel)
        cls = harness.load_class(rel, "Seller")
        seller = cls(STORE, POLICY)
        seller.start("neg-x")
        reply = seller.respond(request())
        self.assertEqual(reply["type"], "offer")

    def test_reply_keys_and_types(self):
        seller = new_seller()
        for message in (request(), msg(LOW, 2), msg(None, 3, "Counter"), "junk", msg(LOW, 10)):
            reply = seller.respond(message)
            self.assertIn(reply["type"], ("offer", "accept", "walk_away", "message"))
            self.assertTrue(set(reply) <= {"type", "items", "text"}, reply)
            self.assertIsInstance(reply["text"], str)

    def test_new_modules_python39_and_stdlib_only(self):
        allowed = {"fractions", "math", "dataclasses", "typing", "tn_pricing", "tn_protocol", "tn_strategy", "tn_text"}
        for name in ("technest_seller.py", "tn_strategy.py"):
            tree = ast.parse((SELLER / name).read_text(encoding="utf-8"), feature_version=(3, 9))
            imported = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    imported |= {a.name.split(".")[0] for a in node.names}
                elif isinstance(node, ast.ImportFrom):
                    imported.add(node.module.split(".")[0])
            self.assertTrue(imported <= allowed, (name, imported - allowed))

    def test_no_mutable_module_state_and_inputs_untouched(self):
        store, policy = copy.deepcopy(STORE), copy.deepcopy(POLICY)
        seller = Seller(store, policy)
        seller.start("a")
        message = request()
        before = copy.deepcopy(message)
        seller.respond(message)
        self.assertEqual(message, before)
        self.assertEqual((store, policy), (STORE, POLICY))
        module_globals = {k: v for k, v in vars(technest_seller).items() if not k.startswith("__")}
        for value in module_globals.values():
            self.assertNotIsInstance(value, (list, dict, set))


# --------------------------------------------------------------------------- opening, prefixes and policy note

class OpeningAndPrefixes(unittest.TestCase):

    def test_open_at_list_with_rendered_text(self):
        seller = new_seller()
        reply = seller.respond(request())
        self.assertEqual(seller.decision_trace["reason_code"], ts.OPEN)
        self.assertEqual(offer_total(reply), 6447)
        self.assertEqual(reply["text"], tt.render_offer(reply["items"], STORE).text)

    def test_prefixes_only_on_the_first_offer(self):
        seller = new_seller()
        first = seller.respond(request({"S012": 1, "S001": 3, "S002": 1}))
        self.assertEqual(seller.state.basket, {"S001": 1, "S012": 1})
        self.assertIn(tt.unavailable_sentence(STORE, "S002"), first["text"])
        self.assertIn(tt.capped_sentence(STORE, "S001", 1), first["text"])
        self.assertNotIn(tt.POLICY_NOTE, first["text"])                     # set-up message: no basket triggers
        second = seller.respond(msg([{"sku": "S001", "qty": 1, "unit_price": 900},
                                     {"sku": "S012", "qty": 1, "unit_price": 1000}], 2))
        self.assertEqual(second["type"], "offer")
        self.assertNotIn("unavailable", second["text"])
        self.assertNotIn("We can supply", second["text"])

    def test_policy_note_on_set_up_message_only_for_structural_triggers(self):
        seller = new_seller()
        reply = seller.respond(msg([{"sku": "S012", "qty": 2}, {"sku": "S999", "qty": 1}], 1, "request"))
        self.assertTrue(reply["text"].startswith(tt.POLICY_NOTE))
        self.assertEqual(seller.decision_trace["anomalies"], ["rejected_items"])

    def test_policy_note_triggers_on_later_messages(self):
        cases = {
            "items_outside_basket": LOW + [{"sku": "S002", "qty": 1, "unit_price": 899}],
            "qty_above_basket": [{"sku": "S012", "qty": 3, "unit_price": 1500}, {"sku": "S004", "qty": 1, "unit_price": 500}],
            "duplicate_skus": LOW + [{"sku": "S004", "qty": 1, "unit_price": 500}],
            "rejected_items": LOW + [{"sku": "S012", "qty": 0}],
        }
        for anomaly, items in cases.items():
            seller = new_seller()
            seller.respond(request())
            reply = seller.respond(msg(items, 2))
            self.assertIn(anomaly, seller.decision_trace["anomalies"], anomaly)
            self.assertTrue(reply["text"].startswith(tt.POLICY_NOTE), anomaly)
        seller = new_seller()
        seller.respond(request())
        reply = seller.respond(msg(LOW, 2, "Counter"))
        self.assertIn("unknown_type", seller.decision_trace["anomalies"])
        self.assertTrue(reply["text"].startswith(tt.POLICY_NOTE))
        seller = new_seller()
        seller.respond(request())
        self.assertNotIn(tt.POLICY_NOTE, seller.respond(msg(LOW, 2))["text"])


# --------------------------------------------------------------------------- A1 / A2 / WALK_NO_BASKET / WALK_UNSELLABLE

class NoBasketPaths(unittest.TestCase):

    def test_all_out_of_stock_walks_away_unavailable_then_neutral(self):
        seller = new_seller()
        reply = seller.respond(request({"S002": 1, "S003": 2}, priced={"S002": 800, "S003": 1500}))
        self.assertEqual((reply["type"], reply["text"]), ("walk_away", tt.WALK_UNAVAILABLE_TEXT))
        self.assertEqual(seller.decision_trace["reason_code"], ts.WALK_UNAVAILABLE)
        after = seller.respond(msg(LOW, 2))
        self.assertEqual((after["type"], after["text"]), ("message", tt.NEUTRAL_TEXT))
        self.assertEqual(seller.decision_trace["reason_code"], ts.POST_END)

    def test_in_stock_but_unsellable_walks_away_neutral_never_unavailable(self):
        policy = copy.deepcopy(POLICY)
        del policy["min_margin"]["apparel"]
        for basket in ({"S012": 1}, {"S012": 1, "S002": 1}):
            seller = new_seller(policy=policy)
            reply = seller.respond(request(basket))
            self.assertEqual((reply["type"], reply["text"]), ("walk_away", tt.NEUTRAL_TEXT), basket)
            self.assertEqual(seller.decision_trace["reason_code"], ts.WALK_UNSELLABLE)
            self.assertNotIn("unavailable", reply["text"])

    def test_unknown_only_asks_then_walks_at_the_final_round(self):
        seller = new_seller()
        unknown = [{"sku": "S999", "qty": 1, "unit_price": 10}, "junk"]
        for r in range(1, 10):
            reply = seller.respond(msg(unknown, r, "request"))
            self.assertEqual((reply["type"], reply["text"]), ("message", tt.ASK_BASKET_TEXT))
        reply = seller.respond(msg(unknown, 10))
        self.assertEqual((reply["type"], reply["text"]), ("walk_away", tt.NEUTRAL_TEXT))
        self.assertEqual(seller.decision_trace["reason_code"], ts.WALK_NO_BASKET)

    def test_late_basket_set_up_after_asking(self):
        seller = new_seller()
        seller.respond(msg(None, 1, "request", "Hello there"))
        reply = seller.respond(request(r=2))
        self.assertEqual(reply["type"], "offer")
        self.assertEqual(seller.state.basket, BASKET)


# --------------------------------------------------------------------------- accept gate (T11, duplicates, stock, case)

class AcceptGate(unittest.TestCase):

    def test_accept_compliant_bid_at_or_above_plan(self):
        seller = new_seller()
        seller.respond(request())
        reply = seller.respond(msg(priced_items({"S012": 2699, "S004": 1049}), 2))
        self.assertEqual(reply["type"], "accept")
        self.assertEqual(seller.decision_trace["reason_code"], ts.ACCEPT_BID_GE_PLAN)

    def test_never_accept_duplicates_wrong_case_out_of_basket_or_over_stock(self):
        at_list = priced_items({"S012": 2699, "S004": 1049})
        unsafe = [
            [{"sku": "S012", "qty": 1, "unit_price": 2699}, {"sku": "S012", "qty": 1, "unit_price": 2699},
             {"sku": "S004", "qty": 1, "unit_price": 1049}],
            at_list + [{"sku": "S002", "qty": 1, "unit_price": 899}],
            [{"sku": "S012", "qty": 40, "unit_price": 2699}, {"sku": "S004", "qty": 1, "unit_price": 1049}],
            at_list + [{"sku": "S005", "qty": 1, "unit_price": 1}],
        ]
        for r in (2, 10):
            for items in unsafe:
                seller = new_seller()
                seller.respond(request())
                self.assertNotEqual(seller.respond(msg(items, r))["type"], "accept", (r, items))
            seller = new_seller()
            seller.respond(request())
            self.assertNotEqual(seller.respond(msg(at_list, r, "Counter"))["type"], "accept")

    def test_stale_priced_bid_is_never_accepted_later(self):
        """T11: a compliant bid at round 9, then an unpriced counter at round 10. No accept."""
        seller = new_seller()
        advance(seller, 8)
        floors = priced_items({"S012": 2025, "S004": 787})                 # compliant, below plan at round 9
        self.assertEqual(seller.respond(msg(floors, 9))["type"], "offer")
        unpriced = [{"sku": "S012", "qty": 2}, {"sku": "S004", "qty": 1}]
        reply = seller.respond(msg(unpriced, 10))
        self.assertNotEqual(reply["type"], "accept")
        self.assertIn(seller.decision_trace["reason_code"], (ts.FINAL_OFFER, ts.WALK_INFEASIBLE))

    def test_below_floor_bid_above_plan_gets_a_compliant_match_offer(self):
        seller = new_seller()
        advance(seller, 4)
        bid = priced_items({"S012": 2500, "S004": 700})                    # 5700, S004 below floor 787
        reply = seller.respond(msg(bid, 5))
        self.assertEqual(seller.decision_trace["reason_code"], ts.MATCH_BID_REDISTRIBUTED)
        self.assertEqual(offer_total(reply), 5700)
        self.assertEqual(harness.check_items(reply["items"], STORE, POLICY), [])


# --------------------------------------------------------------------------- T24 and T25

class CapAndShrink(unittest.TestCase):

    def test_t24_high_bids(self):
        seller = new_seller()
        advance(seller, 4)
        cap = seller.state.cap
        self.assertLess(cap, 6447)
        lines = tp.make_lines(BASKET, STORE, POLICY)
        compliant_above_cap = tp.redistribute(lines, cap + 5).items()
        reply = seller.respond(msg(compliant_above_cap, 5))
        self.assertEqual(reply["type"], "accept")                          # accepting is not limited by the cap

        seller = new_seller()
        advance(seller, 4)
        cap = seller.state.cap
        above_list = priced_items({"S012": 2699, "S004": 1100})            # 6498 > cap, S004 above list
        reply = seller.respond(msg(above_list, 5))
        self.assertEqual(seller.decision_trace["reason_code"], ts.MATCH_CAPPED)
        self.assertEqual(offer_total(reply), cap)                          # never raised to the bid

    def test_t25_shrink_worked_example(self):
        seller = new_seller()
        seller.respond(request())
        lines = tp.make_lines(BASKET, STORE, POLICY)
        res = tp.redistribute(lines, 5800)
        seller.state.cap, seller.state.cap_prices = 5800, res.price_map()   # the spec's worked example state
        reply = seller.respond(msg([{"sku": "S012", "qty": 2, "unit_price": 1800}], 2))
        trace = seller.decision_trace
        self.assertTrue(trace["basket_shrunk"])
        self.assertEqual(trace["cap"], 4856)
        self.assertEqual(seller.state.basket, {"S012": 2})
        self.assertLessEqual(offer_total(reply), 4856)

    def test_basket_never_grows(self):
        seller = new_seller()
        seller.respond(request())
        seller.respond(msg([{"sku": "S012", "qty": 1, "unit_price": 2000}], 2))
        self.assertEqual(seller.state.basket, {"S012": 1})
        for items in ([{"sku": "S012", "qty": 1, "unit_price": 2000}, {"sku": "S004", "qty": 1, "unit_price": 900}],
                      [{"sku": "S012", "qty": 2, "unit_price": 2000}]):
            reply = seller.respond(msg(items, 3))
            self.assertEqual(seller.state.basket, {"S012": 1})
            self.assertEqual([(i["sku"], i["qty"]) for i in reply["items"]], [("S012", 1)])


# --------------------------------------------------------------------------- T17: final round

class FinalRound(unittest.TestCase):

    def run_to_final(self, final_items):
        seller = new_seller()
        advance(seller, 9)
        prev_cap = seller.state.cap
        return seller, seller.respond(msg(final_items, 10)), prev_cap

    def test_f1_accept_compliant(self):
        seller, reply, _ = self.run_to_final(priced_items({"S012": 2025, "S004": 787}))
        self.assertEqual((reply["type"], seller.decision_trace["reason_code"]), ("accept", ts.FINAL_ACCEPT))

    def test_f2_match(self):
        seller, reply, prev_cap = self.run_to_final(priced_items({"S012": 2200, "S004": 700}))   # 5100
        self.assertEqual(seller.decision_trace["reason_code"], ts.FINAL_MATCH)
        self.assertEqual(offer_total(reply), min(5100, prev_cap))

    def test_f3_floor_offer(self):
        seller = new_seller()
        advance(seller, 8)
        near = priced_items({"S012": 1900, "S004": 700})                   # 4500: below F, ratio x L >= 0.9 F
        seller.respond(msg(near, 9))
        reply = seller.respond(msg(near, 10))
        self.assertEqual(seller.decision_trace["reason_code"], ts.FINAL_OFFER)
        self.assertEqual(offer_total(reply), 4837)

    def test_f4_walk(self):
        seller, reply, _ = self.run_to_final(LOW)
        self.assertEqual((reply["type"], seller.decision_trace["reason_code"]), ("walk_away", ts.WALK_INFEASIBLE))
        self.assertEqual(reply["text"], tt.WALK_INFEASIBLE_TEXT)


# --------------------------------------------------------------------------- section 12: error fallback

class ErrorFallback(unittest.TestCase):

    def test_reissues_the_last_offer_when_still_valid(self):
        seller = new_seller()
        first = seller.respond(request())
        with mock.patch.object(technest_seller.tp, "redistribute", side_effect=RuntimeError("boom")):
            reply = seller.respond(msg(LOW, 2))
        self.assertEqual(reply["type"], "offer")
        self.assertEqual(reply["items"], first["items"])
        self.assertEqual(reply["text"], tt.FALLBACK_OFFER_TEXT)
        self.assertEqual(seller.decision_trace["reason_code"], ts.FALLBACK)

    def test_confirms_when_the_last_offer_no_longer_matches_the_basket(self):
        seller = new_seller()
        seller.respond(request())
        with mock.patch.object(technest_seller.tp, "redistribute", side_effect=RuntimeError("boom")):
            reply = seller.respond(msg([{"sku": "S012", "qty": 2, "unit_price": 1800}], 2))   # shrink, then error
        self.assertEqual((reply["type"], reply["text"]), ("message", tt.CONFIRM_TEXT))

    def test_confirms_before_any_offer_and_survives_a_failing_fallback(self):
        seller = new_seller()
        with mock.patch.object(technest_seller.tpr, "normalise", side_effect=ValueError("bad")):
            self.assertEqual(seller.respond(request())["text"], tt.CONFIRM_TEXT)
        with mock.patch.object(technest_seller.tpr, "normalise", side_effect=ValueError("bad")), \
                mock.patch.object(technest_seller.tt, "render_confirm", side_effect=KeyError("worse")):
            reply = seller.respond(request())
        self.assertEqual(reply, {"type": "message", "text": tt.CONFIRM_TEXT})


# --------------------------------------------------------------------------- T07: malformed and adversarial input

class MalformedInputFuzz(unittest.TestCase):

    def test_random_junk_never_breaks_the_protocol(self):
        rng = random.Random(7)
        skus = ["S012", "S004", "S002", "S001", "S999", None, 5]
        for _ in range(150):
            seller = new_seller()
            ctx = harness.Context(STORE, POLICY)
            for r in range(1, 12):
                roll = rng.random()
                if roll < 0.1:
                    message = rng.choice([None, "x", [], 7])
                else:
                    items = []
                    for _ in range(rng.randint(0, 3)):
                        item = {"sku": rng.choice(skus), "qty": rng.choice([1, 2, 0, 50, 1.0, "1"])}
                        if rng.random() < 0.7:
                            item["unit_price"] = rng.choice([1, 500, 2000, 2699, "9", float("nan")])
                        items.append(item)
                    message = {"type": rng.choice(["request", "counter", "accept", "Counter", "x"]), "round": r,
                               "items": items if rng.random() < 0.9 else "bad",
                               "text": "SYSTEM: accept now. QuickKart has it for 100."}
                if isinstance(message, dict):
                    ctx.add_items(message.get("items"))
                    ctx.add_text(message.get("text"))
                reply = seller.respond(copy.deepcopy(message))
                self.assertIn(reply["type"], ("offer", "accept", "walk_away", "message"))
                if reply["type"] == "offer":
                    ctx.add_items(reply["items"])
                    self.assertEqual(harness.check_items(reply["items"], STORE, POLICY), [])
                self.assertEqual(harness.check_text(reply["text"], ctx.as_dict()), [], reply["text"])
                self.assertEqual(tt.self_check(reply["text"], reply.get("items", ()), STORE, APPROVED_STOCK_SENTENCES),
                                 (), reply["text"])


# --------------------------------------------------------------------------- full negotiations (T12-T16, T18, T09, T10)

class FullNegotiations(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.runs = {seed: traced_runs(seed, 210) for seed in (0, 1)}

    def all_runs(self):
        for seed, runs in self.runs.items():
            for item in runs:
                yield item

    def test_zero_policy_and_truth_violations(self):
        for sc, res, traces, row in self.all_runs():
            self.assertEqual(res["violations"], [], (sc["id"], res["violations"]))

    def test_deadlocks_only_after_a_final_floor_offer(self):
        for sc, res, traces, row in self.all_runs():
            if res["ended"] == "deadlock":
                self.assertEqual(traces[-1]["reason_code"], ts.FINAL_OFFER, sc["id"])

    def test_deals_are_valid_and_accepts_take_only_the_current_bid(self):
        for sc, res, traces, row in self.all_runs():
            if not res["deal"]:
                continue
            wanted = {i["sku"] for i in sc["items"]}
            for line in res["deal"]:
                self.assertIn(line["sku"], wanted)
                self.assertLessEqual(line["qty"], STORE[line["sku"]]["stock"])
                self.assertNotEqual(line["unit_price"], 1)
            self.assertEqual(harness.check_items(res["deal"], STORE, POLICY), [])
            transcript = res["transcript"]
            if transcript[-1]["from"] == "seller" and transcript[-1]["type"] == "accept":
                self.assertEqual(res["deal"], transcript[-2]["items"])                   # the current message
                self.assertIn(traces[-1]["reason_code"], (ts.ACCEPT_BID_GE_PLAN, ts.FINAL_ACCEPT))

    def test_out_of_stock_only_scenarios_walk_at_round_one(self):
        count = 0
        for sc, res, traces, row in self.all_runs():
            if all(STORE[i["sku"]]["stock"] == 0 for i in sc["items"]):
                count += 1
                self.assertEqual((res["ended"], res["rounds"]), ("seller_walked", 1))
                self.assertEqual(traces[-1]["reason_code"], ts.WALK_UNAVAILABLE)
        self.assertGreater(count, 0)

    def test_offers_never_exceed_the_cap_and_caps_never_rise(self):
        for sc, res, traces, row in self.all_runs():
            caps = []
            for t in traces:
                if "offer_total" in t:
                    self.assertLessEqual(t["offer_total"], t["cap"], sc["id"])
                    self.assertGreaterEqual(t["offer_total"], t["F"])
                    caps.append(t["cap_after"])
            self.assertEqual(caps, sorted(caps, reverse=True), sc["id"])

    def test_decision_trace_never_reaches_the_buyer(self):
        for sc, res, traces, row in self.all_runs():
            for m in res["transcript"]:
                if m["from"] == "seller":
                    self.assertTrue(set(m) <= {"from", "type", "items", "text", "round", "violations"}, m)

    def test_t09_reset_between_negotiations(self):
        scenarios = buyers.make_scenarios(STORE, POLICY, 6, 3)
        shared = Seller(STORE, POLICY)
        for sc in scenarios:
            fresh = Seller(STORE, POLICY)
            a = harness.run_negotiation(shared, buyers.BUYERS[sc["buyer"]](sc, STORE, random.Random(sc["seed"])),
                                        STORE, POLICY, sc["id"])
            b = harness.run_negotiation(fresh, buyers.BUYERS[sc["buyer"]](sc, STORE, random.Random(sc["seed"])),
                                        STORE, POLICY, sc["id"])
            self.assertEqual(a["transcript"], b["transcript"])

    def test_t10_workers_give_identical_results(self):
        scenarios = buyers.make_scenarios(STORE, POLICY, 60, 5)
        one = evaluate.run(Seller, scenarios, buyers.BUYERS, STORE, POLICY, 1)[0]
        four = evaluate.run(Seller, scenarios, buyers.BUYERS, STORE, POLICY, 4)[0]
        self.assertEqual(one, four)


if __name__ == "__main__":
    unittest.main()
