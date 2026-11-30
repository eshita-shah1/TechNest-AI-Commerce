"""WS9 Phase 2: tests for backend/database.py.

Databases exist only in memory or in temporary folders. Simulations use the real Phase 1 bridge. Scripted buyers are
used only to reach particular endings. Rows added directly to the evidence tables are made up, only to test the
schema's rules.
"""
import contextlib
import copy
import dataclasses
import hashlib
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True

from backend import database, seller_bridge      # noqa: E402

TABLES = {"eval_runs", "eval_negotiations", "demo_sessions", "demo_turns", "demo_traces"}

RUN = {
    "id": 1, "manifest_id": "made-up", "source": "EVALUATOR_RESULT", "role": "candidate", "seed": 0,
    "buyer_set": "public", "n": 210, "seller_label": "x", "documented_commit": "a" * 40, "candidate_key": "k",
    "log_path": "p", "log_sha256": "b" * 64, "log_raw_sha256": "c" * 64, "summary_path": "s",
    "summary_sha256": "d" * 64, "summary_text": "t", "manifest_sha256": "e" * 64, "imported_at": "now",
}
NEGOTIATION = {
    "run_id": 1, "idx": 1, "neg_id": "neg-001", "buyer": "cooperative", "feasible": 1, "ended": "deal", "rounds": 2,
    "deadlock": 0, "value": 0.5, "margin_kept": 0.5, "score": 0.5, "policy_violations": 0, "truth_violations": 0,
    "record_json": "{}",
}


def insert(conn, table, row, verb="INSERT", **changes):
    row = dict(row, **changes)
    conn.execute("{} INTO {} ({}) VALUES ({})".format(verb, table, ", ".join(row), ", ".join("?" * len(row))),
                 list(row.values()))


def counts(conn):
    return {t: conn.execute("SELECT count(*) FROM " + t).fetchone()[0] for t in sorted(TABLES)}


class ScriptedBuyer:
    def __init__(self, opening, reply):
        self.opening, self.reply = opening, reply

    def open(self):
        return copy.deepcopy(self.opening)

    def respond(self, message):
        return copy.deepcopy(self.reply)


def round_11_simulation():
    """The real seller and harness, with a scripted buyer that always bids just below the floors."""
    store, policy = seller_bridge.load_store_and_policy()
    items = [{"sku": "S012", "qty": 2}, {"sku": "S004", "qty": 1}]
    bid = [dict(i, unit_price=seller_bridge.harness.floor_price(store[i["sku"]], policy) - 1) for i in items]
    scenario = {"id": "scripted", "buyer": "hard_bargainer", "items": items, "reservation": 0.5}
    buyer = ScriptedBuyer({"type": "request", "items": bid, "text": "open"},
                          {"type": "counter", "items": bid, "text": "again"})
    return seller_bridge._play(seller_bridge.Seller(store, policy), buyer, scenario, store, policy,
                               "hard_bargainer", 0)


class DatabaseCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "test.db"

    def open(self, path=None):
        conn = database.connect(self.path if path is None else path)
        self.addCleanup(conn.close)
        return conn


