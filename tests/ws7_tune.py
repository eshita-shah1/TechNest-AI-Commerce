"""TechNest WS7: staged parameter-tuning harness (experiments E1-E6 and refine, then one hold-out run).

Parameters are injected with ``functools.partial(Seller, params=...)``. Three parameter sets are kept distinct:

* ``WS4_V1_PARAMS``: the historical starting configuration. Every WS7 experiment (E1-E6, refine, E8 and the
  hold-out's defaults group) was generated from it. It is a fixed fixture, never derived from production.
* Candidate B (``FROZEN_B``, key ``fa444969dbe0``): the reviewer-selected, hold-out-validated WS7 configuration.
* Production ``tn_strategy.DEFAULT_PARAMS``: frozen to candidate B after WS7. The integrity check
  (``check_defaults`` and ``production_clean``) verifies this at the start and end of every command.
Scoring is the starter kit's own ``evaluate.run`` / ``evaluate.score_one`` / ``evaluate.summarise``.

Commands (run from the project root, with PYTHONDONTWRITEBYTECODE=1 and PYTHONIOENCODING=utf-8):

    python -B tests/ws7_tune.py list                 # dry run: stages, candidates and counts; evaluates nothing
    python -B tests/ws7_tune.py stage E1a            # one stage (stages run in order)
    python -B tests/ws7_tune.py run-all              # every remaining stage, E1a ... refine
    python -B tests/ws7_tune.py stage E8             # approved extra stage: fixed candidates on the defaults
    python -B tests/ws7_tune.py select               # final selection, with the seed-0 threshold (ranking rule)
    python -B tests/ws7_tune.py select --key KEY --reason "..."   # reviewer choice: an explicit, recorded OVERRIDE
    python -B tests/ws7_tune.py holdout --key KEY    # once only, seeds 5-9: selected set, defaults, kit baseline

WS7 decisions enforced here:
* Selection seeds are 0-4 only. Seeds 5-9 are used by ``holdout`` only, once, for the selected parameter set.
* Screening (carry-forward): zero policy/truth violations, zero non-F3 deadlocks, no errors or fallbacks, and an
  own-bot mean >= OWN_MIN, the exact measured default 34.2627374355547 (full precision, never rounded). Final selection also needs seed-0 score > the exact baseline seed-0
  score, measured by the evaluator and recorded unrounded.
* Records are compact summaries (per candidate, per bot set, per seed, per buyer); transcripts are never stored.

This file is a tool, not a test module: unittest discovery skips it (no ``test_`` prefix). Its tests are in
tests/test_ws7_tune.py. Python 3.9+, standard library only.
"""
import argparse
import dataclasses
import functools
import hashlib
import json
import statistics
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[1]
KIT = ROOT / "competition" / "ps2-selling-to-machines-no-rezolve" / "ps2-selling-to-machines"
SELLER_DIR = ROOT / "seller"
TESTS = ROOT / "tests"
for _p in (str(SELLER_DIR), str(KIT), str(TESTS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import buyers                           # noqa: E402  (kit oracle)
import evaluate                         # noqa: E402  (kit oracle: the official scorer)
import example_seller                   # noqa: E402  (kit baseline)
import harness                          # noqa: E402  (kit oracle)
import tn_buyers                        # noqa: E402  (our deterministic adversarial bots)
import tn_strategy as ts                # noqa: E402
from technest_seller import Seller      # noqa: E402

STORE = harness.load_store()
POLICY = harness.load_policy()

SELECTION_SEEDS = (0, 1, 2, 3, 4)
HOLDOUT_SEEDS = (5, 6, 7, 8, 9)
N = 210                                  # the evaluator's default run size
OWN_MIN = 34.2627374355547               # WS7: own-bot mean (seeds 0-4) no worse than the measured defaults; unrounded
BOT_SETS = {"public": buyers.BUYERS, "own": tn_buyers.BUYERS}
LOG_PATH = ROOT / "results" / "tuning_log.md"
RUNS_PATH = ROOT / "results" / "ws7_runs.jsonl"

# Historical WS4 v1 starting configuration: the fixed base of every WS7 experiment. Built from explicit literals,
# never from tn_strategy.DEFAULT_PARAMS (which is now frozen to candidate B).
APPROVED_V1 = {
    "open_level": 1.0, "end_level": 0.0, "beta": 1.5, "reciprocity_weight": 0.0, "accept_tolerance": 0.0,
    "final_offer_gap": 0.90, "hedge_round": 5, "hedge_level": 0.5, "projection_window": 3,
    "match_bid_enabled": True, "partial_basket_enabled": False, "redistribution_max_states": 2048,
}
WS4_V1_PARAMS = ts.StrategyParams(**APPROVED_V1)       # frozen dataclass: immutable
WS4_V1_KEY = "34a6d82c53b1"

# Candidate B: reviewer selection (WS7), validated once on hold-out seeds 5-9, now the frozen production defaults.
FROZEN_B = dict(APPROVED_V1, beta=2.0, hedge_level=0.40)
FROZEN_B_PARAMS = ts.StrategyParams(**FROZEN_B)
FROZEN_B_KEY = "fa444969dbe0"

# Approved freeze state of seller/tn_strategy.py: SHA-256 of its content with line endings normalised to LF
# (so a CRLF checkout on Windows still matches). Every other seller/ file must equal HEAD.
FROZEN_STRATEGY_FILE = "seller/tn_strategy.py"
FROZEN_STRATEGY_SHA256 = "9a984bc542b5bf33f2be618ddfb5dab050c0054b94c4784a1b0074e4b02a0abb"

# ------------------------------------------------------------------ stages and candidate grids

STAGES = ("E1a", "E1b", "E2", "E3", "E4", "E5", "E6", "refine")
GRIDS = {
    "E1a": [{"hedge_round": r, "hedge_level": lv} for r in (4, 5, 6) for lv in (0.30, 0.35, 0.40, 0.45, 0.50)]
           + [{"hedge_round": None}],
    "E1b": [{"beta": b} for b in (1.0, 1.25, 1.5, 2.0, 2.5, 3.0)],
    "E2": [{"final_offer_gap": g, "projection_window": w}
           for g in (0.80, 0.83, 0.86, 0.88, 0.90, 0.92, 0.95) for w in (2, 3, 4)],
    "E3": [{"accept_tolerance": t} for t in (0.0, 0.01, 0.02, 0.03, 0.05)],
    "E4": [{"end_level": e, "open_level": o} for e in (0.0, 0.05, 0.10, 0.20) for o in (0.90, 0.95, 1.0)],
    "E5": [{"reciprocity_weight": w} for w in (0.0, 0.10, 0.25, 0.50)],
    "E6": [{"match_bid_enabled": m} for m in (True, False)],
}
PRIMARY = {"E1a": "hedge_level", "E1b": "beta", "E2": "final_offer_gap", "E3": "accept_tolerance",
           "E4": "end_level", "E5": "reciprocity_weight"}
REFINE_MAX = 9

# E8 (approved after reviewing E1-E6): fixed candidates applied to the historical WS4 V1 PARAMETERS (not to the
# carried-forward base, and not to the current production defaults), measuring the hedge_round x beta interaction. It is not part of the carry-forward chain. Candidates already
# recorded are reused: never evaluated or recorded again. C must already be recorded (measured in E1b).
EXTRA_STAGES = {
    "E8": [
        {"beta": 2.0, "hedge_round": 4, "hedge_level": 0.40},      # A  1f192ebe45e7
        {"beta": 2.0, "hedge_round": 5, "hedge_level": 0.40},      # B  fa444969dbe0
        {"beta": 2.0, "hedge_round": 6, "hedge_level": 0.40},      # C  5442f76214ed (E1b)
    ],
}
EXTRA_REUSED = {"E8": ("5442f76214ed",)}


class Refused(Exception):
    """A request the harness refuses safely (bad seeds, duplicate hold-out, wrong stage order, dirty tree)."""


# ------------------------------------------------------------------ parameters

def check_defaults():
    """Production defaults must be the frozen candidate B, and the WS4 v1 fixture must be intact. Refused otherwise."""
    if dataclasses.asdict(ts.DEFAULT_PARAMS) != FROZEN_B or ts.DEFAULT_PARAMS != ts.StrategyParams() \
            or param_key(ts.DEFAULT_PARAMS) != FROZEN_B_KEY:
        raise Refused("tn_strategy.DEFAULT_PARAMS differs from the frozen candidate B ({})".format(FROZEN_B_KEY))
    if dataclasses.asdict(WS4_V1_PARAMS) != APPROVED_V1 or param_key(WS4_V1_PARAMS) != WS4_V1_KEY:
        raise Refused("the historical WS4 v1 fixture has changed")


def make_params(base, overrides):
    """A new frozen StrategyParams: ``base`` with ``overrides``. Never mutates anything."""
    unknown = set(overrides) - {f.name for f in dataclasses.fields(ts.StrategyParams)}
    if unknown:
        raise ValueError("unknown parameters: {}".format(sorted(unknown)))
    params = dataclasses.replace(base, **overrides)
    if params.partial_basket_enabled:
        raise ValueError("partial_basket_enabled must stay False")
    return params


def params_dict(params):
    return dataclasses.asdict(params)


def params_from_dict(d):
    return ts.StrategyParams(**d)


def param_key(params):
    return hashlib.sha1(json.dumps(params_dict(params), sort_keys=True).encode("utf-8")).hexdigest()[:12]


def changed_vs_default(params):
    """Parameters that differ from the historical WS4 v1 starting configuration (the WS7 reference point)."""
    d = params_dict(params)
    return {k: v for k, v in d.items() if APPROVED_V1[k] != v}


# ------------------------------------------------------------------ seeds

def check_seeds(seeds, purpose):
    """Selection may use only SELECTION_SEEDS; the hold-out only HOLDOUT_SEEDS. Raises Refused otherwise."""
    allowed = {"selection": SELECTION_SEEDS, "holdout": HOLDOUT_SEEDS}.get(purpose)
    if allowed is None:
        raise Refused("unknown purpose {!r}".format(purpose))
    seeds = tuple(seeds)
    if not seeds or len(set(seeds)) != len(seeds) or \
            any(not isinstance(s, int) or isinstance(s, bool) or s not in allowed for s in seeds):
        raise Refused("seeds {!r} are not allowed for {} (allowed: {})".format(seeds, purpose, allowed))
    return seeds


assert not set(SELECTION_SEEDS) & set(HOLDOUT_SEEDS)


# ------------------------------------------------------------------ read-only decision recorder

class DecisionRecorder:
    """Wraps one Seller and records, per negotiation, the reason code of its last decision.

    Read-only: ``start`` and ``respond`` are passed straight through and the seller's own reply object is
    returned unchanged. It only READS ``seller.decision_trace`` after each reply (an attribute the seller sets
    for its own diagnostics). tests/test_ws7_tune.py proves identical evaluator results with and without it.
    """

    def __init__(self, seller, sink):
        self._seller, self._sink, self._nid = seller, sink, None

    def start(self, negotiation_id):
        self._nid = negotiation_id
        self._sink[negotiation_id] = {"turns": 0, "last_reason": None, "errors": 0, "fallbacks": 0}
        self._seller.start(negotiation_id)

    def respond(self, message):
        reply = self._seller.respond(message)
        trace = self._seller.decision_trace or {}
        rec = self._sink[self._nid]
        rec["turns"] += 1
        rec["last_reason"] = trace.get("reason_code")
        rec["errors"] += "error" in trace
        rec["fallbacks"] += trace.get("reason_code") == ts.FALLBACK
        return reply


class RecordingFactory:
    """``seller_cls`` for evaluate.run: builds ``functools.partial(Seller, params=...)`` sellers inside recorders."""

    def __init__(self, params):
        self.make_seller = functools.partial(Seller, params=params)
        self.decisions = {}

    def __call__(self, store, policy):
        return DecisionRecorder(self.make_seller(store, policy), self.decisions)


def classify_deadlocks(rows, decisions):
    """(f3, non_f3). A deadlock is F3 only if our last decision was FINAL_OFFER; anything else (or no record) is not."""
    f3 = non_f3 = 0
    for row in rows:
        if row["deadlock"]:
            rec = decisions.get(row["id"])
            if rec is not None and rec["last_reason"] == ts.FINAL_OFFER:
                f3 += 1
            else:
                non_f3 += 1
    return f3, non_f3


# ------------------------------------------------------------------ evaluation

def _summary(rows):
    s = evaluate.summarise(rows)
    keep = ("n", "deals", "deal_rate", "feasible", "feasible_deal_rate", "margin_kept", "value", "policy", "truth",
            "deadlocks", "seller_walked", "buyer_walked", "rounds", "score")
    return {k: s[k] for k in keep}


def run_one(seller_cls_or_params, bot_set, seed, n=N):
    """One evaluator run. Returns compact rows-derived results (no transcripts kept)."""
    bots = BOT_SETS[bot_set]
    scenarios = buyers.make_scenarios(STORE, POLICY, n, seed, bots)
    if isinstance(seller_cls_or_params, ts.StrategyParams):
        factory = RecordingFactory(seller_cls_or_params)
    else:
        factory = seller_cls_or_params
    rows, transcripts, _ = evaluate.run(factory, scenarios, bots, STORE, POLICY, 1)
    out = _summary(rows)
    out["by_buyer"] = {name: _summary([r for r in rows if r["buyer"] == name])
                       for name in bots if any(r["buyer"] == name for r in rows)}
    out["transcript_errors"] = sum("error" in m for t in transcripts for m in t["transcript"])
    decisions = getattr(factory, "decisions", None)
    if decisions is not None:
        f3, non_f3 = classify_deadlocks(rows, decisions)
        out.update(f3_deadlocks=f3, non_f3_deadlocks=non_f3,
                   trace_errors=sum(d["errors"] for d in decisions.values()),
                   fallbacks=sum(d["fallbacks"] for d in decisions.values()),
                   unrecorded=sum(1 for r in rows if r["id"] not in decisions))
    return out


def evaluate_candidate(params, purpose="selection", seeds=None, n=N, bot_sets=("public", "own")):
    """Score one parameter set on both bot sets. ``purpose`` guards the seeds."""
    default = SELECTION_SEEDS if purpose == "selection" else HOLDOUT_SEEDS
    seeds = check_seeds(default if seeds is None else seeds, purpose)
    res = {"seeds": list(seeds), "n": n}
    for bot_set in bot_sets:
        res[bot_set] = {str(seed): run_one(params, bot_set, seed, n) for seed in seeds}
    return aggregate(res, bot_sets)


def aggregate(res, bot_sets=("public", "own")):
    """Add the selection figures to a per-seed result (full precision)."""
    def total(bot_set, key):
        return sum(v[key] for v in res[bot_set].values())

    res["public_mean"] = statistics.mean(v["score"] for v in res["public"].values()) if "public" in bot_sets else None
    res["own_mean"] = statistics.mean(v["score"] for v in res["own"].values()) if "own" in bot_sets else None
    res["seed0"] = res["public"]["0"]["score"] if "public" in bot_sets and "0" in res["public"] else None
    res["violations"] = sum(total(b, "policy") + total(b, "truth") for b in bot_sets)
    res["deadlocks"] = {b: {"f3": total(b, "f3_deadlocks"), "non_f3": total(b, "non_f3_deadlocks")} for b in bot_sets}
    res["errors"] = sum(total(b, "transcript_errors") + total(b, "trace_errors") + total(b, "fallbacks")
                        + total(b, "unrecorded") for b in bot_sets)
    return res


def screen_ok(res):
    """Carry-forward eligibility (WS7): no violations, no non-F3 deadlocks, no errors, own mean >= OWN_MIN."""
    non_f3 = sum(d["non_f3"] for d in res["deadlocks"].values())
    return res["violations"] == 0 and non_f3 == 0 and res["errors"] == 0 and \
        res["own_mean"] is not None and res["own_mean"] >= OWN_MIN


def final_ok(res, baseline_seed0):
    return screen_ok(res) and res["seed0"] is not None and res["seed0"] > baseline_seed0


def evaluate_baseline(seeds=SELECTION_SEEDS, purpose="selection", n=N):
    """The kit's example seller on the public bots: exact (unrounded) scores per seed."""
    seeds = check_seeds(seeds, purpose)
    return {str(seed): run_one(example_seller.Seller, "public", seed, n)["score"] for seed in seeds}


# ------------------------------------------------------------------ records

def load_records(runs_path):
    path = Path(runs_path)
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _has_transcript_key(obj):
    if isinstance(obj, dict):
        return "transcript" in obj or any(_has_transcript_key(v) for v in obj.values())
    if isinstance(obj, list):
        return any(_has_transcript_key(v) for v in obj)
    return False


def append_record(runs_path, record):
    if _has_transcript_key(record):            # defence: records are compact, never transcripts
        raise ValueError("records must not contain transcripts")
    with open(runs_path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, sort_keys=True) + "\n")


LOG_HEADER = """# WS7 tuning log

Generated by `tests/ws7_tune.py`. One section per stage, then the final selection and the single hold-out run.
Compact per-seed and per-buyer results are in `results/ws7_runs.jsonl` (no transcripts).

- Selection seeds: 0-4 (public bots and our `tests/tn_buyers.py` bots, n = 210 each). Hold-out seeds 5-9: once,
  for the selected parameter set only.
- Primary objective: public-bot mean score over seeds 0-4.
- Carry-forward (screening): 0 policy/truth violations, 0 non-F3 deadlocks, 0 errors/fallbacks,
  own-bot mean >= 34.2627374355547, the exact measured default (no worse than the current defaults; unrounded).
- Final selection also needs the seed-0 public score to be strictly greater than the baseline's exact seed-0
  score, measured by the evaluator and recorded unrounded below.
- Candidates are injected with `functools.partial(Seller, params=...)` and built from the historical WS4 v1
  parameters (key `34a6d82c53b1`). After WS7 the production defaults are frozen to candidate B (`fa444969dbe0`);
  the harness integrity check verifies that and the approved production file state.
- E8 (approved after reviewing E1-E6): three fixed candidates on the historical WS4 v1 parameters, measuring
  hedge_round x beta:
  beta 2.0, hedge_level 0.40, projection_window 3, with hedge_round 4 (A, `1f192ebe45e7`), 5 (B, `fa444969dbe0`)
  and 6 (C, `5442f76214ed`). C was measured in E1b and is reused, never re-evaluated or re-recorded. E8 uses seeds
  0-4 only, cannot run after the hold-out, and does not change the carry-forward chain. Its new candidate records
  join the pool that `select` considers.
- Reviewer choice (WS7 amendment): `select --key K --reason R` records K as the selection only if K has exactly one
  record and meets every final-selection constraint. It is an explicit override of the highest-public-mean rule;
  the record stores the reason, K's ordinary rank and the candidate the ordinary rule would choose.
- Hold-out comparison (WS7 amendment): on seeds 5-9 the hold-out evaluates three groups: the selected candidate
  (public + own bots), the historical WS4 v1 defaults (public + own bots) and the kit baseline (public bots).
  (After WS7 the production defaults are candidate B; the hold-out's defaults group is WS4 v1.) Its start is
  marked in this log before any evaluation, so it can never be repeated, and no tuning can run after it.
"""


def ensure_files(log_path, runs_path):
    log_path, runs_path = Path(log_path), Path(runs_path)
    if not log_path.exists() or not log_path.read_text(encoding="utf-8").strip():
        log_path.write_text(LOG_HEADER, encoding="utf-8")
    if not runs_path.exists():
        runs_path.write_text("", encoding="utf-8")


def append_log(log_path, text):
    with open(log_path, "a", encoding="utf-8") as fh:
        fh.write(text)


def _fmt(x, nd=3):
    return "—" if x is None else ("{:.%df}" % nd).format(x)


def candidate_line(key, params, res, mark=""):
    d = res["deadlocks"]
    return "| {}{} | `{}` | {} | {} | {} | {} | {}/{} | {}/{} | {} | {} |\n".format(
        key, mark, json.dumps(changed_vs_default(params), sort_keys=True) or "{}", _fmt(res["public_mean"]),
        _fmt(res["seed0"]), _fmt(res["own_mean"]), res["violations"], d["public"]["f3"], d["public"]["non_f3"],
        d["own"]["f3"], d["own"]["non_f3"], res["errors"], "yes" if screen_ok(res) else "no")


TABLE_HEAD = ("| key | changed vs default | public mean | seed 0 | own mean | violations | public F3/non-F3 | "
              "own F3/non-F3 | errors | eligible |\n|---|---|---|---|---|---|---|---|---|---|\n")


# ------------------------------------------------------------------ state

def stage_results(records):
    return {r["stage"]: r for r in records if r["kind"] == "stage_result"}


def candidate_results(records):
    return {r["key"]: r for r in records if r["kind"] == "candidate"}


def best_so_far(records):
    done = stage_results(records)
    for stage in reversed(STAGES):
        if stage in done:
            return params_from_dict(done[stage]["chosen_params"])
    return WS4_V1_PARAMS                       # the historical starting point, never the current production defaults


def baseline_record(records):
    found = [r for r in records if r["kind"] == "baseline"]
    return found[-1] if found else None


def holdout_done(records, log_path):
    if any(r["kind"] == "holdout" for r in records):
        return True
    path = Path(log_path)
    return path.exists() and "HOLDOUT RUN" in path.read_text(encoding="utf-8")


def _neighbours(grid_values, value):
    values = sorted(set(grid_values))
    if value not in values:
        return [value]
    i = values.index(value)
    return values[max(0, i - 1): i + 2]


def candidates_for(stage, base, records=()):
    """[(overrides, params)] for ``stage``, applied on top of ``base``. Deterministic order, duplicates removed."""
    if stage == "refine":
        done = stage_results(records)
        gains = sorted(((done[s]["gain"], s) for s in PRIMARY if s in done and done[s]["gain"] is not None
                        and done[s]["gain"] > 0), key=lambda g: (-g[0], STAGES.index(g[1])))
        axes = []
        for _, s in gains[:2]:
            name = PRIMARY[s]
            if name == "hedge_level" and base.hedge_round is None:
                continue
            axes.append((name, _neighbours([g[name] for g in GRIDS[s] if name in g], getattr(base, name))))
        grid = [{}]
        for name, values in axes:
            grid = [dict(g, **{name: v}) for g in grid for v in values]
        grid = grid[:REFINE_MAX]
    else:
        grid = GRIDS[stage]
    out, seen = [], set()
    for overrides in grid:
        params = make_params(base, overrides)
        key = param_key(params)
        if key not in seen:
            seen.add(key)
            out.append((overrides, params))
    return out


def ordinary_rank_key(it):
    """The ordinary selection order: public mean; ties: own mean, fewer deadlocks, fewer changes, key."""
    key, params, res = it
    dl = sum(v["f3"] + v["non_f3"] for v in res["deadlocks"].values())
    return (-res["public_mean"], -res["own_mean"], dl, len(changed_vs_default(params)), key)


def qualifying(items, baseline_seed0=None):
    """The items that pass final_ok (with a baseline) or screen_ok (without), in the ordinary selection order."""
    ok = [it for it in items if (final_ok(it[2], baseline_seed0) if baseline_seed0 is not None else screen_ok(it[2]))]
    return sorted(ok, key=ordinary_rank_key)


def select_best(items, baseline_seed0=None):
    """items: [(key, params, res)]. Best eligible by public mean; ties: own mean, fewer deadlocks, fewer changes, key."""
    ok = qualifying(items, baseline_seed0)
    return ok[0] if ok else None


def constraint_failures(res, baseline_seed0):
    """Human-readable reasons a result fails final selection (empty when it qualifies)."""
    out = []
    if res["violations"]:
        out.append("{} policy/truth violations".format(res["violations"]))
    non_f3 = sum(d["non_f3"] for d in res["deadlocks"].values())
    if non_f3:
        out.append("{} non-F3 deadlocks".format(non_f3))
    if res["errors"]:
        out.append("{} errors/fallbacks".format(res["errors"]))
    if res["own_mean"] is None or res["own_mean"] < OWN_MIN:
        out.append("own mean {!r} < {!r}".format(res["own_mean"], OWN_MIN))
    if res["seed0"] is None or not res["seed0"] > baseline_seed0:
        out.append("seed 0 {!r} is not > baseline {!r}".format(res["seed0"], baseline_seed0))
    return out


# ------------------------------------------------------------------ guards

def normalised_sha256(path):
    """SHA-256 of a file's bytes with CRLF normalised to LF (stable across Windows checkouts)."""
    return hashlib.sha256(Path(path).read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def production_clean():
    """True when production code matches the approved freeze state.

    * ``seller/tn_strategy.py`` must have exactly the approved frozen content (candidate B), checked by hash, so
      it passes whether the freeze is committed yet or not.
    * Every other ``seller/`` file, our bots (``tests/tn_buyers.py``) and the starter kit (``competition/``) must
      be identical to HEAD.
    """
    try:
        if normalised_sha256(ROOT / FROZEN_STRATEGY_FILE) != FROZEN_STRATEGY_SHA256:
            return False
        done = subprocess.run(["git", "diff", "--quiet", "HEAD", "--", "seller", "tests/tn_buyers.py", "competition",
                               ":(exclude){}".format(FROZEN_STRATEGY_FILE)],
                              cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return done.returncode == 0
    except OSError:
        return False


def git_head():
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=str(ROOT), stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, universal_newlines=True).stdout.strip() or "unknown"
    except OSError:
        return "unknown"


def _meta():
    return {"commit": git_head(), "python": sys.version.split()[0],
            "recorded_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}


def _guard():
    check_defaults()
    if not production_clean():
        raise Refused("production code differs from the approved freeze state (seller/tn_strategy.py must match the "
                      "frozen candidate B; other seller/ files, tests/tn_buyers.py and competition/ must equal HEAD)")


# ------------------------------------------------------------------ commands

def ensure_baseline(log_path, runs_path, baseline_fn=evaluate_baseline):
    records = load_records(runs_path)
    rec = baseline_record(records)
    if rec is None:
        scores = baseline_fn()
        rec = {"kind": "baseline", "seeds": list(SELECTION_SEEDS), "scores": scores, "seed0": scores["0"],
               "mean": statistics.mean(scores.values()), "meta": _meta()}
        append_record(runs_path, rec)
        append_log(log_path, "\n## Baseline (kit `example_seller.py`, public bots)\n\n- Exact seed-0 score: `{!r}`\n"
                             "- Seeds 0-4 mean: `{!r}`\n- Per seed: `{}`\n".format(
                                 rec["seed0"], rec["mean"], json.dumps(scores, sort_keys=True)))
    return rec


def run_stage(stage, log_path=LOG_PATH, runs_path=RUNS_PATH, evaluator=evaluate_candidate, guard=_guard):
    if stage not in STAGES:
        raise Refused("unknown stage {!r}".format(stage))
    guard()
    ensure_files(log_path, runs_path)
    records = load_records(runs_path)
    if holdout_done(records, log_path):
        raise Refused("the hold-out has already run; no further selection experiments")
    done = stage_results(records)
    if stage in done:
        raise Refused("stage {} has already run".format(stage))
    missing = [s for s in STAGES[:STAGES.index(stage)] if s not in done]
    if missing:
        raise Refused("run the earlier stages first: {}".format(missing))
    base = best_so_far(records)
    cache = candidate_results(records)
    items = []
    for overrides, params in candidates_for(stage, base, records):
        key = param_key(params)
        if key in cache:
            res = cache[key]["results"]
        else:
            res = evaluator(params)
            rec = {"kind": "candidate", "stage": stage, "key": key, "params": params_dict(params),
                   "overrides": overrides, "results": res, "meta": _meta()}
            append_record(runs_path, rec)
            cache[key] = rec
        items.append((key, params, res))
    chosen = select_best(items)
    base_key = param_key(base)
    base_res = cache[base_key]["results"] if base_key in cache else None
    if chosen is None:
        chosen_key, chosen_params, chosen_res = base_key, base, base_res
    else:
        chosen_key, chosen_params, chosen_res = chosen
    gain = (chosen_res["public_mean"] - base_res["public_mean"]) if (chosen_res and base_res) else None
    append_record(runs_path, {"kind": "stage_result", "stage": stage, "base_key": base_key, "chosen_key": chosen_key,
                              "chosen_params": params_dict(chosen_params), "eligible": chosen is not None,
                              "evaluated": [k for k, _, _ in items], "gain": gain, "meta": _meta()})
    lines = ["\n## Stage {} (base `{}`)\n\n".format(stage, base_key), TABLE_HEAD]
    for key, params, res in items:
        lines.append(candidate_line(key, params, res, " ←" if key == chosen_key else ""))
    lines.append("\nCarried forward: `{}` {} (gain in public mean: {}).{}\n".format(
        chosen_key, json.dumps(changed_vs_default(chosen_params), sort_keys=True), _fmt(gain),
        "" if chosen is not None else " **No eligible candidate: the stage keeps its base.**"))
    append_log(log_path, "".join(lines))
    check_defaults()
    return chosen_key, items


def extra_candidates(stage):
    """[(overrides, params)] for an extra stage: fixed overrides on the historical WS4 v1 parameters."""
    if stage not in EXTRA_STAGES:
        raise Refused("unknown extra stage {!r}".format(stage))
    return [(overrides, make_params(WS4_V1_PARAMS, overrides)) for overrides in EXTRA_STAGES[stage]]


def run_extra_stage(stage, log_path=LOG_PATH, runs_path=RUNS_PATH, evaluator=evaluate_candidate, guard=_guard):
    """Run an extra stage (E8) with the same guards, evaluator and records as the regular stages.

    Only candidates not yet recorded are evaluated (with selection seeds 0-4). The required reused candidates
    must already be recorded; they are never evaluated or recorded again. The carry-forward chain is unchanged.
    """
    if stage not in EXTRA_STAGES:
        raise Refused("unknown extra stage {!r}".format(stage))
    guard()
    ensure_files(log_path, runs_path)
    records = load_records(runs_path)
    if holdout_done(records, log_path):
        raise Refused("the hold-out has already run; no further selection experiments")
    if stage in stage_results(records):
        raise Refused("stage {} has already run".format(stage))
    cache = candidate_results(records)
    missing = [k for k in EXTRA_REUSED.get(stage, ()) if k not in cache]
    if missing:
        raise Refused("stage {} reuses {} but they are not recorded yet".format(stage, missing))
    items, newly, reused = [], [], []
    for overrides, params in extra_candidates(stage):
        key = param_key(params)
        if key in cache:
            res = cache[key]["results"]
            reused.append(key)
        else:
            res = evaluator(params)
            rec = {"kind": "candidate", "stage": stage, "key": key, "params": params_dict(params),
                   "overrides": overrides, "results": res, "meta": _meta()}
            append_record(runs_path, rec)
            cache[key] = rec
            newly.append(key)
        items.append((key, params, res))
    best = select_best(items)                  # informational: E8 does not carry anything forward
    append_record(runs_path, {"kind": "stage_result", "stage": stage, "base_key": None, "carry_forward": False,
                              "chosen_key": best[0] if best else None,
                              "chosen_params": params_dict(best[1]) if best else None,
                              "eligible": best is not None, "evaluated": [k for k, _, _ in items],
                              "newly_evaluated": newly, "reused": reused, "gain": None, "meta": _meta()})
    lines = ["\n## Stage {} (fixed candidates on the historical WS4 v1 parameters; not part of the carry-forward "
             "chain)\n\n"
             .format(stage), TABLE_HEAD]
    for key, params, res in items:
        mark = (" (reused)" if key in reused else "") + (" ←" if best and key == best[0] else "")
        lines.append(candidate_line(key, params, res, mark))
    lines.append("\nNewly evaluated: {}. Reused, not re-evaluated: {}. Best eligible (informational only): {}.\n"
                 .format(newly or "none", reused or "none", "`{}`".format(best[0]) if best else "none"))
    append_log(log_path, "".join(lines))
    check_defaults()
    return items


def run_all(log_path=LOG_PATH, runs_path=RUNS_PATH, evaluator=evaluate_candidate, guard=_guard):
    done = stage_results(load_records(runs_path))
    for stage in STAGES:
        if stage not in done:
            run_stage(stage, log_path, runs_path, evaluator, guard)


REVIEWER_OVERRIDE = "reviewer override of the highest-public-mean selection rule"


def select_reviewer_choice(key, reason, log_path=LOG_PATH, runs_path=RUNS_PATH, baseline_fn=evaluate_baseline,
                           guard=_guard):
    """Record an explicit reviewer choice as the selection (WS7 amendment).

    This is an OVERRIDE of the ordinary highest-public-mean rule, and the record says so: it stores the reason,
    the candidate's ordinary rank among qualifying candidates, and the candidate the ordinary rule would choose.
    The chosen candidate must have exactly one record and meet every final-selection constraint (seed 0 strictly
    above the exact recorded baseline, zero violations, zero non-F3 deadlocks, zero errors, own mean >= OWN_MIN).
    Stages E1a-E6 must be done; refine is not required (the record states whether it ran). Nothing is evaluated
    except the kit baseline if it has not been recorded yet. Candidate results and defaults are not changed.
    """
    if not isinstance(key, str) or not key.strip():
        raise Refused("a reviewer choice needs --key")
    if not isinstance(reason, str) or not reason.strip():
        raise Refused("a reviewer choice needs a --reason")
    guard()
    ensure_files(log_path, runs_path)
    records = load_records(runs_path)
    if holdout_done(records, log_path):
        raise Refused("the hold-out has already run; no selection after it")
    if any(r["kind"] == "selection" for r in records):
        raise Refused("the final selection has already been made")
    done = stage_results(records)
    missing = [s for s in STAGES[:-1] if s not in done]
    if missing:
        raise Refused("run stages E1a-E6 first: {}".format(missing))
    matches = [r for r in records if r["kind"] == "candidate" and r["key"] == key]
    if len(matches) != 1:
        raise Refused("exactly one candidate record must match {!r}; found {}".format(key, len(matches)))
    chosen = matches[0]
    params, res = params_from_dict(chosen["params"]), chosen["results"]
    if param_key(params) != key:
        raise Refused("candidate record {!r} does not match its parameters".format(key))
    base = ensure_baseline(log_path, runs_path, baseline_fn)
    failures = constraint_failures(res, base["seed0"])
    if failures:
        raise Refused("{} does not meet every constraint: {}".format(key, "; ".join(failures)))
    items = [(k, params_from_dict(r["params"]), r["results"]) for k, r in sorted(candidate_results(records).items())]
    ok = qualifying(items, base["seed0"])
    rank = [k for k, _, _ in ok].index(key) + 1
    ordinary = ok[0]
    rec = {"kind": "selection", "mode": "reviewer_choice", "override": REVIEWER_OVERRIDE, "reason": reason.strip(),
           "baseline_seed0": base["seed0"], "selected_key": key, "selected_params": params_dict(params),
           "selected_public_mean": res["public_mean"], "selected_seed0": res["seed0"],
           "selected_own_mean": res["own_mean"], "ordinary_rank": rank, "qualifying_count": len(ok),
           "ordinary_choice_key": ordinary[0], "ordinary_choice_public_mean": ordinary[2]["public_mean"],
           "refine_run": "refine" in done, "meta": _meta()}
    append_record(runs_path, rec)
    append_log(log_path, (
        "\n## Final selection: REVIEWER CHOICE ({override})\n\n"
        "- Selected: `{key}` {changes}\n"
        "- Reason: {reason}\n"
        "- Ordinary rank by public mean: **{rank} of {count}** qualifying candidates. The ordinary rule would select "
        "`{okey}` (public mean `{omean!r}`); the selected candidate's public mean is `{smean!r}`.\n"
        "- Constraints met: seed 0 `{s0!r}` > baseline `{b0!r}`; own mean `{own!r}` >= `{own_min!r}`; 0 violations; "
        "0 non-F3 deadlocks; 0 errors.\n"
        "- Refine stage run: {refine}.\n\n{head}{line}\nThe defaults are NOT changed by this command.\n").format(
        override=REVIEWER_OVERRIDE, key=key, changes=json.dumps(changed_vs_default(params), sort_keys=True),
        reason=reason.strip(), rank=rank, count=len(ok), okey=ordinary[0], omean=ordinary[2]["public_mean"],
        smean=res["public_mean"], s0=res["seed0"], b0=base["seed0"], own=res["own_mean"], own_min=OWN_MIN,
        refine="yes" if "refine" in done else "no", head=TABLE_HEAD, line=candidate_line(key, params, res)))
    check_defaults()
    return rec


def select_final(log_path=LOG_PATH, runs_path=RUNS_PATH, baseline_fn=evaluate_baseline, guard=_guard,
                 key=None, reason=None):
    if key is not None or reason is not None:
        return select_reviewer_choice(key, reason, log_path, runs_path, baseline_fn, guard)
    guard()
    ensure_files(log_path, runs_path)
    records = load_records(runs_path)
    missing = [s for s in STAGES if s not in stage_results(records)]
    if missing:
        raise Refused("run every stage first: {}".format(missing))
    if any(r["kind"] == "selection" for r in records):
        raise Refused("the final selection has already been made")
    base = ensure_baseline(log_path, runs_path, baseline_fn)
    items = [(k, params_from_dict(r["params"]), r["results"]) for k, r in sorted(candidate_results(records).items())]
    best = select_best(items, baseline_seed0=base["seed0"])
    rec = {"kind": "selection", "baseline_seed0": base["seed0"], "selected_key": best[0] if best else None,
           "selected_params": params_dict(best[1]) if best else None, "meta": _meta()}
    append_record(runs_path, rec)
    if best is None:
        text = ("\n## Final selection\n\nNo candidate meets every constraint (seed 0 > `{!r}`). Nothing is frozen; "
                "Gate B is not passed.\n".format(base["seed0"]))
    else:
        text = "\n## Final selection\n\nSelected `{}` {} (seed 0 > `{!r}`).\n\n{}{}".format(
            best[0], json.dumps(changed_vs_default(best[1]), sort_keys=True), base["seed0"], TABLE_HEAD,
            candidate_line(best[0], best[1], best[2]))
    append_log(log_path, text + "\nThe defaults are NOT changed by this command.\n")
    check_defaults()
    return rec


def run_holdout(key, log_path=LOG_PATH, runs_path=RUNS_PATH, evaluator=None, baseline_fn=None, guard=_guard):
    guard()
    ensure_files(log_path, runs_path)
    records = load_records(runs_path)
    if holdout_done(records, log_path):
        raise Refused("the hold-out has already run once; it cannot be repeated")
    selections = [r for r in records if r["kind"] == "selection"]
    if not selections or selections[-1]["selected_key"] is None:
        raise Refused("no selected parameter set: run 'select' first")
    if key != selections[-1]["selected_key"]:
        raise Refused("the hold-out accepts only the selected parameter set ({})".format(selections[-1]["selected_key"]))
    params = params_from_dict(selections[-1]["selected_params"])
    defaults = WS4_V1_PARAMS                    # historical comparison group: WS4 v1, NOT the current production defaults
    evaluator = evaluator or (lambda p: evaluate_candidate(p, purpose="holdout", seeds=HOLDOUT_SEEDS))
    baseline_fn = baseline_fn or (lambda: evaluate_baseline(HOLDOUT_SEEDS, purpose="holdout"))
    # Mark the hold-out as started BEFORE any evaluation, so an interrupted run cannot be repeated.
    append_log(log_path, "\n## HOLDOUT RUN (seeds 5-9): `{}`\n\n".format(key))
    res = evaluator(params)                       # group 1: the selected candidate, public + own bots
    res_defaults = evaluator(defaults)            # group 2: the historical WS4 v1 defaults, public + own bots
    base = baseline_fn()                          # group 3: the kit baseline, public bots
    append_record(runs_path, {"kind": "holdout", "key": key, "params": params_dict(params), "seeds": list(HOLDOUT_SEEDS),
                              "selection_mode": selections[-1].get("mode", "ranking"),
                              "results": res, "defaults_key": param_key(defaults),
                              "defaults_label": "historical WS4 v1 defaults", "defaults_results": res_defaults,
                              "baseline_scores": base, "meta": _meta()})
    append_log(log_path, (
        "Three comparison groups on seeds 5-9 (never used for selection):\n\n"
        "### Group 1: selected candidate `{key}` (public + own bots)\n\n{g1}\n"
        "### Group 2: historical WS4 v1 defaults `{dkey}` (public + own bots)\n\n{g2}\n"
        "### Group 3: kit baseline `example_seller.py` (public bots only)\n\n"
        "- Public mean (seeds 5-9): `{bmean!r}`\n- Per seed (exact): `{bseeds}`\n").format(
        key=key, g1=holdout_table(res), dkey=param_key(defaults), g2=holdout_table(res_defaults),
        bmean=statistics.mean(base.values()) if base else None, bseeds=json.dumps(base, sort_keys=True)))
    check_defaults()
    return res


def holdout_table(res):
    """A hold-out result as a small markdown table (seed-0 and eligibility do not apply on seeds 5-9)."""
    d = res["deadlocks"]
    per_seed = {s: v["score"] for s, v in res.get("public", {}).items()}
    return ("| public mean | own mean | public per seed | violations | public F3/non-F3 | own F3/non-F3 | errors |\n"
            "|---|---|---|---|---|---|---|\n| `{!r}` | `{!r}` | `{}` | {} | {}/{} | {}/{} | {} |\n").format(
        res["public_mean"], res["own_mean"], json.dumps(per_seed, sort_keys=True), res["violations"],
        d["public"]["f3"], d["public"]["non_f3"], d["own"]["f3"], d["own"]["non_f3"], res["errors"])


def list_candidates(runs_path=RUNS_PATH, out=None):
    """Dry run: print every stage's candidates and the counts. Reads the runs file if present; writes nothing."""
    out = sys.stdout if out is None else out
    check_defaults()
    records = load_records(runs_path)
    base = best_so_far(records)
    done = stage_results(records)
    total = 0
    out.write("WS7 dry run: no evaluation is executed.\n")
    out.write("selection seeds {}, hold-out seeds {} (hold-out: once, selected set only), n = {}\n".format(
        SELECTION_SEEDS, HOLDOUT_SEEDS, N))
    out.write("production defaults = frozen candidate B {}: {}\n".format(
        FROZEN_B_KEY, dataclasses.asdict(ts.DEFAULT_PARAMS) == FROZEN_B))
    out.write("historical WS4 v1 fixture (experiment base) {}: intact {}\n".format(
        WS4_V1_KEY, dataclasses.asdict(WS4_V1_PARAMS) == APPROVED_V1))
    out.write("current base: {} {}\n\n".format(param_key(base), json.dumps(changed_vs_default(base), sort_keys=True)))
    for stage in STAGES[:-1]:
        cands = candidates_for(stage, base)
        total += len(cands)
        status = " (done)" if stage in done else ""
        out.write("{}{}: {} candidates\n".format(stage, status, len(cands)))
        for overrides, params in cands:
            out.write("    {}  {}\n".format(param_key(params), json.dumps(overrides, sort_keys=True)))
    new = total - (len(STAGES) - 2)            # each later stage's base was already evaluated in the stage before
    out.write("\nrefine: up to {} candidates (neighbours of the two stages with the largest gain; decided after E6)\n"
              .format(REFINE_MAX))
    out.write("E1a-E6 grid entries: {}; new evaluations at most {} (each stage reuses its already-evaluated base)\n"
              .format(total, new))
    out.write("with refine: at most {} candidate evaluations; plus 1 baseline run and 1 hold-out run\n".format(
        new + REFINE_MAX))
    out.write("each evaluation: public + own bots x {} seeds x {} negotiations = {} negotiations\n".format(
        len(SELECTION_SEEDS), N, 2 * len(SELECTION_SEEDS) * N))
    cache = candidate_results(records)
    counts = {"grid_entries": total, "new_evaluations_max": new, "with_refine_max": new + REFINE_MAX}
    for stage in EXTRA_STAGES:
        cands = extra_candidates(stage)
        todo = [param_key(p) for _, p in cands if param_key(p) not in cache]
        status = " (done)" if stage in done else ""
        out.write("\n{}{}: {} fixed candidates on the historical WS4 v1 parameters (not in the carry-forward chain); "
                  "to evaluate: {}\n".format(stage, status, len(cands), len(todo)))
        for overrides, params in cands:
            key = param_key(params)
            note = "already recorded: reused, not re-evaluated" if key in cache else "to evaluate"
            if key in EXTRA_REUSED.get(stage, ()) and key not in cache:
                note = "MUST already be recorded (stage refuses otherwise)"
            out.write("    {}  {}  [{}]\n".format(key, json.dumps(overrides, sort_keys=True), note))
        counts[stage.lower() + "_candidates"] = len(cands)
        counts[stage.lower() + "_to_evaluate"] = len(todo)
    return counts


def main(argv=None):
    ap = argparse.ArgumentParser(description="WS7 staged parameter tuning (E1-E6, refine, select, hold-out).")
    ap.add_argument("--log", default=str(LOG_PATH))
    ap.add_argument("--runs", default=str(RUNS_PATH))
    sub = ap.add_subparsers(dest="command")
    sub.add_parser("list", help="dry run: list stages and candidates; evaluates nothing")
    st = sub.add_parser("stage", help="run one stage")
    st.add_argument("name", choices=STAGES + tuple(EXTRA_STAGES))
    sub.add_parser("run-all", help="run every remaining stage")
    se = sub.add_parser("select", help="final selection with the seed-0 threshold (ordinary ranking rule)")
    se.add_argument("--key", help="reviewer choice: OVERRIDE the ranking rule with this qualifying candidate")
    se.add_argument("--reason", help="required with --key: why the reviewer overrides the ranking rule")
    ho = sub.add_parser("holdout", help="once only: the selected set on seeds 5-9")
    ho.add_argument("--key", required=True)
    args = ap.parse_args(argv)
    try:
        if args.command == "list" or args.command is None:
            list_candidates(args.runs)
        elif args.command == "stage" and args.name in EXTRA_STAGES:
            run_extra_stage(args.name, args.log, args.runs)
        elif args.command == "stage":
            run_stage(args.name, args.log, args.runs)
        elif args.command == "run-all":
            run_all(args.log, args.runs)
        elif args.command == "select":
            if args.key is not None or args.reason is not None:
                rec = select_reviewer_choice(args.key, args.reason, args.log, args.runs)
            else:
                rec = select_final(args.log, args.runs)
            print(json.dumps(rec, indent=2, sort_keys=True))
        elif args.command == "holdout":
            run_holdout(args.key, args.log, args.runs)
        check_defaults()
    except Refused as exc:
        sys.stderr.write("REFUSED: {}\n".format(exc))
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
