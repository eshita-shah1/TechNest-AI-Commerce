"""WS9 Phase 2: tests for backend/import_evidence.py and backend/kpis.py.

Every database is in a temporary folder. The real import command is only tested with its database path redirected
there, so backend/demo.db is never created.
"""
import contextlib
import dataclasses
import io
import shutil
import sqlite3
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True

from backend import database, evidence, import_evidence, kpis, seller_bridge      # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
REAL_DB = ROOT / "backend" / "demo.db"
CANDIDATES = ["public-seed{}".format(s) for s in range(5)]
ALL_IDS = CANDIDATES + ["baseline-seed0"]
SEED_0_SCORE = 49.24873521651954
BASELINE_SCORE = 48.48999517099441
FIVE_SEED_MEAN = 47.14952033283138


def source_state():
    """Hash, size and modified time of every file the importer reads."""
    entries = evidence.load_manifest()
    paths = {ROOT / e[part]["path"] for e in entries for part in ("log", "summary")} | {evidence.MANIFEST_PATH}
    return {p: (evidence.sha256_hex(p.read_bytes()), p.stat().st_size, p.stat().st_mtime_ns) for p in paths}


def setUpModule():
    """Load the evidence once, and build one imported database that tests can copy."""
    global RUNS, TEMPLATE, SOURCES_BEFORE
    SOURCES_BEFORE = source_state()
    RUNS = evidence.load_verified_evidence()
    folder = tempfile.TemporaryDirectory()
    unittest.addModuleCleanup(folder.cleanup)
    TEMPLATE = Path(folder.name) / "template.db"
    with contextlib.closing(database.connect(TEMPLATE)) as conn:
        if import_evidence._import_runs(conn, RUNS) != import_evidence.IMPORTED:
            raise AssertionError("the template import failed")


def dump(conn):
    return list(conn.iterdump())


def counts(conn):
    return tuple(conn.execute("SELECT count(*) FROM " + t).fetchone()[0] for t in ("eval_runs", "eval_negotiations"))


class ImportCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "test.db"

    def open(self):
        conn = database.connect(self.path)
        self.addCleanup(conn.close)
        return conn

    def imported(self):
        shutil.copyfile(TEMPLATE, self.path)
        return self.open()


