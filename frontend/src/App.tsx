import { useState } from "react";
import { LiveNegotiationScreen } from "./components/LiveNegotiationScreen";
import { OverviewScreen } from "./components/OverviewScreen";
import { ConnectionProvider, useConnectionStatus } from "./context/ConnectionContext";

type Screen = "overview" | "live";

function AppShell() {
  const [activeScreen, setActiveScreen] = useState<Screen>("overview");
  const { status, health, retryHealth } = useConnectionStatus();

  const statusLabel =
    status === "connected" ? "API Connected" : status === "offline" ? "API Offline" : "Connecting...";

  return (
    <div className="app-shell">
      <aside className="sidebar" aria-label="Primary navigation">
        <div>
          <div className="brand-block">
            <p className="brand-title">TechNest AI Commerce</p>
            <p className="brand-subtitle">B2B Negotiation Seller</p>
          </div>
          <nav className="nav-list">
            <button
              type="button"
              className={`nav-button ${activeScreen === "overview" ? "active" : ""}`}
              aria-current={activeScreen === "overview" ? "page" : undefined}
              onClick={() => setActiveScreen("overview")}
            >
              <span>Overview</span>
            </button>
            <button
              type="button"
              className={`nav-button ${activeScreen === "live" ? "active" : ""}`}
              aria-current={activeScreen === "live" ? "page" : undefined}
              onClick={() => setActiveScreen("live")}
            >
              <span>Live Negotiation</span>
            </button>
          </nav>
        </div>

        <div className="sidebar-footer" data-testid="api-status-footer">
          <div className="health-row">
            <span className={`health-dot ${status}`} aria-hidden="true" />
            <span data-testid="api-status-label">{statusLabel}</span>
            {status === "offline" ? (
              <button
                type="button"
                className="btn-inline"
                onClick={() => void retryHealth()}
              >
                Retry
              </button>
            ) : null}
          </div>
          {status === "connected" && health ? (
            <div className="health-meta">
              {health.eval_runs} runs · {health.eval_negotiations} negotiations
            </div>
          ) : null}
        </div>
      </aside>

      <main className="main-area">
        {activeScreen === "overview" ? <OverviewScreen /> : <LiveNegotiationScreen />}
      </main>
    </div>
  );
}

export default function App() {
  return (
    <ConnectionProvider>
      <AppShell />
    </ConnectionProvider>
  );
}