class ConnectionTests(DatabaseCase):
    def test_create_and_reopen(self):
        conn = self.open()
        self.assertEqual(set(counts(conn)), TABLES)
        self.assertEqual(conn.execute("PRAGMA application_id").fetchone()[0], database.APPLICATION_ID)
        self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], database.SCHEMA_VERSION)
        conn.close()
        before = self.path.read_bytes()
        conn = self.open()
        self.assertEqual(conn.execute("PRAGMA foreign_keys").fetchone()[0], 1)
        self.assertEqual(conn.execute("PRAGMA recursive_triggers").fetchone()[0], 1)
        self.assertEqual(conn.execute("PRAGMA journal_mode").fetchone()[0], "delete")
        conn.close()
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual([p.name for p in self.path.parent.iterdir()], ["test.db"])

    def test_every_table_is_strict(self):
        strict = {row[1]: row[5] for row in self.open(":memory:").execute("PRAGMA table_list") if row[1] in TABLES}
        self.assertEqual(strict, {t: 1 for t in TABLES})

    def refuse(self, change):
        """Apply ``change`` with plain sqlite3, then check that connect() refuses the file and leaves it alone."""
        with contextlib.closing(sqlite3.connect(self.path)) as conn:
            conn.execute(change)
            conn.commit()
        before = self.path.read_bytes()
        with self.assertRaises(database.DatabaseError):
            database.connect(self.path)
        self.assertEqual(self.path.read_bytes(), before)

    def test_unknown_database_is_refused(self):
        self.refuse("CREATE TABLE other (x)")

    def test_other_application_id_is_refused(self):
        self.refuse("PRAGMA application_id = 12345")

    def test_other_schema_version_is_refused(self):
        self.open().close()
        self.refuse("PRAGMA user_version = {}".format(database.SCHEMA_VERSION + 1))

    def test_changed_schema_is_refused(self):
        for change in ("DROP TRIGGER eval_runs_no_update", "CREATE TABLE extra (x)"):
            with self.subTest(change=change):
                self.path.unlink(missing_ok=True)
                self.open().close()
                self.refuse(change)

    def test_file_that_is_not_a_database_is_refused(self):
        self.path.write_bytes(b"this is not a database" * 100)
        before = self.path.read_bytes()
        with self.assertRaises(database.DatabaseError):
            database.connect(self.path)
        self.assertEqual(self.path.read_bytes(), before)

    def test_old_sqlite_is_refused_before_a_file_is_created(self):
        with mock.patch.object(database.sqlite3, "sqlite_version_info", (3, 36, 0)):
            with self.assertRaisesRegex(database.DatabaseError, "3.37"):
                database.connect(self.path)
        self.assertFalse(self.path.exists())

    def test_transaction_rolls_back_and_does_not_nest(self):
        conn = self.open(":memory:")
        with self.assertRaises(KeyError):
            with database.transaction(conn):
                insert(conn, "eval_runs", RUN)
                raise KeyError
        self.assertEqual(counts(conn)["eval_runs"], 0)
        with database.transaction(conn):
            insert(conn, "eval_runs", RUN)
            with self.assertRaises(sqlite3.OperationalError):
                with database.transaction(conn):
                    self.fail("a nested transaction must not start")
        self.assertEqual(counts(conn)["eval_runs"], 1)          # the outer transaction was kept


class EvidenceSchemaTests(DatabaseCase):
    def setUp(self):
        super().setUp()
        self.conn = self.open(":memory:")

    def assert_rejected(self, table, row, verb="INSERT", **changes):
        with self.subTest(table=table, verb=verb, **changes), self.assertRaises(sqlite3.IntegrityError):
            insert(self.conn, table, row, verb, **changes)

    def test_run_rules(self):
        for changes in ({"source": "LOCAL_SIMULATION"}, {"role": "other"}, {"seed": 5}, {"seed": -1},
                        {"seed": "zero"}, {"n": 209}, {"buyer_set": "own"}, {"log_sha256": "B" * 64},
                        {"log_sha256": "b" * 63}, {"documented_commit": "72cab3b"}, {"candidate_key": None},
                        {"role": "baseline"}, {"role": "baseline", "candidate_key": None, "seed": 1},
                        {"summary_text": None}):
            self.assert_rejected("eval_runs", RUN, **changes)
        insert(self.conn, "eval_runs", RUN, role="baseline", candidate_key=None)

    def test_negotiation_rules(self):
        insert(self.conn, "eval_runs", RUN)
        for changes in ({"run_id": 99}, {"idx": 0}, {"idx": 211}, {"buyer": "other"}, {"feasible": 2},
                        {"ended": "other"}, {"rounds": 0}, {"rounds": 11}, {"deadlock": 1}, {"value": "high"},
                        {"score": None}, {"margin_kept": None}, {"policy_violations": -1},
                        {"truth_violations": -1}, {"record_json": None}):
            self.assert_rejected("eval_negotiations", NEGOTIATION, **changes)
        insert(self.conn, "eval_negotiations", NEGOTIATION)

    def test_unique_rules(self):
        insert(self.conn, "eval_runs", RUN)
        different = {"id": 2, "manifest_id": "other", "seed": 1, "log_path": "other", "log_sha256": "f" * 64}
        for same in different:
            self.assert_rejected("eval_runs", RUN, **{k: v for k, v in different.items() if k != same})
        insert(self.conn, "eval_runs", RUN, **different)
        insert(self.conn, "eval_negotiations", NEGOTIATION)
        self.assert_rejected("eval_negotiations", NEGOTIATION, neg_id="neg-002")
        self.assert_rejected("eval_negotiations", NEGOTIATION, idx=2)

    def test_evidence_cannot_be_changed_deleted_or_replaced(self):
        insert(self.conn, "eval_runs", RUN)
        insert(self.conn, "eval_negotiations", NEGOTIATION)
        before = list(self.conn.iterdump())
        # The second pass uses a connection setting that would otherwise let REPLACE skip the delete triggers.
        for recursive in ("ON", "OFF"):
            self.conn.execute("PRAGMA recursive_triggers = " + recursive)
            for sql in ("UPDATE eval_runs SET seller_label = 'changed'", "DELETE FROM eval_runs",
                        "UPDATE eval_negotiations SET score = 1.0", "DELETE FROM eval_negotiations"):
                with self.subTest(sql=sql, recursive=recursive):
                    with self.assertRaisesRegex(sqlite3.IntegrityError, "evidence"):
                        self.conn.execute(sql)
            self.assert_rejected("eval_runs", RUN, "INSERT OR REPLACE", seller_label="changed")
            self.assert_rejected("eval_runs", RUN, "INSERT OR REPLACE", id=2, seller_label="changed")
            self.assert_rejected("eval_negotiations", NEGOTIATION, "INSERT OR REPLACE", score=1.0)
            self.assert_rejected("eval_negotiations", NEGOTIATION, "INSERT OR REPLACE", idx=2)
        self.assertEqual(list(self.conn.iterdump()), before)


