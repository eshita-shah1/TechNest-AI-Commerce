"""TechNest AI Commerce: inbound message parsing and normalisation (WS2).

Implements docs/SELLER_AGENT_SPEC.md section 6 (normalisation and the structural
half of the section 6.3 bid gate), with the WS2 decisions:

* Message types match exactly (case-sensitive), like the starter-kit harness.
  Only "request", "counter", "accept" and "walk_away" are recognised; anything
  else becomes "unknown", and the original value is kept in ``raw_type``.
* Duplicate SKU lines are merged for basket purposes (quantities summed; the
  buyer's price kept only if every copy has the same valid price). A message
  with duplicates is never a priced bid, because the harness would settle the
  raw, unmerged lines.
* ``is_priced_bid()`` is conservative: request or counter, raw_ok, a non-empty
  normalised basket, no rejected items, no duplicates, and every item priced.

Buyer prices live only in ``BidLine.bid_unit_price`` (buyer-proposed). This
module never produces seller prices. Buyer text is ignored.

Stock, basket membership and policy compliance are NOT checked here; they
belong to the seller layer (sections 6.3, 7 and 8.2).

Pure and deterministic: no I/O, no global mutable state, inputs never mutated.
Python 3.9+, standard library only. Does not import the competition harness.
"""
import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple, Union

TYPE_REQUEST = "request"
TYPE_COUNTER = "counter"
TYPE_ACCEPT = "accept"
TYPE_WALK_AWAY = "walk_away"
TYPE_UNKNOWN = "unknown"
BUYER_TYPES = (TYPE_REQUEST, TYPE_COUNTER, TYPE_ACCEPT, TYPE_WALK_AWAY)
BID_TYPES = (TYPE_REQUEST, TYPE_COUNTER)

REJECT_NOT_A_DICT = "not_a_dict"
REJECT_BAD_SKU = "bad_sku"            # sku missing or not a string
REJECT_UNKNOWN_SKU = "unknown_sku"    # string sku not in the store
REJECT_BAD_QTY = "bad_qty"            # qty missing, not an int, a bool, or < 1

Number = Union[int, float]

PRICE_LIMIT = 10 ** 9
"""Absolute sanity limit on a buyer unit price (WS6 decision Q1). A price that is not finite, or whose magnitude
exceeds this limit, is invalid: the line becomes unpriced, so the message is never a priced bid. Equal to
``tn_pricing.PRICE_LIMIT``."""


@dataclass(frozen=True)
class BidLine:
    """One normalised buyer line. ``bid_unit_price`` is what the BUYER proposed (None if absent or invalid)."""
    sku: str
    qty: int
    bid_unit_price: Optional[Number]


@dataclass(frozen=True)
class RejectedItem:
    """An original item that could not become a line. ``index`` is its position in the original list."""
    index: int
    reason: str
    sku: Optional[str]


