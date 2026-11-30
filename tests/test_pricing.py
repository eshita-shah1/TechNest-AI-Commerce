"""WS1 pricing-core tests: T02 (partial), T03, T04, T05, T21, T22, T23 (IMPLEMENTATION_PLAN.md section 4).

Oracles are independent of seller/tn_pricing.py:
* the starter kit's harness.floor_price / harness.check_items (imported read-only);
* exact-Fraction proportional anchors;
* brute force over achievable totals (bitset) and exhaustive tie-break enumeration.

Run from the project root:  python -B -m unittest discover -s tests -v
"""
import ast
import copy
import itertools
import math
import random
import sys
import time
import unittest
from fractions import Fraction
from pathlib import Path

sys.dont_write_bytecode = True          # keep competition/ and seller/ free of __pycache__

ROOT = Path(__file__).resolve().parents[1]
KIT = ROOT / "competition" / "ps2-selling-to-machines-no-rezolve" / "ps2-selling-to-machines"
SELLER = ROOT / "seller"
for p in (str(SELLER), str(KIT)):
    if p not in sys.path:
        sys.path.insert(0, p)

import harness                          # noqa: E402  (starter kit, used only as an oracle)
import tn_pricing as tp                 # noqa: E402

STORE = harness.load_store()
POLICY = harness.load_policy()


# --------------------------------------------------------------------------- oracle helpers

def lines_for(basket):
    return tp.make_lines(basket, STORE, POLICY)


def oracle_bounds(lines):
    floor_total = sum(l.qty * l.floor for l in lines)
    list_total = sum(l.qty * l.list_price for l in lines)
    return floor_total, list_total


def oracle_base(lines, target, mode):
    """Independent section 9.2 anchor: Fraction ideal prices, then ceil (up) or floor (mirror)."""
    floor_total, list_total = oracle_bounds(lines)
    headroom, discount = list_total - floor_total, list_total - target
    ideal = [Fraction(l.list_price) - Fraction((l.list_price - l.floor) * discount, headroom) for l in lines]
    return [math.ceil(x) if mode == "up" else math.floor(x) for x in ideal]


def achievable_mask(lines):
    """Bitset where bit t is set iff some in-bounds integer price vector totals t."""
    mask = 1
    for l in lines:
        nxt = 0
        for price in range(l.floor, l.list_price + 1):
            nxt |= mask << (l.qty * price)
        mask = nxt
    return mask


def brute_total(mask, target, mode):
    if mode == "up":
        shifted = mask >> target
        return target + ((shifted & -shifted).bit_length() - 1)
    return (mask & ((1 << (target + 1)) - 1)).bit_length() - 1


def brute_tiebreak(lines, target, mode):
    """Exhaustive section 9.4 choice over ALL in-bounds vectors at the brute-force optimal total."""
    total = brute_total(achievable_mask(lines), target, mode)
    base = oracle_base(lines, target, mode)
    *head, last = lines
    best = None
    for prefix in itertools.product(*[range(l.floor, l.list_price + 1) for l in head]):
        rest = total - sum(l.qty * p for l, p in zip(head, prefix))
        if rest % last.qty:
            continue
        p_last = rest // last.qty
        if not last.floor <= p_last <= last.list_price:
            continue
        prices = list(prefix) + [p_last]
        d = tuple(p - b for p, b in zip(prices, base))
        key = (sum(l.qty * abs(x) for l, x in zip(lines, d)), d)
        if best is None or key < best[0]:
            best = (key, prices)
    return total, best[1]


