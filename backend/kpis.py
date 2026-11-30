"""TechNest demo: KPIs from the official evaluator evidence.

Every number comes from the kit's own ``evaluate.summarise()``. Nothing is recalculated here, and no KPI is stored.
Each call first checks the stored evidence with ``verify_run()``, so changed evidence raises an error instead of
producing a KPI. Local simulations (the ``demo_*`` tables) are never read.

Missing evidence raises ``import_evidence.NotImported``. ``summarise()`` already multiplies ``score`` by 100.
"""
from backend import import_evidence
from backend.seller_bridge import buyers, evaluate

CANDIDATE_IDS = tuple("public-seed{}".format(seed) for seed in range(5))
BASELINE_ID = "baseline-seed0"


def run_kpis(conn, manifest_id):
    """KPIs for one approved run."""
    return evaluate.summarise(import_evidence.verify_run(conn, manifest_id))


def buyer_kpis(conn, manifest_id):
    """KPIs for each public buyer type in one approved run."""
    records = import_evidence.verify_run(conn, manifest_id)
    return {name: evaluate.summarise([r for r in records if r["buyer"] == name]) for name in buyers.BUYERS}


def candidate_kpis(conn):
    """KPIs for all 1,050 candidate negotiations (seeds 0-4). Needs all five runs, and never uses the baseline.

    Every run has 210 negotiations, so the score is also the mean of the five seed scores. Margin kept and the
    deal rate where a deal was possible are worked out over all the records, not by averaging the five seeds.
    """
    records = []
    for manifest_id in CANDIDATE_IDS:
        records += import_evidence.verify_run(conn, manifest_id)
    return evaluate.summarise(records)


def baseline_comparison(conn):
    """The candidate and the kit's baseline seller on seed 0, the only seed with approved baseline evidence."""
    return {"seed": 0, "candidate": run_kpis(conn, CANDIDATE_IDS[0]), "baseline": run_kpis(conn, BASELINE_ID)}
