"""Tests for the WS7 tuning harness (tests/ws7_tune.py).

Seed guards, parameter immutability, candidate generation, the dry run, the read-only decision recorder (proved
not to change any evaluator result), deadlock classification, stage logging and ordering, final selection and
the single hold-out. Experiment logic is exercised with a fake evaluator; the only real evaluator runs here are
the recorder-identity and determinism checks, with the default and one non-default parameter set.

Run from the project root:  python -B -m unittest discover -s tests -v
"""
import dataclasses
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[1]
TESTS = ROOT / "tests"
if str(TESTS) not in sys.path:
    sys.path.insert(0, str(TESTS))

import ws7_tune as tune                 # noqa: E402
import buyers                           # noqa: E402  (oracle only)
import evaluate                         # noqa: E402  (oracle only)
import tn_strategy as ts                # noqa: E402
from technest_seller import Seller      # noqa: E402

DEFAULT = ts.DEFAULT_PARAMS             # production defaults: frozen candidate B since WS7
V1 = tune.WS4_V1_PARAMS                 # historical WS7 experiment base
NO_GUARD = (lambda: None)


def fake_res(public_mean, own_mean=40.0, seed0=None, violations=0, non_f3=0, f3=0, errors=0):
    return {"seeds": list(tune.SELECTION_SEEDS), "n": tune.N,
            "public": {"0": {"score": public_mean}}, "own": {"0": {"score": own_mean}},
            "public_mean": public_mean, "own_mean": own_mean, "seed0": public_mean if seed0 is None else seed0,
            "violations": violations, "errors": errors,
            "deadlocks": {"public": {"f3": f3, "non_f3": non_f3}, "own": {"f3": 0, "non_f3": 0}}}


def hedge_evaluator(calls):
    """Fake evaluator: public mean rises as hedge_level falls (and with beta 2.0), everything eligible."""
    def evaluator(params):
        calls.append(params)
        score = 50.0 + 10 * (0.5 - params.hedge_level) + (1.0 if params.beta == 2.0 else 0.0) \
            + (0.5 if params.final_offer_gap == 0.86 else 0.0)
        return fake_res(score)
    return evaluator


