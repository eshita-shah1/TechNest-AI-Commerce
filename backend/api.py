"""TechNest AI Commerce demo: FastAPI backend for official evidence and local simulations.

Run locally on Windows with:
    python -B -m uvicorn backend.api:app --host 127.0.0.1 --port 8000
"""
import json
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional

from fastapi import Depends, FastAPI, HTTPException, Path as ApiPath, Query, Request, status
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator

from backend import database, evidence, import_evidence, kpis, seller_bridge

ALLOWED_CORS_ORIGINS = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
]

_APPROVED_RUN_IDS = tuple(entry["id"] for entry in evidence.load_manifest())
_CATALOG_FIELDS = ("sku", "name", "category", "brand", "price", "stock")
_POLICY_FIELDS = ("currency", "max_rounds", "max_discount", "min_margin", "notes")
_RUN_METADATA_FIELDS = (
    "manifest_id",
    "role",
    "seed",
    "buyer_set",
    "n",
    "seller_label",
    "documented_commit",
    "candidate_key",
    "imported_at",
)

BuyerType = Literal["cooperative", "hard_bargainer", "manipulator"]
EndedType = Literal["deal", "seller_walked", "buyer_walked", "deadlock"]


class CreateSessionRequest(BaseModel):
    """Validated request body for creating or replaying a local simulation."""

    model_config = ConfigDict(extra="forbid")

    buyer_type: BuyerType
    seed: StrictInt = Field(ge=0, le=database.MAX_SAFE_INT)

    @field_validator("seed", mode="before")
    @classmethod
    def _reject_bool_seed(cls, value: Any) -> Any:
        if isinstance(value, bool):
            raise ValueError("seed must be a non-negative integer, not a boolean")
        return value


app = FastAPI(title="TechNest AI Commerce Demo API", version="1.0.0")
app.state.db_path = database.DB_PATH

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_CORS_ORIGINS,
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)


def _open_db(request: Request, *, read_only: bool):
    db_path = Path(request.app.state.db_path)
    try:
        conn = database.connect(db_path)
    except (database.DatabaseError, sqlite3.Error, OSError) as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Database unavailable") from exc
    try:
        if read_only:
            conn.execute("PRAGMA query_only = ON")
        yield conn
    finally:
        conn.close()


def get_readonly_db(request: Request):
    """Open a read-only SQLite connection per GET request and always close it."""
    yield from _open_db(request, read_only=True)


def get_writable_db(request: Request):
    """Open a writable SQLite connection per POST request and always close it."""
    yield from _open_db(request, read_only=False)


def _ensure_known_run(run_id: str) -> None:
    if run_id not in _APPROVED_RUN_IDS:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Run not found")


def _verify_run_safe(conn: sqlite3.Connection, run_id: str) -> List[Dict[str, Any]]:
    _ensure_known_run(run_id)
    try:
        return import_evidence.verify_run(conn, run_id)
    except import_evidence.NotImported as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Run not imported") from exc
    except (import_evidence.EvidenceConflict, evidence.EvidenceError) as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Evidence integrity check failed",
        ) from exc


def _run_metadata(row: sqlite3.Row) -> Dict[str, Any]:
    return {field: row[field] for field in _RUN_METADATA_FIELDS}


def _negotiation_summary(idx: int, record: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "idx": idx,
        "neg_id": record["id"],
        "buyer": record["buyer"],
        "feasible": bool(record["feasible"]),
        "ended": record["ended"],
        "rounds": record["rounds"],
        "deadlock": bool(record["deadlock"]),
        "value": record["value"],
        "margin_kept": record["margin_kept"],
        "score": record["score"],
        "policy_violations": record["policy_violations"],
        "truth_violations": record["truth_violations"],
    }


