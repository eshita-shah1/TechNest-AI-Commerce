import { describe, expect, it, vi, afterEach } from "vitest";
import { ApiError, createSession, fetchRuns } from "../api/client";
import { CREATE_SESSION_FIXTURE, RUNS_FIXTURE } from "./fixtures";

describe("API client", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("returns parsed JSON on success", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify(RUNS_FIXTURE), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);

    const result = await fetchRuns();
    expect(result.runs).toHaveLength(6);
    expect(result.candidate_summary.score).toBe(47.14952033283138);
    expect(fetchMock).toHaveBeenCalledWith("http://127.0.0.1:8000/api/runs", expect.any(Object));
  });

  it("posts JSON payload when creating a session", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify(CREATE_SESSION_FIXTURE), {
        status: 201,
        headers: { "Content-Type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);

    const res = await createSession({ buyer_type: "manipulator", seed: 3 });
    expect(res.session_id).toBe(1);
    expect(fetchMock).toHaveBeenCalledWith(
      "http://127.0.0.1:8000/api/sessions",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({ buyer_type: "manipulator", seed: 3 }),
      }),
    );
  });

  it("throws ApiError with safe server detail on HTTP errors", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(JSON.stringify({ detail: "Run not found" }), {
          status: 404,
          headers: { "Content-Type": "application/json" },
        }),
      ),
    );

    await expect(fetchRuns()).rejects.toMatchObject({
      name: "ApiError",
      message: "Run not found",
      status: 404,
    });
  });

  it("throws ApiError when the network request fails", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));

    await expect(fetchRuns()).rejects.toBeInstanceOf(ApiError);
  });
});
