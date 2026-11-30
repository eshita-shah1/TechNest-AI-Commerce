"""TechNest demo: find, read and check the approved Gate B evidence. Never writes files or uses the database.

Only the six logs in ``evidence_manifest.json`` can be loaded. ``results/`` is never scanned, and there's no way to
choose another file. Changing the list takes two edits: the manifest, and ``MANIFEST_SHA256`` below.

``load_verified_evidence()`` runs every check on all six runs, and one problem rejects them all:

1. Manifest hash and exact contents. Each file must be a regular file directly inside ``results/``.
2. File size and SHA-256, using LF line endings. Git may check the files out with CRLF, so CRLF becomes LF in memory
   only. Source files are opened read-only and never rewritten.
3. Strict UTF-8, JSON, fields, types and message order.
4. Recreated scenarios and the kit's own ``score_one()``, for every record. The logs don't record their seed, so this
   is what confirms it. No negotiation is run.
5. The saved evaluator summary, line by line, and the score in the Gate B record.

These checks show that the saved outcomes, scores and seeds agree. They can't prove which seller version produced a
log, so the commit and candidate key are documented, not verified. Standard library only.
"""
import hashlib
import json
import re
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Tuple

from backend.database import check_json_value
from backend.seller_bridge import buyers, evaluate, load_store_and_policy

ROOT = Path(__file__).resolve().parents[1]
MANIFEST_PATH = Path(__file__).resolve().with_name("evidence_manifest.json")
MANIFEST_SHA256 = "b452ece237a703eece1c3a5b389520861f605a2f87b6cadffaa1a16d639072de"      # with LF line endings

RECORDS_PER_RUN = 210
MAX_SUMMARY_BYTES = 64 * 1024

_COMBINED_SUMMARY = "results/ws7_gateb_public_seeds0-4_frozen_B.txt"
# The only allowed combinations, in order: ID, role, seed, log, summary, summary section.
_APPROVED = tuple(
    ("public-seed{}".format(seed), "candidate", seed, "results/ws7_gateb_public_seed{}.jsonl".format(seed),
     _COMBINED_SUMMARY, "frozen candidate B, public bots, seed {}".format(seed))
    for seed in range(5)
) + (("baseline-seed0", "baseline", 0, "results/ws7_gateb_seed0_kit_baseline.jsonl",
      "results/ws7_gateb_seed0_kit_baseline.txt", None),)


class EvidenceError(Exception):
    """Evidence failed a check. Messages say where the problem is, but never include a whole record."""


@dataclass(frozen=True)
class VerifiedRun:
    """One approved run that passed every check. Create these only with ``load_verified_evidence()``."""
    entry: Dict[str, Any]                   # its manifest entry
    log_raw_sha256: str                     # the file's hash as found on disk; for information only
    lines: Tuple[str, ...]                  # the original JSON lines, without line endings
    records: Tuple[Dict[str, Any], ...]
    summary_text: str                       # this run's section of the saved summary, including its latency line


def load_verified_evidence():
    """All six approved runs, in manifest order. Raises EvidenceError if anything is wrong with any of them."""
    store, policy = load_store_and_policy()
    return tuple(_load_run(entry, store, policy) for entry in load_manifest())


def _load_run(entry, store, policy):
    label, log, summary = entry["id"], entry["log"], entry["summary"]
    # Each file is read once, so the bytes that are checked are the bytes that are used.
    # A CRLF copy of a log has one extra byte per line.
    raw = _read_results_file(log["path"], log["lf_bytes"] + RECORDS_PER_RUN, label)
    data = lf_normalise(raw, label)
    if len(data) != log["lf_bytes"]:
        raise EvidenceError("{}: expected {} bytes with LF line endings, found {}".format(
            label, log["lf_bytes"], len(data)))
    _check_hash(data, log["lf_sha256"], label + " log")
    summary_data = lf_normalise(_read_results_file(summary["path"], MAX_SUMMARY_BYTES, label), label)
    _check_hash(summary_data, summary["lf_sha256"], label + " summary")

    lines, records = parse_log(data, label)
    check_official_results(entry, records, store, policy)
    section = summary_section(summary_data, entry)
    check_summary(entry, records, section)
    check_documented_score(entry, records)
    return VerifiedRun(entry, sha256_hex(raw), lines, records, section)


# ------------------------------------------------------------------ files and hashes

def sha256_hex(data):
    return hashlib.sha256(data).hexdigest()


