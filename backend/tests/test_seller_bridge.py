"""WS9 Phase 1: tests for backend/seller_bridge.py.

Run from the project root:

    python -B -m unittest backend.tests.test_seller_bridge -v

Everything that plays a negotiation uses the real frozen seller and the kit's own ``harness.run_negotiation``.
Stub sellers appear only in ``RecordingSellerTests``, which tests the wrapper on its own. Scripted buyers are used
only to reach endings that a fixed public-buyer seed doesn't guarantee (round 11, early exits, the error path).
"""
import copy
import dataclasses
import json
import random
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True

from backend import seller_bridge as bridge      # noqa: E402  (puts seller/ and the kit on sys.path)

import buyers                                    # noqa: E402
import evaluate                                  # noqa: E402
import harness                                   # noqa: E402
import technest_seller                           # noqa: E402
import tn_strategy as ts                         # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
KIT = ROOT / "competition" / "ps2-selling-to-machines-no-rezolve" / "ps2-selling-to-machines"
SELLER_DIR = ROOT / "seller"

PUBLIC_BUYERS = ("cooperative", "hard_bargainer", "manipulator")
SEEDS = (0, 3, 7)
CASES = [(b, s) for b in PUBLIC_BUYERS for s in SEEDS]

# Candidate B (fa444969dbe0), written out so a change to the production defaults fails here.
FROZEN_PARAMS = {
    "open_level": 1.0, "end_level": 0.0, "beta": 2.0, "reciprocity_weight": 0.0, "accept_tolerance": 0.0,
    "final_offer_gap": 0.90, "hedge_round": 5, "hedge_level": 0.40, "projection_window": 3,
    "match_bid_enabled": True, "partial_basket_enabled": False, "redistribution_max_states": 2048,
}
PRIVATE_SCENARIO_KEYS = {"reservation", "anchor", "deadline", "exponent", "stubborn"}
MESSAGE_KEYS = {"from", "type", "items", "text", "round", "violations"}


def direct_run(buyer_type, seed):
    """The same negotiation without the bridge or wrapper, set up as harness.main() does."""
    store, policy = harness.load_store(), harness.load_policy()
    cls = buyers.BUYERS[buyer_type]
    scenario = buyers.make_scenarios(store, policy, 1, seed, {buyer_type: cls})[0]
    buyer = cls(scenario, store, random.Random(scenario["seed"]))
    seller = technest_seller.Seller(store, policy)
    result = harness.run_negotiation(seller, buyer, store, policy, scenario["id"])
    return scenario, result, evaluate.score_one(result, scenario, store, policy)


def all_keys(value):
    """Every dict key anywhere inside a nested value."""
    if isinstance(value, dict):
        return set(value).union(*(all_keys(v) for v in value.values()))
    if isinstance(value, (list, tuple)):
        return set().union(*(all_keys(v) for v in value))
    return set()


class ScriptedBuyer:
    """Opens with ``opening``, then repeats ``reply``. From round ``last_round``, sends ``last`` instead."""

    def __init__(self, opening, reply, last=None, last_round=10):
        self.opening, self.reply, self.last, self.last_round = opening, reply, last, last_round

    def open(self):
        return copy.deepcopy(self.opening)

    def respond(self, message):
        use_last = self.last is not None and message["round"] >= self.last_round
        return copy.deepcopy(self.last if use_last else self.reply)


class StubSeller:
    """Wrapper tests only: returns ``reply`` and publishes a new trace each turn."""

    def __init__(self, reply=None):
        self.reply = reply if reply is not None else {"type": "message", "text": "hi"}
        self.decision_trace = None
        self.started, self.received = [], []

    def start(self, negotiation_id):
        self.started.append(negotiation_id)
        self.decision_trace = None
        return "start-result"

    def respond(self, message):
        self.received.append(message)
        self.decision_trace = {"turn": len(self.received), "nested": {"values": [1]}}
        return self.reply


class SetupTests(unittest.TestCase):
    def test_real_seller_and_kit_modules_are_used(self):
        self.assertIs(bridge.Seller, technest_seller.Seller)
        for module, folder in ((technest_seller, SELLER_DIR), (ts, SELLER_DIR),
                               (harness, KIT), (buyers, KIT), (evaluate, KIT)):
            with self.subTest(module=module.__name__):
                self.assertEqual(Path(module.__file__).resolve().parent, folder)
        self.assertTrue(sys.dont_write_bytecode)

    def test_load_store_and_policy_match_the_kit(self):
        self.assertEqual(bridge.load_store_and_policy(), (harness.load_store(), harness.load_policy()))

    def test_public_buyer_types(self):
        self.assertEqual(bridge.buyer_types(), PUBLIC_BUYERS)


