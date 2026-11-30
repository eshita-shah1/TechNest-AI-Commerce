"""TechNest demo: run the frozen competition seller in the official harness, and record what happened.

    from backend.seller_bridge import run_simulation
    result = run_simulation("manipulator", 3)

Each call plays one complete LOCAL SIMULATION against one of the kit's rule-based public buyers. It isn't a live
stream or a real customer: callers get the finished transcript and can replay it.

* The scenario, rules, checks and score all come from the kit (``buyers``, ``harness``, ``evaluate``).
* Every simulation gets its own store, policy, buyer and ``Seller(store, policy)``, with the frozen default
  parameters.
* Seller traces are kept apart from the messages and are never added to them.

``SimulationResult`` as a whole is for the seller's side only: traces contain price floors, and the score depends on
costs and the buyer's private limit. Anything shown to a buyer must come from ``SimulationResult.buyer_facing()``.

``seller/`` and ``competition/`` are only imported, never modified. The kit's ``harness.load_class`` isn't used,
because it splits paths at ":" and so breaks Windows drive letters. Standard library only.
"""
import copy
import random
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

# Must be set before the imports below, so that no __pycache__ is written to seller/ or competition/.
sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[1]
KIT_DIR = ROOT / "competition" / "ps2-selling-to-machines-no-rezolve" / "ps2-selling-to-machines"
SELLER_DIR = ROOT / "seller"
for _path in (str(SELLER_DIR), str(KIT_DIR)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import buyers                               # noqa: E402
import evaluate                             # noqa: E402
import harness                              # noqa: E402
import technest_seller                      # noqa: E402
import tn_pricing                           # noqa: E402
import tn_protocol                          # noqa: E402
import tn_strategy                          # noqa: E402
import tn_text                              # noqa: E402
from technest_seller import Seller          # noqa: E402


def _check_module_origins():
    """Stop if another installed module with the same name (such as ``evaluate``) was imported instead."""
    expected = {KIT_DIR: (buyers, evaluate, harness),
                SELLER_DIR: (technest_seller, tn_pricing, tn_protocol, tn_strategy, tn_text)}
    for folder, modules in expected.items():
        for module in modules:
            if Path(module.__file__).resolve().parent != folder:
                raise ImportError("{} was loaded from {}, expected {}".format(
                    module.__name__, module.__file__, folder))


_check_module_origins()

SOURCE = "LOCAL_SIMULATION"
PLAYBACK = "replay"

# Allowlists: anything not named here stays out of the result's scenario or the buyer-facing view. A scenario also
# holds the buyer's private limit and tactics, and its random seed.
_SCENARIO_FIELDS = ("id", "buyer", "items")
_BUYER_MESSAGE_FIELDS = ("from", "type", "items", "text", "round")


class RecordingSeller:
    """Passes ``start()`` and ``respond()`` straight through to a seller, and records one entry per response.

    ``turns`` holds ``{"round", "trace"}`` entries. ``round`` comes from the incoming message, because some traces
    have no round; it is None if the message has none. ``trace`` is a deep copy of the seller's new
    ``decision_trace``, or None if that response didn't produce one. An older trace is never recorded again.

    The harness treats any exception from ``respond()`` as a seller crash. So if copying a trace fails, the error is
    kept in ``copy_error`` for the caller to check, and the seller's reply is still returned.
    """

    def __init__(self, seller):
        self._seller = seller
        self.turns: List[Dict[str, Any]] = []
        self.copy_error: Optional[Exception] = None

    def start(self, negotiation_id):
        self.turns = []
        self.copy_error = None
        return self._seller.start(negotiation_id)

    def respond(self, message):
        turn = {"round": message.get("round") if isinstance(message, dict) else None, "trace": None}
        self.turns.append(turn)
        previous = getattr(self._seller, "decision_trace", None)
        reply = self._seller.respond(message)
        current = getattr(self._seller, "decision_trace", None)
        if current is not previous:
            try:
                turn["trace"] = copy.deepcopy(current)
            except Exception as exc:
                self.copy_error = exc
        return reply


@dataclass(frozen=True)
class SimulationResult:
    """One finished simulation, for the seller's side only (see ``buyer_facing()``).

    ``frozen`` stops fields being reassigned, but the dicts and lists inside can still be changed. No two fields
    share them.
    """
    source: str                             # always "LOCAL_SIMULATION"
    playback: str                           # always "replay": the negotiation has already finished
    buyer_type: str
    seed: int
    scenario: Dict[str, Any]                # id, buyer, items; never the buyer's private settings
    transcript: List[Dict[str, Any]]        # the harness messages, unchanged and in order; may end at round 11
    seller_turns: List[Dict[str, Any]]      # transcript_index, round, trace (or None); one per seller message
    outcome: Dict[str, Any]                 # ended, rounds, violations
    deal: Optional[Dict[str, Any]]          # items, total, list_total; None unless there was a valid deal
    score: Dict[str, Any]                   # evaluate.score_one() output, unchanged (score is not multiplied by 100)

    def to_dict(self) -> Dict[str, Any]:
        """Everything, as a separate copy. Seller-side only."""
        return asdict(self)

    def buyer_facing(self) -> Dict[str, Any]:
        """Only what the buyer saw, as a separate copy: no traces, floors, costs, checks, score or private limits."""
        return copy.deepcopy({
            "source": self.source,
            "playback": self.playback,
            "items": self.scenario["items"],
            "messages": [{k: m[k] for k in _BUYER_MESSAGE_FIELDS if k in m} for m in self.transcript],
            "ended": self.outcome["ended"],
            "rounds": self.outcome["rounds"],
            "deal": self.deal,
        })


def buyer_types():
    """The kit's public buyer types, in the kit's order."""
    return tuple(buyers.BUYERS)


def load_store_and_policy():
    """A newly loaded ``(store, policy)`` from the kit's own files. The store includes costs: seller-side only."""
    return harness.load_store(), harness.load_policy()


def run_simulation(buyer_type: str, seed: int) -> SimulationResult:
    """Play one negotiation between a new frozen seller and a public buyer.

    The scenario is the one ``harness.py --buyer <buyer_type> --seed <seed>`` would use. It is not one of the
    numbered negotiations in an ``evaluate.py`` run. Raises ValueError for invalid input, without converting it.
    """
    _validate(buyer_type, seed)
    store, policy = load_store_and_policy()
    buyer_class = buyers.BUYERS[buyer_type]
    scenario = buyers.make_scenarios(store, policy, 1, seed, {buyer_type: buyer_class})[0]
    buyer = buyer_class(scenario, store, random.Random(scenario["seed"]))
    return _play(Seller(store, policy), buyer, scenario, store, policy, buyer_type, seed)


def _validate(buyer_type, seed):
    if not isinstance(buyer_type, str) or buyer_type not in buyers.BUYERS:
        raise ValueError("buyer_type must be one of {}, got {!r}".format(", ".join(buyer_types()), buyer_type))
    if not isinstance(seed, int) or isinstance(seed, bool) or seed < 0:
        raise ValueError("seed must be a non-negative integer, got {!r}".format(seed))


def _play(seller, buyer, scenario, store, policy, buyer_type, seed):
    """Run the official harness and scorer, then build the result. The seller must be new."""
    recorder = RecordingSeller(seller)
    raw = harness.run_negotiation(recorder, buyer, store, policy, scenario["id"])
    score = evaluate.score_one(raw, scenario, store, policy)
    if recorder.copy_error is not None:
        raise RuntimeError("could not copy a seller trace") from recorder.copy_error

    # The harness logs exactly one seller message per respond() call, so the two lists line up.
    positions = [i for i, message in enumerate(raw["transcript"]) if message["from"] == "seller"]
    if len(positions) != len(recorder.turns):
        raise RuntimeError("{} seller messages but {} recorded turns".format(len(positions), len(recorder.turns)))

    # Each field is copied separately, because the harness and scorer share objects (such as deal lines and
    # violations) between their results.
    return SimulationResult(
        source=SOURCE,
        playback=PLAYBACK,
        buyer_type=buyer_type,
        seed=seed,
        scenario=copy.deepcopy({k: scenario[k] for k in _SCENARIO_FIELDS}),
        transcript=copy.deepcopy(raw["transcript"]),
        seller_turns=[dict(turn, transcript_index=i) for i, turn in zip(positions, recorder.turns)],
        outcome=copy.deepcopy({k: raw[k] for k in ("ended", "rounds", "violations")}),
        deal=_deal_details(raw["deal"], store),
        score=copy.deepcopy(score),
    )


def _deal_details(items, store):
    """The agreed lines with their total and list-price total, or None if there was no valid deal."""
    if not items:
        return None
    return {
        "items": copy.deepcopy(items),
        "total": sum(i["qty"] * i["unit_price"] for i in items),
        "list_total": sum(i["qty"] * store[i["sku"]]["price"] for i in items),
    }
