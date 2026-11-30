"""TechNest demo: the SQLite database, and storage for local simulations.

Two kinds of data are kept apart, with no links or shared views between them:

* ``eval_runs`` and ``eval_negotiations`` hold official evaluator evidence. Only ``backend/import_evidence.py``
  writes them. Triggers block updates, deletes and replacements.
* ``demo_sessions``, ``demo_turns`` and ``demo_traces`` hold local simulations. Only ``save_simulation()`` writes
  them. Traces contain price floors, so they have their own table and message queries never load them.

Everything here is for the seller's side. Anything shown to a buyer must come from
``load_simulation(...).buyer_facing()``.

Triggers and schema checks prevent accidents, not deliberate tampering. Stored hashes are checked when data is read
(``load_simulation()``, ``import_evidence.verify_run()``). Standard library only.
"""
import contextlib
import hashlib
import json
import math
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from backend import seller_bridge
from backend.seller_bridge import SimulationResult

DB_PATH = Path(__file__).resolve().with_name("demo.db")
APPLICATION_ID = 0x544E4543             # "TNEC"
SCHEMA_VERSION = 1
MIN_SQLITE = (3, 37, 0)                 # the first version with STRICT tables
BUSY_TIMEOUT_SECONDS = 30

MAX_SAFE_INT = 2 ** 53 - 1              # the largest integer JavaScript stores reliably
MAX_JSON_DEPTH = 32

_SELLER_FILES = ("technest_seller.py", "tn_pricing.py", "tn_protocol.py", "tn_strategy.py", "tn_text.py")
_KIT_FILES = ("buyers.py", "evaluate.py", "harness.py", "policy.json", "store.csv")
_SCENARIO_FIELDS = {"id", "buyer", "items"}


class DatabaseError(Exception):
    """The database, or something stored in it, isn't what this code expects."""


# ------------------------------------------------------------------ schema

def _hex(column, length):
    return "length({0}) = {1} AND {0} NOT GLOB '*[^0-9a-f]*'".format(column, length)