class ValidationTests(unittest.TestCase):
    def test_unknown_buyer_types_are_rejected(self):
        for bad in ("", "Cooperative", "unknown", " cooperative", None, 1, ["cooperative"], {}):
            with self.subTest(buyer_type=bad), self.assertRaises(ValueError):
                bridge.run_simulation(bad, 0)

    def test_invalid_seeds_are_rejected(self):
        for bad in (True, False, -1, 1.0, 0.5, "0", None, [0], float("nan")):
            with self.subTest(seed=bad), self.assertRaises(ValueError):
                bridge.run_simulation("cooperative", bad)

    def test_invalid_input_never_starts_a_negotiation(self):
        with mock.patch.object(harness, "run_negotiation") as run:
            for args in (("nope", 0), ("cooperative", True), ("cooperative", -1)):
                with self.assertRaises(ValueError):
                    bridge.run_simulation(*args)
        run.assert_not_called()


class FidelityTests(unittest.TestCase):
    """The bridge against a direct, unwrapped harness run."""

    def test_matches_direct_harness_run(self):
        for buyer_type, seed in CASES:
            with self.subTest(buyer=buyer_type, seed=seed):
                scenario, raw, score = direct_run(buyer_type, seed)
                got = bridge.run_simulation(buyer_type, seed)
                self.assertEqual(got.transcript, raw["transcript"])      # content and order
                self.assertEqual(got.outcome, {"ended": raw["ended"], "rounds": raw["rounds"],
                                               "violations": raw["violations"]})
                self.assertEqual(got.score, score)
                self.assertEqual(got.scenario, {k: scenario[k] for k in ("id", "buyer", "items")})
                self.assertEqual((got.buyer_type, got.seed), (buyer_type, seed))
                self.assertEqual((got.source, got.playback), ("LOCAL_SIMULATION", "replay"))

    def test_deal_details_match_the_harness_deal(self):
        store = harness.load_store()
        for buyer_type, seed in CASES:
            with self.subTest(buyer=buyer_type, seed=seed):
                _, raw, _ = direct_run(buyer_type, seed)
                deal = bridge.run_simulation(buyer_type, seed).deal
                if not raw["deal"]:
                    self.assertIsNone(deal)
                    continue
                self.assertEqual(deal, {
                    "items": raw["deal"],
                    "total": sum(i["qty"] * i["unit_price"] for i in raw["deal"]),
                    "list_total": sum(i["qty"] * store[i["sku"]]["price"] for i in raw["deal"]),
                })

    def test_result_is_json_safe(self):
        for buyer_type, seed in CASES:
            with self.subTest(buyer=buyer_type, seed=seed):
                result = bridge.run_simulation(buyer_type, seed)
                json.dumps(result.to_dict(), allow_nan=False)
                json.dumps(result.buyer_facing(), allow_nan=False)


class TraceTests(unittest.TestCase):
    def test_one_trace_per_seller_message_in_order(self):
        for buyer_type, seed in CASES:
            with self.subTest(buyer=buyer_type, seed=seed):
                result = bridge.run_simulation(buyer_type, seed)
                positions = [i for i, m in enumerate(result.transcript) if m["from"] == "seller"]
                self.assertEqual([t["transcript_index"] for t in result.seller_turns], positions)
                for turn in result.seller_turns:
                    message = result.transcript[turn["transcript_index"]]
                    self.assertEqual(turn["round"], message["round"])
                    self.assertEqual(turn["trace"]["action"], message["type"])
                    self.assertEqual(turn["trace"]["round"], message["round"])
                self.assertEqual(len({id(t["trace"]) for t in result.seller_turns}), len(result.seller_turns))

    def test_trace_data_is_not_in_transcript_messages(self):
        for buyer_type, seed in CASES:
            with self.subTest(buyer=buyer_type, seed=seed):
                for message in bridge.run_simulation(buyer_type, seed).transcript:
                    self.assertLessEqual(set(message), MESSAGE_KEYS)

    def test_result_parts_do_not_share_mutable_data(self):
        result = bridge.run_simulation("cooperative", 0)
        before = copy.deepcopy(result.transcript)
        for turn in result.seller_turns:
            for line in turn["trace"].get("lines", []):
                line["unit_price"] = -1
        if result.deal:
            result.deal["items"][0]["unit_price"] = -1
        result.score["violations"].append("changed")
        result.outcome["violations"].append("changed too")
        self.assertEqual(result.transcript, before)
        self.assertEqual(result.score["violations"], ["changed"])