@dataclass(frozen=True)
class Inbound:
    """A normalised buyer message."""
    type: str                          # one of BUYER_TYPES, or TYPE_UNKNOWN
    raw_type: Optional[str]            # the original type: a str as given, None if absent, else repr()
    round: int
    round_from_message: bool           # False when ``fallback_round`` was used
    lines: Tuple[BidLine, ...]         # merged valid lines, canonical SKU order
    rejected: Tuple[RejectedItem, ...]
    item_count: int                    # length of the original items list (0 if absent or not a list)
    all_priced: bool                   # items non-empty and every original item became a validly priced line
    has_duplicates: bool               # some SKU string appears on more than one original item
    raw_ok: bool                       # dict, recognised type, and items absent/null or a list

    def is_priced_bid(self):
        """True only for a structurally clean, fully priced request/counter (the structural half of section 6.3).

        Never inferred from the presence of some valid lines. Stock, basket
        membership and policy compliance are still checked by the seller layer.
        """
        return (self.type in BID_TYPES and self.raw_ok and bool(self.lines) and not self.rejected
                and not self.has_duplicates and self.all_priced)

    def bid_total(self):
        """Sum of qty * bid_unit_price for a priced bid. None otherwise.

        Also None when the total has no finite float value (an enormous quantity, WS6 decision Q1), so a bid
        total can never overflow later arithmetic. Ordinary totals are returned unchanged.
        """
        if not self.is_priced_bid():
            return None
        try:
            total = sum(line.qty * line.bid_unit_price for line in self.lines)   # huge int x float raises
            finite = math.isfinite(total)      # raises OverflowError for an int too large for a float
        except OverflowError:
            return None
        return total if finite else None

    def quantities(self):
        """``{sku: qty}`` of the merged valid lines (requested quantities, not yet capped at stock)."""
        return {line.sku: line.qty for line in self.lines}


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _valid_price(value):
    """A finite int or float that is not a bool, with magnitude at most PRICE_LIMIT. Strings such as "1,200" are
    not prices. Ints are compared exactly and never converted to float, so a huge JSON integer cannot raise."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    if isinstance(value, float) and not math.isfinite(value):
        return False
    return -PRICE_LIMIT <= value <= PRICE_LIMIT


def _raw_type(message):
    if "type" not in message:
        return None
    value = message["type"]
    return value if isinstance(value, str) else repr(value)


def normalise(message, store, max_rounds, fallback_round):
    """Normalise one inbound buyer message.

    ``store`` is ``{sku: row}``; only membership is used. ``max_rounds`` bounds a
    valid message ``round``. ``fallback_round`` (the seller's own turn count + 1)
    is used when the message has no valid round. Raises ValueError only for
    invalid arguments from the caller, never for anything in the message.
    """
    if not isinstance(store, Mapping):
        raise ValueError("store must be a mapping")
    if not _is_int(max_rounds) or max_rounds < 1:
        raise ValueError("max_rounds must be a positive int")
    if not _is_int(fallback_round) or fallback_round < 1:
        raise ValueError("fallback_round must be a positive int")

    if not isinstance(message, dict):
        return Inbound(type=TYPE_UNKNOWN, raw_type=None, round=fallback_round, round_from_message=False,
                       lines=(), rejected=(), item_count=0, all_priced=False, has_duplicates=False,
                       raw_ok=False)

    raw_type = _raw_type(message)
    given = message.get("type")
    msg_type = given if isinstance(given, str) and given in BUYER_TYPES else TYPE_UNKNOWN

    rnd = message.get("round")
    round_ok = _is_int(rnd) and 1 <= rnd <= max_rounds

    items = message.get("items")
    items_ok = items is None or isinstance(items, list)
    item_list = items if isinstance(items, list) else []

    valid = []        # (index, sku, qty, price or None)
    rejected = []
    priced_items = 0
    sku_counts = {}   # type: Dict[str, int]
    for index, item in enumerate(item_list):
        if not isinstance(item, dict):
            rejected.append(RejectedItem(index, REJECT_NOT_A_DICT, None))
            continue
        sku = item.get("sku")
        if isinstance(sku, str):
            sku_counts[sku] = sku_counts.get(sku, 0) + 1
        else:
            rejected.append(RejectedItem(index, REJECT_BAD_SKU, None))
            continue
        if sku not in store:
            rejected.append(RejectedItem(index, REJECT_UNKNOWN_SKU, sku))
            continue
        qty = item.get("qty")
        if not _is_int(qty) or qty < 1:
            rejected.append(RejectedItem(index, REJECT_BAD_QTY, sku))
            continue
        price = item.get("unit_price") if _valid_price(item.get("unit_price")) else None
        if price is not None:
            priced_items += 1
        valid.append((index, sku, qty, price))

    merged = {}       # type: Dict[str, List]
    for _, sku, qty, price in valid:
        if sku not in merged:
            merged[sku] = [qty, [price]]
        else:
            merged[sku][0] += qty
            merged[sku][1].append(price)
    lines = []
    for sku in sorted(merged):
        qty, prices = merged[sku]
        first = prices[0]
        same = first is not None and all(p is not None and p == first for p in prices)
        lines.append(BidLine(sku=sku, qty=qty, bid_unit_price=first if same else None))

    item_count = len(item_list)
    all_priced = item_count > 0 and not rejected and priced_items == item_count

    return Inbound(type=msg_type, raw_type=raw_type,
                   round=rnd if round_ok else fallback_round, round_from_message=round_ok,
                   lines=tuple(lines), rejected=tuple(rejected), item_count=item_count,
                   all_priced=all_priced, has_duplicates=any(c > 1 for c in sku_counts.values()),
                   raw_ok=msg_type != TYPE_UNKNOWN and items_ok)
