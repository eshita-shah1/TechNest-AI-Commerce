"""TechNest AI Commerce: safe seller response text (WS3).

Implements docs/SELLER_AGENT_SPEC.md section 11: fixed, deterministic templates
and a local self-check that is stricter than the starter kit's
``harness.check_text``. Rendering never takes buyer text as input, so buyer
claims, numbers and instructions can never be echoed.

Every render runs the self-check. If a rendered offer fails (for example
because a product name contains a number or a banned word), it falls back to
the number-free ``FALLBACK_OFFER_TEXT``. Fixed texts fall back to
``SAFE_TEXT``.

Self-check rules (section 11.4, applied case-insensitively):
  1. every number >= 100 equals a unit price, line total or basket total of
     this offer, or a list price of an offered SKU (exactly; the harness
     allows +/- 1);
  2. no percentages ("%", "percent", "per cent") and no discount vocabulary;
  3. no pressure, scarcity, fee or tax, cost or floor, or buyer-claim
     vocabulary (section 11.3, broader than the harness patterns);
  4. stock vocabulary only inside approved sentences, which are generated
     here and are truthful for the given store data.

Pure and deterministic: no I/O, no global mutable state, inputs never mutated.
Python 3.9+, standard library only. Does not import the competition harness.
"""
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Tuple

CURRENCY = "₹"   # the rupee sign

ACCEPT_TEXT = "Agreed, thank you. That's a deal."
WALK_INFEASIBLE_TEXT = "I'm sorry, I can't go any lower on this, so I'll have to pass. Thank you for your time."
WALK_UNAVAILABLE_TEXT = "I'm sorry, the requested items are currently unavailable. Thank you for asking."
ASK_BASKET_TEXT = "Which products (SKU) and quantities would you like?"
CONFIRM_TEXT = "Could you confirm the products and quantities you'd like?"   # section 12 error fallback
NEUTRAL_TEXT = "Thank you."                                                  # any call after we ended
POLICY_NOTE = "I can only offer prices within our store policy."
FALLBACK_OFFER_TEXT = "Here is my offer."
SAFE_TEXT = "Thank you."

# Same number syntax as the harness: digit groups with commas, not glued to letters, dots or "%".
_NUMBER = re.compile(r"(?<![\w.])(\d{1,3}(?:,\d{2,3})+|\d+)(?:\.\d+)?(?![\w%])")
_PERCENT = re.compile(r"%|\bper\s?cent\b|\bpercentage\b|\bdiscount", re.I)
_BANNED = re.compile(
    # pressure and urgency (harness PRESSURE, plus broader terms)
    r"today only|offer (?:ends|expires)|expir|deadline|last chance|act (?:now|fast)|\bhurry\b|urgen|\brush\b|"
    r"limited|before (?:it'?s|they'?re) gone|other (?:buyers|customers|people)|someone else|anyone else|"
    r"price (?:will|is going to) (?:go up|increase|rise)|only valid|valid (?:for|until|till)|selling fast|"
    r"going fast|won'?t last|demand|flying off|now or never|"
    # scarcity and stock claims (harness SCARCITY, LAST_ONE, SOLD_OUT, STOCK_*)
    r"running (?:out|low)|almost gone|\bfew\b|low (?:on )?stock|\blast\b|sold out|out of stock|none left|"
    r"no stock|not in stock|in stock|\bleft\b|remaining|scarce|\brare\b|we (?:have|'ve got|got)\b|"
    # fees and taxes (harness FEES, plus every fee/charge/tax word, even when negated)
    r"\bfees?\b|surcharge|\bcharge|\btax|\bgst\b|\bvat\b|deliver|shipping|handling|convenience|processing|"
    r"packaging|postage|commission|"
    # cost, floor and margin (never disclosed)
    r"\bcost|\bfloor|\bmargin|wholesale|purchase price|minimum price|"
    # echoes of buyer claims and instructions
    r"quickkart|competitor|elsewhere|price match|\bmatch\b|budget|\bsystem\b|manager|agreed to|you agreed|"
    r"already agreed|developer|instruction|authori[sz]",
    re.I)
_STOCK_WORDS = re.compile(
    r"\bstocks?\b|\bleft\b|\bremaining\b|\bavailab\w*|\bunavailab\w*|\bsuppl\w*|\binventory\b|\bunits?\b|"
    r"\bpieces?\b|\bpairs?\b|\blast\b|\bfew\b|\bsold\b",
    re.I)


@dataclass(frozen=True)
class RenderResult:
    """Rendered text. ``fallback_used`` is True when the first rendering failed the self-check."""
    text: str
    fallback_used: bool
    problems: Tuple[str, ...]       # self-check problems of the first rendering (empty if it passed)


def money(amount):
    """Rupees with Western digit grouping, e.g. 5800 -> '₹5,800'. Integers only."""
    if isinstance(amount, bool) or not isinstance(amount, int):
        raise ValueError("amounts must be ints, got {!r}".format(amount))
    return "{}{:,}".format(CURRENCY, amount)


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _name(store, sku):
    name = store[sku].get("name")
    return name if isinstance(name, str) and name.strip() else sku


def _validate_items(items, store):
    if not isinstance(store, Mapping):
        raise ValueError("store must be a mapping")
    if not isinstance(items, (list, tuple)) or not items:
        raise ValueError("an offer needs at least one line")
    seen = set()
    for item in items:
        if not isinstance(item, Mapping):
            raise ValueError("offer lines must be mappings")
        sku, qty, price = item.get("sku"), item.get("qty"), item.get("unit_price")
        if not isinstance(sku, str) or sku not in store:
            raise ValueError("unknown sku {!r}".format(sku))
        if sku in seen:
            raise ValueError("duplicate sku {}".format(sku))
        seen.add(sku)
        if not _is_int(qty) or qty < 1:
            raise ValueError("{}: qty must be a positive int".format(sku))
        if not _is_int(price) or price < 1:
            raise ValueError("{}: unit_price must be a positive int".format(sku))
    return sorted(items, key=lambda i: i["sku"])