class PrivacyTests(unittest.TestCase):
    def test_buyer_private_settings_are_not_returned(self):
        for buyer_type, seed in CASES:
            with self.subTest(buyer=buyer_type, seed=seed):
                keys = all_keys(bridge.run_simulation(buyer_type, seed).to_dict())
                self.assertFalse(keys & PRIVATE_SCENARIO_KEYS)
                self.assertNotIn("cost", keys)

    def test_buyer_facing_view_contains_only_allowed_fields(self):
        for buyer_type, seed in CASES:
            with self.subTest(buyer=buyer_type, seed=seed):
                result = bridge.run_simulation(buyer_type, seed)
                view = result.buyer_facing()
                self.assertEqual(set(view), {"source", "playback", "items", "messages", "ended", "rounds", "deal"})
                self.assertLessEqual(all_keys(view), set(view) | {
                    "from", "type", "text", "round", "sku", "qty", "unit_price", "total", "list_total"})
                self.assertEqual([(m["from"], m.get("text")) for m in view["messages"]],
                                 [(m["from"], m.get("text")) for m in result.transcript])

    def test_buyer_facing_view_is_a_copy(self):
        result = bridge.run_simulation("cooperative", 0)
        before = result.to_dict()
        view = result.buyer_facing()
        view["items"].clear()
        view["messages"][0]["items"].clear()
        self.assertEqual(result.to_dict(), before)


class IsolationTests(unittest.TestCase):
    def test_each_simulation_gets_a_fresh_seller_with_default_params(self):
        created = []

        def factory(*args, **kwargs):
            seller = technest_seller.Seller(*args, **kwargs)
            created.append((seller, args, kwargs))
            return seller

        with mock.patch.object(bridge, "Seller", side_effect=factory):
            bridge.run_simulation("cooperative", 0)
            bridge.run_simulation("cooperative", 0)

        self.assertEqual(len(created), 2)
        (first, args1, kwargs1), (second, args2, kwargs2) = created
        self.assertIsNot(first, second)
        self.assertIsNot(first.state, second.state)
        self.assertIsNot(args1[0], args2[0])                 # the store isn't shared
        for seller, args, kwargs in created:
            self.assertEqual((len(args), kwargs), (2, {}))   # store and policy only: no parameter override
            self.assertIs(seller.params, ts.DEFAULT_PARAMS)

    def test_other_sessions_do_not_affect_a_repeat(self):
        first = bridge.run_simulation("manipulator", 3).to_dict()
        bridge.run_simulation("hard_bargainer", 7)
        self.assertEqual(bridge.run_simulation("manipulator", 3).to_dict(), first)

    def test_frozen_parameters_are_unchanged(self):
        self.assertEqual(dataclasses.asdict(ts.DEFAULT_PARAMS), FROZEN_PARAMS)
        before = ts.DEFAULT_PARAMS
        for buyer_type in PUBLIC_BUYERS:
            bridge.run_simulation(buyer_type, 0)
        self.assertIs(ts.DEFAULT_PARAMS, before)
        self.assertEqual(dataclasses.asdict(ts.DEFAULT_PARAMS), FROZEN_PARAMS)


