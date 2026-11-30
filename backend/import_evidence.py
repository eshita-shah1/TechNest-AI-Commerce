"""TechNest demo: import the approved Gate B evidence, and check what is stored.

    python -B -m backend.import_evidence --check      # check the evidence files; never opens a database
    python -B -m backend.import_evidence              # check them, then import into backend/demo.db

There's no way to choose other files (see ``backend/evidence.py``). All six runs are imported in one transaction, or
none are. Importing again changes nothing. A partial or different set of stored evidence stops the import, and is
never repaired or overwritten.
"""
import argparse
import sqlite3
import sys
from datetime import datetime, timezone

from backend import database, evidence
from backend.evidence import EvidenceError

IMPORTED = "imported"
ALREADY_IMPORTED = "already_imported"


class EvidenceConflict(EvidenceError):
    """Stored evidence doesn't match the approved evidence."""


class NotImported(EvidenceError):
    """This approved run isn't in the database."""


def import_evidence(db_path):
    """Check every evidence file, then import all six runs into ``db_path``. Returns IMPORTED or ALREADY_IMPORTED.

    The database isn't opened or created unless every check passes.
    """
    runs = evidence.load_verified_evidence()
    conn = database.connect(db_path)
    try:
        return _import_runs(conn, runs)
    finally:
        conn.close()


def _import_runs(conn, runs):
    """Import ``runs``, which must come from ``evidence.load_verified_evidence()``."""
    entries = evidence.load_manifest()
    if [run.entry for run in runs] != list(entries):
        raise EvidenceError("expected exactly the six approved runs, in order")
    approved = {entry["id"] for entry in entries}

    with database.transaction(conn):            # takes the write lock, so a second import waits here
        stored = {row["manifest_id"]: row for row in conn.execute("SELECT * FROM eval_runs")}
        if not stored:
            imported_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
            for run in runs:
                _insert_run(conn, run, imported_at)
            for run in runs:
                verify_run(conn, run.entry["id"])           # any problem rolls everything back
            return IMPORTED
        if set(stored) != approved:
            raise EvidenceConflict("the database has {} of 6 approved runs and {} others; nothing was changed".format(
                len(approved & set(stored)), len(set(stored) - approved)))
        for run in runs:
            verify_run(conn, run.entry["id"])
            if stored[run.entry["id"]]["summary_text"] != run.summary_text:
                raise EvidenceConflict("{}: the stored summary is different; nothing was changed".format(
                    run.entry["id"]))
        return ALREADY_IMPORTED


def verify_run(conn, manifest_id):
    """Check a stored run against the manifest, and return its records.

    Joining the stored lines must recreate the approved log exactly, so its SHA-256 has to match. Every other column
    must match those lines or the manifest. The exceptions are ``log_raw_sha256``, ``imported_at`` and the latency
    values, which nothing here can recalculate.
    """
    entry = next((e for e in evidence.load_manifest() if e["id"] == manifest_id), None)
    if entry is None:
        raise EvidenceError("{!r} is not an approved run".format(manifest_id))
    run = conn.execute("SELECT * FROM eval_runs WHERE manifest_id = ?", (manifest_id,)).fetchone()
    if run is None:
        raise NotImported("{} has not been imported".format(manifest_id))
    for column, value in _manifest_columns(entry).items():
        if run[column] != value:
            raise EvidenceConflict("{}: stored {} doesn't match the manifest".format(manifest_id, column))

    rows = conn.execute("SELECT * FROM eval_negotiations WHERE run_id = ? ORDER BY idx", (run["id"],)).fetchall()
    if len(rows) != entry["n"]:
        raise EvidenceConflict("{}: expected {} stored records, found {}".format(manifest_id, entry["n"], len(rows)))
    data = "".join(row["record_json"] + "\n" for row in rows).encode("utf-8")
    if evidence.sha256_hex(data) != entry["log"]["lf_sha256"]:
        raise EvidenceConflict("{}: stored records don't match the approved SHA-256".format(manifest_id))
    try:
        _, records = evidence.parse_log(data, manifest_id)
        evidence.check_summary(entry, records, run["summary_text"])
    except EvidenceError as exc:
        raise EvidenceConflict("stored evidence failed a check: {}".format(exc)) from exc
    for idx, (row, record) in enumerate(zip(rows, records), 1):
        for column, value in _record_columns(idx, record).items():
            if row[column] != value:
                raise EvidenceConflict("{} record {}: stored {} doesn't match its JSON line".format(
                    manifest_id, idx, column))
    return list(records)


def _manifest_columns(entry):
    """The ``eval_runs`` columns that come from the manifest."""
    return {
        "manifest_id": entry["id"],
        "source": "EVALUATOR_RESULT",
        "role": entry["role"],
        "seed": entry["seed"],
        "buyer_set": entry["buyer_set"],
        "n": entry["n"],
        "seller_label": entry["seller_label"],
        "documented_commit": entry["documented"]["commit"],
        "candidate_key": entry["documented"]["candidate_key"],
        "log_path": entry["log"]["path"],
        "log_sha256": entry["log"]["lf_sha256"],
        "summary_path": entry["summary"]["path"],
        "summary_sha256": entry["summary"]["lf_sha256"],
        "manifest_sha256": evidence.MANIFEST_SHA256,
    }


def _record_columns(idx, record):
    """The ``eval_negotiations`` columns copied from a record, for filtering."""
    columns = {name: record[name] for name in ("buyer", "ended", "rounds", "value", "margin_kept", "score",
                                               "policy_violations", "truth_violations")}
    return dict(columns, idx=idx, neg_id=record["id"], feasible=int(record["feasible"]),
                deadlock=int(record["deadlock"]))


def _insert_run(conn, run, imported_at):
    run_id = _insert(conn, "eval_runs", dict(
        _manifest_columns(run.entry), log_raw_sha256=run.log_raw_sha256, summary_text=run.summary_text,
        imported_at=imported_at))
    for idx, (line, record) in enumerate(zip(run.lines, run.records), 1):
        _insert(conn, "eval_negotiations", dict(_record_columns(idx, record), run_id=run_id, record_json=line))


def _insert(conn, table, row):
    """Insert one row and return its ID. Table and column names are always fixed by this module."""
    return conn.execute("INSERT INTO {} ({}) VALUES ({})".format(
        table, ", ".join(row), ", ".join("?" * len(row))), list(row.values())).lastrowid


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -B -m backend.import_evidence",
                                     description="Import the six approved Gate B runs into backend/demo.db.")
    parser.add_argument("--check", action="store_true", help="only check the evidence files; never open a database")
    args = parser.parse_args(argv)
    try:
        if args.check:
            runs = evidence.load_verified_evidence()
            for run in runs:
                print("OK  {:15} {} records  SHA-256 {}  score {}".format(
                    run.entry["id"], len(run.records), run.entry["log"]["lf_sha256"],
                    run.entry["documented"]["score"]))
            print("All checks passed: {} runs, {} records. No database was opened.".format(
                len(runs), sum(len(run.records) for run in runs)))
        elif import_evidence(database.DB_PATH) == IMPORTED:
            print("Imported all six approved runs into {}".format(database.DB_PATH))
        else:
            print("Already imported: the stored evidence matches, so nothing was changed.")
    except (EvidenceError, database.DatabaseError, sqlite3.Error, OSError) as exc:
        print("ERROR: {}".format(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