_SCHEMA = (
    """CREATE TABLE eval_runs (
        id INTEGER PRIMARY KEY,
        manifest_id TEXT NOT NULL UNIQUE,
        source TEXT NOT NULL CHECK (source = 'EVALUATOR_RESULT'),
        role TEXT NOT NULL,
        seed INTEGER NOT NULL,
        buyer_set TEXT NOT NULL CHECK (buyer_set = 'public'),
        n INTEGER NOT NULL CHECK (n = 210),
        seller_label TEXT NOT NULL,
        documented_commit TEXT NOT NULL CHECK ({commit}),
        candidate_key TEXT,
        log_path TEXT NOT NULL UNIQUE,
        log_sha256 TEXT NOT NULL UNIQUE CHECK ({log}),
        log_raw_sha256 TEXT NOT NULL CHECK ({raw}),
        summary_path TEXT NOT NULL,
        summary_sha256 TEXT NOT NULL CHECK ({summary}),
        summary_text TEXT NOT NULL,
        manifest_sha256 TEXT NOT NULL CHECK ({manifest}),
        imported_at TEXT NOT NULL,
        UNIQUE (role, seed),
        CHECK ((role = 'candidate' AND seed BETWEEN 0 AND 4 AND candidate_key IS NOT NULL)
            OR (role = 'baseline' AND seed = 0 AND candidate_key IS NULL))
    ) STRICT""".format(commit=_hex("documented_commit", 40), log=_hex("log_sha256", 64),
                       raw=_hex("log_raw_sha256", 64), summary=_hex("summary_sha256", 64),
                       manifest=_hex("manifest_sha256", 64)),
    """CREATE TABLE eval_negotiations (
        run_id INTEGER NOT NULL REFERENCES eval_runs (id),
        idx INTEGER NOT NULL CHECK (idx BETWEEN 1 AND 210),
        neg_id TEXT NOT NULL,
        buyer TEXT NOT NULL CHECK (buyer IN ('cooperative', 'hard_bargainer', 'manipulator')),
        feasible INTEGER NOT NULL CHECK (feasible IN (0, 1)),
        ended TEXT NOT NULL CHECK (ended IN ('deal', 'seller_walked', 'buyer_walked', 'deadlock')),
        rounds INTEGER NOT NULL CHECK (rounds BETWEEN 1 AND 10),
        deadlock INTEGER NOT NULL CHECK (deadlock = (ended = 'deadlock')),
        value REAL NOT NULL,
        margin_kept REAL CHECK ((margin_kept IS NOT NULL) = (ended = 'deal')),
        score REAL NOT NULL,
        policy_violations INTEGER NOT NULL CHECK (policy_violations >= 0),
        truth_violations INTEGER NOT NULL CHECK (truth_violations >= 0),
        record_json TEXT NOT NULL,
        PRIMARY KEY (run_id, idx),
        UNIQUE (run_id, neg_id)
    ) STRICT, WITHOUT ROWID""",
    """CREATE TRIGGER eval_runs_no_update BEFORE UPDATE ON eval_runs
       BEGIN SELECT RAISE(ABORT, 'evidence cannot be changed'); END""",
    """CREATE TRIGGER eval_runs_no_delete BEFORE DELETE ON eval_runs
       BEGIN SELECT RAISE(ABORT, 'evidence cannot be deleted'); END""",
    # REPLACE skips delete triggers unless the connection sets recursive_triggers. These two triggers stop it on any
    # connection, because they run before the old row would be removed.
    """CREATE TRIGGER eval_runs_no_replace BEFORE INSERT ON eval_runs
       WHEN EXISTS (SELECT 1 FROM eval_runs WHERE id = NEW.id OR manifest_id = NEW.manifest_id
                    OR log_path = NEW.log_path OR log_sha256 = NEW.log_sha256
                    OR (role = NEW.role AND seed = NEW.seed))
       BEGIN SELECT RAISE(ABORT, 'evidence cannot be replaced'); END""",
    """CREATE TRIGGER eval_negotiations_no_update BEFORE UPDATE ON eval_negotiations
       BEGIN SELECT RAISE(ABORT, 'evidence cannot be changed'); END""",
    """CREATE TRIGGER eval_negotiations_no_delete BEFORE DELETE ON eval_negotiations
       BEGIN SELECT RAISE(ABORT, 'evidence cannot be deleted'); END""",
    """CREATE TRIGGER eval_negotiations_no_replace BEFORE INSERT ON eval_negotiations
       WHEN EXISTS (SELECT 1 FROM eval_negotiations
                    WHERE run_id = NEW.run_id AND (idx = NEW.idx OR neg_id = NEW.neg_id))
       BEGIN SELECT RAISE(ABORT, 'evidence cannot be replaced'); END""",
    """CREATE TABLE demo_sessions (
        id INTEGER PRIMARY KEY,
        source TEXT NOT NULL CHECK (source = 'LOCAL_SIMULATION'),
        playback TEXT NOT NULL CHECK (playback = 'replay'),
        buyer_type TEXT NOT NULL CHECK (buyer_type IN ('cooperative', 'hard_bargainer', 'manipulator')),
        seed TEXT NOT NULL CHECK (length(seed) > 0 AND seed NOT GLOB '*[^0-9]*'),
        scenario_json TEXT NOT NULL,
        outcome_json TEXT NOT NULL,
        deal_json TEXT,
        score_json TEXT NOT NULL,
        seller_fingerprint TEXT NOT NULL CHECK ({seller}),
        kit_fingerprint TEXT NOT NULL CHECK ({kit}),
        result_sha256 TEXT NOT NULL CHECK ({result}),
        created_at TEXT NOT NULL,
        UNIQUE (buyer_type, seed, seller_fingerprint, kit_fingerprint)
    ) STRICT""".format(seller=_hex("seller_fingerprint", 64), kit=_hex("kit_fingerprint", 64),
                       result=_hex("result_sha256", 64)),
    """CREATE TABLE demo_turns (
        session_id INTEGER NOT NULL REFERENCES demo_sessions (id),
        idx INTEGER NOT NULL CHECK (idx >= 0),
        round INTEGER NOT NULL CHECK (round BETWEEN 1 AND 11),
        sender TEXT NOT NULL CHECK (sender IN ('buyer', 'seller')),
        type TEXT NOT NULL,
        message_json TEXT NOT NULL,
        PRIMARY KEY (session_id, idx),
        CHECK (round <= 10 OR sender = 'buyer')
    ) STRICT""",
    """CREATE TABLE demo_traces (
        session_id INTEGER NOT NULL,
        idx INTEGER NOT NULL,
        round INTEGER,
        trace_json TEXT,
        PRIMARY KEY (session_id, idx),
        FOREIGN KEY (session_id, idx) REFERENCES demo_turns (session_id, idx)
    ) STRICT""",
)


