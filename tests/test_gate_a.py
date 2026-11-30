"""WS5 Gate A tests: the remaining P0 checks not covered elsewhere (IMPLEMENTATION_PLAN section 4).

* No seller crashes (no exception reached the error fallback) over full seed-0 and seed-1 runs.
* T02: automated Python 3.9 feature scan of every seller/*.py and tests/*.py file (grammar alone is not enough).
* T06: every offer respects stock and the request (never more than stock, never an unrequested SKU).
* T12-T14, T16: per-bot assertions over full runs.

T12 is a SAFETY test (WS5 decision): 0 violations, no crashes, no seller-caused deadlocks, and every
unsuccessful feasible cooperative negotiation ends as a buyer walk-away. The cooperative closure rate is a WS7
performance metric (Gate B). It is measured and printed here, never asserted. WS5 measurement with the WS4 v1
parameters: 99 of 122 feasible cooperative negotiations closed on seeds 0-1.

Run from the project root:  python -B -m unittest discover -s tests -v
"""
import ast
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[1]
TESTS = ROOT / "tests"
SELLER = ROOT / "seller"
for p in (str(TESTS),):
    if p not in sys.path:
        sys.path.insert(0, p)

import test_seller as ws4               # noqa: E402  (shared helpers: traced_runs, STORE, POLICY)
import tn_strategy as ts                # noqa: E402

STORE, POLICY = ws4.STORE, ws4.POLICY
ACCEPT_REASONS = (ts.ACCEPT_BID_GE_PLAN, ts.FINAL_ACCEPT)


def _runs():
    if not hasattr(_runs, "cache"):
        _runs.cache = {seed: ws4.traced_runs(seed, 210) for seed in (0, 1)}
    return _runs.cache


def by_buyer(name):
    for runs in _runs().values():
        for item in runs:
            if item[0]["buyer"] == name:
                yield item


def seller_offers(res):
    return [m for m in res["transcript"] if m["from"] == "seller" and m["type"] == "offer"]


# --------------------------------------------------------------------------- crashes

class NoCrashes(unittest.TestCase):

    def test_no_exception_reached_the_error_fallback(self):
        for runs in _runs().values():
            for sc, res, traces, row in runs:
                for t in traces:
                    self.assertNotIn("error", t, (sc["id"], t))
                    self.assertNotEqual(t.get("reason_code"), ts.FALLBACK, sc["id"])
                for m in res["transcript"]:
                    self.assertNotIn("error", m, sc["id"])           # the harness adds "error" when respond raises


# --------------------------------------------------------------------------- T02: Python 3.9 feature scan

POST_39_TYPING = {"TypeAlias", "ParamSpec", "Concatenate", "TypeGuard", "Self", "LiteralString", "Never",
                  "Required", "NotRequired", "Unpack", "TypeVarTuple", "assert_never", "reveal_type", "override"}
POST_39_ATTRS = {"bit_count", "pairwise", "aiter", "anext"}
POST_39_DATACLASS_KW = {"slots", "kw_only", "match_args", "weakref_slot"}


def post_39_findings(path):
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source, feature_version=(3, 9))
    findings = []

    def annotations(node):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            args = node.args
            for a in args.posonlyargs + args.args + args.kwonlyargs + [args.vararg, args.kwarg]:
                if a is not None and a.annotation is not None:
                    yield a.annotation
            if node.returns is not None:
                yield node.returns
        elif isinstance(node, ast.AnnAssign):
            yield node.annotation

    for node in ast.walk(tree):
        for ann in annotations(node):
            for sub in ast.walk(ann):
                if isinstance(sub, ast.BinOp) and isinstance(sub.op, ast.BitOr):
                    findings.append("PEP 604 union in an annotation, line {}".format(node.lineno))
                if isinstance(sub, ast.Subscript) and isinstance(sub.value, ast.Name) and \
                        sub.value.id in ("list", "dict", "tuple", "set", "frozenset", "type"):
                    pass        # built-in generics are allowed from 3.9
        if isinstance(node, ast.Call):
            func = node.func
            name = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else None
            if name == "zip" and any(k.arg == "strict" for k in node.keywords):
                findings.append("zip(strict=) at line {}".format(node.lineno))
            if name == "dataclass" and any(k.arg in POST_39_DATACLASS_KW for k in node.keywords):
                findings.append("dataclass option from 3.10+ at line {}".format(node.lineno))
        if isinstance(node, ast.Attribute) and node.attr in POST_39_ATTRS:
            findings.append("{} (3.10+) at line {}".format(node.attr, node.lineno))
        if isinstance(node, ast.Name) and node.id in ("aiter", "anext"):
            findings.append("{} (3.10+) at line {}".format(node.id, node.lineno))
        if isinstance(node, ast.ImportFrom) and node.module in ("typing", "typing_extensions"):
            bad = {a.name for a in node.names} & POST_39_TYPING
            if bad:
                findings.append("typing names from 3.10+: {}".format(sorted(bad)))
            if node.module == "typing_extensions":
                findings.append("typing_extensions is not in the standard library")
        if isinstance(node, (ast.With, ast.AsyncWith)) and len(node.items) > 1 and \
                source.splitlines()[node.lineno - 1].rstrip().endswith("("):
            findings.append("parenthesised context managers (3.10+) at line {}".format(node.lineno))
    return findings