class ImportTests(ImportCase):
    def test_import_stores_every_original_line(self):
        conn = self.imported()
        self.assertEqual(counts(conn), (6, 1260))
        for run in RUNS:
            with self.subTest(id=run.entry["id"]):
                stored = [row[0] for row in conn.execute(
                    "SELECT n.record_json FROM eval_negotiations n JOIN eval_runs r ON r.id = n.run_id "
                    "WHERE r.manifest_id = ? ORDER BY n.idx", (run.entry["id"],))]
                self.assertEqual(stored, list(run.lines))
                data = "".join(line + "\n" for line in stored).encode("utf-8")
                self.assertEqual(evidence.sha256_hex(data), run.entry["log"]["lf_sha256"])
                self.assertEqual(import_evidence.verify_run(conn, run.entry["id"]), list(run.records))

    def test_run_details_are_stored(self):
        conn = self.imported()
        for run in RUNS:
            row = conn.execute("SELECT * FROM eval_runs WHERE manifest_id = ?", (run.entry["id"],)).fetchone()
            with self.subTest(id=run.entry["id"]):
                self.assertEqual(row["source"], "EVALUATOR_RESULT")
                self.assertEqual((row["role"], row["seed"]), (run.entry["role"], run.entry["seed"]))
                self.assertEqual(row["log_raw_sha256"], run.log_raw_sha256)
                self.assertEqual(row["summary_text"], run.summary_text)
                self.assertEqual(row["manifest_sha256"], evidence.MANIFEST_SHA256)
                self.assertTrue(row["imported_at"].endswith("+00:00"))

    def test_second_import_changes_nothing(self):
        conn = self.imported()
        before = dump(conn)
        self.assertEqual(import_evidence._import_runs(conn, RUNS), import_evidence.ALREADY_IMPORTED)
        self.assertEqual(dump(conn), before)                     # including imported_at
        self.assertFalse(conn.in_transaction)

    def test_different_raw_hash_is_not_a_conflict(self):
        """Another checkout may use different line endings. Only the LF hash decides."""
        conn = self.imported()
        other = [dataclasses.replace(run, log_raw_sha256="0" * 64) for run in RUNS]
        before = dump(conn)
        self.assertEqual(import_evidence._import_runs(conn, other), import_evidence.ALREADY_IMPORTED)
        self.assertEqual(dump(conn), before)

    def test_bad_evidence_stops_before_the_database_is_opened(self):
        with mock.patch.object(evidence, "load_verified_evidence", side_effect=evidence.EvidenceError("bad")), \
                mock.patch.object(database, "connect") as connect:
            with self.assertRaises(evidence.EvidenceError):
                import_evidence.import_evidence(self.path)
        connect.assert_not_called()
        self.assertFalse(self.path.exists())

    def test_wrong_set_of_runs_is_refused(self):
        conn = self.open()
        for bad in (RUNS[:5], RUNS + RUNS[:1], tuple(reversed(RUNS)), ()):
            with self.subTest(n=len(bad)), self.assertRaises(evidence.EvidenceError):
                import_evidence._import_runs(conn, bad)
        self.assertEqual(counts(conn), (0, 0))

    def test_changed_line_in_the_last_run_rolls_back_everything(self):
        conn = self.open()
        last = RUNS[-1]
        changed = dataclasses.replace(last, lines=(last.lines[0] + " ",) + tuple(last.lines[1:]))
        with self.assertRaisesRegex(evidence.EvidenceError, "baseline-seed0.*SHA-256"):
            import_evidence._import_runs(conn, RUNS[:-1] + (changed,))
        self.assertEqual(counts(conn), (0, 0))
        self.assertFalse(conn.in_transaction)

    def test_failure_partway_through_rolls_back_everything(self):
        conn = self.open()
        conn.execute("CREATE TEMP TRIGGER stop BEFORE INSERT ON eval_negotiations "
                     "WHEN NEW.run_id = 4 AND NEW.idx = 100 "
                     "BEGIN SELECT RAISE(ABORT, 'forced failure'); END")
        with self.assertRaisesRegex(sqlite3.IntegrityError, "forced failure"):
            import_evidence._import_runs(conn, RUNS)
        self.assertEqual(counts(conn), (0, 0))
        self.assertFalse(conn.in_transaction)
        conn.execute("DROP TRIGGER stop")
        self.assertEqual(import_evidence._import_runs(conn, RUNS), import_evidence.IMPORTED)

    def test_partial_database_is_refused_unchanged(self):
        conn = self.open()
        with database.transaction(conn):
            for run in RUNS[:3]:
                import_evidence._insert_run(conn, run, "earlier")
        before = dump(conn)
        with self.assertRaisesRegex(import_evidence.EvidenceConflict, "3 of 6"):
            import_evidence._import_runs(conn, RUNS)
        self.assertEqual(dump(conn), before)

    def test_conflicting_database_is_refused_unchanged(self):
        for column, value in (("summary_text", "changed"), ("manifest_sha256", "0" * 64),
                              ("documented_commit", "0" * 40), ("manifest_id", "other")):
            with self.subTest(column=column):
                conn = self.imported()
                conn.execute("DROP TRIGGER eval_runs_no_update")
                conn.execute("UPDATE eval_runs SET {} = ? WHERE id = 2".format(column), (value,))
                before = dump(conn)
                with self.assertRaises(import_evidence.EvidenceConflict):
                    import_evidence._import_runs(conn, RUNS)
                self.assertEqual(dump(conn), before)
                conn.close()

    def test_two_imports_at_once_do_not_create_duplicates(self):
        barrier = threading.Barrier(2)
        outcomes = []

        def work():
            try:
                barrier.wait(timeout=30)
                with contextlib.closing(database.connect(self.path)) as conn:
                    outcomes.append(import_evidence._import_runs(conn, RUNS))
            except Exception as exc:
                outcomes.append(repr(exc))

        threads = [threading.Thread(target=work) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=120)
        self.assertFalse(any(thread.is_alive() for thread in threads))
        self.assertEqual(sorted(outcomes), sorted([import_evidence.IMPORTED, import_evidence.ALREADY_IMPORTED]))
        self.assertEqual(counts(self.open()), (6, 1260))