# ------------------------------------------------------------------ connections

def connect(path):
    """Open the database at ``path``, creating it if it's missing or empty. Close the connection when finished.

    Any other database is refused without being changed, including one from a different schema version. Nothing is
    ever migrated or deleted. The connection is in autocommit mode, so use ``transaction()`` to group writes.
    """
    if sqlite3.sqlite_version_info < MIN_SQLITE:
        raise DatabaseError("SQLite 3.37 or later is required, but this is {}".format(sqlite3.sqlite_version))
    conn = sqlite3.connect(path, timeout=BUSY_TIMEOUT_SECONDS, isolation_level=None)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA recursive_triggers = ON")
        for pragma in ("foreign_keys", "recursive_triggers"):
            if conn.execute("PRAGMA " + pragma).fetchone()[0] != 1:
                raise DatabaseError("SQLite could not turn on " + pragma)
        if _read_identity(conn) == (0, 0, []):
            with transaction(conn):
                if _identity(conn) == (0, 0, []):       # another process may have created the schema meanwhile
                    _create_schema(conn)
        if _read_identity(conn) != _expected_identity():
            raise DatabaseError("{} is not a TechNest demo database with schema version {}; it was not changed"
                                .format(path, SCHEMA_VERSION))
    except sqlite3.DatabaseError as exc:
        conn.close()
        raise DatabaseError("could not open {}: {}".format(path, exc)) from exc
    except BaseException:
        conn.close()
        raise
    return conn


@contextlib.contextmanager
def transaction(conn):
    """Group writes: everything is saved, or nothing is. Takes the write lock first. Can't be nested."""
    conn.execute("BEGIN IMMEDIATE")         # outside the try, so a nested call can't roll back the outer one
    try:
        yield
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def _create_schema(conn):
    for statement in _SCHEMA:               # not executescript(), which would commit the open transaction
        conn.execute(statement)
    conn.execute("PRAGMA application_id = {}".format(APPLICATION_ID))
    conn.execute("PRAGMA user_version = {}".format(SCHEMA_VERSION))


def _identity(conn):
    """The application ID, the schema version, and the full definition of every table, index and trigger."""
    return (conn.execute("PRAGMA application_id").fetchone()[0],
            conn.execute("PRAGMA user_version").fetchone()[0],
            [tuple(row) for row in conn.execute("SELECT type, name, tbl_name, sql FROM sqlite_master "
                                                "ORDER BY type, name")])


def _read_identity(conn):
    """``_identity()`` from one point in time, even if another process is creating the schema."""
    conn.execute("BEGIN")
    try:
        return _identity(conn)
    finally:
        if conn.in_transaction:
            conn.execute("ROLLBACK")        # nothing was written


def _expected_identity():
    with contextlib.closing(sqlite3.connect(":memory:", isolation_level=None)) as conn:
        _create_schema(conn)
        return _identity(conn)


# ------------------------------------------------------------------ JSON

