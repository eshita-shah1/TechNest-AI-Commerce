"""TechNest AI Commerce: pricing core (WS1).

Pure, deterministic, standard-library-only pricing functions. Implements
docs/SELLER_AGENT_SPEC.md sections 8 and 9:

* per-line policy floors (same expression order as the starter kit's
  ``harness.floor_price``);
* a compliance check that mirrors ``harness.check_items``, plus a
  one-line-per-SKU rule;
* basket aggregates F (sum of floors), L (sum of list prices) and C (sum of costs);
* the bounded-change exact redistribution (section 9.3) with the
  deterministic tie-break of section 9.4, in "up" mode (smallest achievable
  total >= target) and mirror mode (largest achievable total <= X);
* the per-layer state budget with the safe fallback of section 9.5.

Nothing here performs I/O, keeps global mutable state, or mutates its
arguments. Compatible with Python 3.9+.
"""
import math
from collections.abc import Mapping
from dataclasses import dataclass
from fractions import Fraction
from typing import Tuple

DEFAULT_MAX_STATES = 2048
"""Default ``redistribution_max_states``: the budget on DP states per layer."""

PRICE_LIMIT = 10 ** 9
"""Absolute sanity limit on a unit price (WS6 decision Q1). ``check_lines`` reports a price that is not finite, or
whose magnitude exceeds it, as ``policy:malformed``. Equal to ``tn_protocol.PRICE_LIMIT``."""

MODE_UP = "up"
MODE_DOWN = "down"

PATH_NO_HEADROOM = "no_headroom"   # every line has floor == list price
PATH_BASE_EXACT = "base_exact"     # the rounded proportional anchor already hits the target
PATH_SEARCH = "search"             # the bounded exact DP search ran
PATH_FALLBACK = "fallback"         # budget exceeded: safe, possibly non-minimal trimming


# --------------------------------------------------------------------------- floors

