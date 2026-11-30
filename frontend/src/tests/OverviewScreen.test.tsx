import { render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { OverviewScreen } from "../components/OverviewScreen";
import { RUNS_FIXTURE, RUN_DETAIL_SEED0_FIXTURE } from "./fixtures";

describe("OverviewScreen", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("shows loading state then renders official KPI values, comparison, five-seed summary, and buyer breakdown", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL) => {
        const url = String(input);
        if (url.endsWith("/api/runs")) {
          return Promise.resolve(new Response(JSON.stringify(RUNS_FIXTURE), { status: 200 }));
        }
        if (url.endsWith("/api/runs/public-seed0")) {
          return Promise.resolve(new Response(JSON.stringify(RUN_DETAIL_SEED0_FIXTURE), { status: 200 }));
        }
        return Promise.resolve(new Response(JSON.stringify({ detail: "Not found" }), { status: 404 }));
      }),
    );

    render(<OverviewScreen />);
    expect(screen.getByText(/Loading official evaluator runs/i)).toBeInTheDocument();

    await waitFor(() => {
      expect(screen.getByTestId("kpi-score")).toHaveTextContent("49.24873521651954");
      expect(screen.getByText("Cooperative")).toBeInTheDocument();
    });

    expect(screen.getByTestId("provenance-badge")).toHaveTextContent("EVALUATOR RESULT");
    expect(screen.getByTestId("candidate-seed0-score")).toHaveTextContent("49.24873521651954");
    expect(screen.getByTestId("baseline-seed0-score")).toHaveTextContent("48.48999517099441");
    expect(screen.getByTestId("candidate-five-seed-mean")).toHaveTextContent("47.14952033283138");
    expect(screen.getByTestId("tradeoff-summary")).toHaveTextContent(/12 fewer deals \(147 vs 159\)/i);
    expect(screen.getByText("Hard bargainer")).toBeInTheDocument();
    expect(screen.getByText("Manipulator")).toBeInTheDocument();
    expect(screen.getByText(/Aggregate mean score across 1050 negotiations/i)).toBeInTheDocument();
    // Raw seller_label path must never be displayed
    expect(screen.queryByText(/technest_seller\.py/i)).not.toBeInTheDocument();
  });

  it("preserves fallback state when buyer breakdown data is genuinely unavailable", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL) => {
        const url = String(input);
        if (url.endsWith("/api/runs")) {
          return Promise.resolve(new Response(JSON.stringify(RUNS_FIXTURE), { status: 200 }));
        }
        if (url.endsWith("/api/runs/public-seed0")) {
          return Promise.resolve(
            new Response(
              JSON.stringify({ ...RUNS_FIXTURE.runs[0], kpis: RUNS_FIXTURE.runs[0].kpis, by_buyer: undefined }),
              { status: 200 },
            ),
          );
        }
        return Promise.resolve(new Response(JSON.stringify({ detail: "Not found" }), { status: 404 }));
      }),
    );

    render(<OverviewScreen />);
    await waitFor(() => {
      expect(screen.getByText(/Select a run to view buyer-type breakdown/i)).toBeInTheDocument();
    });
  });

  it("shows error state without fake KPI data when the API fails", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Network error")));

    render(<OverviewScreen />);

    await waitFor(() => {
      expect(screen.getByRole("alert")).toBeInTheDocument();
    });
    expect(screen.queryByTestId("kpi-score")).not.toBeInTheDocument();
    expect(screen.queryByText("49.24873521651954")).not.toBeInTheDocument();
  });

  it("shows empty state when zero official runs are returned", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(
          JSON.stringify({
            runs: [],
            candidate_summary: RUNS_FIXTURE.candidate_summary,
            baseline_comparison: RUNS_FIXTURE.baseline_comparison,
          }),
          { status: 200 },
        ),
      ),
    );

    render(<OverviewScreen />);
    await waitFor(() => {
      expect(screen.getByText(/No official evaluator runs have been imported yet/i)).toBeInTheDocument();
    });
  });
});
