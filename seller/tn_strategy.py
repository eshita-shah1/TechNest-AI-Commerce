"""TechNest AI Commerce: balanced negotiation strategy (WS4).

Pure decision functions for docs/NEGOTIATION_STRATEGY.md sections 4, 5 and 8:
the concession schedule, the planned total, buyer signals (share-of-list
ratios of valid bids), and the precedence rules A3-A5 (rounds < R) and F1-F4
(final round). The seller layer (technest_seller.py) handles A1/A2, the
basket, the cap, validation and text.

The defaults are the WS7-frozen production parameters: candidate B
(fa444969dbe0), a reviewer selection after tuning, validated once on hold-out
seeds 5-9 (results/tuning_log.md). Relative to the original WS4 v1 defaults,
only beta (1.5 -> 2.0) and hedge_level (0.5 -> 0.40) changed (section 10).

No I/O, no mutable module state. Python 3.9+, standard library only.
"""
import math
from dataclasses import dataclass
from typing import Optional

# Reason codes (SELLER_AGENT_SPEC section 14; NEGOTIATION_STRATEGY section 8).
OPEN = "OPEN"
CONCEDE = "CONCEDE"
ACCEPT_BID_GE_PLAN = "ACCEPT_BID_GE_PLAN"
MATCH_BID_REDISTRIBUTED = "MATCH_BID_REDISTRIBUTED"
MATCH_CAPPED = "MATCH_CAPPED"
FINAL_ACCEPT = "FINAL_ACCEPT"
FINAL_MATCH = "FINAL_MATCH"
FINAL_OFFER = "FINAL_OFFER"
WALK_INFEASIBLE = "WALK_INFEASIBLE"
WALK_UNAVAILABLE = "WALK_UNAVAILABLE"
WALK_UNSELLABLE = "WALK_UNSELLABLE"
WALK_NO_BASKET = "WALK_NO_BASKET"
ASK_BASKET = "ASK_BASKET"
POST_END = "POST_END"
FALLBACK = "FALLBACK"

ACTION_OFFER = "offer"
ACTION_ACCEPT = "accept"
ACTION_WALK = "walk_away"
ACTION_MESSAGE = "message"


@dataclass(frozen=True)
class StrategyParams:
    """NEGOTIATION_STRATEGY section 10. The defaults are the WS7-frozen values (candidate B, fa444969dbe0).

    WS4 v1 had beta = 1.5 and hedge_level = 0.5; every other default is unchanged from WS4 v1.
    """
    open_level: float = 1.0                 # P1
    end_level: float = 0.0                  # P2
    beta: float = 2.0                       # P3 (WS7 frozen; WS4 v1: 1.5)
    reciprocity_weight: float = 0.0         # P4 (off)
    accept_tolerance: float = 0.0           # P5
    final_offer_gap: float = 0.90           # P6
    hedge_round: Optional[int] = 5          # P7 (None disables the hedge)
    hedge_level: float = 0.40               # P7 (WS7 frozen; WS4 v1: 0.5)
    projection_window: int = 3              # P8
    match_bid_enabled: bool = True          # P9
    partial_basket_enabled: bool = False    # P10 (not implemented; must stay False)
    redistribution_max_states: int = 2048   # P11


DEFAULT_PARAMS = StrategyParams()


@dataclass(frozen=True)
class BidRecord:
    """A valid buyer bid, kept with its own lines' list total so it stays comparable after the basket shrinks."""
    round: int
    total: float
    list_total: int

    @property
    def ratio(self):
        return self.total / self.list_total


@dataclass(frozen=True)
class BidView:
    """The current message's bid, as seen by the strategy (after the basket shrink)."""
    valid: bool          # structural gate AND every line within the basket
    compliant: bool      # valid AND the raw items pass the full compliance check
    total: Optional[float]


@dataclass(frozen=True)
class Decision:
    action: str
    reason: str
    target: Optional[int] = None     # integer offer target; None unless action == "offer"


