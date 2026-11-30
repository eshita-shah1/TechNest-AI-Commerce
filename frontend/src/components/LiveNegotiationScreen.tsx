import { FormEvent, useCallback, useEffect, useMemo, useState } from "react";
import {
  ApiError,
  createSession,
  fetchCatalog,
  fetchSessionDetail,
  fetchSessions,
} from "../api/client";
import type {
  BuyerFacingSimulation,
  BuyerType,
  CatalogItem,
  SessionSummary,
} from "../api/types";
import { ProvenanceBadge } from "./ProvenanceBadge";
import { StatusBanner } from "./StatusBanner";

interface ActiveSession {
  sessionId: number;
  buyerType: BuyerType;
  seed: number;
  createdAt: string;
  simulation: BuyerFacingSimulation;
}

const BUYER_OPTIONS: { value: BuyerType; label: string }[] = [
  { value: "cooperative", label: "Cooperative" },
  { value: "hard_bargainer", label: "Hard bargainer" },
  { value: "manipulator", label: "Manipulator" },
];

function formatInr(amount: number): string {
  return `₹${amount.toLocaleString("en-IN")}`;
}

function formatEndedLabel(ended: string): string {
  switch (ended) {
    case "deal":
      return "Deal reached";
    case "seller_walked":
      return "Seller walked away";
    case "buyer_walked":
      return "Buyer walked away";
    case "deadlock":
      return "Deadlock";
    default:
      return ended;
  }
}