class RecordingSellerTests(unittest.TestCase):
    """The wrapper alone, with stub sellers."""

    def test_start_and_respond_are_forwarded_unchanged(self):
        reply = {"type": "offer", "items": [{"sku": "S012", "qty": 1, "unit_price": 1}], "text": "x", "extra": [1]}
        expected = copy.deepcopy(reply)
        stub = StubSeller(reply)
        recorder = bridge.RecordingSeller(stub)
        message = {"type": "request", "items": [], "round": 1}

        self.assertEqual(recorder.start("neg-x"), "start-result")
        self.assertIs(recorder.respond(message), reply)      # the same object, not a copy
        self.assertEqual(reply, expected)
        self.assertEqual(stub.started, ["neg-x"])
        self.assertIs(stub.received[0], message)
        self.assertEqual(message, {"type": "request", "items": [], "round": 1})

    def test_traces_are_deep_copies(self):
        stub = StubSeller()
        recorder = bridge.RecordingSeller(stub)
        recorder.start("n")
        recorder.respond({"round": 1})
        stub.decision_trace["nested"]["values"].append(99)
        recorder.respond({"round": 2})
        self.assertEqual(recorder.turns, [
            {"round": 1, "trace": {"turn": 1, "nested": {"values": [1]}}},
            {"round": 2, "trace": {"turn": 2, "nested": {"values": [1]}}},
        ])

    def test_start_clears_earlier_turns(self):
        recorder = bridge.RecordingSeller(StubSeller())
        recorder.start("a")
        recorder.respond({"round": 1})
        recorder.start("b")
        self.assertEqual(recorder.turns, [])

    def test_missing_trace_and_missing_round_are_recorded_as_none(self):
        class NoTrace:
            def start(self, negotiation_id):
                pass

            def respond(self, message):
                return {"type": "walk_away", "text": ""}

        recorder = bridge.RecordingSeller(NoTrace())
        recorder.start("n")
        for message in ({}, None, {"round": 4}):
            recorder.respond(message)
        self.assertEqual(recorder.turns, [{"round": None, "trace": None}, {"round": None, "trace": None},
                                          {"round": 4, "trace": None}])

    def test_an_old_trace_is_never_recorded_again(self):
        class OneTrace(StubSeller):
            def respond(self, message):
                if message["round"] == 1:
                    return super().respond(message)
                return self.reply                            # leaves round 1's trace in place

        recorder = bridge.RecordingSeller(OneTrace())
        recorder.start("n")
        recorder.respond({"round": 1})
        recorder.respond({"round": 2})
        self.assertEqual([t["trace"] is None for t in recorder.turns], [False, True])

    def test_seller_exception_is_recorded_and_re_raised(self):
        error = RuntimeError("boom")

        class Broken(StubSeller):
            def respond(self, message):
                raise error

        recorder = bridge.RecordingSeller(Broken())
        recorder.start("n")
        with self.assertRaises(RuntimeError) as caught:
            recorder.respond({"round": 1})
        self.assertIs(caught.exception, error)
        self.assertEqual(recorder.turns, [{"round": 1, "trace": None}])

    def test_trace_copy_failure_does_not_change_the_reply(self):
        class Uncopyable:
            def __deepcopy__(self, memo):
                raise TypeError("cannot copy")

        class BadTrace(StubSeller):
            def respond(self, message):
                self.decision_trace = {"value": Uncopyable()}
                return self.reply

        stub = BadTrace()
        recorder = bridge.RecordingSeller(stub)
        recorder.start("n")
        self.assertIs(recorder.respond({"round": 1}), stub.reply)
        self.assertEqual(recorder.turns, [{"round": 1, "trace": None}])
        self.assertIsInstance(recorder.copy_error, TypeError)


