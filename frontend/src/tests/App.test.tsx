import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import App from "../App";
import {
  CATALOG_FIXTURE,
  HEALTH_FIXTURE,
  RUNS_FIXTURE,
  RUN_DETAIL_SEED0_FIXTURE,
  SESSIONS_LIST_FIXTURE,
} from "./fixtures";

describe("App navigation", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("navigates between Overview and Live Negotiation screens", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL) => {
        const url = String(input);
        if (url.endsWith("/api/health")) {
          return Promise.resolve(new Response(JSON.stringify(HEALTH_FIXTURE), { status: 200 }));
        }
        if (url.endsWith("/api/runs")) {
          return Promise.resolve(new Response(JSON.stringify(RUNS_FIXTURE), { status: 200 }));
        }
        if (url.endsWith("/api/runs/public-seed0")) {
          return Promise.resolve(new Response(JSON.stringify(RUN_DETAIL_SEED0_FIXTURE), { status: 200 }));
        }
        if (url.endsWith("/api/catalog")) {
          return Promise.resolve(new Response(JSON.stringify(CATALOG_FIXTURE), { status: 200 }));
        }
        if (url.includes("/api/sessions?")) {
          return Promise.resolve(new Response(JSON.stringify(SESSIONS_LIST_FIXTURE), { status: 200 }));
        }
        return Promise.resolve(new Response(JSON.stringify({ detail: "Not found" }), { status: 404 }));
      }),
    );

    render(<App />);

    await waitFor(() => {
      expect(screen.getByText("API Connected")).toBeInTheDocument();
    });

    expect(screen.getByRole("heading", { name: "Overview" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Live Negotiation" }));

    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "Live Negotiation" })).toBeInTheDocument();
    });
  });
});