class VerifyTests(ImportCase):
    def test_unknown_and_missing_runs(self):
        conn = self.open()
        for manifest_id in ("other", "", None):
            with self.subTest(id=manifest_id), self.assertRaisesRegex(evidence.EvidenceError, "not an approved"):
                import_evidence.verify_run(conn, manifest_id)
        with self.assertRaises(import_evidence.NotImported):
            import_evidence.verify_run(conn, "public-seed0")

    def test_changed_records_and_columns_are_detected(self):
        changes = ["record_json = replace(record_json, '\"neg-001\"', '\"neg-0x1\"')", "record_json = record_json || ' '",
                   "neg_id = 'x'", "buyer = 'manipulator'", "feasible = 1 - feasible",
                   "ended = 'buyer_walked', margin_kept = NULL",         # both, or the schema itself refuses
                   "rounds = 9", "value = 0.123", "margin_kept = 0.123", "score = 0.123",
                   "policy_violations = 1", "truth_violations = 1"]
        conn = self.imported()
        conn.execute("DROP TRIGGER eval_negotiations_no_update")
        for change in changes:
            with self.subTest(change=change):
                conn.execute("BEGIN")
                conn.execute("UPDATE eval_negotiations SET {} WHERE run_id = 1 AND idx = 1".format(change))
                with self.assertRaises(import_evidence.EvidenceConflict):
                    import_evidence.verify_run(conn, "public-seed0")
                with self.assertRaises(evidence.EvidenceError):
                    kpis.run_kpis(conn, "public-seed0")          # KPIs never use changed evidence
                conn.execute("ROLLBACK")
        self.assertEqual(len(import_evidence.verify_run(conn, "public-seed0")), 210)

    def test_missing_record_is_detected(self):
        conn = self.imported()
        conn.execute("DROP TRIGGER eval_negotiations_no_delete")
        conn.execute("DELETE FROM eval_negotiations WHERE run_id = 1 AND idx = 210")
        with self.assertRaisesRegex(import_evidence.EvidenceConflict, "209"):
            import_evidence.verify_run(conn, "public-seed0")