class TempFiles(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.log = Path(self.tmp.name) / "tuning_log.md"
        self.runs = Path(self.tmp.name) / "ws7_runs.jsonl"

    def tearDown(self):
        self.tmp.cleanup()


# --------------------------------------------------------------------------- seeds

class SeedGuards(unittest.TestCase):

    def test_selection_and_holdout_seeds_are_disjoint(self):
        self.assertEqual(tune.SELECTION_SEEDS, (0, 1, 2, 3, 4))
        self.assertEqual(tune.HOLDOUT_SEEDS, (5, 6, 7, 8, 9))
        self.assertFalse(set(tune.SELECTION_SEEDS) & set(tune.HOLDOUT_SEEDS))

    def test_selection_refuses_holdout_and_malformed_seeds(self):
        for seeds in ((5,), (0, 5), (9,), (), (0, 0), (True,), ("0",), (0.0,), (10,), (-1,)):
            with self.subTest(seeds=seeds):
                with self.assertRaises(tune.Refused):
                    tune.check_seeds(seeds, "selection")
        self.assertEqual(tune.check_seeds((0, 1, 2, 3, 4), "selection"), (0, 1, 2, 3, 4))

    def test_holdout_refuses_selection_seeds(self):
        for seeds in ((0,), (4, 5), ()):
            with self.assertRaises(tune.Refused):
                tune.check_seeds(seeds, "holdout")
        with self.assertRaises(tune.Refused):
            tune.check_seeds((5,), "tuning")

    def test_evaluators_refuse_before_running_anything(self):
        with mock.patch.object(tune, "run_one", side_effect=AssertionError("must not run")):
            for seeds in ((5,), (0, 7)):
                with self.assertRaises(tune.Refused):
                    tune.evaluate_candidate(DEFAULT, seeds=seeds)
                with self.assertRaises(tune.Refused):
                    tune.evaluate_baseline(seeds)
            with self.assertRaises(tune.Refused):
                tune.evaluate_candidate(DEFAULT, purpose="holdout", seeds=(0,))


# --------------------------------------------------------------------------- parameters

class ParameterImmutability(unittest.TestCase):

    def test_production_defaults_are_the_frozen_candidate_b(self):
        self.assertEqual(dataclasses.asdict(DEFAULT), tune.FROZEN_B)
        self.assertEqual(tune.param_key(DEFAULT), "fa444969dbe0")
        self.assertEqual(tune.FROZEN_B_KEY, "fa444969dbe0")
        tune.check_defaults()

    def test_ws4_v1_fixture_is_the_fixed_historical_base(self):
        self.assertEqual(dataclasses.asdict(V1), tune.APPROVED_V1)
        self.assertEqual(tune.param_key(V1), "34a6d82c53b1")
        self.assertEqual(tune.WS4_V1_KEY, "34a6d82c53b1")
        self.assertNotEqual(V1, DEFAULT)
        diff = {k for k, v in tune.FROZEN_B.items() if tune.APPROVED_V1[k] != v}
        self.assertEqual(diff, {"beta", "hedge_level"})                  # B = WS4 v1 + the two frozen changes
        with self.assertRaises(dataclasses.FrozenInstanceError):
            V1.beta = 2.0

    def test_ws4_v1_fixture_does_not_follow_production_defaults(self):
        other = dataclasses.replace(DEFAULT, end_level=0.1)
        with mock.patch.object(tune.ts, "DEFAULT_PARAMS", other):
            self.assertEqual(tune.WS4_V1_PARAMS, V1)
            self.assertEqual(tune.best_so_far([]), V1)
            self.assertEqual([tune.param_key(p) for _, p in tune.extra_candidates("E8")],
                             ["1f192ebe45e7", "fa444969dbe0", "5442f76214ed"])

    def test_candidates_never_mutate_the_parameter_sets(self):
        before_prod, before_v1 = dataclasses.asdict(DEFAULT), dataclasses.asdict(V1)
        for stage in tune.STAGES[:-1]:
            for overrides, params in tune.candidates_for(stage, V1):
                self.assertIsNot(params, V1)
        self.assertEqual(dataclasses.asdict(ts.DEFAULT_PARAMS), before_prod)
        self.assertEqual(dataclasses.asdict(tune.WS4_V1_PARAMS), before_v1)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            DEFAULT.beta = 9.0

    def test_make_params_rejects_unknown_and_partial_basket(self):
        with self.assertRaises(ValueError):
            tune.make_params(V1, {"not_a_param": 1})
        with self.assertRaises(ValueError):
            tune.make_params(V1, {"partial_basket_enabled": True})

    def test_check_defaults_detects_a_changed_default(self):
        for wrong in (V1, dataclasses.replace(DEFAULT, beta=1.5), dataclasses.replace(DEFAULT, hedge_level=0.5),
                      dataclasses.replace(DEFAULT, hedge_round=6), dataclasses.replace(DEFAULT, final_offer_gap=0.8)):
            with self.subTest(wrong=tune.param_key(wrong)):
                with mock.patch.object(tune.ts, "DEFAULT_PARAMS", wrong):
                    with self.assertRaises(tune.Refused):
                        tune.check_defaults()

    def test_check_defaults_detects_a_changed_ws4_v1_fixture(self):
        with mock.patch.object(tune, "WS4_V1_PARAMS", dataclasses.replace(V1, beta=1.25)):
            with self.assertRaises(tune.Refused):
                tune.check_defaults()

    def test_dirty_production_code_is_refused_before_any_evaluation(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(tune, "production_clean", return_value=False):
            with self.assertRaises(tune.Refused):
                tune.run_stage("E1a", Path(tmp) / "l.md", Path(tmp) / "r.jsonl",
                               evaluator=lambda p: self.fail("must not evaluate"))


# --------------------------------------------------------------------------- candidates

class CandidateGeneration(unittest.TestCase):

    def test_stage_counts(self):
        counts = {s: len(tune.candidates_for(s, V1)) for s in tune.STAGES[:-1]}
        self.assertEqual(counts, {"E1a": 16, "E1b": 6, "E2": 21, "E3": 5, "E4": 12, "E5": 4, "E6": 2})

    def test_historical_candidate_keys_are_unchanged(self):
        """Keys regenerated from the WS4 v1 fixture equal the keys recorded during WS7."""
        e1a = [tune.param_key(p) for _, p in tune.candidates_for("E1a", tune.best_so_far([]))]
        for key in ("34a6d82c53b1", "6d274db62a3c", "3f10fd8ab790", "23f747502d75", "70ae930033df"):
            self.assertIn(key, e1a)
        e1a_choice = tune.make_params(V1, {"hedge_round": 6, "hedge_level": 0.40})
        self.assertEqual(tune.param_key(e1a_choice), "23f747502d75")
        e1b = [tune.param_key(p) for _, p in tune.candidates_for("E1b", e1a_choice)]
        self.assertIn("5442f76214ed", e1b)
        self.assertEqual([tune.param_key(p) for _, p in tune.extra_candidates("E8")],
                         ["1f192ebe45e7", "fa444969dbe0", "5442f76214ed"])

    def test_recorded_ws7_results_match_the_regenerated_keys(self):
        """Read-only check of the real results file: records keep their keys, E1a matches the WS4 v1 grid."""
        if not tune.RUNS_PATH.exists():
            self.skipTest("results/ws7_runs.jsonl not present")
        records = tune.load_records(tune.RUNS_PATH)
        for r in records:
            if r["kind"] == "candidate":
                self.assertEqual(tune.param_key(tune.params_from_dict(r["params"])), r["key"])
        e1a = [r for r in records if r["kind"] == "stage_result" and r["stage"] == "E1a"]
        if e1a:
            self.assertEqual(e1a[0]["evaluated"], [tune.param_key(p) for _, p in tune.candidates_for("E1a", V1)])
            self.assertEqual(e1a[0]["base_key"], tune.WS4_V1_KEY)
        holdouts = [r for r in records if r["kind"] == "holdout"]
        if holdouts:
            self.assertEqual(len(holdouts), 1)
            self.assertEqual(holdouts[0]["defaults_key"], tune.WS4_V1_KEY)       # historical group: WS4 v1
            self.assertEqual(holdouts[0]["key"], tune.FROZEN_B_KEY)

    def test_each_stage_contains_its_base_and_is_deterministic(self):
        base = tune.make_params(V1, {"beta": 2.0})
        for stage in tune.STAGES[:-1]:
            keys = [tune.param_key(p) for _, p in tune.candidates_for(stage, base)]
            self.assertEqual(len(keys), len(set(keys)), stage)
            self.assertEqual(keys, [tune.param_key(p) for _, p in tune.candidates_for(stage, base)])
            self.assertIn(tune.param_key(base), keys, stage)

    def test_candidates_build_on_the_carried_forward_base(self):
        base = tune.make_params(V1, {"hedge_level": 0.35, "beta": 2.0})
        for _, params in tune.candidates_for("E2", base):
            self.assertEqual((params.hedge_level, params.beta), (0.35, 2.0))

    def test_refine_uses_the_two_largest_gains(self):
        base = tune.make_params(V1, {"hedge_level": 0.40, "final_offer_gap": 0.86, "beta": 2.0})
        records = [{"kind": "stage_result", "stage": s, "gain": g} for s, g in
                   (("E1a", 2.0), ("E1b", 0.3), ("E2", 1.0), ("E3", 0.0), ("E4", -0.5), ("E5", None), ("E6", 0.0))]
        cands = tune.candidates_for("refine", base, records)
        self.assertEqual(len(cands), 9)
        self.assertEqual({p.hedge_level for _, p in cands}, {0.35, 0.40, 0.45})
        self.assertEqual({p.final_offer_gap for _, p in cands}, {0.83, 0.86, 0.88})
        self.assertTrue(all(p.beta == 2.0 for _, p in cands))

    def test_refine_without_gains_is_just_the_base(self):
        records = [{"kind": "stage_result", "stage": s, "gain": 0.0} for s in tune.STAGES[:-1]]
        self.assertEqual([tune.param_key(p) for _, p in tune.candidates_for("refine", V1, records)],
                         [tune.param_key(V1)])


# --------------------------------------------------------------------------- dry run

class DryRun(TempFiles):

    def test_list_evaluates_nothing_and_writes_nothing(self):
        out = io.StringIO()
        with mock.patch.object(evaluate, "run", side_effect=AssertionError("must not evaluate")), \
                mock.patch.object(tune, "run_one", side_effect=AssertionError("must not evaluate")):
            counts = tune.list_candidates(self.runs, out)
            with mock.patch("sys.stdout", io.StringIO()):
                self.assertEqual(tune.main(["--log", str(self.log), "--runs", str(self.runs), "list"]), 0)
        self.assertEqual(counts, {"grid_entries": 66, "new_evaluations_max": 60, "with_refine_max": 69,
                                  "e8_candidates": 3, "e8_to_evaluate": 3})    # empty runs file: nothing recorded
        self.assertFalse(self.log.exists())
        self.assertFalse(self.runs.exists())
        self.assertIn("no evaluation is executed", out.getvalue())


# --------------------------------------------------------------------------- recorder

class _StubSeller:
    def __init__(self):
        self.decision_trace = None
        self.reply = {"type": "message", "text": "Thank you."}

    def start(self, negotiation_id):
        self.started = negotiation_id

    def respond(self, message):
        self.decision_trace = {"reason_code": ts.FINAL_OFFER}
        return self.reply


class DecisionRecorderIsReadOnly(unittest.TestCase):

    def test_returns_the_sellers_own_reply_object(self):
        stub, sink = _StubSeller(), {}
        rec = tune.DecisionRecorder(stub, sink)
        rec.start("n1")
        self.assertIs(rec.respond({"type": "request"}), stub.reply)
        self.assertEqual(stub.started, "n1")
        self.assertEqual(sink["n1"], {"turns": 1, "last_reason": ts.FINAL_OFFER, "errors": 0, "fallbacks": 0})

    def test_identical_evaluator_results_with_and_without_the_recorder(self):
        """Same rows (scores, outcomes, deals) and the same transcripts, message by message, in the same order."""
        non_default = tune.make_params(V1, {"hedge_level": 0.40, "final_offer_gap": 0.86})
        for params in (DEFAULT, non_default):
            for bot_set, seed in (("public", 0), ("own", 1)):
                with self.subTest(params=tune.param_key(params), bots=bot_set, seed=seed):
                    bots = tune.BOT_SETS[bot_set]
                    scenarios = buyers.make_scenarios(tune.STORE, tune.POLICY, tune.N, seed, bots)
                    plain_rows, plain_tx, _ = evaluate.run(tune.functools.partial(Seller, params=params), scenarios,
                                                           bots, tune.STORE, tune.POLICY, 1)
                    factory = tune.RecordingFactory(params)
                    rec_rows, rec_tx, _ = evaluate.run(factory, scenarios, bots, tune.STORE, tune.POLICY, 1)
                    self.assertEqual(rec_rows, plain_rows)
                    # Compare serialised: our extreme_numbers bot sends NaN prices, and NaN != NaN in Python.
                    self.assertEqual(json.dumps(rec_tx, sort_keys=True), json.dumps(plain_tx, sort_keys=True))
                    self.assertEqual(set(factory.decisions), {r["id"] for r in rec_rows})
                    for row, tx in zip(rec_rows, rec_tx):
                        seller_turns = sum(m["from"] == "seller" for m in tx["transcript"])
                        self.assertEqual(factory.decisions[row["id"]]["turns"], seller_turns, row["id"])


# --------------------------------------------------------------------------- deadlocks

class DeadlockClassification(unittest.TestCase):

    def test_only_a_final_offer_counts_as_f3(self):
        rows = [{"id": "a", "deadlock": True}, {"id": "b", "deadlock": True}, {"id": "c", "deadlock": True},
                {"id": "d", "deadlock": False}]
        decisions = {"a": {"last_reason": ts.FINAL_OFFER}, "b": {"last_reason": ts.CONCEDE},
                     "d": {"last_reason": ts.FINAL_OFFER}}
        self.assertEqual(tune.classify_deadlocks(rows, decisions), (1, 2))      # "c" has no record: non-F3

    def test_screening_rules(self):
        self.assertEqual(tune.OWN_MIN, 34.2627374355547)                               # exact, unrounded
        self.assertTrue(tune.screen_ok(fake_res(50.0, own_mean=tune.OWN_MIN)))
        self.assertTrue(tune.screen_ok(fake_res(50.0, own_mean=34.2627374355547)))     # current default: equal
        self.assertFalse(tune.screen_ok(fake_res(50.0, own_mean=34.2627374355546)))    # just below: rejected
        self.assertFalse(tune.screen_ok(fake_res(50.0, violations=1)))
        self.assertFalse(tune.screen_ok(fake_res(50.0, non_f3=1)))
        self.assertFalse(tune.screen_ok(fake_res(50.0, errors=1)))
        self.assertTrue(tune.screen_ok(fake_res(50.0, f3=5)))                          # F3 deadlocks allowed
        self.assertTrue(tune.final_ok(fake_res(50.0, seed0=48.49999517), 48.48999517099441))
        self.assertFalse(tune.final_ok(fake_res(50.0, seed0=48.48999517099441), 48.48999517099441))   # strict

    def test_real_run_classifies_every_deadlock(self):
        res = tune.run_one(DEFAULT, "own", 2)                  # production defaults (candidate B); this run has F3 deadlocks
        self.assertGreater(res["deadlocks"], 0)
        self.assertEqual(res["f3_deadlocks"] + res["non_f3_deadlocks"], res["deadlocks"])
        self.assertEqual((res["unrecorded"], res["trace_errors"], res["fallbacks"]), (0, 0, 0))


# --------------------------------------------------------------------------- stages, logging, selection, hold-out

class StageFlowAndLogging(TempFiles):

    def test_stage_writes_compact_records_and_a_log_table(self):
        calls = []
        chosen, items = tune.run_stage("E1a", self.log, self.runs, hedge_evaluator(calls), NO_GUARD)
        records = tune.load_records(self.runs)
        self.assertEqual(len(calls), 16)
        self.assertEqual(sum(r["kind"] == "candidate" for r in records), 16)
        result = [r for r in records if r["kind"] == "stage_result"][0]
        self.assertEqual(result["chosen_params"]["hedge_level"], 0.30)
        self.assertTrue(result["eligible"])
        self.assertNotIn("transcript", self.runs.read_text(encoding="utf-8"))
        log = self.log.read_text(encoding="utf-8")
        self.assertIn("# WS7 tuning log", log)
        self.assertIn("## Stage E1a", log)
        self.assertEqual(log.count(" ←"), 1)
        tune.check_defaults()

    def test_stage_order_duplicates_and_caching(self):
        calls = []
        with self.assertRaises(tune.Refused):
            tune.run_stage("E2", self.log, self.runs, hedge_evaluator(calls), NO_GUARD)       # E1a, E1b first
        tune.run_stage("E1a", self.log, self.runs, hedge_evaluator(calls), NO_GUARD)
        with self.assertRaises(tune.Refused):
            tune.run_stage("E1a", self.log, self.runs, hedge_evaluator(calls), NO_GUARD)      # no repeats
        before = len(calls)
        tune.run_stage("E1b", self.log, self.runs, hedge_evaluator(calls), NO_GUARD)
        self.assertEqual(len(calls) - before, 5)                         # the carried-forward base is cached
        with self.assertRaises(tune.Refused):
            tune.run_stage("nope", self.log, self.runs, hedge_evaluator(calls), NO_GUARD)

    def test_ineligible_stage_keeps_its_base(self):
        tune.run_stage("E1a", self.log, self.runs, lambda p: fake_res(60.0, own_mean=30.0), NO_GUARD)
        result = [r for r in tune.load_records(self.runs) if r["kind"] == "stage_result"][0]
        self.assertFalse(result["eligible"])
        self.assertEqual(result["chosen_key"], tune.param_key(V1))
        self.assertIn("No eligible candidate", self.log.read_text(encoding="utf-8"))

    def test_violations_and_non_f3_deadlocks_are_never_carried_forward(self):
        def evaluator(params):
            if params.hedge_level == 0.30:
                return fake_res(99.0, violations=1)
            if params.hedge_level == 0.35:
                return fake_res(98.0, non_f3=1)
            return fake_res(40.0 + params.hedge_level)
        chosen, _ = tune.run_stage("E1a", self.log, self.runs, evaluator, NO_GUARD)
        chosen_params = [r for r in tune.load_records(self.runs) if r["kind"] == "stage_result"][0]["chosen_params"]
        self.assertEqual(chosen_params["hedge_level"], 0.50)

    def test_select_applies_the_exact_seed0_threshold_then_holdout_runs_once(self):
        calls = []
        tune.run_all(self.log, self.runs, hedge_evaluator(calls), NO_GUARD)
        baseline = {str(s): 48.48999517099441 + s for s in tune.SELECTION_SEEDS}
        sel = tune.select_final(self.log, self.runs, baseline_fn=lambda: baseline, guard=NO_GUARD)
        self.assertEqual(sel["baseline_seed0"], 48.48999517099441)
        self.assertIsNotNone(sel["selected_key"])
        records = tune.load_records(self.runs)
        best_mean = max(r["results"]["public_mean"] for r in records if r["kind"] == "candidate")
        selected = [r for r in records if r["kind"] == "candidate" and r["key"] == sel["selected_key"]][0]
        self.assertEqual(selected["results"]["public_mean"], best_mean)
        self.assertIn("48.48999517099441", self.log.read_text(encoding="utf-8"))
        with self.assertRaises(tune.Refused):
            tune.select_final(self.log, self.runs, baseline_fn=lambda: baseline, guard=NO_GUARD)

        holdout_calls = []
        fake_holdout = (lambda p: holdout_calls.append(p) or fake_res(50.0))
        with self.assertRaises(tune.Refused):
            tune.run_holdout("not-the-selected-key", self.log, self.runs, fake_holdout, lambda: {}, NO_GUARD)
        self.assertEqual(holdout_calls, [])
        tune.run_holdout(sel["selected_key"], self.log, self.runs, fake_holdout, lambda: {"5": 1.0}, NO_GUARD)
        self.assertEqual([tune.param_key(p) for p in holdout_calls],                # candidate, then defaults
                         [sel["selected_key"], tune.param_key(V1)])
        with self.assertRaises(tune.Refused):                                       # never twice
            tune.run_holdout(sel["selected_key"], self.log, self.runs, fake_holdout, lambda: {}, NO_GUARD)
        with self.assertRaises(tune.Refused):                                       # no tuning after it
            tune.run_stage("E1a", self.log, self.runs, hedge_evaluator(calls), NO_GUARD)
        self.assertEqual(len(holdout_calls), 2)
        self.assertEqual(sum(r["kind"] == "holdout" for r in tune.load_records(self.runs)), 1)

    def test_select_with_no_qualifying_candidate_freezes_nothing(self):
        tune.run_all(self.log, self.runs, lambda p: fake_res(45.0), NO_GUARD)
        sel = tune.select_final(self.log, self.runs, baseline_fn=lambda: {str(s): 48.5 for s in range(5)},
                                guard=NO_GUARD)
        self.assertIsNone(sel["selected_key"])
        self.assertIn("Gate B is not passed", self.log.read_text(encoding="utf-8"))
        with self.assertRaises(tune.Refused):
            tune.run_holdout("anything", self.log, self.runs, lambda p: self.fail("no"), lambda: {}, NO_GUARD)

    def test_holdout_refused_before_selection_and_after_an_interrupted_start(self):
        with self.assertRaises(tune.Refused):
            tune.run_holdout("k", self.log, self.runs, lambda p: self.fail("no"), lambda: {}, NO_GUARD)
        tune.ensure_files(self.log, self.runs)
        tune.append_log(self.log, "\n## HOLDOUT RUN (seeds 5-9): `k`\n")              # started, then interrupted
        self.assertTrue(tune.holdout_done(tune.load_records(self.runs), self.log))


E8_A, E8_B, E8_C = "1f192ebe45e7", "fa444969dbe0", "5442f76214ed"


def fake_seed_summary():
    """What run_one returns for one seed, with the fields aggregate() reads."""
    return {"score": 40.0, "policy": 0, "truth": 0, "deadlocks": 0, "f3_deadlocks": 0, "non_f3_deadlocks": 0,
            "transcript_errors": 0, "trace_errors": 0, "fallbacks": 0, "unrecorded": 0, "by_buyer": {}}


class E8Stage(TempFiles):

    def record_c(self):
        """C as E1b recorded it (the precondition for E8)."""
        params = tune.make_params(V1, {"beta": 2.0, "hedge_round": 6, "hedge_level": 0.40})
        tune.ensure_files(self.log, self.runs)
        tune.append_record(self.runs, {"kind": "candidate", "stage": "E1b", "key": tune.param_key(params),
                                       "params": tune.params_dict(params), "overrides": {}, "results": fake_res(47.0)})

    def candidate_keys(self):
        return [r["key"] for r in tune.load_records(self.runs) if r["kind"] == "candidate"]

    def test_candidate_identities_and_parameter_values(self):
        cands = tune.extra_candidates("E8")
        self.assertEqual([tune.param_key(p) for _, p in cands], [E8_A, E8_B, E8_C])
        for (overrides, params), round_ in zip(cands, (4, 5, 6)):
            self.assertEqual((params.beta, params.hedge_round, params.hedge_level, params.projection_window),
                             (2.0, round_, 0.40, 3))
            others = {k: v for k, v in tune.params_dict(params).items()
                      if k not in ("beta", "hedge_round", "hedge_level")}
            self.assertEqual(others, {k: v for k, v in tune.APPROVED_V1.items() if k in others})
        self.assertEqual(tune.EXTRA_REUSED["E8"], (E8_C,))
        with self.assertRaises(tune.Refused):
            tune.extra_candidates("E9")
        tune.check_defaults()

    def test_evaluates_only_a_and_b_and_never_re_records_c(self):
        self.record_c()
        calls = []
        items = tune.run_extra_stage("E8", self.log, self.runs,
                                     lambda p: calls.append(tune.param_key(p)) or fake_res(46.0), NO_GUARD)
        self.assertEqual(calls, [E8_A, E8_B])
        self.assertEqual(self.candidate_keys(), [E8_C, E8_A, E8_B])          # C exactly once, from E1b
        self.assertEqual([k for k, _, _ in items], [E8_A, E8_B, E8_C])
        result = [r for r in tune.load_records(self.runs) if r["kind"] == "stage_result"][0]
        self.assertEqual((result["stage"], result["newly_evaluated"], result["reused"], result["carry_forward"]),
                         ("E8", [E8_A, E8_B], [E8_C], False))
        new = [r for r in tune.load_records(self.runs) if r["kind"] == "candidate" and r["stage"] == "E8"]
        self.assertEqual(sorted(r["key"] for r in new), sorted([E8_A, E8_B]))
        log = self.log.read_text(encoding="utf-8")
        self.assertIn("## Stage E8", log)
        self.assertIn(E8_C + " (reused)", log)
        tune.check_defaults()

    def test_duplicate_run_is_refused_without_evaluating(self):
        self.record_c()
        tune.run_extra_stage("E8", self.log, self.runs, lambda p: fake_res(46.0), NO_GUARD)
        with self.assertRaises(tune.Refused):
            tune.run_extra_stage("E8", self.log, self.runs, lambda p: self.fail("must not evaluate"), NO_GUARD)
        self.assertEqual(sorted(self.candidate_keys()), sorted([E8_A, E8_B, E8_C]))

    def test_refused_when_c_is_not_recorded(self):
        with self.assertRaises(tune.Refused):
            tune.run_extra_stage("E8", self.log, self.runs, lambda p: self.fail("must not evaluate"), NO_GUARD)
        self.assertEqual(self.candidate_keys(), [])

    def test_refused_after_the_holdout(self):
        self.record_c()
        tune.append_record(self.runs, {"kind": "holdout", "key": "x"})
        with self.assertRaises(tune.Refused):
            tune.run_extra_stage("E8", self.log, self.runs, lambda p: self.fail("must not evaluate"), NO_GUARD)

    def test_integrity_guard_still_enforced(self):
        self.record_c()
        with mock.patch.object(tune, "production_clean", return_value=False):
            with self.assertRaises(tune.Refused):
                tune.run_extra_stage("E8", self.log, self.runs, lambda p: self.fail("must not evaluate"))
        with mock.patch.object(tune, "production_clean", return_value=True), \
                mock.patch.object(tune.ts, "DEFAULT_PARAMS", V1):
            with self.assertRaises(tune.Refused):                       # the real guard checks the defaults first
                tune.run_extra_stage("E8", self.log, self.runs, lambda p: self.fail("must not evaluate"))
        self.assertEqual(self.candidate_keys(), [E8_C])

    def test_default_evaluator_uses_only_selection_seeds(self):
        self.record_c()
        seen = []

        def fake_run_one(params, bot_set, seed, n=tune.N):
            seen.append((tune.param_key(params), bot_set, seed, n))
            return fake_seed_summary()
        with mock.patch.object(tune, "run_one", side_effect=fake_run_one):
            tune.run_extra_stage("E8", self.log, self.runs, guard=NO_GUARD)
        self.assertEqual({s for _, _, s, _ in seen}, set(tune.SELECTION_SEEDS))
        self.assertEqual({b for _, b, _, _ in seen}, {"public", "own"})
        self.assertEqual({k for k, _, _, _ in seen}, {E8_A, E8_B})
        self.assertEqual({n for _, _, _, n in seen}, {tune.N})
        self.assertEqual(len(seen), 2 * 2 * len(tune.SELECTION_SEEDS))

    def test_e8_records_join_the_select_pool_but_not_the_carry_forward_chain(self):
        self.record_c()
        tune.run_extra_stage("E8", self.log, self.runs, lambda p: fake_res(46.0), NO_GUARD)
        records = tune.load_records(self.runs)
        self.assertEqual(set(tune.candidate_results(records)), {E8_A, E8_B, E8_C})    # the pool select reads
        self.assertEqual(tune.best_so_far(records), V1)                           # chain unaffected
        self.assertNotIn("E8", tune.STAGES)

    def test_dry_run_lists_e8_against_real_records(self):
        self.record_c()
        out = io.StringIO()
        with mock.patch.object(tune, "run_one", side_effect=AssertionError("must not evaluate")):
            counts = tune.list_candidates(self.runs, out)
        self.assertEqual((counts["e8_candidates"], counts["e8_to_evaluate"]), (3, 2))
        self.assertIn(E8_C, out.getvalue())


B_KEY = "fa444969dbe0"
BASE0 = 48.48999517099441
BASELINE5 = {str(s): BASE0 + s for s in tune.SELECTION_SEEDS}
REASON = "Round-5 hedge: robustness trade-off against less-patient buyers."


class ReviewerChoiceAndHoldout(TempFiles):
    """WS7 amendment: `select --key/--reason` (an explicit, recorded override) and the three-group hold-out."""

    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(tune, "git_head", return_value="test")   # speed: no git call per fake record
        patcher.start()
        self.addCleanup(patcher.stop)

    def build_pool(self, b_res=None, b_copies=1):
        """E1a-E6 with a fake evaluator (all qualify, public ~59.5-59.7), plus B recorded as E8 measured it."""
        for stage in tune.STAGES[:-1]:
            tune.run_stage(stage, self.log, self.runs, lambda p: fake_res(60.0 - p.hedge_level), NO_GUARD)
        params = tune.make_params(V1, {"beta": 2.0, "hedge_level": 0.40})
        self.assertEqual(tune.param_key(params), B_KEY)
        res = b_res or fake_res(47.1495, own_mean=34.3005, seed0=49.2487, f3=7)
        for _ in range(b_copies):
            tune.append_record(self.runs, {"kind": "candidate", "stage": "E8", "key": B_KEY,
                                           "params": tune.params_dict(params), "overrides": {}, "results": res})
        return params

    def selections(self):
        return [r for r in tune.load_records(self.runs) if r["kind"] == "selection"]

    def candidates_snapshot(self):
        return [r for r in tune.load_records(self.runs) if r["kind"] == "candidate"]

    def choose_b(self):
        return tune.select_final(self.log, self.runs, baseline_fn=lambda: BASELINE5, guard=NO_GUARD,
                                 key=B_KEY, reason=REASON)

    # ---- plain select is unchanged

    def test_plain_select_keeps_the_ranking_rule_and_its_refine_requirement(self):
        self.build_pool()
        with self.assertRaises(tune.Refused):                                  # refine still required
            tune.select_final(self.log, self.runs, baseline_fn=lambda: BASELINE5, guard=NO_GUARD)
        self.assertEqual(self.selections(), [])
        tune.run_stage("refine", self.log, self.runs, lambda p: fake_res(60.0 - p.hedge_level), NO_GUARD)
        records = tune.load_records(self.runs)
        items = [(k, tune.params_from_dict(r["params"]), r["results"])
                 for k, r in sorted(tune.candidate_results(records).items())]
        expected = tune.select_best(items, baseline_seed0=BASE0)
        sel = tune.select_final(self.log, self.runs, baseline_fn=lambda: BASELINE5, guard=NO_GUARD)
        self.assertEqual(sel["selected_key"], expected[0])
        self.assertNotEqual(sel["selected_key"], B_KEY)
        self.assertEqual(set(sel), {"kind", "baseline_seed0", "selected_key", "selected_params", "meta"})   # as before
        self.assertNotIn("REVIEWER CHOICE", self.log.read_text(encoding="utf-8"))

    # ---- reviewer choice

    def test_reviewer_choice_records_b_its_rank_and_the_override(self):
        params = self.build_pool()
        before = self.candidates_snapshot()
        sel = self.choose_b()
        self.assertEqual(self.selections(), [sel])
        self.assertEqual((sel["mode"], sel["selected_key"], sel["selected_params"]),
                         ("reviewer_choice", B_KEY, tune.params_dict(params)))
        self.assertEqual(sel["override"], "reviewer override of the highest-public-mean selection rule")
        self.assertEqual(sel["reason"], REASON)
        self.assertEqual(sel["baseline_seed0"], BASE0)
        self.assertEqual(sel["ordinary_rank"], sel["qualifying_count"])         # B is last in this fake pool
        self.assertGreater(sel["qualifying_count"], 1)
        self.assertNotEqual(sel["ordinary_choice_key"], B_KEY)
        self.assertGreater(sel["ordinary_choice_public_mean"], sel["selected_public_mean"])
        self.assertFalse(sel["refine_run"])
        self.assertEqual(self.candidates_snapshot(), before)                   # results untouched
        log = self.log.read_text(encoding="utf-8")
        for text in ("REVIEWER CHOICE", "reviewer override of the highest-public-mean selection rule", REASON,
                     "{} of {}".format(sel["ordinary_rank"], sel["qualifying_count"]), sel["ordinary_choice_key"]):
            self.assertIn(text, log)
        tune.check_defaults()

    def test_reviewer_rank_matches_the_ordinary_order(self):
        self.build_pool(b_res=fake_res(59.65, own_mean=40.0, seed0=59.65))     # mid-pool
        sel = self.choose_b()
        records = tune.load_records(self.runs)
        items = [(k, tune.params_from_dict(r["params"]), r["results"])
                 for k, r in sorted(tune.candidate_results(records).items())]
        order = [k for k, _, _ in tune.qualifying(items, BASE0)]
        self.assertEqual(sel["ordinary_rank"], order.index(B_KEY) + 1)
        self.assertEqual(sel["ordinary_choice_key"], order[0])

    def test_missing_duplicate_and_unqualified_keys_are_refused_without_a_selection(self):
        cases = [("missing", None, 1, "000000000000"), ("duplicate", None, 2, B_KEY),
                 ("seed0 equal to baseline", fake_res(47.0, own_mean=34.3005, seed0=BASE0), 1, B_KEY),
                 ("own below threshold", fake_res(47.0, own_mean=34.2627374355546, seed0=49.0), 1, B_KEY),
                 ("violation", fake_res(47.0, own_mean=34.3005, seed0=49.0, violations=1), 1, B_KEY),
                 ("non-F3 deadlock", fake_res(47.0, own_mean=34.3005, seed0=49.0, non_f3=1), 1, B_KEY),
                 ("error", fake_res(47.0, own_mean=34.3005, seed0=49.0, errors=1), 1, B_KEY)]
        for label, b_res, copies, key in cases:
            with self.subTest(case=label):
                self.tearDown()
                self.setUp()
                self.build_pool(b_res=b_res, b_copies=copies)
                with self.assertRaises(tune.Refused):
                    tune.select_final(self.log, self.runs, baseline_fn=lambda: BASELINE5, guard=NO_GUARD,
                                      key=key, reason=REASON)
                self.assertEqual(self.selections(), [])
                self.assertNotIn("REVIEWER CHOICE", self.log.read_text(encoding="utf-8"))

    def test_reason_is_required_and_stages_must_be_done(self):
        with self.assertRaises(tune.Refused):                                  # E1a-E6 not done
            self.choose_b()
        self.build_pool()
        for key, reason in ((B_KEY, None), (B_KEY, "   "), (None, REASON), ("", REASON)):
            with self.assertRaises(tune.Refused):
                tune.select_final(self.log, self.runs, baseline_fn=lambda: BASELINE5, guard=NO_GUARD,
                                  key=key, reason=reason)
        self.assertEqual(self.selections(), [])
        with mock.patch("sys.stdout", io.StringIO()), mock.patch("sys.stderr", io.StringIO()):
            self.assertEqual(tune.main(["--log", str(self.log), "--runs", str(self.runs), "select", "--key", B_KEY]), 2)
        self.assertEqual(self.selections(), [])

    def test_only_one_selection_and_none_after_the_holdout(self):
        self.build_pool()
        self.choose_b()
        with self.assertRaises(tune.Refused):
            self.choose_b()
        self.assertEqual(len(self.selections()), 1)
        self.tearDown()
        self.setUp()
        self.build_pool()
        tune.append_log(self.log, "\n## HOLDOUT RUN (seeds 5-9): `x`\n")
        with self.assertRaises(tune.Refused):
            self.choose_b()
        self.assertEqual(self.selections(), [])

    def test_reviewer_choice_keeps_the_integrity_guard(self):
        self.build_pool()
        with mock.patch.object(tune, "production_clean", return_value=False):
            with self.assertRaises(tune.Refused):
                tune.select_final(self.log, self.runs, baseline_fn=lambda: BASELINE5, key=B_KEY, reason=REASON)
        self.assertEqual(self.selections(), [])

    # ---- hold-out: three groups, seeds 5-9

    def test_holdout_evaluates_candidate_defaults_and_kit_baseline_on_seeds_5_to_9(self):
        self.build_pool()
        self.choose_b()
        seen = []

        def fake_run_one(seller_cls_or_params, bot_set, seed, n=tune.N):
            if isinstance(seller_cls_or_params, tune.ts.StrategyParams):
                who = tune.param_key(seller_cls_or_params)
            else:
                who = "kit_baseline" if seller_cls_or_params is tune.example_seller.Seller else "other"
            seen.append((who, bot_set, seed, n))
            return fake_seed_summary()
        with mock.patch.object(tune, "run_one", side_effect=fake_run_one):
            tune.run_holdout(B_KEY, self.log, self.runs, guard=NO_GUARD)
        groups = {}
        for who, bot_set, seed, n in seen:
            groups.setdefault(who, set()).add((bot_set, seed))
            self.assertEqual(n, tune.N)
        five_to_nine = set(tune.HOLDOUT_SEEDS)
        self.assertEqual(set(groups), {B_KEY, tune.param_key(V1), "kit_baseline"})
        self.assertEqual(groups[B_KEY], {(b, s) for b in ("public", "own") for s in five_to_nine})
        self.assertEqual(groups[tune.param_key(V1)], {(b, s) for b in ("public", "own") for s in five_to_nine})
        self.assertEqual(groups["kit_baseline"], {("public", s) for s in five_to_nine})
        self.assertFalse(any(seed in tune.SELECTION_SEEDS for _, _, seed, _ in seen))
        hold = [r for r in tune.load_records(self.runs) if r["kind"] == "holdout"]
        self.assertEqual(len(hold), 1)
        self.assertEqual((hold[0]["key"], hold[0]["selection_mode"], hold[0]["defaults_key"], hold[0]["seeds"]),
                         (B_KEY, "reviewer_choice", tune.param_key(V1), list(tune.HOLDOUT_SEEDS)))
        self.assertEqual(hold[0]["defaults_key"], tune.WS4_V1_KEY)          # historical WS4 v1, not production B
        self.assertNotEqual(hold[0]["defaults_key"], tune.param_key(DEFAULT))
        self.assertEqual(hold[0]["defaults_label"], "historical WS4 v1 defaults")
        self.assertEqual(sorted(hold[0]["baseline_scores"]), [str(s) for s in tune.HOLDOUT_SEEDS])
        log = self.log.read_text(encoding="utf-8")
        for heading in ("### Group 1: selected candidate", "### Group 2: historical WS4 v1 defaults",
                        "### Group 3: kit baseline"):
            self.assertIn(heading, log)
        self.assertNotIn("Group 2: approved defaults", log)
        self.assertLess(log.index("## HOLDOUT RUN"), log.index("### Group 1"))
        tune.check_defaults()

    def test_holdout_integrity_guard_runs_before_the_marker(self):
        self.build_pool()
        self.choose_b()
        with mock.patch.object(tune, "production_clean", return_value=False):
            with self.assertRaises(tune.Refused):
                tune.run_holdout(B_KEY, self.log, self.runs, lambda p: self.fail("no"), lambda: {})
        self.assertNotIn("HOLDOUT RUN", self.log.read_text(encoding="utf-8"))
        self.assertFalse(any(r["kind"] == "holdout" for r in tune.load_records(self.runs)))

    def test_interrupted_holdout_cannot_be_repeated_and_blocks_all_tuning(self):
        self.build_pool()
        self.choose_b()
        calls = []

        def crashing(params):
            calls.append(params)
            raise RuntimeError("interrupted")
        with self.assertRaises(RuntimeError):
            tune.run_holdout(B_KEY, self.log, self.runs, crashing, lambda: {}, NO_GUARD)
        self.assertEqual(len(calls), 1)
        self.assertIn("HOLDOUT RUN", self.log.read_text(encoding="utf-8"))       # marker written first
        self.assertFalse(any(r["kind"] == "holdout" for r in tune.load_records(self.runs)))
        with self.assertRaises(tune.Refused):
            tune.run_holdout(B_KEY, self.log, self.runs, lambda p: self.fail("no"), lambda: {}, NO_GUARD)
        with self.assertRaises(tune.Refused):
            tune.run_stage("refine", self.log, self.runs, lambda p: self.fail("no"), NO_GUARD)
        with self.assertRaises(tune.Refused):
            tune.run_extra_stage("E8", self.log, self.runs, lambda p: self.fail("no"), NO_GUARD)
        with self.assertRaises(tune.Refused):
            tune.run_all(self.log, self.runs, lambda p: self.fail("no"), NO_GUARD)
        self.assertEqual(len(calls), 1)


class ProductionIntegrity(unittest.TestCase):
    """production_clean recognises the approved freeze state: frozen tn_strategy.py by hash, the rest equal HEAD."""

    def test_the_recorded_freeze_hash_matches_the_frozen_strategy_file(self):
        self.assertEqual(tune.normalised_sha256(tune.ROOT / tune.FROZEN_STRATEGY_FILE), tune.FROZEN_STRATEGY_SHA256)

    def test_hash_ignores_crlf_line_endings(self):
        with tempfile.TemporaryDirectory() as tmp:
            lf, crlf = Path(tmp) / "lf.py", Path(tmp) / "crlf.py"
            lf.write_bytes(b"a = 1\nb = 2\n")
            crlf.write_bytes(b"a = 1\r\nb = 2\r\n")
            self.assertEqual(tune.normalised_sha256(lf), tune.normalised_sha256(crlf))

    def test_wrong_strategy_content_fails_without_calling_git(self):
        with mock.patch.object(tune, "normalised_sha256", return_value="0" * 64), \
                mock.patch.object(tune.subprocess, "run", side_effect=AssertionError("git must not run")):
            self.assertFalse(tune.production_clean())

    def test_git_check_covers_seller_bots_and_kit_but_excludes_only_the_frozen_file(self):
        calls = []

        def fake_run(args, **kw):
            calls.append(args)
            return mock.Mock(returncode=0)
        with mock.patch.object(tune, "normalised_sha256", return_value=tune.FROZEN_STRATEGY_SHA256), \
                mock.patch.object(tune.subprocess, "run", side_effect=fake_run):
            self.assertTrue(tune.production_clean())
        args = calls[0]
        self.assertEqual(args[:4], ["git", "diff", "--quiet", "HEAD"])
        for path in ("seller", "tests/tn_buyers.py", "competition", ":(exclude)seller/tn_strategy.py"):
            self.assertIn(path, args)
        with mock.patch.object(tune, "normalised_sha256", return_value=tune.FROZEN_STRATEGY_SHA256), \
                mock.patch.object(tune.subprocess, "run", return_value=mock.Mock(returncode=1)):
            self.assertFalse(tune.production_clean())                 # any other change: refused

    def test_guard_refuses_when_production_is_not_the_freeze_state(self):
        with mock.patch.object(tune, "production_clean", return_value=False):
            with self.assertRaises(tune.Refused):
                tune._guard()


class RealRecordShape(TempFiles):

    def test_a_real_evaluation_result_can_be_recorded_and_transcripts_cannot(self):
        res = tune.evaluate_candidate(DEFAULT, seeds=(0,), n=15)          # real summary keys, e.g. transcript_errors
        self.assertIn("transcript_errors", res["public"]["0"])
        tune.append_record(self.runs, {"kind": "candidate", "results": res})
        self.assertEqual(len(tune.load_records(self.runs)), 1)
        for bad in ({"results": {"public": {"0": {"transcript": []}}}}, {"transcript": [{"from": "buyer"}]},
                    {"results": {"x": [{"transcript": 1}]}}):
            with self.assertRaises(ValueError):
                tune.append_record(self.runs, bad)
        self.assertEqual(len(tune.load_records(self.runs)), 1)


class Determinism(unittest.TestCase):

    def test_same_candidate_twice_gives_identical_results(self):
        params = tune.make_params(V1, {"hedge_level": 0.40})
        a = tune.evaluate_candidate(params, seeds=(0,), n=45)
        b = tune.evaluate_candidate(params, seeds=(0,), n=45)
        self.assertEqual(json.dumps(a, sort_keys=True), json.dumps(b, sort_keys=True))
        tune.check_defaults()


if __name__ == "__main__":
    unittest.main()