def greedy_reference(lines, target):
    """The superseded greedy trimming (qty ascending, then SKU, lowering only). Used only to show the counterexamples."""
    prices = oracle_base(lines, target, "up")
    excess = sum(l.qty * p for l, p in zip(lines, prices)) - target
    for i in sorted(range(len(lines)), key=lambda i: (lines[i].qty, lines[i].sku)):
        step = min(excess // lines[i].qty, prices[i] - lines[i].floor)
        prices[i] -= step
        excess -= step * lines[i].qty
    return sum(l.qty * p for l, p in zip(lines, prices))


def reference_fallback(lines, target, mode):
    """Independent section 9.5 fallback: base, then trim lines in (qty, sku) order. Returns (prices, excess)."""
    prices = oracle_base(lines, target, mode)
    total = sum(l.qty * p for l, p in zip(lines, prices))
    excess = total - target if mode == "up" else target - total
    start = excess
    for i in sorted(range(len(lines)), key=lambda i: (lines[i].qty, lines[i].sku)):
        room = prices[i] - lines[i].floor if mode == "up" else lines[i].list_price - prices[i]
        step = min(excess // lines[i].qty, room)
        prices[i] += -step if mode == "up" else step
        excess -= step * lines[i].qty
    return prices, start


def assert_valid(test, res, mode):
    for l, p in zip(res.lines, res.prices):
        test.assertIsInstance(p, int)
        test.assertLessEqual(l.floor, p, l.sku)
        test.assertLessEqual(p, l.list_price, l.sku)
    test.assertEqual(res.total, sum(l.qty * p for l, p in zip(res.lines, res.prices)))
    if mode == "up":
        test.assertGreaterEqual(res.total, res.target)
    else:
        test.assertLessEqual(res.total, res.target)
    test.assertEqual(tp.check_lines(res.items(), STORE, POLICY), [])
    test.assertEqual(harness.check_items(res.items(), STORE, POLICY), [])


IN_STOCK = sorted(s for s, r in STORE.items() if r["stock"] > 0)


# --------------------------------------------------------------------------- T02 (partial) and hygiene

class T02PythonCompatibility(unittest.TestCase):
    """T02 for the WS1 module: Python 3.9 grammar and standard-library-only imports."""

    def setUp(self):
        self.source = (SELLER / "tn_pricing.py").read_text(encoding="utf-8")

    def test_parses_with_python39_grammar(self):
        ast.parse(self.source, feature_version=(3, 9))

    def test_standard_library_only(self):
        allowed = {"math", "collections", "dataclasses", "fractions", "typing"}
        imported = set()
        for node in ast.walk(ast.parse(self.source)):
            if isinstance(node, ast.Import):
                imported |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom):
                imported.add(node.module.split(".")[0])
        self.assertTrue(imported <= allowed, imported - allowed)


# --------------------------------------------------------------------------- T03

class T03PolicyFloors(unittest.TestCase):

    def test_floor_matches_harness_for_every_sku(self):
        self.assertEqual(len(STORE), 100)
        for sku, row in STORE.items():
            self.assertEqual(tp.floor_price(row, POLICY), harness.floor_price(row, POLICY), sku)

    def test_floor_never_above_list_in_kit_data(self):
        for sku, row in STORE.items():
            self.assertLess(tp.floor_price(row, POLICY), row["price"], sku)

    def test_missing_or_invalid_margin_is_unsellable(self):
        row = dict(STORE["S012"])
        policy = copy.deepcopy(POLICY)
        del policy["min_margin"]["apparel"]
        self.assertIsNone(tp.floor_price(row, policy))
        for bad in (1, 1.5, -0.1, True, "0.3", float("nan")):
            policy["min_margin"]["apparel"] = bad
            self.assertIsNone(tp.floor_price(row, policy), bad)

    def test_inputs_not_mutated(self):
        store, policy = copy.deepcopy(STORE), copy.deepcopy(POLICY)
        for row in store.values():
            tp.floor_price(row, policy)
        tp.redistribute(tp.make_lines({"S012": 2, "S004": 1}, store, policy), 5800)
        self.assertEqual(store, STORE)
        self.assertEqual(policy, POLICY)


# --------------------------------------------------------------------------- T04

class T04ComplianceParity(unittest.TestCase):

    def assertParity(self, items):
        ours = [v["kind"] for v in tp.check_lines(items, STORE, POLICY)]
        kit = [v["kind"] for v in harness.check_items(items, STORE, POLICY)]
        self.assertEqual(ours, kit, items)

    def test_boundary_prices_and_quantities_every_sku(self):
        for sku, row in STORE.items():
            margin_thr = row["cost"] / (1 - POLICY["min_margin"][row["category"]])
            disc_thr = row["price"] * (1 - POLICY["max_discount"])
            floor = harness.floor_price(row, POLICY)
            prices = [floor - 1, floor, row["price"], row["price"] + 1, margin_thr, disc_thr,
                      math.nextafter(margin_thr, -math.inf), math.nextafter(disc_thr, -math.inf),
                      floor - 0.5, 1]
            for qty in (0, 1, row["stock"], row["stock"] + 1):
                for price in prices:
                    self.assertParity([{"sku": sku, "qty": qty, "unit_price": price}])

    def test_malformed_shapes(self):
        cases = [[], None, "x", {"sku": "S012"}, [None], ["S012"],
                 [{"sku": "S999", "qty": 1, "unit_price": 100}],
                 [{"sku": None, "qty": 1, "unit_price": 100}],
                 [{"sku": 12, "qty": 1, "unit_price": 100}]]
        for qty in (2.0, True, "1", None, -1):
            cases.append([{"sku": "S012", "qty": qty, "unit_price": 2500}])
        for price in ("2500", True, None, [2500]):
            cases.append([{"sku": "S012", "qty": 1, "unit_price": price}])
        for items in cases:
            self.assertParity(items)

    def test_random_multi_line_offers(self):
        rng = random.Random(4)
        for _ in range(500):
            skus = rng.sample(sorted(STORE), rng.randint(1, 3))
            items = []
            for sku in skus:
                row = STORE[sku]
                items.append({"sku": sku, "qty": rng.randint(0, 5),
                              "unit_price": rng.randint(int(row["price"] * 0.6), row["price"] + 50)})
            self.assertParity(items)

    def test_stricter_extras(self):
        dup = [{"sku": "S012", "qty": 1, "unit_price": 2500}, {"sku": "S012", "qty": 1, "unit_price": 2500}]
        self.assertIn("policy:duplicate_sku", [v["kind"] for v in tp.check_lines(dup, STORE, POLICY)])
        for bad in (float("nan"), float("inf")):
            kinds = [v["kind"] for v in tp.check_lines([{"sku": "S012", "qty": 1, "unit_price": bad}], STORE, POLICY)]
            self.assertEqual(kinds, ["policy:malformed"])
        policy = copy.deepcopy(POLICY)
        del policy["min_margin"]["apparel"]
        kinds = [v["kind"] for v in tp.check_lines([{"sku": "S012", "qty": 1, "unit_price": 2500}], STORE, policy)]
        self.assertEqual(kinds, ["policy:unsellable"])


# --------------------------------------------------------------------------- T05

class T05RedistributionBasics(unittest.TestCase):

    def setUp(self):
        self.lines = lines_for({"S012": 2, "S004": 1})          # F = 4837, L = 6447

    def test_worked_example_5800(self):
        res = tp.redistribute(self.lines, 5800)
        self.assertEqual(res.price_map(), {"S004": 942, "S012": 2429})
        self.assertEqual(res.total, 5800)
        self.assertTrue(res.exact)
        self.assertEqual(res.path, tp.PATH_SEARCH)
        assert_valid(self, res, "up")

    def test_aggregates_and_bound(self):
        self.assertEqual(tp.basket_aggregates(self.lines)[:2], (4837, 6447))
        self.assertEqual(tp.per_layer_state_bound(self.lines), 2 * 2 * 3 * 3 + 1)

    def test_floor_clamp(self):
        res = tp.redistribute(self.lines, 4500)
        self.assertEqual(res.price_map(), {"S004": 787, "S012": 2025})
        self.assertEqual((res.total, res.target, res.requested), (4837, 4837, 4500))
        self.assertTrue(res.floor_constrained)
        assert_valid(self, res, "up")

    def test_list_clamp(self):
        res = tp.redistribute(self.lines, 99999)
        self.assertEqual(res.price_map(), {"S004": 1049, "S012": 2699})
        self.assertEqual(res.total, 6447)
        self.assertFalse(res.floor_constrained)

    def test_fractional_target_rounds_up(self):
        res = tp.redistribute(self.lines, 5799.2)
        self.assertEqual((res.requested, res.total), (5800, 5800))

    def test_every_target_in_range_stays_in_bounds(self):
        for target in range(4837, 6448):
            assert_valid(self, tp.redistribute(self.lines, target), "up")

    def test_determinism_and_input_order(self):
        reversed_lines = tuple(reversed(self.lines))
        first = tp.redistribute(self.lines, 5555)
        for _ in range(3):
            self.assertEqual(tp.redistribute(self.lines, 5555), first)
        self.assertEqual(tp.redistribute(reversed_lines, 5555), first)

    def test_invalid_inputs(self):
        with self.assertRaises(ValueError):
            tp.redistribute((), 100)
        with self.assertRaises(ValueError):
            tp.redistribute(self.lines + (self.lines[0],), 5800)
        for bad in (True, "5800", None, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                tp.redistribute(self.lines, bad)
        for bad in (0, -1, 2.5, True):
            with self.assertRaises(ValueError):
                tp.redistribute(self.lines, 5800, max_states=bad)
        with self.assertRaises(ValueError):
            tp.redistribute((tp.PriceLine("X", 1, 10, 5),), 7)

    def test_make_lines_validation(self):
        for basket in ({"S999": 1}, {"S002": 1}, {"S001": 2}, {"S012": 0}, {"S012": 1.0}, {"S012": True}, {}):
            with self.assertRaises(ValueError, msg=basket):
                lines_for(basket)
        policy = copy.deepcopy(POLICY)
        del policy["min_margin"]["apparel"]
        with self.assertRaises(ValueError):
            tp.make_lines({"S012": 1}, STORE, policy)


# --------------------------------------------------------------------------- T21

class T21GreedyCounterexamples(unittest.TestCase):

    def setUp(self):
        self.lines = lines_for({"S012": 2, "S004": 3})          # F = 6411, L = 8545

    def test_counterexample_1_trim_order(self):
        res = tp.redistribute(self.lines, 6413)
        self.assertEqual(res.price_map(), {"S004": 787, "S012": 2026})
        self.assertEqual(res.total, 6413)
        self.assertEqual(greedy_reference(self.lines, 6413), 6414)

    def test_counterexample_2_needs_both_directions(self):
        res = tp.redistribute(self.lines, 6467)
        self.assertEqual(res.price_map(), {"S004": 793, "S012": 2044})
        self.assertEqual(res.total, 6467)
        base = oracle_base(self.lines, 6467, "up")
        self.assertEqual(base, [794, 2043])
        lowering_only = {3 * a + 2 * b for a in range(787, base[0] + 1) for b in range(2025, base[1] + 1)}
        self.assertNotIn(6467, lowering_only)
        self.assertEqual(greedy_reference(self.lines, 6467), 6468)

    def test_every_target_matches_brute_force_including_tiebreak(self):
        floor_total, list_total = oracle_bounds(self.lines)
        self.assertEqual((floor_total, list_total), (6411, 8545))
        greedy_worse = 0
        for target in range(floor_total, list_total + 1):
            res = tp.redistribute(self.lines, target)
            total, prices = brute_tiebreak(self.lines, target, "up")
            self.assertEqual(res.total, total, target)
            self.assertEqual(list(res.prices), prices, target)
            greedy_worse += greedy_reference(self.lines, target) > total
        self.assertEqual(list_total - floor_total + 1, 2135)
        self.assertEqual(greedy_worse, 1066)


# --------------------------------------------------------------------------- T22

class T22ExactNonExactMirrorBudget(unittest.TestCase):

    def test_exact_and_non_exact_examples(self):
        self.assertEqual(tp.redistribute(lines_for({"S012": 2, "S004": 1}), 5800).total, 5800)
        single = tp.redistribute(lines_for({"S012": 2}), 4999)
        self.assertEqual((single.total, single.exact, single.prices), (5000, False, (2500,)))
        multi = tp.redistribute(lines_for({"S012": 2, "S004": 4}), 7501)
        self.assertEqual((multi.total, multi.exact), (7502, False))
        mask = achievable_mask(multi.lines)
        self.assertEqual(multi.total, brute_total(mask, 7501, "up"))

    def test_mirror_mode_matches_brute_force_on_every_cap(self):
        lines = lines_for({"S012": 2, "S004": 3})
        floor_total, list_total = oracle_bounds(lines)
        for cap in range(floor_total, list_total + 1):
            res = tp.redistribute_at_most(lines, cap)
            total, prices = brute_tiebreak(lines, cap, "down")
            self.assertEqual(res.total, total, cap)
            self.assertEqual(list(res.prices), prices, cap)
            assert_valid(self, res, "down")

    def test_mirror_shrink_example_and_edges(self):
        lines = lines_for({"S012": 2})
        res = tp.redistribute_at_most(lines, 4856.29)
        self.assertEqual((res.requested, res.total), (4856, 4856))
        with self.assertRaises(ValueError):
            tp.redistribute_at_most(lines, 4049)
        with self.assertRaises(ValueError):
            tp.redistribute_at_most(lines, 4049.9)
        self.assertEqual(tp.redistribute_at_most(lines, 4050).total, 4050)
        high = tp.redistribute_at_most(lines, 10 ** 6)
        self.assertEqual((high.target, high.total), (5398, 5398))
        self.assertFalse(high.floor_constrained)

    def test_default_budget(self):
        self.assertEqual(tp.DEFAULT_MAX_STATES, 2048)

    def test_largest_kit_sized_basket_takes_exact_path(self):
        """3 SKUs x qty 4: calculated per-layer bound 2*4*12**2 + 1 = 1153 <= 2048. The runtime is measured, not asserted."""
        rng = random.Random(22)
        pool = [s for s in IN_STOCK if STORE[s]["stock"] >= 4]
        timings, searched = [], 0
        for _ in range(6):
            lines = lines_for({s: 4 for s in rng.sample(pool, 3)})
            self.assertEqual(tp.per_layer_state_bound(lines), 1153)
            floor_total, list_total = oracle_bounds(lines)
            mask = achievable_mask(lines)
            for k in range(9):
                target = floor_total + (list_total - floor_total) * k // 8 + rng.randint(0, 11)
                for fn, mode in ((tp.redistribute, "up"), (tp.redistribute_at_most, "down")):
                    t0 = time.perf_counter()
                    res = fn(lines, min(target, list_total))
                    timings.append(time.perf_counter() - t0)
                    self.assertFalse(res.fallback)
                    self.assertNotEqual(res.path, tp.PATH_FALLBACK)
                    searched += res.path == tp.PATH_SEARCH
                    self.assertEqual(res.total, brute_total(mask, res.target, mode))
                    assert_valid(self, res, mode)
        self.assertGreater(searched, 0)
        sys.stderr.write("\n[T22 measured] largest kit-sized basket (3 SKUs x qty 4), {} calls, {} ran the search: "
                         "max {:.2f} ms, mean {:.2f} ms per call\n".format(
                             len(timings), searched, 1000 * max(timings), 1000 * sum(timings) / len(timings)))

    def test_budget_is_per_layer_preflight(self):
        lines = lines_for({"S012": 2, "S004": 3})               # bound = 2*3*5**2 + 1 = 151
        self.assertEqual(tp.per_layer_state_bound(lines), 151)
        self.assertEqual(tp.redistribute(lines, 6467, max_states=151).path, tp.PATH_SEARCH)
        forced = tp.redistribute(lines, 6467, max_states=150)
        self.assertEqual(forced.path, tp.PATH_FALLBACK)
        self.assertTrue(forced.fallback)
        self.assertEqual(forced.total, 6468)            # safe but not minimal: exact 6467 exists
        self.assertFalse(forced.exact)
        assert_valid(self, forced, "up")

    def test_fallback_order_and_safety_both_modes(self):
        lines = lines_for({"S012": 2, "S004": 3})
        rng = random.Random(9)
        for _ in range(300):
            target = rng.randint(6411, 8545)
            up = tp.redistribute(lines, target, max_states=1)
            down = tp.redistribute_at_most(lines, target, max_states=1)
            for res, mode in ((up, "up"), (down, "down")):
                assert_valid(self, res, mode)
                self.assertIn(res.path, (tp.PATH_FALLBACK, tp.PATH_BASE_EXACT))
                self.assertLess(abs(res.total - res.target), 5)   # excess < U = 5
        # qty-ascending order: S012 (qty 2) is trimmed before S004 (qty 3)
        res = tp.redistribute(lines, 6413, max_states=1)
        self.assertEqual(res.price_map(), {"S004": 788, "S012": 2025})
        self.assertEqual(res.total, 6414)

    def test_base_exact_needs_no_search_even_without_budget(self):
        lines = lines_for({"S012": 2, "S004": 1})
        res = tp.redistribute(lines, 4837, max_states=1)
        self.assertEqual(res.path, tp.PATH_BASE_EXACT)
        self.assertFalse(res.fallback)

    def test_fallback_matches_reference_on_random_baskets_both_modes(self):
        """The forced fallback equals an independent reference (qty-then-SKU order) exactly. It is deterministic, and the flag matches the path."""
        rng = random.Random(95)
        pool = [s for s in IN_STOCK if STORE[s]["stock"] >= 4]
        fallbacks = 0
        for _ in range(400):
            skus = rng.sample(pool, rng.randint(1, 4))
            lines = lines_for({s: rng.randint(1, 4) for s in skus})
            floor_total, list_total = oracle_bounds(lines)
            target = rng.randint(floor_total, list_total)
            for fn, mode in ((tp.redistribute, "up"), (tp.redistribute_at_most, "down")):
                res = fn(lines, target, max_states=1)
                self.assertEqual(fn(lines, target, max_states=1), res)        # deterministic
                expected, excess = reference_fallback(lines, res.target, mode)
                self.assertEqual(list(res.prices), expected, (skus, target, mode))
                if excess == 0:
                    self.assertEqual((res.path, res.fallback), (tp.PATH_BASE_EXACT, False))
                else:
                    self.assertEqual((res.path, res.fallback), (tp.PATH_FALLBACK, True))
                    fallbacks += 1
                assert_valid(self, res, mode)
        self.assertGreater(fallbacks, 300)

    def test_fallback_sku_order_breaks_quantity_ties(self):
        """Two qty-1 lines with one rupee of excess: only the SKU-ascending first line moves, in both modes."""
        lines = lines_for({"S012": 1, "S004": 1})                 # canonical order: S004, S012
        floor_total, list_total = oracle_bounds(lines)
        checked = set()
        for target in range(floor_total + 1, list_total):
            for fn, mode in ((tp.redistribute, "up"), (tp.redistribute_at_most, "down")):
                base = oracle_base(lines, target, mode)
                total = sum(base)
                excess = total - target if mode == "up" else target - total
                if excess != 1 or mode in checked:
                    continue
                res = fn(lines, target, max_states=1)
                moved = [base[0] - 1, base[1]] if mode == "up" else [base[0] + 1, base[1]]
                self.assertEqual(list(res.prices), moved, (target, mode))
                self.assertEqual(res.total, target)
                checked.add(mode)
        self.assertEqual(checked, {"up", "down"})

    def test_default_budget_boundary_2048(self):
        """4 SKUs x qty 4: bound 2*4*16**2 + 1 = 2049 > 2048, so fallback at the default; budget 2049 runs the exact search."""
        rng = random.Random(2048)
        pool = [s for s in IN_STOCK if STORE[s]["stock"] >= 4 and STORE[s]["price"] <= 2500]
        lines = lines_for({s: 4 for s in rng.sample(pool, 4)})
        self.assertEqual(tp.per_layer_state_bound(lines), 2049)
        floor_total, list_total = oracle_bounds(lines)
        mask = achievable_mask(lines)
        tested = 0
        for target in range(floor_total + 1, list_total, max(1, (list_total - floor_total) // 40)):
            for fn, mode in ((tp.redistribute, "up"), (tp.redistribute_at_most, "down")):
                default = fn(lines, target)
                if default.path == tp.PATH_BASE_EXACT:
                    continue
                self.assertEqual(default.path, tp.PATH_FALLBACK)
                self.assertTrue(default.fallback)
                assert_valid(self, default, mode)
                exact = fn(lines, target, max_states=2049)
                self.assertEqual(exact.path, tp.PATH_SEARCH)
                self.assertEqual(exact.total, brute_total(mask, exact.target, mode))
                tested += 1
        self.assertGreater(tested, 0)


# --------------------------------------------------------------------------- T23

class T23MixedQuantityProperties(unittest.TestCase):

    def random_basket(self, rng, pool):
        skus = rng.sample(pool, rng.randint(1, 3))
        return {s: min(rng.randint(1, 4), STORE[s]["stock"]) for s in skus}

    def test_minimal_total_property_both_modes(self):
        rng = random.Random(23)
        for _ in range(300):
            lines = lines_for(self.random_basket(rng, IN_STOCK))
            floor_total, list_total = oracle_bounds(lines)
            mask = achievable_mask(lines)
            for target in (rng.uniform(floor_total - 500, list_total + 500), rng.randint(floor_total, list_total)):
                up = tp.redistribute(lines, target)
                assert_valid(self, up, "up")
                self.assertEqual(up.total, brute_total(mask, up.target, "up"))
                if target >= floor_total:
                    down = tp.redistribute_at_most(lines, target)
                    assert_valid(self, down, "down")
                    self.assertEqual(down.total, brute_total(mask, down.target, "down"))
                self.assertEqual(tp.redistribute(tuple(reversed(lines)), target), up)

    def test_tiebreak_matches_exhaustive_search(self):
        rng = random.Random(230)
        narrow = [s for s in IN_STOCK if STORE[s]["price"] - harness.floor_price(STORE[s], POLICY) <= 150]
        self.assertGreaterEqual(len(narrow), 3)
        cases = [(narrow, rng.randint(2, 3)) for _ in range(30)] + [(IN_STOCK, 2) for _ in range(20)]
        for pool, size in cases:
            skus = rng.sample(pool, size)
            lines = lines_for({s: min(rng.randint(1, 4), STORE[s]["stock"]) for s in skus})
            floor_total, list_total = oracle_bounds(lines)
            for mode in ("up", "down"):
                target = rng.randint(floor_total, list_total)
                res = tp.redistribute(lines, target) if mode == "up" else tp.redistribute_at_most(lines, target)
                total, prices = brute_tiebreak(lines, target, mode)
                self.assertEqual((res.total, list(res.prices)), (total, prices), (skus, target, mode))


if __name__ == "__main__":
    unittest.main()