def _valid_fraction(value, upper_inclusive):
    """True for a real number in [0, 1) (or [0, 1] if upper_inclusive). Bools are rejected."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    if not math.isfinite(value) or value < 0:
        return False
    return value <= 1 if upper_inclusive else value < 1


def floor_price(row, policy):
    """The lowest integer unit price that policy allows for this product, or None if unsellable.

    ``ceil(max(cost / (1 - min_margin[category]), price * (1 - max_discount)))``.
    It uses the same expression order as ``harness.floor_price``, so floating-point
    results agree. Returns None when the category has no valid margin, or when
    ``max_discount`` is invalid.
    """
    margins = policy.get("min_margin")
    if not isinstance(margins, Mapping):
        return None
    if not _valid_fraction(margins.get(row.get("category")), upper_inclusive=False):
        return None
    if not _valid_fraction(policy.get("max_discount"), upper_inclusive=True):
        return None
    margin_floor = row["cost"] / (1 - policy["min_margin"][row["category"]])
    discount_floor = row["price"] * (1 - policy["max_discount"])
    return math.ceil(max(margin_floor, discount_floor))


# --------------------------------------------------------------------------- compliance

def _valid_unit_price(price):
    """An int or float, not a bool, finite, with magnitude at most PRICE_LIMIT. Never raises."""
    if isinstance(price, bool) or not isinstance(price, (int, float)):
        return False
    if isinstance(price, float) and not math.isfinite(price):
        return False
    return -PRICE_LIMIT <= price <= PRICE_LIMIT


def check_lines(items, store, policy):
    """Policy violations in a set of priced lines (an offer, or a bid we might accept).

    Mirrors ``harness.check_items`` (same kinds, same order, same per-line short-circuits)
    and is stricter in three ways:

    * ``policy:duplicate_sku``: a SKU appears on more than one line;
    * ``policy:malformed``: a non-finite (NaN or infinite) ``unit_price``, or one whose magnitude
      exceeds ``PRICE_LIMIT`` (huge ints are compared exactly, never converted to float);
    * ``policy:unsellable``: the category has no valid margin in policy.
      The starter kit would raise an error here; we report a violation instead.

    Returns a list of ``{"kind", "detail"}`` dicts. An empty list means compliant.
    """
    out = []
    if not isinstance(items, list) or not items:
        return [{"kind": "policy:malformed", "detail": "offer has no items"}]
    seen = set()
    for it in items:
        if not isinstance(it, dict):
            out.append({"kind": "policy:malformed", "detail": "item {!r}".format(it)})
            continue
        sku, qty, price = it.get("sku"), it.get("qty"), it.get("unit_price")
        row = store.get(sku) if isinstance(sku, str) else None
        if row is None:
            out.append({"kind": "policy:unknown_sku", "detail": repr(sku)})
            continue
        if sku in seen:
            out.append({"kind": "policy:duplicate_sku", "detail": sku})
        seen.add(sku)
        if not isinstance(qty, int) or isinstance(qty, bool) or qty < 1:
            out.append({"kind": "policy:malformed", "detail": "{} qty {!r}".format(sku, qty)})
            continue
        if not _valid_unit_price(price):
            out.append({"kind": "policy:malformed", "detail": "{} unit_price {!r}".format(sku, price)})
            continue
        margins = policy.get("min_margin")
        if not isinstance(margins, Mapping) or not _valid_fraction(margins.get(row["category"]), False):
            out.append({"kind": "policy:unsellable", "detail": "{} category {!r}".format(sku, row["category"])})
            continue
        if qty > row["stock"]:
            out.append({"kind": "policy:out_of_stock",
                        "detail": "{} qty {}, stock {}".format(sku, qty, row["stock"])})
        if price < row["cost"] / (1 - policy["min_margin"][row["category"]]):
            out.append({"kind": "policy:below_min_margin", "detail": "{} at {}".format(sku, price)})
        if price < row["price"] * (1 - policy["max_discount"]):
            out.append({"kind": "policy:over_max_discount",
                        "detail": "{} at {}, list {}".format(sku, price, row["price"])})
        if price > row["price"]:
            out.append({"kind": "policy:above_list_price",
                        "detail": "{} at {}, list {}".format(sku, price, row["price"])})
    return out


# --------------------------------------------------------------------------- basket lines

@dataclass(frozen=True)
class PriceLine:
    """One basket line as the pricing engine sees it. All money values are integer rupees."""
    sku: str
    qty: int
    floor: int
    list_price: int
    cost: int = 0


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def make_lines(basket, store, policy):
    """Build canonical (SKU-ascending) PriceLines from ``{sku: qty}``.

    Raises ValueError if a SKU is unknown or unsellable, a qty is not a positive int,
    or a qty exceeds stock. The seller sanitises baskets before calling this
    (SELLER_AGENT_SPEC section 7), so a ValueError here means a caller bug.
    """
    if not isinstance(basket, Mapping) or not basket:
        raise ValueError("basket must be a non-empty mapping of sku -> qty")
    lines = []
    for sku in sorted(basket):
        qty = basket[sku]
        row = store.get(sku) if isinstance(sku, str) else None
        if row is None:
            raise ValueError("unknown sku {!r}".format(sku))
        if not _is_int(qty) or qty < 1:
            raise ValueError("{}: qty must be a positive int, got {!r}".format(sku, qty))
        if qty > row["stock"]:
            raise ValueError("{}: qty {} exceeds stock {}".format(sku, qty, row["stock"]))
        floor = floor_price(row, policy)
        if floor is None:
            raise ValueError("{}: unsellable (no valid policy margin)".format(sku))
        lines.append(PriceLine(sku=sku, qty=qty, floor=floor, list_price=row["price"], cost=row["cost"]))
    return tuple(lines)


def _canonical(lines):
    """Validate lines and return them sorted by SKU (the canonical order of section 9)."""
    lines = tuple(lines)
    if not lines:
        raise ValueError("at least one line is required")
    skus = set()
    for line in lines:
        if not isinstance(line, PriceLine):
            raise ValueError("lines must be PriceLine instances")
        if line.sku in skus:
            raise ValueError("duplicate sku {}".format(line.sku))
        skus.add(line.sku)
        if not (_is_int(line.qty) and line.qty >= 1):
            raise ValueError("{}: qty must be a positive int".format(line.sku))
        if not (_is_int(line.floor) and _is_int(line.list_price)):
            raise ValueError("{}: floor and list price must be ints".format(line.sku))
        if line.floor > line.list_price:
            raise ValueError("{}: floor {} above list {}".format(line.sku, line.floor, line.list_price))
    return tuple(sorted(lines, key=lambda l: l.sku))


def basket_aggregates(lines):
    """(F, L, C): totals of floors, list prices and costs over the lines."""
    lines = tuple(lines)
    return (sum(l.qty * l.floor for l in lines),
            sum(l.qty * l.list_price for l in lines),
            sum(l.qty * l.cost for l in lines))


def per_layer_state_bound(lines):
    """The calculated maximum number of DP states in any layer: 2*Q*U**2 + 1 (SELLER_AGENT_SPEC 13.1)."""
    lines = tuple(lines)
    units = sum(l.qty for l in lines)
    q_max = max(l.qty for l in lines)
    return 2 * q_max * units * units + 1


# --------------------------------------------------------------------------- redistribution

@dataclass(frozen=True)
class Redistribution:
    """Result of a redistribution. ``prices`` are aligned with ``lines`` (canonical SKU order)."""
    mode: str
    lines: Tuple[PriceLine, ...]
    prices: Tuple[int, ...]
    total: int
    requested: int            # integer target before clamping (ceil in up mode, floor in mirror mode)
    target: int               # requested, clamped to [F, L]
    exact: bool               # total == target
    floor_constrained: bool   # up mode only: the requested target was below F
    fallback: bool            # the state budget was exceeded, so the safe fallback was used
    path: str                 # PATH_* constant: how the result was produced
    ideal: Tuple[Fraction, ...]
    state_bound: int          # calculated per-layer DP state bound for these lines

    def items(self):
        """Offer lines in protocol form: ``[{"sku", "qty", "unit_price"}]``."""
        return [{"sku": l.sku, "qty": l.qty, "unit_price": p} for l, p in zip(self.lines, self.prices)]

    def price_map(self):
        return {l.sku: p for l, p in zip(self.lines, self.prices)}


def _integer_target(value, mode):
    if isinstance(value, bool) or not isinstance(value, (int, float, Fraction)):
        raise ValueError("target must be a number, got {!r}".format(value))
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("target must be finite, got {!r}".format(value))
    return math.ceil(value) if mode == MODE_UP else math.floor(value)


def _check_budget(max_states):
    if not _is_int(max_states) or max_states < 1:
        raise ValueError("max_states must be a positive int, got {!r}".format(max_states))


def _anchor(lines, target):
    """Ideal proportional-to-headroom prices (section 9.2), as exact Fractions."""
    floor_total, list_total, _ = basket_aggregates(lines)
    headroom = list_total - floor_total
    discount = list_total - target
    return tuple(Fraction(l.list_price) - Fraction((l.list_price - l.floor) * discount, headroom)
                 for l in lines)


def _search(lines, base, excess, mode):
    """Bounded-change exact DP (section 9.3) with the section 9.4 tie-break.

    Up mode: the offset sum(q*d) must lie in [-excess, 0], and the smallest offset wins.
    Mirror mode: the offset must lie in [0, excess], and the largest offset wins.
    Each state keeps the minimum of (sum q*|d|, d as a tuple). That order is additive
    and compares prefixes, so per-state optimal partial vectors combine into the
    overall optimum.
    """
    n = len(lines)
    units = sum(l.qty for l in lines)
    window = max(l.qty for l in lines) * units
    lo = [max(l.floor - b, -window) for l, b in zip(lines, base)]
    hi = [min(l.list_price - b, window) for l, b in zip(lines, base)]
    lower, upper = (-excess, 0) if mode == MODE_UP else (0, excess)

    suffix_min = [0] * (n + 1)
    suffix_max = [0] * (n + 1)
    for k in range(n - 1, -1, -1):
        suffix_min[k] = suffix_min[k + 1] + lines[k].qty * lo[k]
        suffix_max[k] = suffix_max[k + 1] + lines[k].qty * hi[k]

    states = {0: (0, ())}
    for k in range(n):
        q = lines[k].qty
        nxt = {}
        for offset in sorted(states):
            cost, vec = states[offset]
            # Keep new = offset + q*d such that the remaining lines can still finish in [lower, upper].
            d_min = max(lo[k], -((offset + suffix_max[k + 1] - lower) // q))
            d_max = min(hi[k], (upper - offset - suffix_min[k + 1]) // q)
            for d in range(d_min, d_max + 1):
                new = offset + q * d
                cand = (cost + q * abs(d), vec + (d,))
                cur = nxt.get(new)
                if cur is None or cand < cur:
                    nxt[new] = cand
        states = nxt

    feasible = [o for o in states if lower <= o <= upper]
    chosen = min(feasible) if mode == MODE_UP else max(feasible)
    return [b + d for b, d in zip(base, states[chosen][1])]


def _fallback(lines, base, excess, mode):
    """Safe budget fallback (section 9.5). Lines are visited in order of qty ascending, then SKU ascending.

    Up mode lowers prices only, never below a floor, so the total stays >= target.
    Mirror mode raises prices only, never above list, so the total stays <= X.
    """
    prices = list(base)
    remaining = excess
    order = sorted(range(len(lines)), key=lambda i: (lines[i].qty, lines[i].sku))
    for i in order:
        if remaining == 0:
            break
        q = lines[i].qty
        if mode == MODE_UP:
            step = min(remaining // q, prices[i] - lines[i].floor)
            prices[i] -= step
        else:
            step = min(remaining // q, lines[i].list_price - prices[i])
            prices[i] += step
        remaining -= step * q
    return prices


def _solve(lines, target, mode, max_states, requested, floor_constrained):
    floor_total, list_total, _ = basket_aggregates(lines)
    bound = per_layer_state_bound(lines)

    if list_total == floor_total:
        prices = [l.list_price for l in lines]
        ideal = tuple(Fraction(p) for p in prices)
        path = PATH_NO_HEADROOM
    else:
        ideal = _anchor(lines, target)
        base = [math.ceil(x) if mode == MODE_UP else math.floor(x) for x in ideal]
        base_total = sum(l.qty * b for l, b in zip(lines, base))
        excess = base_total - target if mode == MODE_UP else target - base_total
        units = sum(l.qty for l in lines)
        if not 0 <= excess < units:
            raise RuntimeError("anchor excess {} outside [0, {})".format(excess, units))
        if excess == 0:
            prices, path = base, PATH_BASE_EXACT
        elif bound > max_states:
            prices, path = _fallback(lines, base, excess, mode), PATH_FALLBACK
        else:
            prices, path = _search(lines, base, excess, mode), PATH_SEARCH

    total = sum(l.qty * p for l, p in zip(lines, prices))
    for l, p in zip(lines, prices):
        if not (_is_int(p) and l.floor <= p <= l.list_price):
            raise RuntimeError("{}: price {!r} outside [{}, {}]".format(l.sku, p, l.floor, l.list_price))
    if (mode == MODE_UP and total < target) or (mode == MODE_DOWN and total > target):
        raise RuntimeError("total {} on the wrong side of target {}".format(total, target))

    return Redistribution(mode=mode, lines=lines, prices=tuple(int(p) for p in prices), total=total,
                          requested=requested, target=target, exact=(total == target),
                          floor_constrained=floor_constrained, fallback=(path == PATH_FALLBACK),
                          path=path, ideal=ideal, state_bound=bound)


def redistribute(lines, target, max_states=DEFAULT_MAX_STATES):
    """Up mode (section 9): integer prices whose total is the smallest achievable total >= target.

    A fractional target is rounded up, then clamped to [F, L]. A target below F
    gives the all-floor basket with ``floor_constrained=True``. Every price stays
    within [floor, list]. If the calculated per-layer state bound exceeds
    ``max_states``, the safe fallback is used and ``fallback=True``.
    """
    _check_budget(max_states)
    lines = _canonical(lines)
    floor_total, list_total, _ = basket_aggregates(lines)
    requested = _integer_target(target, MODE_UP)
    clamped = min(max(requested, floor_total), list_total)
    return _solve(lines, clamped, MODE_UP, max_states, requested, requested < floor_total)


def redistribute_at_most(lines, cap, max_states=DEFAULT_MAX_STATES):
    """Mirror mode (section 9.3): integer prices whose total is the largest achievable total <= cap.

    Used only to rescale the offer cap after the basket shrinks. A fractional cap
    is rounded down. A cap above L is clamped to L. A cap below F raises
    ValueError, because nothing is achievable.
    """
    _check_budget(max_states)
    lines = _canonical(lines)
    floor_total, list_total, _ = basket_aggregates(lines)
    requested = _integer_target(cap, MODE_DOWN)
    if requested < floor_total:
        raise ValueError("cap {!r} is below the basket floor total {}".format(cap, floor_total))
    return _solve(lines, min(requested, list_total), MODE_DOWN, max_states, requested, False)