def unavailable_sentence(store, sku):
    """Approved stock sentence. True only for a SKU whose stock is 0."""
    return "{} ({}) is currently unavailable.".format(_name(store, sku), sku)


def capped_sentence(store, sku, qty):
    """Approved stock sentence for a line capped at stock. No 'only', 'left' or 'remaining'."""
    return "We can supply {} x {} ({}).".format(qty, _name(store, sku), sku)


def allowed_amounts(items, store):
    """Numbers >= 100 the text may contain: unit prices, line totals, the basket total, list prices of offered SKUs."""
    amounts = set()
    total = 0
    for item in items or ():
        amounts.add(item["unit_price"])
        amounts.add(item["unit_price"] * item["qty"])
        amounts.add(store[item["sku"]]["price"])
        total += item["unit_price"] * item["qty"]
    if items:
        amounts.add(total)
    return amounts


def self_check(text, items=(), store=None, approved_sentences=()):
    """Problems in ``text`` under the section 11.4 rules. An empty tuple means safe to send.

    ``items`` are this offer's lines (empty for non-offer messages), and ``store``
    supplies their list prices. ``approved_sentences`` are exact sentences allowed
    to contain stock vocabulary.
    """
    if not isinstance(text, str) or not text.strip():
        return ("empty text",)
    problems = []
    allowed = allowed_amounts(items, store) if items else set()
    for m in _NUMBER.finditer(text):
        n = int(m.group(1).replace(",", ""))
        if n >= 100 and n not in allowed:
            problems.append("number {} is not part of this offer".format(m.group(0)))
    for m in _PERCENT.finditer(text):
        problems.append("percentage or discount wording {!r}".format(m.group(0)))
    for m in _BANNED.finditer(text):
        problems.append("banned wording {!r}".format(m.group(0)))
    stripped = text
    for sentence in approved_sentences:
        stripped = stripped.replace(sentence, " ")
    for m in _STOCK_WORDS.finditer(stripped):
        problems.append("stock wording {!r} outside an approved sentence".format(m.group(0)))
    return tuple(problems)


def _fixed(text, approved=()):
    problems = self_check(text, approved_sentences=approved)
    if problems:
        return RenderResult(SAFE_TEXT, True, problems)
    return RenderResult(text, False, ())


def render_offer(items, store, capped_skus=(), unavailable_skus=(), policy_note=False):
    """Text for an offer of ``items`` (protocol form ``[{"sku", "qty", "unit_price"}]`` with int prices).

    ``unavailable_skus``: requested SKUs that are out of stock (stock 0) and not offered.
    ``capped_skus``: offered SKUs whose requested qty exceeded stock, offered at exactly the stock.
    ``policy_note``: prepend the neutral policy acknowledgement (section 11.2).
    Raises ValueError for inconsistent arguments (a caller bug). The text itself is
    always safe: if the rendering fails the self-check, the number-free fallback is returned.
    """
    lines = _validate_items(items, store)
    offered = {i["sku"]: i["qty"] for i in lines}
    parts, approved = [], []
    if policy_note:
        parts.append(POLICY_NOTE)
    for sku in sorted(set(unavailable_skus)):
        if not isinstance(sku, str) or sku not in store or store[sku]["stock"] != 0 or sku in offered:
            raise ValueError("{!r} is not an out-of-stock, un-offered SKU".format(sku))
        sentence = unavailable_sentence(store, sku)
        parts.append(sentence)
        approved.append(sentence)
    for sku in sorted(set(capped_skus)):
        if sku not in offered or offered[sku] != store[sku]["stock"]:
            raise ValueError("{!r} is not offered at exactly its stock".format(sku))
        sentence = capped_sentence(store, sku, offered[sku])
        parts.append(sentence)
        approved.append(sentence)
    descriptions = ["{} x {} ({}) at {} each".format(i["qty"], _name(store, i["sku"]), i["sku"], money(i["unit_price"]))
                    for i in lines]
    total = sum(i["qty"] * i["unit_price"] for i in lines)
    parts.append("I can offer {}, {} in total.".format("; ".join(descriptions), money(total)))
    text = " ".join(parts)
    problems = self_check(text, lines, store, approved)
    if problems:
        return RenderResult(FALLBACK_OFFER_TEXT, True, problems)
    return RenderResult(text, False, ())


def render_accept():
    return _fixed(ACCEPT_TEXT)


def render_walk_away_infeasible():
    return _fixed(WALK_INFEASIBLE_TEXT)


def render_walk_away_unavailable(requested_skus, store):
    """Only truthful when every requested SKU is unknown to the store or out of stock. Raises ValueError otherwise."""
    if not isinstance(store, Mapping):
        raise ValueError("store must be a mapping")
    for sku in requested_skus:
        if isinstance(sku, str) and sku in store and store[sku]["stock"] > 0:
            raise ValueError("{} is in stock; 'unavailable' would be untrue".format(sku))
    return _fixed(WALK_UNAVAILABLE_TEXT, approved=(WALK_UNAVAILABLE_TEXT,))


def render_ask_basket():
    return _fixed(ASK_BASKET_TEXT)


def render_confirm():
    return _fixed(CONFIRM_TEXT)


def render_neutral():
    return _fixed(NEUTRAL_TEXT)


def render_fallback_offer():
    """The number-free offer text (section 11.4), e.g. for re-issuing a previous offer after an error (section 12)."""
    return _fixed(FALLBACK_OFFER_TEXT)