def position(r, max_rounds, params=DEFAULT_PARAMS):
    """Position on the negotiable range at round r (1 = list total, 0 = floor total), section 4.3, with the P7 hedge."""
    if max_rounds <= 1:
        progress = 1.0
    else:
        progress = min(1.0, max(0.0, (r - 1) / (max_rounds - 1)))
    pos = params.open_level - (params.open_level - params.end_level) * progress ** params.beta
    if params.hedge_round is not None and r >= params.hedge_round:
        pos = min(pos, params.hedge_level)
    return min(1.0, max(0.0, pos))


def planned_total(floor_total, list_total, cap, r, max_rounds, params=DEFAULT_PARAMS, buyer_concession=0.0):
    """T_plan(r) = min(cap, clamp(T_time(r) - reciprocity adjustment, F, L)). Always in [F, cap]."""
    t_time = floor_total + position(r, max_rounds, params) * (list_total - floor_total)
    adjustment = params.reciprocity_weight * max(0.0, buyer_concession) * list_total
    t_sched = min(max(t_time - adjustment, floor_total), list_total)
    return min(cap, t_sched)


def buyer_concession(bids):
    """The latest change in the buyer's bid ratio (share of list). 0 with fewer than two valid bids."""
    if len(bids) < 2:
        return 0.0
    return bids[-1].ratio - bids[-2].ratio


def projected_ratio(bids, max_rounds, window):
    """Least-squares linear extrapolation of the last ``window`` valid bid ratios to the final round.

    Returns None with no bids, and the latest ratio with a single bid (or all bids
    in one round). The result is a signal for the F3 decision only.
    """
    recent = list(bids)[-window:] if window > 0 else []
    if not recent:
        return None
    rounds = [b.round for b in recent]
    ratios = [b.ratio for b in recent]
    n = len(recent)
    mean_r, mean_y = sum(rounds) / n, sum(ratios) / n
    spread = sum((x - mean_r) ** 2 for x in rounds)
    if spread == 0:
        return ratios[-1]
    slope = sum((x - mean_r) * (y - mean_y) for x, y in zip(rounds, ratios)) / spread
    return mean_y + slope * (max_rounds - mean_r)


def _match_target(bid_total, cap):
    return min(int(math.ceil(bid_total)), cap)


def decide(r, max_rounds, floor_total, list_total, cap, plan, bid, history, has_offered, params=DEFAULT_PARAMS):
    """Rules A3-A5 (r < R) or F1-F4 (r >= R), first match wins (section 8.0).

    ``bid`` is the current message's BidView. ``history`` holds the valid BidRecords
    so far (including the current one, if valid). Accepting is not limited by the
    cap. Every offer target is <= cap.
    """
    final = r >= max_rounds
    b = bid.total
    if not final:
        if bid.compliant and b >= plan - params.accept_tolerance * (list_total - floor_total):
            return Decision(ACTION_ACCEPT, ACCEPT_BID_GE_PLAN)
        if params.match_bid_enabled and bid.valid and not bid.compliant and b >= plan:
            reason = MATCH_BID_REDISTRIBUTED if b <= cap else MATCH_CAPPED
            return Decision(ACTION_OFFER, reason, _match_target(b, cap))
        return Decision(ACTION_OFFER, CONCEDE if has_offered else OPEN, int(math.ceil(plan)))

    if bid.compliant:
        return Decision(ACTION_ACCEPT, FINAL_ACCEPT)
    if params.match_bid_enabled and bid.valid and b >= floor_total:
        return Decision(ACTION_OFFER, FINAL_MATCH, _match_target(b, cap))
    if final_offer_plausible(floor_total, list_total, history, max_rounds, params):
        return Decision(ACTION_OFFER, FINAL_OFFER, floor_total)
    return Decision(ACTION_WALK, WALK_INFEASIBLE)


def final_offer_plausible(floor_total, list_total, history, max_rounds, params=DEFAULT_PARAMS):
    """F3 (decision 5): last valid ratio x L >= gap x F, or the projected ratio x L >= F. All in share-of-list terms."""
    if not history:
        return False
    if history[-1].ratio * list_total >= params.final_offer_gap * floor_total:
        return True
    projected = projected_ratio(history, max_rounds, params.projection_window)
    return projected is not None and projected * list_total >= floor_total