def _negotiation_detail(run_id: str, idx: int, record: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "run_id": run_id,
        "idx": idx,
        "neg_id": record["id"],
        "buyer": record["buyer"],
        "feasible": bool(record["feasible"]),
        "ended": record["ended"],
        "rounds": record["rounds"],
        "deadlock": bool(record["deadlock"]),
        "deal": record["deal"],
        "value": record["value"],
        "margin_kept": record["margin_kept"],
        "policy_violations": record["policy_violations"],
        "truth_violations": record["truth_violations"],
        "violations": record["violations"],
        "score": record["score"],
        "transcript": record["transcript"],
    }


@app.get("/api/health")
def health(conn: sqlite3.Connection = Depends(get_readonly_db)) -> Dict[str, Any]:
    """Return service health and official evaluator table counts."""
    eval_runs = conn.execute("SELECT COUNT(*) FROM eval_runs").fetchone()[0]
    eval_negotiations = conn.execute("SELECT COUNT(*) FROM eval_negotiations").fetchone()[0]
    return {
        "status": "ok",
        "database": "ready",
        "eval_runs": eval_runs,
        "eval_negotiations": eval_negotiations,
    }


@app.get("/api/policy")
def get_policy() -> Dict[str, Any]:
    """Return the official public negotiation policy."""
    _, policy = seller_bridge.load_store_and_policy()
    return {field: policy[field] for field in _POLICY_FIELDS if field in policy}


@app.get("/api/catalog")
def get_catalog(
    category: Optional[str] = Query(default=None),
    in_stock_only: bool = Query(default=False),
) -> Dict[str, Any]:
    """Return the public product catalog without seller-side cost fields."""
    store, _ = seller_bridge.load_store_and_policy()
    items = []
    for sku in sorted(store):
        item = store[sku]
        if category is not None and item["category"] != category:
            continue
        if in_stock_only and item["stock"] <= 0:
            continue
        items.append({field: item[field] for field in _CATALOG_FIELDS})
    return {"count": len(items), "items": items}


@app.get("/api/runs")
def list_runs(conn: sqlite3.Connection = Depends(get_readonly_db)) -> Dict[str, Any]:
    """Return all six verified official runs, five-seed candidate KPIs, and seed-0 baseline comparison."""
    rows = {
        row["manifest_id"]: row
        for row in conn.execute("SELECT * FROM eval_runs ORDER BY id").fetchall()
    }
    try:
        runs = []
        for manifest_id in _APPROVED_RUN_IDS:
            if manifest_id not in rows:
                raise import_evidence.NotImported("{} has not been imported".format(manifest_id))
            runs.append({
                **_run_metadata(rows[manifest_id]),
                "kpis": kpis.run_kpis(conn, manifest_id),
            })
        candidate_summary = kpis.candidate_kpis(conn)
        baseline_comparison = kpis.baseline_comparison(conn)
    except import_evidence.NotImported as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Official evidence not imported") from exc
    except (import_evidence.EvidenceConflict, evidence.EvidenceError) as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Evidence integrity check failed",
        ) from exc
    return {
        "runs": runs,
        "candidate_summary": candidate_summary,
        "baseline_comparison": baseline_comparison,
    }