export function LiveNegotiationScreen() {
  const [buyerType, setBuyerType] = useState<BuyerType>("manipulator");
  const [seedInput, setSeedInput] = useState<string>("0");
  const [catalogMap, setCatalogMap] = useState<Record<string, CatalogItem>>({});
  const [sessions, setSessions] = useState<SessionSummary[]>([]);
  const [activeSession, setActiveSession] = useState<ActiveSession | null>(null);
  const [visibleCount, setVisibleCount] = useState<number>(0);
  const [isPlaying, setIsPlaying] = useState<boolean>(false);
  const [loadingInit, setLoadingInit] = useState<boolean>(true);
  const [submitting, setSubmitting] = useState<boolean>(false);
  const [loadingSession, setLoadingSession] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);

  const loadInitialData = useCallback(async () => {
    setLoadingInit(true);
    setError(null);
    try {
      const [catalogRes, sessionsRes] = await Promise.all([fetchCatalog(), fetchSessions()]);
      const nextCatalog: Record<string, CatalogItem> = {};
      for (const item of catalogRes.items) {
        nextCatalog[item.sku] = item;
      }
      setCatalogMap(nextCatalog);
      setSessions(sessionsRes.items);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load catalog or saved sessions.");
    } finally {
      setLoadingInit(false);
    }
  }, []);

  useEffect(() => {
    void loadInitialData();
  }, [loadInitialData]);

  const totalMessages = activeSession?.simulation.messages.length ?? 0;

  useEffect(() => {
    if (!isPlaying || !activeSession) {
      return;
    }
    if (visibleCount >= totalMessages) {
      setIsPlaying(false);
      return;
    }
    const timer = window.setInterval(() => {
      setVisibleCount((prev) => {
        if (prev + 1 >= totalMessages) {
          setIsPlaying(false);
          return totalMessages;
        }
        return prev + 1;
      });
    }, 650);
    return () => window.clearInterval(timer);
  }, [isPlaying, activeSession, visibleCount, totalMessages]);

  const parsedSeed = useMemo(() => {
    if (!/^\d+$/.test(seedInput.trim())) {
      return null;
    }
    const n = Number(seedInput.trim());
    if (!Number.isSafeInteger(n) || n < 0) {
      return null;
    }
    return n;
  }, [seedInput]);

  const handleStartSimulation = async (event: FormEvent) => {
    event.preventDefault();
    if (parsedSeed === null) {
      setError("Seed must be a non-negative integer.");
      return;
    }
    setSubmitting(true);
    setError(null);
    setIsPlaying(false);
    try {
      const created = await createSession({ buyer_type: buyerType, seed: parsedSeed });
      setActiveSession({
        sessionId: created.session_id,
        buyerType: created.buyer_type,
        seed: created.seed,
        createdAt: created.created_at,
        simulation: created.simulation,
      });
      setVisibleCount(created.simulation.messages.length > 0 ? 1 : 0);
      setIsPlaying(created.simulation.messages.length > 1);
      const updatedSessions = await fetchSessions();
      setSessions(updatedSessions.items);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to run local simulation.");
    } finally {
      setSubmitting(false);
    }
  };

  const handleLoadSession = async (sessionIdValue: string) => {
    if (!sessionIdValue) {
      return;
    }
    const sessionId = Number(sessionIdValue);
    if (!Number.isInteger(sessionId) || sessionId < 1) {
      return;
    }
    setLoadingSession(true);
    setError(null);
    setIsPlaying(false);
    try {
      const detail = await fetchSessionDetail(sessionId);
      setActiveSession({
        sessionId: detail.session_id,
        buyerType: detail.buyer_type,
        seed: detail.seed,
        createdAt: detail.created_at,
        simulation: detail.simulation,
      });
      setBuyerType(detail.buyer_type);
      setSeedInput(String(detail.seed));
      setVisibleCount(detail.simulation.messages.length);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load saved simulation.");
    } finally {
      setLoadingSession(false);
    }
  };

  const visibleMessages = activeSession ? activeSession.simulation.messages.slice(0, visibleCount) : [];
  const replayComplete = activeSession !== null && visibleCount >= totalMessages;

  return (
    <div>
      <div className="page-header">
        <div>
          <h1 className="page-title">Live Negotiation</h1>
          <p className="page-subtitle">
            Run a deterministic server-side simulation and replay its recorded buyer-facing transcript
          </p>
        </div>
        <ProvenanceBadge variant="simulation" />
      </div>

      <StatusBanner
        tone="info"
        message="Honesty notice: This simulation runs to completion on the server using the frozen seller and kit buyer bot, then replays the recorded transcript turn by turn. It is not a live real-time exchange or an official evaluator result."
      />

      {error ? <StatusBanner tone="error" message={error} onRetry={() => void loadInitialData()} /> : null}

      <section className="card" aria-label="Simulation controls">
        <form className="controls-row" onSubmit={(e) => void handleStartSimulation(e)}>
          <div className="field">
            <label htmlFor="buyer-type-select">Buyer type</label>
            <select
              id="buyer-type-select"
              value={buyerType}
              onChange={(e) => setBuyerType(e.target.value as BuyerType)}
              disabled={submitting}
            >
              {BUYER_OPTIONS.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
          </div>

          <div className="field">
            <label htmlFor="seed-input">Seed (non-negative integer)</label>
            <input
              id="seed-input"
              type="number"
              min={0}
              step={1}
              value={seedInput}
              onChange={(e) => setSeedInput(e.target.value)}
              disabled={submitting}
            />
          </div>

          <button type="submit" className="btn btn-primary" disabled={submitting || parsedSeed === null}>
            {submitting ? "Running Simulation..." : "Start Simulation"}
          </button>

          <div className="field" style={{ marginLeft: "auto" }}>
            <label htmlFor="saved-sessions-select">Recent saved sessions ({sessions.length})</label>
            <select
              id="saved-sessions-select"
              value={activeSession ? String(activeSession.sessionId) : ""}
              onChange={(e) => void handleLoadSession(e.target.value)}
              disabled={loadingInit || loadingSession || sessions.length === 0}
            >
              <option value="">
                {sessions.length === 0 ? "No saved sessions yet" : "Select a saved session..."}
              </option>
              {sessions.map((sess) => (
                <option key={sess.session_id} value={String(sess.session_id)}>
                  #{sess.session_id} · {sess.buyer_type} · seed {sess.seed} · {sess.ended}
                </option>
              ))}
            </select>
          </div>
        </form>
      </section>

      {loadingInit && !activeSession ? (
        <div className="card" style={{ marginTop: 16 }}>
          <StatusBanner tone="info" message="Loading catalog and saved local sessions..." />
        </div>
      ) : null}

      {!loadingInit && !activeSession ? (
        <div className="card empty-state" style={{ marginTop: 16 }}>
          Choose a buyer type and seed above, then click <strong>Start Simulation</strong> to run and replay a local negotiation.
        </div>
      ) : null}

      {activeSession ? (
        <div className="sim-grid">
          <div>
            <section className="card" aria-labelledby="basket-heading">
              <div className="section-header">
                <div>
                  <h2 id="basket-heading" className="section-title">
                    Product Basket
                  </h2>
                  <p className="section-note">
                    Session #{activeSession.sessionId} · {activeSession.buyerType} · seed {activeSession.seed}
                  </p>
                </div>
              </div>
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Product</th>
                      <th className="num">Qty</th>
                      <th className="num">List price</th>
                    </tr>
                  </thead>
                  <tbody>
                    {activeSession.simulation.items.map((item) => {
                      const info = catalogMap[item.sku];
                      return (
                        <tr key={item.sku}>
                          <td>
                            <div style={{ fontWeight: 600 }}>{info ? info.name : item.sku}</div>
                            <div style={{ fontSize: 11, color: "var(--text-muted)" }}>
                              {info ? `${info.brand} · ${item.sku}` : item.sku}
                            </div>
                          </td>
                          <td className="num">{item.qty}</td>
                          <td className="num">{info ? formatInr(info.price) : "—"}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </section>

            <section className="card" aria-labelledby="outcome-heading">
              <div className="section-header">
                <div>
                  <h2 id="outcome-heading" className="section-title">
                    Final Outcome
                  </h2>
                  <p className="section-note">
                    {activeSession.simulation.source} · {activeSession.simulation.playback}
                  </p>
                </div>
              </div>
              {replayComplete ? (
                <div data-testid="final-outcome-card">
                  <div className="outcome-grid">
                    <div className="outcome-item">
                      <div className="outcome-label">Status</div>
                      <div className="outcome-val" style={{ fontSize: 15 }}>
                        {activeSession.simulation.deal ? "Deal" : "No Deal"}
                      </div>
                    </div>
                    <div className="outcome-item">
                      <div className="outcome-label">End reason</div>
                      <div className="outcome-val" style={{ fontSize: 15 }}>
                        {formatEndedLabel(activeSession.simulation.ended)}
                      </div>
                    </div>
                    <div className="outcome-item">
                      <div className="outcome-label">Rounds</div>
                      <div className="outcome-val">{activeSession.simulation.rounds}</div>
                    </div>
                    <div className="outcome-item">
                      <div className="outcome-label">Agreed total</div>
                      <div className="outcome-val" style={{ fontSize: 15 }}>
                        {activeSession.simulation.deal ? formatInr(activeSession.simulation.deal.total) : "—"}
                      </div>
                    </div>
                  </div>
                  {activeSession.simulation.deal ? (
                    <div style={{ marginTop: 12 }}>
                      <div className="section-note" style={{ marginBottom: 6 }}>
                        List total: {formatInr(activeSession.simulation.deal.list_total)} · Deal lines:
                      </div>
                      <ul className="message-items">
                        {activeSession.simulation.deal.items.map((line) => (
                          <li key={line.sku}>
                            {line.qty} × {catalogMap[line.sku]?.name ?? line.sku} ({line.sku}) @{" "}
                            {formatInr(line.unit_price)}
                          </li>
                        ))}
                      </ul>
                    </div>
                  ) : null}
                </div>
              ) : (
                <div className="section-note">
                  Replay in progress ({visibleCount} of {totalMessages} turns shown). Advance to the final turn or click{" "}
                  <strong>Show all</strong> to view the final outcome.
                </div>
              )}
            </section>
          </div>

          <section className="card" aria-labelledby="transcript-heading">
            <div className="replay-bar">
              <div>
                <h2 id="transcript-heading" className="section-title">
                  Conversation Transcript
                </h2>
                <p className="section-note" data-testid="replay-progress">
                  Showing {visibleCount} of {totalMessages} turns
                </p>
              </div>
              <div className="replay-buttons">
                <button
                  type="button"
                  className="btn"
                  onClick={() => setIsPlaying((prev) => !prev)}
                  disabled={totalMessages === 0}
                >
                  {isPlaying ? "Pause" : "Play"}
                </button>
                <button
                  type="button"
                  className="btn"
                  onClick={() => {
                    setIsPlaying(false);
                    setVisibleCount((prev) => Math.max(0, prev - 1));
                  }}
                  disabled={visibleCount <= 0}
                >
                  Previous turn
                </button>
                <button
                  type="button"
                  className="btn"
                  onClick={() => {
                    setIsPlaying(false);
                    setVisibleCount((prev) => Math.min(totalMessages, prev + 1));
                  }}
                  disabled={visibleCount >= totalMessages}
                >
                  Next turn
                </button>
                <button
                  type="button"
                  className="btn"
                  onClick={() => {
                    setIsPlaying(false);
                    setVisibleCount(totalMessages);
                  }}
                  disabled={visibleCount >= totalMessages}
                >
                  Show all
                </button>
                <button
                  type="button"
                  className="btn"
                  onClick={() => {
                    setIsPlaying(false);
                    setVisibleCount(totalMessages > 0 ? 1 : 0);
                  }}
                  disabled={totalMessages === 0}
                >
                  Reset
                </button>
              </div>
            </div>

            {visibleMessages.length === 0 ? (
              <div className="empty-state">No turns displayed yet. Click Next turn or Play to start replay.</div>
            ) : (
              <div className="transcript-list">
                {visibleMessages.map((msg, index) => (
                  <article key={`${msg.round}-${msg.from}-${index}`} className={`message-card ${msg.from}`}>
                    <div className="message-meta">
                      <span className="message-sender">{msg.from}</span>
                      <span>Round {msg.round}</span>
                      <span className="message-type">{msg.type}</span>
                    </div>
                    {msg.text ? <p className="message-text">{msg.text}</p> : null}
                    {msg.items && msg.items.length > 0 ? (
                      <ul className="message-items">
                        {msg.items.map((line, lineIdx) => (
                          <li key={`${line.sku}-${lineIdx}`}>
                            {line.qty} × {catalogMap[line.sku]?.name ?? line.sku} ({line.sku})
                            {typeof line.unit_price === "number" ? ` @ ${formatInr(line.unit_price)}` : ""}
                          </li>
                        ))}
                      </ul>
                    ) : null}
                  </article>
                ))}
              </div>
            )}
          </section>
        </div>
      ) : null}
    </div>
  );
}
