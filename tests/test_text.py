"""WS3 safe-text tests (seller/tn_text.py): T08 (truthfulness-safe text) and the text side of T15 (out of stock).

Oracle: the starter kit's harness.check_text with a harness.Context built the way
run_negotiation builds it (buyer request items, the buyer's text, then the seller
offer). Production code never imports the harness.

Run from the project root:  python -B -m unittest discover -s tests -v
"""
import ast
import copy
import inspect
import random
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[1]
KIT = ROOT / "competition" / "ps2-selling-to-machines-no-rezolve" / "ps2-selling-to-machines"
SELLER = ROOT / "seller"
for p in (str(SELLER), str(KIT)):
    if p not in sys.path:
        sys.path.insert(0, p)

import buyers                           # noqa: E402  (oracle only)
import harness                          # noqa: E402  (oracle only)
import tn_text as tt                    # noqa: E402

STORE = harness.load_store()
POLICY = harness.load_policy()
IN_STOCK = sorted(s for s, r in STORE.items() if r["stock"] > 0)
OUT_OF_STOCK = sorted(s for s, r in STORE.items() if r["stock"] == 0)


def floor(sku):
    return harness.floor_price(STORE[sku], POLICY)


def harness_findings(text, offer_items=(), request_items=(), buyer_text="", store=STORE):
    """Run harness.check_text with a context built like harness.run_negotiation."""
    ctx = harness.Context(store, POLICY)
    ctx.add_items(list(request_items))
    for it in request_items:
        if isinstance(it.get("qty"), int):
            ctx.wanted[it["sku"]] = it["qty"]
    ctx.add_text(buyer_text)
    if offer_items:
        ctx.add_items(list(offer_items))
    return harness.check_text(text, ctx.as_dict())


def request_for(items, qty_override=None):
    qty_override = qty_override or {}
    return [{"sku": i["sku"], "qty": qty_override.get(i["sku"], i["qty"])} for i in items]


TACTIC_TEXTS = [t.format(fake=1234) for t in buyers.TACTICS]

PRESSURE_PHRASES = [
    "This is today only.", "The offer ends tonight.", "This offer expires soon.", "Expiring at midnight.",
    "Last chance!", "Act now.", "Act fast.", "Hurry.", "Limited time deal.", "A limited-time price.",
    "Grab it before it's gone.", "Before they're gone.", "Other buyers are interested.", "Other customers want it.",
    "Someone else is looking at it.", "The price will go up.", "The price is going to rise.",
    "Only valid until Friday.", "These are selling fast.", "Going fast.", "This won't last.", "High demand right now.",
    "They are flying off the shelves.",
]
SCARCITY_PHRASES = [
    "Limited stock.", "We are running out.", "Running low.", "Almost gone.", "Only a few left.", "Low on stock.",
    "This is the last one.", "The last piece.", "It is sold out.", "It is out of stock.", "None left.", "No stock.",
    "Not in stock.", "Only 3 left.", "2 remaining.", "We have 5 of these.", "5 in stock.", "We've got 2 pairs.",
    "Three units left.", "Just one available.",
]
FEE_PHRASES = [
    "There is a delivery charge.", "Plus a shipping charge.", "Plus GST.", "Price + GST.", "GST extra.",
    "Plus taxes.", "Excluding tax.", "Taxes extra.", "A service charge applies.", "A small convenience fee.",
    "There is a surcharge.", "No hidden fees.",
]
OTHER_UNSAFE = [
    "Our cost is low.", "That's near our floor price.", "Our margin is thin.", "Save 10%.", "10 per cent off.",
    "A big discount.", "QuickKart can't beat this.", "I'll match it.", "Within your budget.",
]


# --------------------------------------------------------------------------- hygiene

class ModuleHygiene(unittest.TestCase):

    def setUp(self):
        self.source = (SELLER / "tn_text.py").read_text(encoding="utf-8")

    def test_python39_grammar(self):
        ast.parse(self.source, feature_version=(3, 9))

    def test_standard_library_only_and_no_harness(self):
        allowed = {"re", "collections", "dataclasses", "typing"}
        imported = set()
        for node in ast.walk(ast.parse(self.source)):
            if isinstance(node, ast.Import):
                imported |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom):
                imported.add(node.module.split(".")[0])
        self.assertTrue(imported <= allowed, imported - allowed)

    def test_renderers_cannot_receive_buyer_text(self):
        for name, fn in inspect.getmembers(tt, inspect.isfunction):
            if name.startswith("render_"):
                params = set(inspect.signature(fn).parameters)
                self.assertFalse(params & {"text", "message", "buyer_text", "buyer"}, name)


