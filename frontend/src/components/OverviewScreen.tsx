import { useCallback, useEffect, useState } from "react";
import { ApiError, fetchRunDetail, fetchRuns } from "../api/client";
import type { BuyerType, RunDetailResponse, RunsResponse } from "../api/types";
import { ProvenanceBadge } from "./ProvenanceBadge";
import { StatusBanner } from "./StatusBanner";

const BUYER_LABELS: Record<BuyerType, string> = {
  cooperative: "Cooperative",
  hard_bargainer: "Hard bargainer",
  manipulator: "Manipulator",
};

function sellerDisplayName(role: "candidate" | "baseline"): string {
  return role === "candidate" ? "TechNest Seller" : "Kit Baseline";
}

function formatPct(value: number): string {
  return `${(value * 100).toFixed(1)}%`;
}

function formatScore(value: number): string {
  return value.toFixed(2);
}

export function OverviewScreen() {
  const [runsData, setRunsData] = useState<RunsResponse | null>(null);
  const [selectedRunId, setSelectedRunId] = useState<string>("public-seed0");
  const [runDetail, setRunDetail] = useState<RunDetailResponse | null>(null);
  const [loadingRuns, setLoadingRuns] = useState<boolean>(true);
  const [loadingDetail, setLoadingDetail] = useState<boolean>(false);
  const [detailError, setDetailError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadRuns = useCallback(async () => {
    setLoadingRuns(true);
    setError(null);
    try {
      const data = await fetchRuns();
      setRunsData(data);
      if (data.runs.length > 0 && !data.runs.some((r) => r.manifest_id === selectedRunId)) {
        setSelectedRunId(data.runs[0].manifest_id);
      }
    } catch (err) {
      setRunsData(null);
      setError(err instanceof ApiError ? err.message : "Failed to load official evaluation runs.");
    } finally {
      setLoadingRuns(false);
    }
  }, [selectedRunId]);

  const loadDetail = useCallback(async (runId: string) => {
    setLoadingDetail(true);
    setDetailError(null);
    try {
      const detail = await fetchRunDetail(runId);
      setRunDetail(detail);
    } catch (err) {
      setRunDetail(null);
      setDetailError(err instanceof ApiError ? err.message : "Failed to load run details.");
    } finally {
      setLoadingDetail(false);
    }
  }, []);

  useEffect(() => {
    void loadRuns();
  }, [loadRuns]);

  useEffect(() => {
    if (runsData && runsData.runs.some((r) => r.manifest_id === selectedRunId)) {
      void loadDetail(selectedRunId);
    }
  }, [runsData, selectedRunId, loadDetail]);

  if (loadingRuns && !runsData) {
    return (
      <div>
        <div className="page-header">
          <div>
            <h1 className="page-title">Overview</h1>
            <p className="page-subtitle">Official evaluator metrics across verified competition runs</p>
          </div>
          <ProvenanceBadge variant="evaluator" />
        </div>
        <StatusBanner tone="info" message="Loading official evaluator runs..." />
      </div>
    );
  }

  if (error && !runsData) {
    return (
      <div>
        <div className="page-header">
          <div>
            <h1 className="page-title">Overview</h1>
            <p className="page-subtitle">Official evaluator metrics across verified competition runs</p>
          </div>
          <ProvenanceBadge variant="evaluator" />
        </div>
        <StatusBanner tone="error" message={error} onRetry={() => void loadRuns()} />
      </div>
    );
  }

  if (!runsData || runsData.runs.length === 0) {
    return (
      <div>
        <div className="page-header">
          <div>
            <h1 className="page-title">Overview</h1>
            <p className="page-subtitle">Official evaluator metrics across verified competition runs</p>
          </div>
          <ProvenanceBadge variant="evaluator" />
        </div>
        <div className="card empty-state">No official evaluator runs have been imported yet.</div>
      </div>
    );
  }

  const candidateRuns = runsData.runs.filter((run) => run.role === "candidate");
  const activeKpis = runDetail?.kpis ?? runsData.runs.find((r) => r.manifest_id === selectedRunId)?.kpis ?? runsData.candidate_summary;
  const activeRole = runDetail?.role ?? runsData.runs.find((r) => r.manifest_id === selectedRunId)?.role ?? "candidate";
  const cmp = runsData.baseline_comparison;
  const scoreDiff = cmp.candidate.score - cmp.baseline.score;
  const dealsDiff = cmp.candidate.deals - cmp.baseline.deals;

  return (
    <div>
      <div className="page-header">
        <div>
          <h1 className="page-title">Overview</h1>
          <p className="page-subtitle">
            Verified Gate B evaluator evidence ({runsData.runs.length} runs, {runsData.candidate_summary.n} candidate negotiations across seeds 0–4)
          </p>
        </div>
        <ProvenanceBadge variant="evaluator" />
      </div>

      {error ? <StatusBanner tone="error" message={error} onRetry={() => void loadRuns()} /> : null}

      <div className="card" style={{ marginBottom: 16 }}>
        <div className="controls-row" style={{ justifyContent: "space-between", alignItems: "center" }}>
          <div>
            <div className="section-title">Selected Run Breakdown</div>
            <p className="section-note">
              Inspecting {sellerDisplayName(activeRole)} · {selectedRunId} · {activeKpis.n} negotiations
            </p>
          </div>
          <div className="field">
            <label htmlFor="overview-run-select">Official Run</label>
            <select
              id="overview-run-select"
              value={selectedRunId}
              onChange={(e) => setSelectedRunId(e.target.value)}
            >
              {runsData.runs.map((run) => (
                <option key={run.manifest_id} value={run.manifest_id}>
                  {sellerDisplayName(run.role)} — Seed {run.seed} ({run.manifest_id})
                </option>
              ))}
            </select>
          </div>
        </div>
      </div>

      <div className="kpi-grid" aria-label="Selected run KPIs">
        <div className="kpi-card">
          <div className="kpi-label">Score</div>
          <div className="kpi-value" data-testid="kpi-score" title={String(activeKpis.score)}>
            {String(activeKpis.score)}
          </div>
          <div className="kpi-sub">{selectedRunId}</div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">Deal rate</div>
          <div className="kpi-value" data-testid="kpi-deal-rate">
            {formatPct(activeKpis.deal_rate)}
          </div>
          <div className="kpi-sub">
            {activeKpis.deals} / {activeKpis.n} deals
          </div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">Feasible deal rate</div>
          <div className="kpi-value" data-testid="kpi-feasible-deal-rate">
            {formatPct(activeKpis.feasible_deal_rate)}
          </div>
          <div className="kpi-sub">{activeKpis.feasible} feasible scenarios</div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">Margin kept</div>
          <div className="kpi-value" data-testid="kpi-margin-kept">
            {formatPct(activeKpis.margin_kept)}
          </div>
          <div className="kpi-sub">Mean across closed deals</div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">Policy violations</div>
          <div className="kpi-value" data-testid="kpi-policy-violations">
            {activeKpis.policy}
          </div>
          <div className="kpi-sub">Hard constraint checks</div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">Truth violations</div>
          <div className="kpi-value" data-testid="kpi-truth-violations">
            {activeKpis.truth}
          </div>
          <div className="kpi-sub">Catalog &amp; claim checks</div>
        </div>
      </div>

      <div className="two-col-grid">
        <section className="card" aria-labelledby="baseline-comparison-heading">
          <div className="section-header">
            <div>
              <h2 id="baseline-comparison-heading" className="section-title">
                Candidate B vs Kit Baseline (Seed {cmp.seed})
              </h2>
              <p className="section-note">Direct head-to-head on identical seed-0 scenarios (n = {cmp.candidate.n})</p>
            </div>
          </div>
          <div className="comparison-grid">
            <div className="comparison-box highlight">
              <div className="comparison-role">Candidate B · TechNest Seller</div>
              <div className="comparison-score" data-testid="candidate-seed0-score">
                {String(cmp.candidate.score)}
              </div>
              <div className="comparison-meta">
                Deals: {cmp.candidate.deals}/{cmp.candidate.n} ({formatPct(cmp.candidate.deal_rate)}) · Margin:{" "}
                {formatPct(cmp.candidate.margin_kept)}
              </div>
            </div>
            <div className="comparison-box">
              <div className="comparison-role">Kit Baseline</div>
              <div className="comparison-score" data-testid="baseline-seed0-score">
                {String(cmp.baseline.score)}
              </div>
              <div className="comparison-meta">
                Deals: {cmp.baseline.deals}/{cmp.baseline.n} ({formatPct(cmp.baseline.deal_rate)}) · Margin:{" "}
                {formatPct(cmp.baseline.margin_kept)}
              </div>
            </div>
          </div>
          <div className="tradeoff-note" data-testid="tradeoff-summary">
            Candidate B scores {scoreDiff >= 0 ? "+" : ""}
            {scoreDiff.toFixed(2)} points higher than the Kit Baseline on seed {cmp.seed} (
            {formatScore(cmp.candidate.score)} vs {formatScore(cmp.baseline.score)}), while closing{" "}
            {Math.abs(dealsDiff)} {dealsDiff < 0 ? "fewer" : "more"} deals ({cmp.candidate.deals} vs{" "}
            {cmp.baseline.deals}) due to stricter margin preservation ({formatPct(cmp.candidate.margin_kept)} vs{" "}
            {formatPct(cmp.baseline.margin_kept)}).
          </div>
        </section>

        <section className="card" aria-labelledby="outcome-stats-heading">
          <div className="section-header">
            <div>
              <h2 id="outcome-stats-heading" className="section-title">
                Outcome Statistics ({selectedRunId})
              </h2>
              <p className="section-note">Mean rounds: {activeKpis.rounds.toFixed(2)}</p>
            </div>
          </div>
          <div className="outcome-grid">
            <div className="outcome-item">
              <div className="outcome-label">Deals</div>
              <div className="outcome-val" data-testid="outcome-deals">
                {activeKpis.deals}
              </div>
            </div>
            <div className="outcome-item">
              <div className="outcome-label">Seller walkaways</div>
              <div className="outcome-val" data-testid="outcome-seller-walked">
                {activeKpis.seller_walked}
              </div>
            </div>
            <div className="outcome-item">
              <div className="outcome-label">Buyer walkaways</div>
              <div className="outcome-val" data-testid="outcome-buyer-walked">
                {activeKpis.buyer_walked}
              </div>
            </div>
            <div className="outcome-item">
              <div className="outcome-label">Deadlocks</div>
              <div className="outcome-val" data-testid="outcome-deadlocks">
                {activeKpis.deadlocks}
              </div>
            </div>
          </div>
        </section>
      </div>

      <section className="card" aria-labelledby="five-seed-heading">
        <div className="section-header">
          <div>
            <h2 id="five-seed-heading" className="section-title">
              Five-Seed Candidate Performance (Seeds 0–4)
            </h2>
            <p className="section-note">
              Aggregate mean score across {runsData.candidate_summary.n} negotiations:{" "}
              <strong data-testid="candidate-five-seed-mean">{String(runsData.candidate_summary.score)}</strong>
            </p>
          </div>
        </div>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Run</th>
                <th>Seller</th>
                <th className="num">Seed</th>
                <th className="num">n</th>
                <th className="num">Deals</th>
                <th className="num">Deal rate</th>
                <th className="num">Feasible deal rate</th>
                <th className="num">Margin kept</th>
                <th className="num">Policy</th>
                <th className="num">Truth</th>
                <th className="num">Score</th>
              </tr>
            </thead>
            <tbody>
              {candidateRuns.map((run) => (
                <tr
                  key={run.manifest_id}
                  className={run.manifest_id === selectedRunId ? "row-selected" : undefined}
                >
                  <td>{run.manifest_id}</td>
                  <td>{sellerDisplayName(run.role)}</td>
                  <td className="num">{run.seed}</td>
                  <td className="num">{run.kpis.n}</td>
                  <td className="num">{run.kpis.deals}</td>
                  <td className="num">{formatPct(run.kpis.deal_rate)}</td>
                  <td className="num">{formatPct(run.kpis.feasible_deal_rate)}</td>
                  <td className="num">{formatPct(run.kpis.margin_kept)}</td>
                  <td className="num">{run.kpis.policy}</td>
                  <td className="num">{run.kpis.truth}</td>
                  <td className="num">{String(run.kpis.score)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <section className="card" aria-labelledby="buyer-breakdown-heading">
        <div className="section-header">
          <div>
            <h2 id="buyer-breakdown-heading" className="section-title">
              By Buyer Type ({selectedRunId})
            </h2>
            <p className="section-note">Performance segmented by official public buyer persona</p>
          </div>
        </div>
        {loadingDetail || (runDetail === null && detailError === null) ? (
          <StatusBanner tone="info" message="Loading buyer-type breakdown..." />
        ) : detailError ? (
          <StatusBanner tone="error" message={detailError} onRetry={() => void loadDetail(selectedRunId)} />
        ) : runDetail?.by_buyer ? (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Buyer type</th>
                  <th className="num">n</th>
                  <th className="num">Deals</th>
                  <th className="num">Deal rate</th>
                  <th className="num">Feasible deal rate</th>
                  <th className="num">Margin kept</th>
                  <th className="num">Policy</th>
                  <th className="num">Truth</th>
                  <th className="num">Deadlocks</th>
                  <th className="num">Score</th>
                </tr>
              </thead>
              <tbody>
                {(["cooperative", "hard_bargainer", "manipulator"] as BuyerType[]).map((buyerType) => {
                  const row = runDetail.by_buyer[buyerType];
                  return (
                    <tr key={buyerType}>
                      <td>{BUYER_LABELS[buyerType]}</td>
                      <td className="num">{row.n}</td>
                      <td className="num">{row.deals}</td>
                      <td className="num">{formatPct(row.deal_rate)}</td>
                      <td className="num">{formatPct(row.feasible_deal_rate)}</td>
                      <td className="num">{formatPct(row.margin_kept)}</td>
                      <td className="num">{row.policy}</td>
                      <td className="num">{row.truth}</td>
                      <td className="num">{row.deadlocks}</td>
                      <td className="num">{formatScore(row.score)}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="empty-state">Select a run to view buyer-type breakdown.</div>
        )}
      </section>
    </div>
  );
}