class EndingTests(unittest.TestCase):
    """Endings reached with scripted buyers, the real frozen seller and the official harness."""

    def setUp(self):
        self.store, self.policy = bridge.load_store_and_policy()

    def play(self, buyer, items):
        """Play through the bridge's own code path, and check it against an unwrapped run."""
        scenario = {"id": "scripted", "buyer": "scripted", "items": items, "reservation": 0.5}
        seller = technest_seller.Seller(self.store, self.policy)
        result = bridge._play(seller, copy.deepcopy(buyer), scenario, self.store, self.policy,
                              buyer_type="scripted", seed=0)
        raw = harness.run_negotiation(technest_seller.Seller(self.store, self.policy), copy.deepcopy(buyer),
                                      self.store, self.policy, "scripted")
        self.assertEqual(result.transcript, raw["transcript"])
        self.assertEqual(result.outcome["ended"], raw["ended"])
        self.assertEqual(len(result.seller_turns), sum(m["from"] == "seller" for m in raw["transcript"]))
        json.dumps(result.to_dict(), allow_nan=False)
        return result

    def just_below_floor(self):
        """A basket, and a bid ₹1 per unit below its floors: never compliant, but close enough for a final offer."""
        items = [{"sku": "S012", "qty": 2}, {"sku": "S004", "qty": 1}]
        bid = [dict(i, unit_price=harness.floor_price(self.store[i["sku"]], self.policy) - 1) for i in items]
        return items, bid

    def assert_round_11_is_last(self, result, message_type):
        senders = [(m["from"], m["round"]) for m in result.transcript]
        expected = [(who, r) for r in range(1, 11) for who in ("buyer", "seller")] + [("buyer", 11)]
        self.assertEqual(senders, expected)
        self.assertEqual(result.transcript[-1]["type"], message_type)
        self.assertEqual(result.outcome["rounds"], 10)
        self.assertEqual([t["round"] for t in result.seller_turns], list(range(1, 11)))
        self.assertEqual(result.seller_turns[-1]["trace"]["reason_code"], ts.FINAL_OFFER)
        self.assertEqual(result.buyer_facing()["messages"][-1]["round"], 11)

    def test_round_11_acceptance_is_kept_in_order(self):
        items, bid = self.just_below_floor()
        result = self.play(ScriptedBuyer({"type": "request", "items": bid, "text": "open"},
                                         {"type": "counter", "items": bid, "text": "again"},
                                         last={"type": "accept", "text": "ok"}), items)
        self.assert_round_11_is_last(result, "accept")
        self.assertEqual(result.outcome["ended"], "deal")
        self.assertEqual(result.deal["items"], result.transcript[-2]["items"])

    def test_round_11_deadlock_is_kept_in_order(self):
        items, bid = self.just_below_floor()
        result = self.play(ScriptedBuyer({"type": "request", "items": bid, "text": "open"},
                                         {"type": "counter", "items": bid, "text": "again"}), items)
        self.assert_round_11_is_last(result, "counter")
        self.assertEqual(result.outcome["ended"], "deadlock")
        self.assertTrue(result.score["deadlock"])
        self.assertIsNone(result.deal)

    def test_out_of_stock_early_exit_has_no_pricing_fields(self):
        sku = next(s for s in sorted(self.store) if self.store[s]["stock"] == 0)
        items = [{"sku": sku, "qty": 1}]
        result = self.play(ScriptedBuyer({"type": "request", "items": items, "text": "hi"},
                                         {"type": "walk_away", "text": "bye"}), items)
        self.assertEqual(result.outcome["ended"], "seller_walked")
        self.assertEqual(len(result.seller_turns), 1)
        trace = result.seller_turns[0]["trace"]
        self.assertEqual(trace["reason_code"], ts.WALK_UNAVAILABLE)
        self.assertFalse({"F", "L", "cap", "planned_total", "offer_total"} & set(trace))

    def test_no_basket_exit_has_no_pricing_fields(self):
        chat = {"type": "request", "text": "hello"}
        result = self.play(ScriptedBuyer(chat, chat), [{"sku": "S012", "qty": 1}])
        self.assertEqual(result.outcome["ended"], "seller_walked")
        self.assertEqual([t["trace"]["reason_code"] for t in result.seller_turns],
                         [ts.ASK_BASKET] * 9 + [ts.WALK_NO_BASKET])
        self.assertTrue(all("F" not in t["trace"] for t in result.seller_turns))

    def test_error_fallback_trace_without_round(self):
        items, bid = self.just_below_floor()
        buyer = ScriptedBuyer({"type": "request", "items": bid, "text": "open"},
                              {"type": "walk_away", "text": "bye"})
        with mock.patch.object(technest_seller.tpr, "normalise", side_effect=RuntimeError("forced")):
            result = self.play(buyer, items)
        turn = result.seller_turns[0]
        self.assertEqual(turn["trace"]["reason_code"], ts.FALLBACK)
        self.assertNotIn("round", turn["trace"])
        self.assertEqual(turn["round"], 1)                   # taken from the harness message instead
        self.assertEqual(result.outcome["ended"], "buyer_walked")

    def test_trace_copy_failure_is_reported_not_hidden(self):
        class Uncopyable:
            def __deepcopy__(self, memo):
                raise TypeError("cannot copy")

        class BadTraceSeller(technest_seller.Seller):
            def respond(self, message):
                reply = super().respond(message)
                self.decision_trace["bad"] = Uncopyable()
                return reply

        items, bid = self.just_below_floor()
        buyer = ScriptedBuyer({"type": "request", "items": bid, "text": "open"},
                              {"type": "walk_away", "text": "bye"})
        seller = BadTraceSeller(self.store, self.policy)
        scenario = {"id": "scripted", "buyer": "scripted", "items": items, "reservation": 0.5}
        with self.assertRaisesRegex(RuntimeError, "trace"):
            bridge._play(seller, buyer, scenario, self.store, self.policy, buyer_type="scripted", seed=0)


if __name__ == "__main__":
    unittest.main()