class KpiTests(ImportCase):
    def test_run_and_buyer_kpis_match_the_saved_summaries(self):
        conn = self.imported()
        for run in RUNS:
            run_id = run.entry["id"]
            with self.subTest(id=run_id):
                self.assertEqual(kpis.run_kpis(conn, run_id), seller_bridge.evaluate.summarise(run.records))
                by_buyer = kpis.buyer_kpis(conn, run_id)
                self.assertEqual(list(by_buyer), list(seller_bridge.buyer_types()))
                for buyer, values in by_buyer.items():
                    rows = [r for r in run.records if r["buyer"] == buyer]
                    self.assertEqual(values, seller_bridge.evaluate.summarise(rows))
                    self.assertEqual(values["n"], 70)
                    line = next(x for x in run.summary_text.split("\n") if x.startswith("  " + buyer + " "))
                    self.assertEqual(line.split()[1:], [
                        str(values["n"]), format(values["deal_rate"], ".2f"), format(values["margin_kept"], ".2f"),
                        format(values["value"], ".2f"), str(values["policy"]), str(values["truth"]),
                        str(values["deadlocks"]), format(values["score"], ".1f")])

    def test_five_seed_kpis_are_exact_and_exclude_the_baseline(self):
        conn = self.imported()
        with mock.patch.object(import_evidence, "verify_run", wraps=import_evidence.verify_run) as verify:
            total = kpis.candidate_kpis(conn)
        self.assertEqual([call.args[1] for call in verify.call_args_list], CANDIDATES)
        self.assertEqual(total["score"], FIVE_SEED_MEAN)
        self.assertEqual((total["n"], total["deals"], total["deadlocks"], total["policy"], total["truth"]),
                         (1050, 709, 7, 0, 0))
        scores = [kpis.run_kpis(conn, run_id)["score"] for run_id in CANDIDATES]
        self.assertEqual(sum(scores) / 5, FIVE_SEED_MEAN)

    def test_baseline_comparison_is_seed_0_only(self):
        comparison = kpis.baseline_comparison(self.imported())
        self.assertEqual(set(comparison), {"seed", "candidate", "baseline"})
        self.assertEqual(comparison["seed"], 0)
        self.assertEqual(comparison["candidate"]["score"], SEED_0_SCORE)
        self.assertEqual(comparison["baseline"]["score"], BASELINE_SCORE)
        self.assertEqual((comparison["candidate"]["deals"], comparison["baseline"]["deals"]), (147, 159))
        self.assertEqual((comparison["candidate"]["deadlocks"], comparison["baseline"]["deadlocks"]), (0, 21))

    def test_five_seed_kpis_need_all_five_runs(self):
        for missing in (0, 4):
            self.path.unlink(missing_ok=True)
            conn = self.open()
            with database.transaction(conn):
                for i, run in enumerate(RUNS):
                    if i != missing:
                        import_evidence._insert_run(conn, run, "now")
            with self.subTest(missing=missing), self.assertRaises(import_evidence.NotImported):
                kpis.candidate_kpis(conn)
            conn.close()

    def test_no_kpis_without_evidence(self):
        conn = self.open()
        database.save_simulation(conn, seller_bridge.run_simulation("cooperative", 0))
        for call in (kpis.candidate_kpis, kpis.baseline_comparison, lambda c: kpis.run_kpis(c, "public-seed0"),
                     lambda c: kpis.buyer_kpis(c, "public-seed0")):
            with self.assertRaises(import_evidence.NotImported):
                call(conn)

    def test_simulations_do_not_change_kpis_or_evidence(self):
        def everything(conn):
            return (kpis.candidate_kpis(conn), kpis.baseline_comparison(conn),
                    [kpis.run_kpis(conn, i) for i in ALL_IDS], [kpis.buyer_kpis(conn, i) for i in ALL_IDS])

        conn = self.imported()
        before = everything(conn)
        for buyer in seller_bridge.buyer_types():
            database.save_simulation(conn, seller_bridge.run_simulation(buyer, 0))
        self.assertEqual(conn.execute("SELECT count(*) FROM demo_sessions").fetchone()[0], 3)
        self.assertEqual(everything(conn), before)
        self.assertEqual(counts(conn), (6, 1260))
        self.assertEqual(import_evidence._import_runs(conn, RUNS), import_evidence.ALREADY_IMPORTED)


class CommandTests(ImportCase):
    def run_main(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                mock.patch.object(database, "DB_PATH", self.path):
            code = import_evidence.main(list(args))
        return code, out.getvalue(), err.getvalue()

    def test_check_never_opens_a_database(self):
        existed = REAL_DB.exists()
        with mock.patch.object(database, "connect", side_effect=AssertionError("opened a database")), \
                mock.patch.object(sqlite3, "connect", side_effect=AssertionError("opened a database")):
            code, out, err = self.run_main("--check")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("6 runs, 1260 records", out)
        for run_id in ALL_IDS:
            self.assertIn(run_id, out)
        self.assertEqual(list(self.path.parent.iterdir()), [])
        self.assertEqual(REAL_DB.exists(), existed)

    def test_import_command_imports_once(self):
        existed = REAL_DB.exists()
        code, out, _ = self.run_main()
        self.assertEqual(code, 0)
        self.assertIn("Imported", out)
        code, out, _ = self.run_main()
        self.assertEqual(code, 0)
        self.assertIn("Already imported", out)
        self.assertEqual(counts(self.open()), (6, 1260))
        self.assertEqual(REAL_DB.exists(), existed)

    def test_errors_return_exit_code_1(self):
        for args in (("--check",), ()):
            with mock.patch.object(evidence, "load_verified_evidence",
                                   side_effect=evidence.EvidenceError("bad evidence")):
                code, out, err = self.run_main(*args)
            self.assertEqual((code, out), (1, ""))
            self.assertIn("bad evidence", err)
        self.assertFalse(self.path.exists())

    def test_paths_and_patterns_are_not_accepted(self):
        for args in (["results/x.jsonl"], ["*.jsonl"], ["--db", "x"], ["--check", "x"]):
            with self.subTest(args=args), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit):
                    import_evidence.main(args)

    def test_source_files_are_unchanged(self):
        self.run_main("--check")
        self.run_main()
        self.assertEqual(source_state(), SOURCES_BEFORE)


if __name__ == "__main__":
    unittest.main()