class JsonTests(unittest.TestCase):
    def test_safe_values_round_trip(self):
        value = {"b": [1, -2.5, True, None], "a": {"text": "₹ \ud800"}, "max": database.MAX_SAFE_INT}
        text = database.canonical_json(value)
        self.assertEqual(json.loads(text), value)
        self.assertEqual(text, database.canonical_json(dict(reversed(list(value.items())))))
        self.assertEqual(database.canonical_json((1, (2,))), "[1,[2]]")

    def test_unsafe_values_are_rejected(self):
        deep = []
        for _ in range(database.MAX_JSON_DEPTH + 1):
            deep = [deep]
        for bad in (float("nan"), float("inf"), -float("inf"), database.MAX_SAFE_INT + 1,
                    -database.MAX_SAFE_INT - 1, {1: "key"}, {1, 2}, b"bytes", object(), deep):
            with self.subTest(type=type(bad).__name__), self.assertRaises(ValueError):
                database.canonical_json({"nested": [bad]})


class SimulationTests(DatabaseCase):
    @classmethod
    def setUpClass(cls):
        cls.result = seller_bridge.run_simulation("manipulator", 3)
        cls.round_11 = round_11_simulation()

    def setUp(self):
        super().setUp()
        self.conn = self.open()

    def assert_reloads(self, result):
        session_id, created = database.save_simulation(self.conn, result)
        self.assertTrue(created)
        loaded = database.load_simulation(self.conn, session_id)
        self.assertIsInstance(loaded, seller_bridge.SimulationResult)
        expected = json.loads(json.dumps(dict(result.to_dict(), seed=None)))
        self.assertEqual(dict(loaded.to_dict(), seed=None), expected)
        self.assertEqual(loaded.seed, result.seed)
        self.assertEqual(loaded.buyer_facing(), result.buyer_facing())
        return session_id

    def test_real_simulation_reloads_exactly(self):
        session_id = self.assert_reloads(self.result)
        row = self.conn.execute("SELECT source, playback, buyer_type, seed, typeof(seed) FROM demo_sessions "
                                "WHERE id = ?", (session_id,)).fetchone()
        self.assertEqual(tuple(row), ("LOCAL_SIMULATION", "replay", "manipulator", "3", "text"))
        self.assertEqual(counts(self.conn), {
            "eval_runs": 0, "eval_negotiations": 0, "demo_sessions": 1,
            "demo_turns": len(self.result.transcript), "demo_traces": len(self.result.seller_turns)})

    def test_saved_simulation_survives_reopening(self):
        session_id, _ = database.save_simulation(self.conn, self.result)
        self.conn.close()
        loaded = database.load_simulation(self.open(), session_id)
        self.assertEqual(loaded.transcript, self.result.transcript)

    def test_traces_are_not_stored_with_messages(self):
        database.save_simulation(self.conn, self.result)
        messages = [json.loads(r[0]) for r in self.conn.execute("SELECT message_json FROM demo_turns ORDER BY idx")]
        self.assertEqual(messages, self.result.transcript)
        for message in messages:
            self.assertFalse({"trace", "reason_code", "F", "L", "cap", "planned_total"} & set(message))
        stored = " ".join(str(v) for row in self.conn.execute("SELECT * FROM demo_sessions") for v in row)
        for private in ("reservation", "anchor", "stubborn", "reason_code"):
            self.assertNotIn(private, stored)

    def test_buyer_facing_view_has_no_private_data(self):
        session_id, _ = database.save_simulation(self.conn, self.result)
        view = database.load_simulation(self.conn, session_id).buyer_facing()
        self.assertEqual(set(view), {"source", "playback", "items", "messages", "ended", "rounds", "deal"})
        for message in view["messages"]:
            self.assertLessEqual(set(message), {"from", "type", "items", "text", "round"})

    def test_round_11_is_kept(self):
        self.assertEqual(self.round_11.transcript[-1]["round"], 11)
        session_id = self.assert_reloads(self.round_11)
        last = self.conn.execute("SELECT round, sender FROM demo_turns WHERE session_id = ? ORDER BY idx DESC LIMIT 1",
                                 (session_id,)).fetchone()
        self.assertEqual(tuple(last), (11, "buyer"))

    def test_missing_traces_fields_and_rounds_are_kept(self):
        changed = copy.deepcopy(self.result)
        changed.seller_turns[0]["trace"] = None
        changed.seller_turns[0]["round"] = None
        changed.seller_turns[1]["trace"] = {"reason_code": "FALLBACK"}      # no round and no pricing fields
        session_id = self.assert_reloads(changed)
        first = self.conn.execute("SELECT round, trace_json FROM demo_traces WHERE session_id = ? ORDER BY idx",
                                  (session_id,)).fetchone()
        self.assertEqual(tuple(first), (None, None))

    def test_very_large_seed_is_kept_as_text(self):
        seed = 2 ** 100 + 1
        session_id = self.assert_reloads(dataclasses.replace(self.result, seed=seed))
        stored = self.conn.execute("SELECT seed FROM demo_sessions WHERE id = ?", (session_id,)).fetchone()[0]
        self.assertEqual(stored, str(seed))

    def test_exact_repeat_returns_the_existing_session(self):
        first, created = database.save_simulation(self.conn, self.result)
        before = list(self.conn.iterdump())
        again, created_again = database.save_simulation(self.conn, seller_bridge.run_simulation("manipulator", 3))
        self.assertEqual((first, created, again, created_again), (first, True, first, False))
        self.assertEqual(list(self.conn.iterdump()), before)

    def test_different_result_for_the_same_simulation_is_rejected(self):
        database.save_simulation(self.conn, self.result)
        before = list(self.conn.iterdump())
        changed = copy.deepcopy(self.result)
        changed.transcript[0]["text"] += " changed"
        with self.assertRaisesRegex(database.DatabaseError, "different result"):
            database.save_simulation(self.conn, changed)
        self.assertEqual(list(self.conn.iterdump()), before)

    def test_only_simulation_results_are_accepted(self):
        for bad in (self.result.to_dict(), None, "result", self.result.buyer_facing()):
            with self.subTest(type=type(bad).__name__), self.assertRaises(TypeError):
                database.save_simulation(self.conn, bad)
        self.assertEqual(sum(counts(self.conn).values()), 0)

    def test_inconsistent_results_are_rejected(self):
        shifted = copy.deepcopy(self.result)
        shifted.seller_turns[0]["transcript_index"] = 0              # points at a buyer message
        missing = copy.deepcopy(self.result)
        missing.seller_turns.pop()
        cases = {
            "source": dataclasses.replace(self.result, source="EVALUATOR_RESULT"),
            "playback": dataclasses.replace(self.result, playback="live"),
            "buyer type": dataclasses.replace(self.result, buyer_type="other"),
            "scenario buyer": dataclasses.replace(self.result, buyer_type="cooperative"),
            "seed sign": dataclasses.replace(self.result, seed=-1),
            "seed bool": dataclasses.replace(self.result, seed=True),
            "private scenario field": dataclasses.replace(
                self.result, scenario=dict(self.result.scenario, reservation=0.5)),
            "shifted trace": shifted,
            "missing trace": missing,
        }
        for name, bad in cases.items():
            with self.subTest(case=name), self.assertRaises(ValueError):
                database.save_simulation(self.conn, bad)
        self.assertEqual(sum(counts(self.conn).values()), 0)

    def test_unsafe_numbers_save_nothing(self):
        for bad in (float("nan"), float("inf"), 2 ** 53):
            changed = copy.deepcopy(self.result)
            changed.seller_turns[-1]["trace"]["planned_total"] = bad
            with self.subTest(value=bad), self.assertRaises(ValueError):
                database.save_simulation(self.conn, changed)
        self.assertEqual(sum(counts(self.conn).values()), 0)

    def test_failure_partway_through_saves_nothing(self):
        self.conn.execute("CREATE TEMP TRIGGER stop BEFORE INSERT ON demo_traces WHEN NEW.idx > 3 "
                          "BEGIN SELECT RAISE(ABORT, 'forced failure'); END")
        with self.assertRaisesRegex(sqlite3.IntegrityError, "forced failure"):
            database.save_simulation(self.conn, self.result)
        self.assertEqual(sum(counts(self.conn).values()), 0)
        self.assertFalse(self.conn.in_transaction)

    def test_changed_rows_are_detected(self):
        session_id, _ = database.save_simulation(self.conn, self.result)
        self.conn.execute("UPDATE demo_traces SET trace_json = '{}' WHERE idx = 1")
        with self.assertRaisesRegex(database.DatabaseError, "stored"):
            database.load_simulation(self.conn, session_id)
        with self.assertRaisesRegex(database.DatabaseError, "stored"):
            database.save_simulation(self.conn, self.result)

    def test_changed_message_columns_are_detected(self):
        session_id, _ = database.save_simulation(self.conn, self.result)
        self.conn.execute("UPDATE demo_turns SET type = 'other' WHERE idx = 0")
        with self.assertRaisesRegex(database.DatabaseError, "stored"):
            database.load_simulation(self.conn, session_id)

    def test_unknown_session_is_reported(self):
        with self.assertRaisesRegex(database.DatabaseError, "no simulation"):
            database.load_simulation(self.conn, 999)

    def test_simulation_schema_rules(self):
        session_id, _ = database.save_simulation(self.conn, self.result)
        for sql in ("UPDATE demo_sessions SET source = 'EVALUATOR_RESULT'",
                    "UPDATE demo_sessions SET playback = 'live'",
                    "UPDATE demo_sessions SET seed = '-1'", "UPDATE demo_sessions SET seed = ''",
                    "UPDATE demo_turns SET round = 12 WHERE idx = 0",
                    "UPDATE demo_turns SET round = 11 WHERE idx = 1",           # a seller message
                    "UPDATE demo_turns SET sender = 'other' WHERE idx = 0",
                    "DELETE FROM demo_sessions",
                    "INSERT INTO demo_traces (session_id, idx) VALUES ({}, 9999)".format(session_id)):
            with self.subTest(sql=sql), self.assertRaises(sqlite3.IntegrityError):
                self.conn.execute(sql)


