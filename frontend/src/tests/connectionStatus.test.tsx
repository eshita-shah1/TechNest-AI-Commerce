import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App from "../App";
import { ApiError, fetchRunDetail, fetchRuns, resetRequestSequenceForTests } from "../api/client";
import { ConnectionProvider, HEALTH_POLL_INTERVAL_MS, useConnectionStatus } from "../context/ConnectionContext";
import {
  CATALOG_FIXTURE,
  HEALTH_FIXTURE,
  RUNS_FIXTURE,
  RUN_DETAIL_SEED0_FIXTURE,
  SESSIONS_LIST_FIXTURE,
} from "./fixtures";

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

function StatusHarness() {
  const { status, retryHealth } = useConnectionStatus();
  return (
    <div>
      <span data-testid="harness-status">{status}</span>
      <button type="button" onClick={() => void retryHealth()}>
        Manual Retry
      </button>
    </div>
  );
}

describe("Shared API connection status", () => {
  beforeEach(() => {
    resetRequestSequenceForTests();
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    Object.defineProperty(document, "visibilityState", { value: "visible", configurable: true });
  });

  it("transitions from Connecting... to API Connected on startup and stays accurate across navigation", async () => {
    const healthDeferred = deferred<Response>();
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL) => {
        const url = String(input);
        if (url.endsWith("/api/health")) {
          return healthDeferred.promise;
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
    expect(screen.getByTestId("api-status-label")).toHaveTextContent("Connecting...");

    await act(async () => {
      healthDeferred.resolve(new Response(JSON.stringify(HEALTH_FIXTURE), { status: 200 }));
    });

    await waitFor(() => {
      expect(screen.getByTestId("api-status-label")).toHaveTextContent("API Connected");
    });

    fireEvent.click(screen.getByRole("button", { name: "Live Negotiation" }));
    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "Live Negotiation" })).toBeInTheDocument();
    });
    expect(screen.getByTestId("api-status-label")).toHaveTextContent("API Connected");
  });

  it("shows API Offline on network failure and recovers via manual Retry", async () => {
    let failHealth = true;
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL) => {
        const url = String(input);
        if (url.endsWith("/api/health")) {
          if (failHealth) {
            return Promise.reject(new TypeError("Network error"));
          }
          return Promise.resolve(new Response(JSON.stringify(HEALTH_FIXTURE), { status: 200 }));
        }
        return Promise.reject(new TypeError("Network error"));
      }),
    );

    render(<App />);
    await waitFor(() => {
      expect(screen.getByTestId("api-status-label")).toHaveTextContent("API Offline");
    });

    failHealth = false;
    fireEvent.click(screen.getByTestId("api-status-footer").querySelector("button")!);

    await waitFor(() => {
      expect(screen.getByTestId("api-status-label")).toHaveTextContent("API Connected");
    });
  });

  it("recovers to connected when a child API request succeeds, and treats 400/404/422/500 as reachable", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL) => {
        const url = String(input);
        if (url.endsWith("/api/health")) {
          return Promise.reject(new TypeError("Network error"));
        }
        if (url.endsWith("/api/runs")) {
          return Promise.resolve(new Response(JSON.stringify(RUNS_FIXTURE), { status: 200 }));
        }
        return Promise.resolve(new Response(JSON.stringify({ detail: "Not found" }), { status: 404 }));
      }),
    );

    render(
      <ConnectionProvider>
        <StatusHarness />
      </ConnectionProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId("harness-status")).toHaveTextContent("offline");
    });

    // Child API request succeeds -> restores connected
    await act(async () => {
      await fetchRuns();
    });
    expect(screen.getByTestId("harness-status")).toHaveTextContent("connected");

    // 400, 404, 422, 500 propagate ApiError and keep API connected
    for (const statusCode of [400, 404, 422, 500]) {
      vi.stubGlobal(
        "fetch",
        vi.fn().mockResolvedValue(
          new Response(JSON.stringify({ detail: `Error ${statusCode}` }), { status: statusCode }),
        ),
      );
      await act(async () => {
        await expect(fetchRunDetail("unknown")).rejects.toMatchObject({
          name: "ApiError",
          status: statusCode,
          message: `Error ${statusCode}`,
        });
      });
      expect(screen.getByTestId("harness-status")).toHaveTextContent("connected");
    }

    // 503 Service Unavailable marks offline and still propagates ApiError
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(new Response(JSON.stringify({ detail: "Database unavailable" }), { status: 503 })),
    );
    await act(async () => {
      await expect(fetchRuns()).rejects.toBeInstanceOf(ApiError);
    });
    expect(screen.getByTestId("harness-status")).toHaveTextContent("offline");
  });

  it("polls every 10 seconds, rechecks on visibilitychange, and prevents overlapping health requests", async () => {
    vi.useFakeTimers();
    let healthCalls = 0;
    let pendingHealth: ReturnType<typeof deferred<Response>> | null = null;

    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL) => {
        if (String(input).endsWith("/api/health")) {
          healthCalls += 1;
          pendingHealth = deferred<Response>();
          return pendingHealth.promise;
        }
        return Promise.resolve(new Response(JSON.stringify({}), { status: 200 }));
      }),
    );

    const { unmount } = render(
      <ConnectionProvider>
        <StatusHarness />
      </ConnectionProvider>,
    );

    expect(healthCalls).toBe(1);

    // Triggering visibilitychange while first health check is still in flight must NOT overlap
    Object.defineProperty(document, "visibilityState", { value: "visible", configurable: true });
    document.dispatchEvent(new Event("visibilitychange"));
    expect(healthCalls).toBe(1);

    // Resolve first health check
    await act(async () => {
      pendingHealth!.resolve(new Response(JSON.stringify(HEALTH_FIXTURE), { status: 200 }));
    });

    // Advance 10 seconds -> second poll fires
    await act(async () => {
      await vi.advanceTimersByTimeAsync(HEALTH_POLL_INTERVAL_MS);
    });
    expect(healthCalls).toBe(2);

    await act(async () => {
      pendingHealth!.resolve(new Response(JSON.stringify(HEALTH_FIXTURE), { status: 200 }));
    });

    // Visibility change to visible triggers another check when idle
    document.dispatchEvent(new Event("visibilitychange"));
    expect(healthCalls).toBe(3);

    await act(async () => {
      pendingHealth!.resolve(new Response(JSON.stringify(HEALTH_FIXTURE), { status: 200 }));
    });

    // Unmount cleans up interval and listener
    unmount();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(HEALTH_POLL_INTERVAL_MS * 2);
    });
    document.dispatchEvent(new Event("visibilitychange"));
    expect(healthCalls).toBe(3);
  });

  it("ignores stale responses in both directions using monotonic request sequence", async () => {
    const seq1Health = deferred<Response>();
    const seq2Child = deferred<Response>();

    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL) => {
        const url = String(input);
        if (url.endsWith("/api/health")) {
          return seq1Health.promise;
        }
        if (url.endsWith("/api/runs")) {
          return seq2Child.promise;
        }
        return Promise.resolve(new Response(JSON.stringify({}), { status: 200 }));
      }),
    );

    render(
      <ConnectionProvider>
        <StatusHarness />
      </ConnectionProvider>,
    );

    // Start seq 2 child request while seq 1 health is still in flight
    let childPromise!: Promise<unknown>;
    act(() => {
      childPromise = fetchRuns();
    });

    // seq 2 succeeds first -> connected
    await act(async () => {
      seq2Child.resolve(new Response(JSON.stringify(RUNS_FIXTURE), { status: 200 }));
      await childPromise;
    });
    expect(screen.getByTestId("harness-status")).toHaveTextContent("connected");

    // Stale seq 1 health failure arrives later -> must NOT overwrite connected
    await act(async () => {
      seq1Health.reject(new TypeError("Stale network failure"));
    });
    expect(screen.getByTestId("harness-status")).toHaveTextContent("connected");

    // Now test the reverse direction: older success (seq 3) must NOT overwrite newer failure (seq 4)
    const seq3ChildSuccess = deferred<Response>();
    const seq4ChildFailure = deferred<Response>();
    let callCount = 0;
    vi.stubGlobal(
      "fetch",
      vi.fn(() => {
        callCount += 1;
        return callCount === 1 ? seq3ChildSuccess.promise : seq4ChildFailure.promise;
      }),
    );

    let p3!: Promise<unknown>;
    let p4!: Promise<unknown>;
    act(() => {
      p3 = fetchRuns();
      p4 = fetchRuns();
    });

    // seq 4 fails first -> offline
    await act(async () => {
      seq4ChildFailure.reject(new TypeError("Newer network failure"));
      await expect(p4).rejects.toBeInstanceOf(ApiError);
    });
    expect(screen.getByTestId("harness-status")).toHaveTextContent("offline");

    // Stale seq 3 success arrives later -> must NOT overwrite offline
    await act(async () => {
      seq3ChildSuccess.resolve(new Response(JSON.stringify(RUNS_FIXTURE), { status: 200 }));
      await p3;
    });
    expect(screen.getByTestId("harness-status")).toHaveTextContent("offline");
  });
});