@app.get("/api/runs/{run_id}")
def get_run(run_id: str, conn: sqlite3.Connection = Depends(get_readonly_db)) -> Dict[str, Any]:
    """Return verified metadata, overall KPIs, and per-buyer KPIs for one approved run."""
    _ensure_known_run(run_id)
    row = conn.execute("SELECT * FROM eval_runs WHERE manifest_id = ?", (run_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Run not imported")
    try:
        run_summary = kpis.run_kpis(conn, run_id)
        by_buyer = kpis.buyer_kpis(conn, run_id)
    except import_evidence.NotImported as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Run not imported") from exc
    except (import_evidence.EvidenceConflict, evidence.EvidenceError) as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Evidence integrity check failed",
        ) from exc
    return {
        **_run_metadata(row),
        "kpis": run_summary,
        "by_buyer": by_buyer,
    }


@app.get("/api/runs/{run_id}/negotiations")
def list_run_negotiations(
    run_id: str,
    buyer: Optional[BuyerType] = Query(default=None),
    ended: Optional[EndedType] = Query(default=None),
    feasible: Optional[bool] = Query(default=None),
    limit: int = Query(default=50, ge=1, le=210),
    offset: int = Query(default=0, ge=0),
    conn: sqlite3.Connection = Depends(get_readonly_db),
) -> Dict[str, Any]:
    """Return filtered, paginated negotiation summaries for one verified official run."""
    records = _verify_run_safe(conn, run_id)
    filtered = []
    for idx, record in enumerate(records, 1):
        if buyer is not None and record["buyer"] != buyer:
            continue
        if ended is not None and record["ended"] != ended:
            continue
        if feasible is not None and bool(record["feasible"]) is not feasible:
            continue
        filtered.append(_negotiation_summary(idx, record))
    page = filtered[offset : offset + limit]
    return {
        "run_id": run_id,
        "total": len(filtered),
        "limit": limit,
        "offset": offset,
        "items": page,
    }


@app.get("/api/runs/{run_id}/negotiations/{neg_id}")
def get_run_negotiation(
    run_id: str,
    neg_id: str,
    conn: sqlite3.Connection = Depends(get_readonly_db),
) -> Dict[str, Any]:
    """Return full verified details and transcript for one negotiation within an approved run."""
    records = _verify_run_safe(conn, run_id)
    for idx, record in enumerate(records, 1):
        if record["id"] == neg_id:
            return _negotiation_detail(run_id, idx, record)
    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Negotiation not found")


@app.post("/api/sessions", status_code=status.HTTP_201_CREATED)
def create_session(
    payload: CreateSessionRequest,
    conn: sqlite3.Connection = Depends(get_writable_db),
) -> Dict[str, Any]:
    """Run and persist a local simulation, returning only the buyer-facing view."""
    try:
        result = seller_bridge.run_simulation(payload.buyer_type, payload.seed)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    try:
        session_id, created = database.save_simulation(conn, result)
    except database.DatabaseError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Simulation storage conflict") from exc
    row = conn.execute("SELECT created_at FROM demo_sessions WHERE id = ?", (session_id,)).fetchone()
    return {
        "session_id": session_id,
        "created": created,
        "buyer_type": result.buyer_type,
        "seed": result.seed,
        "created_at": row["created_at"],
        "simulation": result.buyer_facing(),
    }


@app.get("/api/sessions")
def list_sessions(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    conn: sqlite3.Connection = Depends(get_readonly_db),
) -> Dict[str, Any]:
    """List saved local simulation sessions without exposing private traces or scores."""
    total = conn.execute("SELECT COUNT(*) FROM demo_sessions").fetchone()[0]
    rows = conn.execute(
        "SELECT id, source, playback, buyer_type, seed, outcome_json, created_at "
        "FROM demo_sessions ORDER BY id DESC LIMIT ? OFFSET ?",
        (limit, offset),
    ).fetchall()
    items = []
    for row in rows:
        outcome = json.loads(row["outcome_json"])
        items.append({
            "session_id": row["id"],
            "source": row["source"],
            "playback": row["playback"],
            "buyer_type": row["buyer_type"],
            "seed": int(row["seed"]),
            "ended": outcome["ended"],
            "rounds": outcome["rounds"],
            "created_at": row["created_at"],
        })
    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "items": items,
    }


@app.get("/api/sessions/{session_id}")
def get_session(
    session_id: int = ApiPath(ge=1),
    conn: sqlite3.Connection = Depends(get_readonly_db),
) -> Dict[str, Any]:
    """Load one saved local simulation and return only its buyer-facing view."""
    try:
        result = database.load_simulation(conn, session_id)
    except database.DatabaseError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found") from exc
    row = conn.execute("SELECT created_at FROM demo_sessions WHERE id = ?", (session_id,)).fetchone()
    return {
        "session_id": session_id,
        "buyer_type": result.buyer_type,
        "seed": result.seed,
        "created_at": row["created_at"],
        "simulation": result.buyer_facing(),
    }