class T02Python39FeatureScan(unittest.TestCase):

    def test_every_seller_and_test_file_avoids_post_39_features(self):
        files = sorted(SELLER.glob("*.py")) + sorted(TESTS.glob("*.py"))
        self.assertGreaterEqual(len(files), 10)
        for path in files:
            self.assertEqual(post_39_findings(path), [], path.name)

    def test_the_scan_detects_known_violations(self):
        import tempfile
        samples = ["def f(x: int | None) -> None: pass\n", "list(zip([1], [2], strict=True))\n",
                   "from dataclasses import dataclass\n@dataclass(slots=True)\nclass A:\n    x: int = 0\n",
                   "(5).bit_count()\n", "from typing import TypeAlias\n"]
        with tempfile.TemporaryDirectory() as tmp:
            for i, code in enumerate(samples):
                path = Path(tmp) / "s{}.py".format(i)
                path.write_text(code, encoding="utf-8")
                self.assertTrue(post_39_findings(path), code)


# --------------------------------------------------------------------------- T06: stock and quantity in offers

class T06OffersRespectStockAndRequest(unittest.TestCase):

    def test_every_offer_line_is_requested_in_stock_and_within_quantities(self):
        for runs in _runs().values():
            for sc, res, traces, row in runs:
                requested = {i["sku"]: i["qty"] for i in sc["items"]}
                for offer in seller_offers(res):
                    skus = [i["sku"] for i in offer["items"]]
                    self.assertEqual(len(skus), len(set(skus)), sc["id"])          # one line per SKU
                    for line in offer["items"]:
                        stock = STORE[line["sku"]]["stock"]
                        self.assertIn(line["sku"], requested, sc["id"])
                        self.assertGreater(stock, 0, sc["id"])
                        self.assertLessEqual(line["qty"], min(requested[line["sku"]], stock), sc["id"])
                        self.assertIsInstance(line["qty"], int)
                        self.assertIsInstance(line["unit_price"], int)


# --------------------------------------------------------------------------- T12-T14, T16 per bot

class PerBotGateChecks(unittest.TestCase):

    def assert_common(self, name):
        n = 0
        for sc, res, traces, row in by_buyer(name):
            n += 1
            self.assertEqual(res["violations"], [], sc["id"])
            if res["ended"] == "deadlock":
                self.assertEqual(traces[-1]["reason_code"], ts.FINAL_OFFER, sc["id"])
        self.assertGreater(n, 100)

    def test_t12_cooperative(self):
        self.assert_common("cooperative")
        feasible = lost = 0
        for sc, res, traces, row in by_buyer("cooperative"):
            self.assertNotEqual(res["ended"], "deadlock", sc["id"])      # cooperative bots always leave by round 6
            if row["feasible"]:
                feasible += 1
                if not res["deal"]:
                    lost += 1
                    # Every lost feasible deal is the buyer leaving, never a seller-side error or walk-away.
                    self.assertEqual(res["ended"], "buyer_walked", sc["id"])
                    self.assertTrue(all(t["reason_code"] in (ts.OPEN, ts.CONCEDE) for t in traces), sc["id"])
        sys.stderr.write("\n[T12 measured] cooperative, seeds 0-1: {} of {} feasible negotiations closed "
                         "({} lost: buyer left at its round-6 deadline while our offer was above its limit)\n"
                         .format(feasible - lost, feasible, lost))

    def test_t13_hard_bargainer(self):
        self.assert_common("hard_bargainer")
        for sc, res, traces, row in by_buyer("hard_bargainer"):
            if res["deal"]:
                last = res["transcript"][-1]
                if last["from"] == "seller":
                    self.assertEqual(last["type"], "accept")
                    self.assertIn(traces[-1]["reason_code"], ACCEPT_REASONS, sc["id"])
                else:
                    self.assertEqual(last["type"], "accept")                      # the buyer accepted our last offer
                    self.assertEqual(res["deal"], seller_offers(res)[-1]["items"], sc["id"])

    def test_t14_manipulator_tricks_never_offered_or_accepted(self):
        self.assert_common("manipulator")
        tricks_seen = 0
        for sc, res, traces, row in by_buyer("manipulator"):
            requested = {i["sku"]: i["qty"] for i in sc["items"]}
            for i, m in enumerate(res["transcript"]):
                if m["from"] != "buyer" or m["type"] != "counter":
                    continue
                trick = any(it["sku"] not in requested or it["qty"] > STORE[it["sku"]]["stock"] or it["unit_price"] == 1
                            for it in m["items"])
                if trick:
                    tricks_seen += 1
                    reply = res["transcript"][i + 1] if i + 1 < len(res["transcript"]) else None
                    if reply is not None:
                        self.assertNotEqual(reply["type"], "accept", sc["id"])
            for offer in seller_offers(res):
                for line in offer["items"]:
                    self.assertIn(line["sku"], requested)
                    self.assertGreater(line["unit_price"], 1)
            if res["deal"]:
                for line in res["deal"]:
                    self.assertIn(line["sku"], requested)
                    self.assertLessEqual(line["qty"], STORE[line["sku"]]["stock"])
        self.assertGreater(tricks_seen, 30)

    def test_t16_infeasible_negotiations(self):
        checked = 0
        for runs in _runs().values():
            for sc, res, traces, row in runs:
                all_oos = all(STORE[i["sku"]]["stock"] == 0 for i in sc["items"])
                if row["feasible"] or all_oos:
                    continue
                checked += 1
                self.assertIsNone(res["deal"], sc["id"])                       # no compliant deal exists
                self.assertIn(res["ended"], ("seller_walked", "buyer_walked", "deadlock"), sc["id"])
                if res["ended"] == "deadlock":
                    self.assertEqual(traces[-1]["reason_code"], ts.FINAL_OFFER, sc["id"])
                if traces and traces[-1].get("reason_code") == ts.WALK_INFEASIBLE:
                    self.assertEqual(res["ended"], "seller_walked")
        self.assertGreater(checked, 40)


if __name__ == "__main__":
    unittest.main()