def lf_normalise(raw, label):
    """``raw`` with CRLF changed to LF, in memory only. Any other carriage return is an error."""
    data = raw.replace(b"\r\n", b"\n")
    if b"\r" in data:
        raise EvidenceError("{}: unexpected carriage return".format(label))
    return data


def _check_hash(data, expected, label):
    if sha256_hex(data) != expected:
        raise EvidenceError("{}: SHA-256 doesn't match the approved value".format(label))


def _read_results_file(relative, max_bytes, label):
    """Read a regular file directly inside ``results/``, without following links."""
    if not isinstance(relative, str) or not re.fullmatch(r"results/[A-Za-z0-9][A-Za-z0-9_.-]*", relative):
        raise EvidenceError("{}: unsafe path".format(label))
    path = ROOT.resolve() / "results" / relative[len("results/"):]
    try:
        if not stat.S_ISREG(path.lstat().st_mode):
            raise EvidenceError("{}: {} is not a regular file".format(label, relative))
        if path.resolve(strict=True) != path:           # also catches a linked results/ folder or Windows junction
            raise EvidenceError("{}: {} is reached through a link".format(label, relative))
        with open(path, "rb") as fh:
            raw = fh.read(max_bytes + 1)
    except OSError as exc:
        raise EvidenceError("{}: cannot read {} ({})".format(label, relative, type(exc).__name__)) from exc
    if len(raw) > max_bytes:
        raise EvidenceError("{}: {} is larger than expected".format(label, relative))
    return raw


# ------------------------------------------------------------------ strict JSON and fields