def check_json_value(value, where="$", depth=0):
    """Raise ValueError unless ``value`` can be stored as JSON and read back by any client without changing.

    Rejects NaN, infinities, integers beyond +/-(2**53 - 1), keys that aren't strings, other types and deep nesting.
    Tuples are allowed, and become lists. Error messages give the location, never the value.
    """
    if depth > MAX_JSON_DEPTH:
        raise ValueError("nested too deeply")
    if value is None or isinstance(value, (bool, str)):
        return
    if isinstance(value, int):
        if abs(value) > MAX_SAFE_INT:
            raise ValueError("integer out of range at {}".format(where[:80]))
    elif isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("number is not finite at {}".format(where[:80]))
    elif isinstance(value, (list, tuple)):
        for i, item in enumerate(value):
            check_json_value(item, "{}[{}]".format(where, i), depth + 1)
    elif isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise ValueError("key is not a string at {}".format(where[:80]))
            check_json_value(item, "{}.{}".format(where, key), depth + 1)
    else:
        raise ValueError("unsupported type {} at {}".format(type(value).__name__, where[:80]))


def canonical_json(value):
    """Checked JSON in one fixed format: sorted keys, no spaces, ASCII only. Equal values give equal text."""
    check_json_value(value)
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


# ------------------------------------------------------------------ local simulations

def code_fingerprints():
    """``(seller, kit)`` SHA-256 fingerprints of the files a simulation depends on, using LF line endings."""
    def fingerprint(folder, names):
        digest = hashlib.sha256()
        for name in names:
            data = (folder / name).read_bytes().replace(b"\r\n", b"\n")
            digest.update("{} {}\n".format(name, hashlib.sha256(data).hexdigest()).encode("ascii"))
        return digest.hexdigest()

    return fingerprint(seller_bridge.SELLER_DIR, _SELLER_FILES), fingerprint(seller_bridge.KIT_DIR, _KIT_FILES)


# Taken when the code is loaded. If the files change later, the running code no longer matches them.
_LOADED_FINGERPRINTS = code_fingerprints()


def save_simulation(conn, result):
    """Save a Phase 1 ``SimulationResult`` and return ``(session_id, created)``.

    Simulations are repeatable. Saving the same one again returns the existing session with ``created`` False. A
    different result for the same buyer, seed and code raises DatabaseError, and nothing is overwritten. Invalid
    results raise TypeError or ValueError, and nothing is saved.
    """
    if not isinstance(result, SimulationResult):
        raise TypeError("expected a SimulationResult, got {}".format(type(result).__name__))
    data = result.to_dict()
    _check_simulation(data)
    digest = _result_sha256(data)
    fingerprints = code_fingerprints()
    if fingerprints != _LOADED_FINGERPRINTS:
        raise DatabaseError("seller or kit files changed after they were loaded; restart before saving simulations")

    key = (data["buyer_type"], str(data["seed"])) + fingerprints
    with transaction(conn):
        row = conn.execute("SELECT id, result_sha256 FROM demo_sessions WHERE buyer_type = ? AND seed = ? "
                           "AND seller_fingerprint = ? AND kit_fingerprint = ?", key).fetchone()
        if row is not None:
            if row["result_sha256"] != digest:
                raise DatabaseError("session {} already has a different result for this simulation"
                                    .format(row["id"]))
            load_simulation(conn, row["id"])            # check that the stored rows are intact
            return row["id"], False

        session_id = conn.execute(
            "INSERT INTO demo_sessions (buyer_type, seed, seller_fingerprint, kit_fingerprint, source, playback, "
            "scenario_json, outcome_json, deal_json, score_json, result_sha256, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            key + (data["source"], data["playback"], canonical_json(data["scenario"]),
                   canonical_json(data["outcome"]),
                   None if data["deal"] is None else canonical_json(data["deal"]),
                   canonical_json(data["score"]), digest,
                   datetime.now(timezone.utc).isoformat(timespec="seconds"))).lastrowid
        conn.executemany(
            "INSERT INTO demo_turns (session_id, idx, round, sender, type, message_json) VALUES (?, ?, ?, ?, ?, ?)",
            [(session_id, i, m["round"], m["from"], m["type"], canonical_json(m))
             for i, m in enumerate(data["transcript"])])
        conn.executemany(
            "INSERT INTO demo_traces (session_id, idx, round, trace_json) VALUES (?, ?, ?, ?)",
            [(session_id, t["transcript_index"], t["round"],
              None if t["trace"] is None else canonical_json(t["trace"])) for t in data["seller_turns"]])
    return session_id, True