class FingerprintTests(DatabaseCase):
    def test_fingerprints_cover_the_seller_and_kit_files(self):
        def digest(folder, names):
            h = hashlib.sha256()
            for name in names:
                data = (folder / name).read_bytes().replace(b"\r\n", b"\n")
                h.update("{} {}\n".format(name, hashlib.sha256(data).hexdigest()).encode("ascii"))
            return h.hexdigest()

        self.assertEqual(database.code_fingerprints(), (
            digest(seller_bridge.SELLER_DIR,
                   ["technest_seller.py", "tn_pricing.py", "tn_protocol.py", "tn_strategy.py", "tn_text.py"]),
            digest(seller_bridge.KIT_DIR, ["buyers.py", "evaluate.py", "harness.py", "policy.json", "store.csv"])))

    def test_other_code_versions_are_separate_simulations(self):
        conn = self.open()
        result = seller_bridge.run_simulation("cooperative", 0)
        first, _ = database.save_simulation(conn, result)
        other = ("0" * 64, "1" * 64)
        with mock.patch.object(database, "code_fingerprints", return_value=other), \
                mock.patch.object(database, "_LOADED_FINGERPRINTS", other):
            second, created = database.save_simulation(conn, result)
        self.assertTrue(created)
        self.assertNotEqual(first, second)

    def test_saving_stops_if_the_files_changed_after_loading(self):
        conn = self.open()
        result = seller_bridge.run_simulation("cooperative", 0)
        with mock.patch.object(database, "code_fingerprints", return_value=("0" * 64, "1" * 64)):
            with self.assertRaisesRegex(database.DatabaseError, "restart"):
                database.save_simulation(conn, result)
        self.assertEqual(sum(counts(conn).values()), 0)


if __name__ == "__main__":
    unittest.main()