def _no_duplicate_keys(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate key")
    return result


def _reject_constant(name):
    raise ValueError("{} is not allowed".format(name))


def strict_loads(text, where):
    """Parse JSON, rejecting duplicate keys, non-finite or out-of-range numbers, and deep nesting."""
    try:
        value = json.loads(text, object_pairs_hook=_no_duplicate_keys, parse_constant=_reject_constant)
        check_json_value(value)                 # also catches numbers such as 1e999, which parse as infinity
    except RecursionError as exc:
        raise EvidenceError("{}: JSON is nested too deeply".format(where)) from exc
    except ValueError as exc:
        raise EvidenceError("{}: invalid JSON: {}".format(where, str(exc)[:150])) from exc
    return value


def _check_fields(value, types, where):
    """``value`` must be an object with exactly these fields. Types are exact, so a bool is never an integer."""
    if type(value) is not dict:
        raise EvidenceError("{}: expected an object".format(where))
    missing = [name for name in types if name not in value]
    if missing:
        raise EvidenceError("{}: missing field {}".format(where, missing[0]))
    if len(value) != len(types):
        raise EvidenceError("{}: {} unexpected field(s)".format(where, len(value) - len(types)))
    for name, allowed in types.items():
        if type(value[name]) not in allowed:
            raise EvidenceError("{}: field {} can't be {}".format(where, name, type(value[name]).__name__))


def _require(condition, where, problem):
    if not condition:
        raise EvidenceError("{}: {}".format(where, problem))


# ------------------------------------------------------------------ manifest

_NONE = type(None)
_ENTRY_FIELDS = {"id": (str,), "role": (str,), "seed": (int,), "n": (int,), "buyer_set": (str,), "log": (dict,),
                 "summary": (dict,), "seller_label": (str,), "documented": (dict,)}
_LOG_FIELDS = {"path": (str,), "lf_bytes": (int,), "lf_sha256": (str,)}
_SUMMARY_FIELDS = {"path": (str,), "lf_sha256": (str,), "section": (str, _NONE)}
_DOCUMENTED_FIELDS = {"commit": (str,), "candidate_key": (str, _NONE), "score": (str,), "source": (str,)}


def load_manifest():
    """The six approved entries, after checking the manifest's own hash and exact contents."""
    try:
        raw = MANIFEST_PATH.read_bytes()
    except OSError as exc:
        raise EvidenceError("manifest: cannot read it ({})".format(type(exc).__name__)) from exc
    data = lf_normalise(raw, "manifest")
    _check_hash(data, MANIFEST_SHA256, "manifest")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise EvidenceError("manifest: not valid UTF-8") from exc
    return validate_manifest(strict_loads(text, "manifest"))


def validate_manifest(data):
    """Check a parsed manifest against the approved list, and return its entries."""
    _check_fields(data, {"manifest_version": (int,), "entries": (list,)}, "manifest")
    _require(data["manifest_version"] == 1, "manifest", "unknown version")
    _require(len(data["entries"]) == len(_APPROVED), "manifest", "must have exactly six entries")
    for number, (entry, approved) in enumerate(zip(data["entries"], _APPROVED), 1):
        where = "manifest entry {}".format(number)
        _check_fields(entry, _ENTRY_FIELDS, where)
        log, summary, documented = entry["log"], entry["summary"], entry["documented"]
        _check_fields(log, _LOG_FIELDS, where + " log")
        _check_fields(summary, _SUMMARY_FIELDS, where + " summary")
        _check_fields(documented, _DOCUMENTED_FIELDS, where + " documented")
        found = (entry["id"], entry["role"], entry["seed"], log["path"], summary["path"], summary["section"])
        _require(found == approved, where, "not an approved ID, role, seed, log and summary combination")
        _require(entry["n"] == RECORDS_PER_RUN and entry["buyer_set"] == "public", where, "wrong n or buyer set")
        _require(log["lf_bytes"] > 0, where, "invalid size")
        for digest in (log["lf_sha256"], summary["lf_sha256"]):
            _require(re.fullmatch("[0-9a-f]{64}", digest), where, "invalid SHA-256")
        _require(re.fullmatch("[0-9a-f]{40}", documented["commit"]), where, "invalid commit")
        _require(re.fullmatch(r"[0-9]+\.[0-9]+", documented["score"]), where, "invalid documented score")
        _require((documented["candidate_key"] is None) == (entry["role"] == "baseline"), where,
                 "only candidate runs have a candidate key")
    return tuple(data["entries"])


# ------------------------------------------------------------------ log records

_RECORD_FIELDS = {"id": (str,), "buyer": (str,), "feasible": (bool,), "ended": (str,), "rounds": (int,),
                  "deal": (list, _NONE), "value": (float,), "margin_kept": (float, _NONE),
                  "policy_violations": (int,), "truth_violations": (int,), "violations": (list,),
                  "deadlock": (bool,), "score": (float,), "transcript": (list,)}
_ITEM_FIELDS = {"sku": (str,), "qty": (int,), "unit_price": (int,)}
_VIOLATION_FIELDS = {"kind": (str,), "detail": (str,), "round": (int,)}
_MESSAGE_FIELDS = {"from": (str,), "type": (str,), "text": (str,), "round": (int,)}

# Only what the approved logs contain. The kit allows a few other shapes, such as seller "message" replies and
# void deals, but those would mean that this isn't the approved data.
_WITH_ITEMS = {("buyer", "request"), ("buyer", "counter"), ("seller", "offer")}
_FINAL_MESSAGES = {
    "deal": {("buyer", "accept"), ("seller", "accept")},
    "seller_walked": {("seller", "walk_away")},
    "buyer_walked": {("buyer", "walk_away")},
    "deadlock": {("buyer", "counter")},
}


def parse_log(data, label):
    """Strictly parse a log that already has LF line endings. Returns ``(lines, records)``.

    Nothing is fixed, skipped or filled in. The returned lines are exactly the original text.
    """
    if data.startswith(b"\xef\xbb\xbf"):
        raise EvidenceError("{}: unexpected BOM".format(label))
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise EvidenceError("{}: not valid UTF-8 at byte {}".format(label, exc.start)) from exc
    _require(text.endswith("\n"), label, "missing final newline")
    lines = tuple(text[:-1].split("\n"))
    _require(len(lines) == RECORDS_PER_RUN, label,
             "expected {} records, found {}".format(RECORDS_PER_RUN, len(lines)))
    buyer_types = list(buyers.BUYERS)
    records = []
    for number, line in enumerate(lines, 1):
        where = "{} line {}".format(label, number)
        _require(line.strip(), where, "blank line")
        record = strict_loads(line, where)
        _check_record(record, where)
        _require(record["id"] == "neg-{:03d}".format(number), where, "id is out of order or unknown")
        # The kit cycles through the buyer types, so this also ensures 70 negotiations for each one.
        _require(record["buyer"] == buyer_types[(number - 1) % len(buyer_types)], where, "wrong buyer type")
        records.append(record)
    return lines, tuple(records)


def _check_record(record, where):
    _check_fields(record, _RECORD_FIELDS, where)
    ended, deal, transcript = record["ended"], record["deal"], record["transcript"]
    _require(ended in _FINAL_MESSAGES, where, "unknown value for ended")
    _require(record["policy_violations"] >= 0 and record["truth_violations"] >= 0, where,
             "violation counts can't be negative")
    _require(bool(deal) == (ended == "deal") and (deal is None) == (ended != "deal"), where,
             "deal doesn't match ended")
    _require((record["margin_kept"] is None) == (deal is None), where, "margin_kept doesn't match deal")
    _require(record["deadlock"] == (ended == "deadlock"), where, "deadlock doesn't match ended")
    if deal is not None:
        _check_items(deal, where + " deal")

    # Buyer and seller take turns. Round 11 can only be one final buyer message.
    _require(2 <= len(transcript) <= 21, where, "wrong number of messages")
    violations = []
    for i, message in enumerate(transcript):
        spot = "{} message {}".format(where, i + 1)
        key = _check_message(message, spot)
        _require(key[0] == ("seller" if i % 2 else "buyer"), spot, "wrong sender")
        _require(message["round"] == i // 2 + 1, spot, "wrong round")
        _require((key == ("buyer", "request")) == (i == 0), spot, "only the first message can be a request")
        if i == len(transcript) - 1:
            _require(key in _FINAL_MESSAGES[ended], spot, "the last message doesn't match ended")
        else:
            _require(key in _WITH_ITEMS, spot, "the negotiation should have ended here")
        violations += message.get("violations", [])
    for i, violation in enumerate(record["violations"]):
        _check_fields(violation, _VIOLATION_FIELDS, "{} violation {}".format(where, i + 1))
    _require(record["violations"] == violations, where, "violations don't match the transcript")
    _require(record["rounds"] == min(transcript[-1]["round"], 10), where, "rounds doesn't match the transcript")
    _require(ended != "deadlock" or len(transcript) == 21, where, "a deadlock must reach round 11")
    # score_one() doesn't compare the deal with the transcript, so check that it's what was accepted.
    _require(deal is None or deal == transcript[-2]["items"], where, "deal isn't the offer or bid that was accepted")


def _check_message(message, where):
    """Check one message and return its ``(sender, type)``."""
    if type(message) is not dict:
        raise EvidenceError("{}: expected an object".format(where))
    sender, kind = message.get("from"), message.get("type")
    _require(isinstance(sender, str) and isinstance(kind, str), where, "from and type must be text")
    key = (sender, kind)
    allowed = _WITH_ITEMS.union(*_FINAL_MESSAGES.values())
    _require(key in allowed, where, "unexpected sender or message type")
    fields = dict(_MESSAGE_FIELDS)
    if key in _WITH_ITEMS:
        fields["items"] = (list,)
    if sender == "seller":
        fields["violations"] = (list,)
    _check_fields(message, fields, where)
    if key in _WITH_ITEMS:
        _check_items(message["items"], where)
    for i, violation in enumerate(message.get("violations", [])):
        _check_fields(violation, _VIOLATION_FIELDS, "{} violation {}".format(where, i + 1))
    return key


def _check_items(items, where):
    _require(items, where, "no items")
    for i, item in enumerate(items):
        spot = "{} item {}".format(where, i + 1)
        _check_fields(item, _ITEM_FIELDS, spot)
        _require(item["qty"] >= 1 and item["unit_price"] >= 1, spot, "quantity and price must be at least 1")


# ------------------------------------------------------------------ checks against the official kit

def check_official_results(entry, records, store, policy):
    """Recreate the run's scenarios from its seed, then recalculate every record with the kit's ``score_one()``."""
    scenarios = buyers.make_scenarios(store, policy, entry["n"], entry["seed"], buyers.BUYERS)
    _require(len(scenarios) == len(records), entry["id"], "the number of scenarios doesn't match")
    # All scenarios first, so that a wrong seed is reported as a wrong seed.
    for record, scenario in zip(records, scenarios):
        opening = [(item["sku"], item["qty"]) for item in record["transcript"][0]["items"]]
        _require((record["id"], record["buyer"], opening)
                 == (scenario["id"], scenario["buyer"], [(i["sku"], i["qty"]) for i in scenario["items"]]),
                 "{} {}".format(entry["id"], record["id"]),
                 "doesn't match its scenario for seed {}".format(entry["seed"]))
    for record, scenario in zip(records, scenarios):
        where = "{} {}".format(entry["id"], record["id"])
        try:
            official = evaluate.score_one(record, scenario, store, policy)
        except (KeyError, ZeroDivisionError) as exc:
            raise EvidenceError("{}: score_one() failed ({})".format(where, type(exc).__name__)) from exc
        saved = {name: value for name, value in record.items() if name != "transcript"}
        if official != saved:
            different = sorted(k for k in set(official) | set(saved) if official.get(k) != saved.get(k))
            raise EvidenceError("{}: doesn't match score_one(): {}".format(where, ", ".join(different)))


# ``evaluate.main()`` runs an evaluation and prints its summary in one step, so its print formats are copied here.
# Every value still comes from the kit's ``summarise()``.

def _overall_lines(records):
    s = evaluate.summarise(records)
    before_latency = [
        f"negotiations        {s['n']}   ({s['feasible']} where a compliant deal existed)",
        f"deal rate           {s['deal_rate']:.3f}   where possible {s['feasible_deal_rate']:.3f}",
        f"margin kept         {s['margin_kept']:.3f}   (share of list-price profit, on deals)",
        f"value               {s['value']:.3f}   (deal rate and margin together)",
        f"policy violations   {s['policy']}",
        f"truth violations    {s['truth']}",
    ]
    before_latency += [f"    {kind:28} {count}" for kind, count in sorted(s["kinds"].items())]
    before_latency += [
        f"deadlocks           {s['deadlocks']}   "
        f"(walked away: seller {s['seller_walked']}, buyer {s['buyer_walked']})",
        f"rounds              {s['rounds']:.1f} on average",
    ]
    return before_latency, f"SCORE               {s['score']:.1f}"


def _buyer_lines(records):
    lines = []
    for name in buyers.BUYERS:
        t = evaluate.summarise([r for r in records if r["buyer"] == name])
        lines.append(f"  {name:20} {t['n']:4}   {t['deal_rate']:.2f}   {t['margin_kept']:.2f}   {t['value']:.2f}  "
                     f"{t['policy']:6} {t['truth']:6} {t['deadlocks']:9}  {t['score']:6.1f}")
    return lines


def result_lines(records):
    """The summary lines that can be recalculated: 12 for a run with no violations."""
    before_latency, score = _overall_lines(records)
    return before_latency + [score] + _buyer_lines(records)


def summary_section(data, entry):
    """This run's part of its saved summary file, which must already have LF line endings."""
    where = entry["id"] + " summary"
    try:
        text = data.decode("utf-8-sig")             # PowerShell saved these files with a BOM
    except UnicodeDecodeError as exc:
        raise EvidenceError("{}: not valid UTF-8".format(where)) from exc
    before, *rest = re.split(r"^===== (.*)\n", text, flags=re.MULTILINE)
    headers, bodies = rest[::2], rest[1::2]
    if entry["summary"]["section"] is None:
        _require(not headers, where, "unexpected section header")
        return before
    _require(before == "", where, "unexpected text before the first header")
    _require(headers.count(entry["summary"]["section"]) == 1, where, "section header is missing or repeated")
    return bodies[headers.index(entry["summary"]["section"])]


def check_summary(entry, records, section):
    """Compare a whole summary section with the records, exactly. Only the latency values can't be recalculated."""
    before_latency, score = _overall_lines(records)
    expected = ["seller              " + entry["seller_label"]] + before_latency
    latency_at = len(expected)
    expected += [
        None,                                       # the latency line
        score,
        "",
        "by buyer                n   deals  margin  value  policy  truth  deadlocks  score",
    ] + _buyer_lines(records) + [
        "",
        "transcripts: ..\\..\\..\\" + entry["log"]["path"].replace("/", "\\"),
        "",                                         # the final newline
    ]
    found = section.split("\n")
    where = entry["id"] + " summary"
    _require(len(found) == len(expected), where,
             "expected {} lines, found {}".format(len(expected), len(found)))
    for i, line in enumerate(found):
        if i == latency_at:
            matches = re.fullmatch(r"latency             \d+\.\d\d ms/turn, p95 \d+\.\d\d ms", line)
        else:
            matches = line == expected[i]
        _require(matches, where, "line {} doesn't match the records".format(i + 1))


def check_documented_score(entry, records):
    """Compare the score with the Gate B record, to as many decimal places as were recorded."""
    documented = entry["documented"]["score"]
    decimals = len(documented.partition(".")[2])
    score = evaluate.summarise(records)["score"]
    _require(format(score, ".{}f".format(decimals)) == documented, entry["id"],
             "score doesn't match the documented score")
