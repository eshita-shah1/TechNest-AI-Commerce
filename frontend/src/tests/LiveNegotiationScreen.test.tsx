import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { LiveNegotiationScreen } from "../components/LiveNegotiationScreen";
import {
  CATALOG_FIXTURE,
  CREATE_SESSION_FIXTURE,
  SESSIONS_LIST_FIXTURE,
  SESSION_DETAIL_FIXTURE,
} from "./fixtures";

describe("LiveNegotiationScreen", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("creates a simulation, replays turns with controls, and hides seller-private fields", async () => {
    const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/api/catalog")) {
        return Promise.resolve(new Response(JSON.stringify(CATALOG_FIXTURE), { status: 200 }));
      }
      if (url.includes("/api/sessions?")) {
        return Promise.resolve(new Response(JSON.stringify(SESSIONS_LIST_FIXTURE), { status: 200 }));
      }
      if (url.endsWith("/api/sessions") && init?.method === "POST") {
        return Promise.resolve(new Response(JSON.stringify(CREATE_SESSION_FIXTURE), { status: 201 }));
      }
      return Promise.resolve(new Response(JSON.stringify({ detail: "Not found" }), { status: 404 }));
    });
    vi.stubGlobal("fetch", fetchMock);

    const { container } = render(<LiveNegotiationScreen />);

    await waitFor(() => {
      expect(screen.getByText(/Choose a buyer type and seed above/i)).toBeInTheDocument();
    });

    expect(screen.getByTestId("provenance-badge")).toHaveTextContent("LOCAL SIMULATION · REPLAY");

    fireEvent.change(screen.getByLabelText(/Buyer type/i), { target: { value: "manipulator" } });
    fireEvent.change(screen.getByLabelText(/Seed/i), { target: { value: "3" } });
    fireEvent.click(screen.getByRole("button", { name: /Start Simulation/i }));

    await waitFor(() => {
      expect(screen.getByTestId("replay-progress")).toHaveTextContent("Showing 1 of 3 turns");
    });

    // Next turn -> 2 of 3
    fireEvent.click(screen.getByRole("button", { name: /Next turn/i }));
    expect(screen.getByTestId("replay-progress")).toHaveTextContent("Showing 2 of 3 turns");

    // Previous turn -> 1 of 3
    fireEvent.click(screen.getByRole("button", { name: /Previous turn/i }));
    expect(screen.getByTestId("replay-progress")).toHaveTextContent("Showing 1 of 3 turns");

    // Show all -> 3 of 3 and reveals Final Outcome card
    fireEvent.click(screen.getByRole("button", { name: /Show all/i }));
    expect(screen.getByTestId("replay-progress")).toHaveTextContent("Showing 3 of 3 turns");
    expect(screen.getByTestId("final-outcome-card")).toHaveTextContent("Deal reached");
    expect(screen.getByText("UrbanWalk Leather Sneakers")).toBeInTheDocument();

    // Ensure no seller-private fields are rendered
    const html = container.textContent ?? "";
    expect(html).not.toMatch(/decision_trace|seller_turns|price floor/i);
  });

  it("loads a saved session from the selector", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL) => {
        const url = String(input);
        if (url.endsWith("/api/catalog")) {
          return Promise.resolve(new Response(JSON.stringify(CATALOG_FIXTURE), { status: 200 }));
        }
        if (url.includes("/api/sessions?")) {
          return Promise.resolve(new Response(JSON.stringify(SESSIONS_LIST_FIXTURE), { status: 200 }));
        }
        if (url.endsWith("/api/sessions/1")) {
          return Promise.resolve(new Response(JSON.stringify(SESSION_DETAIL_FIXTURE), { status: 200 }));
        }
        return Promise.resolve(new Response(JSON.stringify({ detail: "Not found" }), { status: 404 }));
      }),
    );

    render(<LiveNegotiationScreen />);

    await waitFor(() => {
      expect(screen.getByLabelText(/Recent saved sessions/i)).not.toBeDisabled();
    });

    fireEvent.change(screen.getByLabelText(/Recent saved sessions/i), { target: { value: "1" } });

    await waitFor(() => {
      expect(screen.getByTestId("final-outcome-card")).toBeInTheDocument();
    });
    expect(screen.getByTestId("replay-progress")).toHaveTextContent("Showing 3 of 3 turns");
  });
});