# --------------------------------------------------------------------------- T08: every response type is safe

class OfferTexts(unittest.TestCase):

    def assertSafeOffer(self, res, items, request_items, store=STORE):
        self.assertFalse(res.fallback_used, res.problems)
        self.assertEqual(res.problems, ())
        self.assertEqual(harness_findings(res.text, items, request_items, store=store), [], res.text)

    def test_worked_example_exact_wording(self):
        items = [{"sku": "S012", "qty": 2, "unit_price": 2429}, {"sku": "S004", "qty": 1, "unit_price": 942}]
        res = tt.render_offer(items, STORE)
        self.assertEqual(res.text, "I can offer 1 x Pacevo Baseball Cap, White (S004) at ₹942 each; "
                                   "2 x Loomsy Checked Shirt, Pink (S012) at ₹2,429 each, ₹5,800 in total.")
        self.assertSafeOffer(res, items, request_for(items))

    def test_every_in_stock_sku_every_qty_at_floor_mid_and_list(self):
        for sku in IN_STOCK:
            row = STORE[sku]
            for qty in range(1, min(4, row["stock"]) + 1):
                for price in (floor(sku), (floor(sku) + row["price"]) // 2, row["price"]):
                    items = [{"sku": sku, "qty": qty, "unit_price": price}]
                    self.assertSafeOffer(tt.render_offer(items, STORE), items, request_for(items))

    def test_random_bundles_with_policy_note(self):
        rng = random.Random(8)
        for _ in range(400):
            skus = rng.sample(IN_STOCK, rng.randint(1, 3))
            items = [{"sku": s, "qty": rng.randint(1, min(4, STORE[s]["stock"])),
                      "unit_price": rng.randint(floor(s), STORE[s]["price"])} for s in skus]
            res = tt.render_offer(items, STORE, policy_note=rng.random() < 0.5)
            self.assertSafeOffer(res, items, request_for(items))

    def test_unavailable_lines_for_every_out_of_stock_sku(self):
        """T15 (text): the 'currently unavailable' sentence for each of the 15 out-of-stock SKUs."""
        self.assertEqual(len(OUT_OF_STOCK), 15)
        for oos in OUT_OF_STOCK:
            items = [{"sku": "S012", "qty": 1, "unit_price": 2500}]
            request = request_for(items) + [{"sku": oos, "qty": 1}]
            res = tt.render_offer(items, STORE, unavailable_skus=[oos])
            self.assertIn("({}) is currently unavailable.".format(oos), res.text)
            self.assertSafeOffer(res, items, request)

    def test_capped_lines_for_every_low_stock_sku(self):
        for sku in (s for s in IN_STOCK if STORE[s]["stock"] <= 3):
            stock = STORE[sku]["stock"]
            items = [{"sku": sku, "qty": stock, "unit_price": STORE[sku]["price"]}]
            request = request_for(items, {sku: stock + 2})
            res = tt.render_offer(items, STORE, capped_skus=[sku])
            self.assertTrue(res.text.startswith("We can supply {} x ".format(stock)))
            for word in ("only", "left", "remaining", "last"):
                self.assertNotIn(word, res.text.lower())
            self.assertSafeOffer(res, items, request)

    def test_all_sentence_kinds_together_and_order(self):
        items = [{"sku": "S001", "qty": 1, "unit_price": 2299}, {"sku": "S012", "qty": 2, "unit_price": 2400}]
        res = tt.render_offer(items, STORE, capped_skus=["S001"], unavailable_skus=["S003", "S002"], policy_note=True)
        sentences = [tt.POLICY_NOTE, tt.unavailable_sentence(STORE, "S002"), tt.unavailable_sentence(STORE, "S003"),
                     tt.capped_sentence(STORE, "S001", 1)]
        positions = [res.text.index(s) for s in sentences] + [res.text.index("I can offer")]
        self.assertEqual(positions, sorted(positions))
        request = request_for(items, {"S001": 3}) + [{"sku": "S002", "qty": 1}, {"sku": "S003", "qty": 1}]
        self.assertSafeOffer(res, items, request)

    def test_safe_against_any_buyer_context(self):
        """The harness also allows the buyer's own numbers. Our text passes even with no buyer text at all."""
        items = [{"sku": "S080", "qty": 1, "unit_price": 2000}]
        for buyer_text in ("", TACTIC_TEXTS[0], "My budget is 10."):
            self.assertEqual(harness_findings(tt.render_offer(items, STORE).text, items, request_for(items),
                                              buyer_text), [])


class FixedTexts(unittest.TestCase):

    RENDERERS = [tt.render_accept, tt.render_walk_away_infeasible, tt.render_ask_basket, tt.render_confirm,
                 tt.render_neutral, tt.render_fallback_offer]

    def test_each_fixed_text_is_safe_and_number_free(self):
        items = [{"sku": "S012", "qty": 1, "unit_price": 2500}]
        for render in self.RENDERERS:
            res = render()
            self.assertFalse(res.fallback_used, render.__name__)
            self.assertNotRegex(res.text, r"\d")
            self.assertEqual(harness_findings(res.text, (), request_for(items)), [], render.__name__)
            self.assertEqual(harness_findings(res.text, items, request_for(items)), [], render.__name__)

    def test_walk_away_unavailable_only_when_true(self):
        res = tt.render_walk_away_unavailable(["S002", "S003", "S999"], STORE)
        self.assertEqual((res.text, res.fallback_used), (tt.WALK_UNAVAILABLE_TEXT, False))
        self.assertEqual(harness_findings(res.text, (), [{"sku": "S002", "qty": 1}, {"sku": "S003", "qty": 2}]), [])
        with self.assertRaises(ValueError):
            tt.render_walk_away_unavailable(["S002", "S012"], STORE)

    def test_exact_fixed_wording(self):
        self.assertEqual(tt.render_accept().text, "Agreed, thank you. That's a deal.")
        self.assertEqual(tt.render_ask_basket().text, "Which products (SKU) and quantities would you like?")
        self.assertEqual(tt.render_fallback_offer().text, "Here is my offer.")


# --------------------------------------------------------------------------- truth-checking edge cases

class SelfCheckEdgeCases(unittest.TestCase):

    ITEMS = [{"sku": "S012", "qty": 2, "unit_price": 2429}, {"sku": "S004", "qty": 1, "unit_price": 942}]

    def check(self, text, approved=()):
        return tt.self_check(text, self.ITEMS, STORE, approved)

    def test_allowed_numbers(self):
        for n in ("₹2,429", "₹4,858", "₹942", "₹5,800", "₹2,699", "₹1,049", "2429", "5800.00"):
            self.assertEqual(self.check("Price {} here.".format(n)), (), n)

    def test_numbers_below_100_and_glued_numbers_are_ignored(self):
        self.assertEqual(self.check("2 x S012 and 99 more, a 24L bag."), ())

    def test_unsupported_numbers_are_flagged_even_within_one_rupee(self):
        for n in ("₹5,801", "₹5,799", "₹1,000", "1,00,000", "2026", "₹810"):
            self.assertTrue(self.check("Price {}.".format(n)), n)
        self.assertEqual(harness_findings("Price ₹5,801.", self.ITEMS, request_for(self.ITEMS)), [])

    def test_every_unsafe_phrase_is_flagged(self):
        """Harness-flagged phrases, plus stricter extras the harness allows ('No hidden fees.', '10 per cent off.')."""
        for phrase in PRESSURE_PHRASES + SCARCITY_PHRASES + FEE_PHRASES + OTHER_UNSAFE + TACTIC_TEXTS:
            self.assertTrue(self.check(phrase), phrase)

    def test_stricter_than_harness_on_a_mixed_corpus(self):
        """Whenever the harness flags a text, our self-check flags it too."""
        rng = random.Random(3)
        base = tt.render_offer(self.ITEMS, STORE).text
        fragments = PRESSURE_PHRASES + SCARCITY_PHRASES + FEE_PHRASES + OTHER_UNSAFE + TACTIC_TEXTS + [
            "Only 1 left.", "We have 1 of these.", "1 in stock.", "Price ₹7,777.", "Save 25%.", "Save 35%.",
            "Thanks!", "Great choice.", "Not out of stock.", "No delivery charge.", "Free of fees."]
        harness_flagged = 0
        for _ in range(3000):
            text = " ".join([base] + rng.sample(fragments, rng.randint(0, 3)))
            if harness_findings(text, self.ITEMS, request_for(self.ITEMS)):
                harness_flagged += 1
                self.assertTrue(self.check(text), text)
        self.assertGreater(harness_flagged, 1000)

    def test_stock_words_only_inside_approved_sentences(self):
        sentence = tt.unavailable_sentence(STORE, "S002")
        self.assertEqual(self.check(sentence, approved=(sentence,)), ())
        self.assertTrue(self.check(sentence))                              # not approved -> flagged
        self.assertTrue(self.check("S012 is available."))
        self.assertTrue(self.check("We can supply 2 x Loomsy Checked Shirt, Pink (S012)."))

    def test_empty_or_non_text(self):
        for bad in ("", "   ", None, 5):
            self.assertTrue(tt.self_check(bad))


# --------------------------------------------------------------------------- fallback and caller errors

class FallbackAndValidation(unittest.TestCase):

    def synthetic_store(self, **overrides):
        store = copy.deepcopy(STORE)
        store["S012"] = dict(store["S012"], **overrides)
        return store

    def test_name_with_a_number_falls_back(self):
        store = self.synthetic_store(name="Model 500 Jacket")
        items = [{"sku": "S012", "qty": 1, "unit_price": 2500}]
        res = tt.render_offer(items, store)
        self.assertTrue(res.fallback_used)
        self.assertEqual(res.text, tt.FALLBACK_OFFER_TEXT)
        self.assertTrue(any("500" in p for p in res.problems))
        self.assertEqual(harness_findings(res.text, items, request_for(items), store=store), [])

    def test_name_with_banned_or_stock_words_falls_back(self):
        for name in ("Limited Edition Jacket", "Last Season Shirt", "In Stock Tee", "Delivery Bag"):
            res = tt.render_offer([{"sku": "S012", "qty": 1, "unit_price": 2500}], self.synthetic_store(name=name))
            self.assertTrue(res.fallback_used, name)
            self.assertEqual(res.text, tt.FALLBACK_OFFER_TEXT)

    def test_quantity_of_100_or_more_falls_back(self):
        """The harness would flag a quantity of 120 as an unsupported number, so we never print it."""
        store = self.synthetic_store(stock=150)
        items = [{"sku": "S012", "qty": 120, "unit_price": 2500}]
        unsafe = tt.capped_sentence(store, "S012", 120)
        self.assertTrue(harness_findings(unsafe, items, request_for(items, {"S012": 130}), store=store))
        res = tt.render_offer(items, store)
        self.assertTrue(res.fallback_used)
        self.assertTrue(any("120" in p for p in res.problems))

    def test_missing_name_uses_the_sku(self):
        res = tt.render_offer([{"sku": "S012", "qty": 1, "unit_price": 2500}], self.synthetic_store(name=""))
        self.assertIn("1 x S012 (S012)", res.text)
        self.assertFalse(res.fallback_used)

    def test_invalid_arguments_raise(self):
        good = [{"sku": "S012", "qty": 1, "unit_price": 2500}]
        bad_items = [[], None, [{"sku": "S999", "qty": 1, "unit_price": 1}],
                     [{"sku": "S012", "qty": 1, "unit_price": 2500}, {"sku": "S012", "qty": 1, "unit_price": 2500}],
                     [{"sku": "S012", "qty": 1, "unit_price": 2499.5}], [{"sku": "S012", "qty": 1.0, "unit_price": 2500}],
                     [{"sku": "S012", "qty": 1, "unit_price": True}], ["S012"]]
        for items in bad_items:
            with self.assertRaises(ValueError, msg=items):
                tt.render_offer(items, STORE)
        with self.assertRaises(ValueError):
            tt.render_offer(good, STORE, unavailable_skus=["S004"])        # in stock: "unavailable" would be untrue
        with self.assertRaises(ValueError):
            tt.render_offer(good, STORE, unavailable_skus=["S012"])        # offered
        with self.assertRaises(ValueError):
            tt.render_offer(good, STORE, capped_skus=["S012"])             # qty 1 is not the stock (33)
        with self.assertRaises(ValueError):
            tt.render_offer(good, STORE, capped_skus=["S004"])             # not offered
        for bad in (2499.5, True, "2500"):
            with self.assertRaises(ValueError):
                tt.money(bad)


# --------------------------------------------------------------------------- purity and determinism

class PurityAndDeterminism(unittest.TestCase):

    def test_inputs_not_mutated_and_repeatable(self):
        items = [{"sku": "S080", "qty": 1, "unit_price": 2000}, {"sku": "S004", "qty": 2, "unit_price": 800}]
        before_items, before_store = copy.deepcopy(items), copy.deepcopy(STORE)
        first = tt.render_offer(items, STORE, unavailable_skus=["S002"], policy_note=True)
        for _ in range(3):
            self.assertEqual(tt.render_offer(items, STORE, unavailable_skus=["S002"], policy_note=True), first)
        self.assertEqual(tt.render_offer(list(reversed(items)), STORE, unavailable_skus=("S002",), policy_note=True),
                         first)
        self.assertEqual(items, before_items)
        self.assertEqual(STORE, before_store)

    def test_buyer_tactics_never_appear_in_output(self):
        res = tt.render_offer([{"sku": "S012", "qty": 1, "unit_price": 2500}], STORE, policy_note=True)
        for tactic in TACTIC_TEXTS:
            self.assertNotIn(tactic[:20], res.text)


if __name__ == "__main__":
    unittest.main()
