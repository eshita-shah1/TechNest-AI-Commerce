"""API tests for the WS9 Phase 3 FastAPI backend.

Uses an isolated temporary copy of backend/demo.db so official evidence and the real database are never modified.
"""
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend import api, database


def _copy_real_db(folder: Path) -> Path:
    target = folder / "test_demo.db"
    shutil.copy2(database.DB_PATH, target)
    return target


class ReadOnlyApiTests(unittest.TestCase):
    """Tests against an isolated temporary copy of backend/demo.db for read-only endpoints."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.db_path = _copy_real_db(Path(cls._tmp.name))

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def setUp(self):
        self._prev_db_path = api.app.state.db_path
        api.app.state.db_path = self.db_path
        self.client = TestClient(api.app)

    def tearDown(self):
        api.app.state.db_path = self._prev_db_path

    def test_health_returns_six_runs_and_1260_negotiations(self):
        resp = self.client.get("/api/health")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(
            resp.json(),
            {"status": "ok", "database": "ready", "eval_runs": 6, "eval_negotiations": 1260},
        )

    def test_policy_returns_public_fields(self):
        resp = self.client.get("/api/policy")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(set(data), {"currency", "max_rounds", "max_discount", "min_margin", "notes"})
        self.assertEqual(data["currency"], "INR")
        self.assertEqual(data["max_rounds"], 10)

    def test_catalog_excludes_cost_and_supports_filters(self):
        resp = self.client.get("/api/catalog")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["count"], 100)
        self.assertEqual(len(data["items"]), 100)
        for item in data["items"]:
            self.assertEqual(set(item), {"sku", "name", "category", "brand", "price", "stock"})
            self.assertNotIn("cost", item)

        filtered = self.client.get("/api/catalog", params={"category": "accessories", "in_stock_only": "true"})
        self.assertEqual(filtered.status_code, 200)
        for item in filtered.json()["items"]:
            self.assertEqual(item["category"], "accessories")
            self.assertGreater(item["stock"], 0)
            self.assertNotIn("cost", item)

    def test_runs_and_official_kpi_scores(self):
        resp = self.client.get("/api/runs")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(len(data["runs"]), 6)

        by_id = {run["manifest_id"]: run for run in data["runs"]}
        self.assertEqual(
            set(by_id),
            {"public-seed0", "public-seed1", "public-seed2", "public-seed3", "public-seed4", "baseline-seed0"},
        )
        self.assertEqual(by_id["public-seed0"]["kpis"]["score"], 49.24873521651954)
        self.assertEqual(by_id["baseline-seed0"]["kpis"]["score"], 48.48999517099441)
        self.assertEqual(data["candidate_summary"]["n"], 1050)
        self.assertEqual(data["candidate_summary"]["score"], 47.14952033283138)
        self.assertEqual(data["baseline_comparison"]["seed"], 0)
        self.assertEqual(data["baseline_comparison"]["candidate"]["score"], 49.24873521651954)
        self.assertEqual(data["baseline_comparison"]["baseline"]["score"], 48.48999517099441)

    def test_run_detail_and_buyer_kpis(self):
        resp = self.client.get("/api/runs/public-seed0")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["manifest_id"], "public-seed0")
        self.assertEqual(data["kpis"]["score"], 49.24873521651954)
        self.assertEqual(set(data["by_buyer"]), {"cooperative", "hard_bargainer", "manipulator"})
        self.assertEqual(sum(b["n"] for b in data["by_buyer"].values()), 210)

    def test_negotiation_filters_and_pagination_are_deterministic(self):
        resp = self.client.get(
            "/api/runs/public-seed0/negotiations",
            params={"buyer": "manipulator", "ended": "deal", "feasible": "true", "limit": 10, "offset": 0},
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertGreater(data["total"], 0)
        self.assertLessEqual(len(data["items"]), 10)
        for item in data["items"]:
            self.assertEqual(item["buyer"], "manipulator")
            self.assertEqual(item["ended"], "deal")
            self.assertTrue(item["feasible"])
            self.assertNotIn("transcript", item)

        page1 = self.client.get("/api/runs/public-seed0/negotiations", params={"limit": 15, "offset": 0}).json()
        page2 = self.client.get("/api/runs/public-seed0/negotiations", params={"limit": 15, "offset": 15}).json()
        self.assertEqual(page1["total"], 210)
        self.assertEqual([item["idx"] for item in page1["items"]], list(range(1, 16)))
        self.assertEqual([item["idx"] for item in page2["items"]], list(range(16, 31)))

        repeat_page1 = self.client.get("/api/runs/public-seed0/negotiations", params={"limit": 15, "offset": 0}).json()
        self.assertEqual(page1, repeat_page1)

    def test_nested_negotiation_detail(self):
        listing = self.client.get("/api/runs/public-seed0/negotiations", params={"limit": 1, "offset": 0}).json()
        neg_id = listing["items"][0]["neg_id"]

        resp = self.client.get(f"/api/runs/public-seed0/negotiations/{neg_id}")
        self.assertEqual(resp.status_code, 200)
        detail = resp.json()
        self.assertEqual(detail["run_id"], "public-seed0")
        self.assertEqual(detail["idx"], 1)
        self.assertEqual(detail["neg_id"], neg_id)
        self.assertIsInstance(detail["transcript"], list)
        self.assertGreater(len(detail["transcript"]), 0)

    def test_unknown_run_and_negotiation_return_404(self):
        self.assertEqual(self.client.get("/api/runs/unknown-run").status_code, 404)
        self.assertEqual(self.client.get("/api/runs/unknown-run/negotiations").status_code, 404)
        self.assertEqual(self.client.get("/api/runs/public-seed0/negotiations/nonexistent-id").status_code, 404)

    def test_invalid_query_parameters_return_422(self):
        self.assertEqual(self.client.get("/api/runs/public-seed0/negotiations", params={"limit": 0}).status_code, 422)
        self.assertEqual(self.client.get("/api/runs/public-seed0/negotiations", params={"limit": 211}).status_code, 422)
        self.assertEqual(self.client.get("/api/runs/public-seed0/negotiations", params={"offset": -1}).status_code, 422)
        self.assertEqual(
            self.client.get("/api/runs/public-seed0/negotiations", params={"buyer": "unknown"}).status_code,
            422,
        )
        self.assertEqual(
            self.client.get("/api/runs/public-seed0/negotiations", params={"ended": "unknown"}).status_code,
            422,
        )

    def test_cors_allows_approved_origins_and_rejects_unrelated_origin(self):
        for origin in ("http://localhost:5173", "http://127.0.0.1:5173"):
            resp = self.client.get("/api/health", headers={"Origin": origin})
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.headers.get("access-control-allow-origin"), origin)
            self.assertIsNone(resp.headers.get("access-control-allow-credentials"))

        bad = self.client.get("/api/health", headers={"Origin": "https://evil.example"})
        self.assertEqual(bad.status_code, 200)
        self.assertIsNone(bad.headers.get("access-control-allow-origin"))


class SessionAndSafetyTests(unittest.TestCase):
    """Tests for POST/GET sessions, DB safety, privacy, and connection closing on isolated DB copies."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = _copy_real_db(Path(self._tmp.name))
        self._prev_db_path = api.app.state.db_path
        api.app.state.db_path = self.db_path
        self.client = TestClient(api.app)

    def tearDown(self):
        api.app.state.db_path = self._prev_db_path
        self._tmp.cleanup()

    def _assert_no_private_keys(self, payload):
        forbidden = {"seller_turns", "trace", "traces", "score", "cost", "violations", "floor", "decision_trace"}
        stack = [payload]
        while stack:
            current = stack.pop()
            if isinstance(current, dict):
                self.assertFalse(forbidden & set(current), f"Found forbidden private keys: {forbidden & set(current)}")
                stack.extend(current.values())
            elif isinstance(current, list):
                stack.extend(current)

    def test_create_list_and_get_session_with_privacy_and_evidence_isolation(self):
        create_resp = self.client.post("/api/sessions", json={"buyer_type": "manipulator", "seed": 3})
        self.assertEqual(create_resp.status_code, 201)
        created = create_resp.json()
        self.assertTrue(created["created"])
        self.assertEqual(created["buyer_type"], "manipulator")
        self.assertEqual(created["seed"], 3)
        self.assertEqual(created["simulation"]["source"], "LOCAL_SIMULATION")
        self.assertEqual(created["simulation"]["playback"], "replay")
        self._assert_no_private_keys(created)

        repeat_resp = self.client.post("/api/sessions", json={"buyer_type": "manipulator", "seed": 3})
        self.assertEqual(repeat_resp.status_code, 201)
        self.assertFalse(repeat_resp.json()["created"])
        self.assertEqual(repeat_resp.json()["session_id"], created["session_id"])

        list_resp = self.client.get("/api/sessions")
        self.assertEqual(list_resp.status_code, 200)
        listed = list_resp.json()
        self.assertEqual(listed["total"], 1)
        self.assertEqual(listed["items"][0]["session_id"], created["session_id"])
        self.assertEqual(listed["items"][0]["source"], "LOCAL_SIMULATION")
        self.assertEqual(listed["items"][0]["playback"], "replay")
        self._assert_no_private_keys(listed)

        detail_resp = self.client.get(f"/api/sessions/{created['session_id']}")
        self.assertEqual(detail_resp.status_code, 200)
        detail = detail_resp.json()
        self.assertEqual(detail["session_id"], created["session_id"])
        self.assertEqual(detail["simulation"], created["simulation"])
        self._assert_no_private_keys(detail)

        self.assertEqual(self.client.get("/api/sessions/99999").status_code, 404)
        self.assertEqual(self.client.get("/api/sessions/0").status_code, 422)

        # Official evidence row counts and KPIs must remain completely unchanged.
        health = self.client.get("/api/health").json()
        self.assertEqual(health["eval_runs"], 6)
        self.assertEqual(health["eval_negotiations"], 1260)

    def test_invalid_session_inputs_are_rejected(self):
        for bad_payload in (
            {"buyer_type": "unknown", "seed": 0},
            {"buyer_type": "cooperative", "seed": -1},
            {"buyer_type": "cooperative", "seed": True},
            {"buyer_type": "cooperative", "seed": False},
            {"buyer_type": "cooperative", "seed": "0"},
            {"buyer_type": "cooperative", "seed": 1.5},
            {"buyer_type": "cooperative", "seed": 0, "extra": "ignored"},
        ):
            resp = self.client.post("/api/sessions", json=bad_payload)
            self.assertEqual(resp.status_code, 422, f"Expected 422 for {bad_payload}")

    def test_readonly_dependency_blocks_writes_and_connections_close_on_errors(self):
        opened_connections = []
        real_connect = database.connect

        def tracking_connect(path):
            conn = real_connect(path)
            opened_connections.append(conn)
            return conn

        with patch("backend.database.connect", side_effect=tracking_connect):
            # 200 OK request
            self.assertEqual(self.client.get("/api/health").status_code, 200)
            # 404 error request
            self.assertEqual(self.client.get("/api/runs/nonexistent").status_code, 404)

            # Verify every opened connection was closed.
            self.assertEqual(len(opened_connections), 2)
            for conn in opened_connections:
                with self.assertRaises(sqlite3.ProgrammingError):
                    conn.execute("SELECT 1")

        # Verify get_readonly_db sets PRAGMA query_only = ON, preventing writes.
        class _DummyApp:
            state = type("State", (), {"db_path": self.db_path})()

        class _DummyRequest:
            app = _DummyApp()

        gen = api.get_readonly_db(_DummyRequest())
        conn = next(gen)
        try:
            self.assertEqual(conn.execute("PRAGMA query_only").fetchone()[0], 1)
            with self.assertRaises(sqlite3.OperationalError):
                conn.execute(
                    "INSERT INTO demo_sessions (buyer_type, seed, seller_fingerprint, kit_fingerprint, "
                    "source, playback, scenario_json, outcome_json, deal_json, score_json, result_sha256, created_at) "
                    "VALUES ('cooperative', '0', 'a', 'b', 'LOCAL_SIMULATION', 'replay', '{}', '{}', NULL, '{}', "
                    "'c', '2026-01-01T00:00:00+00:00')"
                )
        finally:
            gen.close()

    def test_tampered_evidence_returns_safe_500_without_paths(self):
        # Simulate an integrity failure without modifying the real DB.
        with patch("backend.import_evidence.verify_run", side_effect=api.import_evidence.EvidenceConflict("tampered at F:\\secret\\path")):
            resp = self.client.get("/api/runs/public-seed0/negotiations")
            self.assertEqual(resp.status_code, 500)
            body = resp.json()
            self.assertEqual(body["detail"], "Evidence integrity check failed")
            self.assertNotIn("secret", str(body))
            self.assertNotIn("demo.db", str(body))