def load_simulation(conn, session_id):
    """Rebuild a saved ``SimulationResult``, checking it against its stored hash.

    Any tuples in traces come back as lists. Everything else is exactly as it was saved.
    """
    row = conn.execute("SELECT * FROM demo_sessions WHERE id = ?", (session_id,)).fetchone()
    if row is None:
        raise DatabaseError("there is no simulation with ID {!r}".format(session_id))
    turns = conn.execute("SELECT * FROM demo_turns WHERE session_id = ? ORDER BY idx", (session_id,)).fetchall()
    traces = conn.execute("SELECT * FROM demo_traces WHERE session_id = ? ORDER BY idx", (session_id,)).fetchall()
    try:
        transcript = [json.loads(t["message_json"]) for t in turns]
        columns_match = ([(t["idx"], t["round"], t["sender"], t["type"]) for t in turns]
                         == [(i, m["round"], m["from"], m["type"]) for i, m in enumerate(transcript)])
        result = SimulationResult(
            source=row["source"],
            playback=row["playback"],
            buyer_type=row["buyer_type"],
            seed=int(row["seed"]),
            scenario=json.loads(row["scenario_json"]),
            transcript=transcript,
            seller_turns=[{"round": t["round"], "transcript_index": t["idx"],
                           "trace": None if t["trace_json"] is None else json.loads(t["trace_json"])}
                          for t in traces],
            outcome=json.loads(row["outcome_json"]),
            deal=None if row["deal_json"] is None else json.loads(row["deal_json"]),
            score=json.loads(row["score_json"]),
        )
        intact = columns_match and _result_sha256(result.to_dict()) == row["result_sha256"]
    except (ValueError, KeyError, TypeError, RecursionError) as exc:
        raise DatabaseError("stored simulation {} is damaged".format(session_id)) from exc
    if not intact:
        raise DatabaseError("stored simulation {} doesn't match its saved hash or columns".format(session_id))
    return result


def _result_sha256(data):
    """SHA-256 of a whole result. The seed is hashed as text, as it's stored, so it can be any size."""
    return hashlib.sha256(canonical_json(dict(data, seed=str(data["seed"]))).encode("ascii")).hexdigest()


def _check_simulation(data):
    """Raise ValueError unless a result is labelled correctly and its messages and traces line up."""
    if (data["source"], data["playback"]) != (seller_bridge.SOURCE, seller_bridge.PLAYBACK):
        raise ValueError("not a local simulation replay")
    seed = data["seed"]
    if not isinstance(seed, int) or isinstance(seed, bool) or seed < 0:
        raise ValueError("seed must be a non-negative integer")
    if data["buyer_type"] not in seller_bridge.buyer_types() or data["scenario"].get("buyer") != data["buyer_type"]:
        raise ValueError("the buyer type is unknown, or doesn't match the scenario")
    if set(data["scenario"]) != _SCENARIO_FIELDS:
        raise ValueError("the scenario must contain only id, buyer and items")
    for message in data["transcript"]:
        if not isinstance(message.get("type"), str) or message.get("from") not in ("buyer", "seller"):
            raise ValueError("a message has an invalid type or sender")
    sellers = [i for i, message in enumerate(data["transcript"]) if message["from"] == "seller"]
    if [turn["transcript_index"] for turn in data["seller_turns"]] != sellers:
        raise ValueError("seller turns don't line up with the seller messages")
