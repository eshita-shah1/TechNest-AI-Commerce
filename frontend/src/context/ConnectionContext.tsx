import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { fetchHealth, setConnectivityListener, type ConnectivityEvent } from "../api/client";
import type { HealthResponse } from "../api/types";

export type ConnectionStatus = "connecting" | "connected" | "offline";

export const HEALTH_POLL_INTERVAL_MS = 10_000;

interface ConnectionContextValue {
  status: ConnectionStatus;
  health: HealthResponse | null;
  checkHealth: () => Promise<void>;
  retryHealth: () => Promise<void>;
}

const ConnectionContext = createContext<ConnectionContextValue | null>(null);

export function ConnectionProvider({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<ConnectionStatus>("connecting");
  const [health, setHealth] = useState<HealthResponse | null>(null);

  const mountedRef = useRef<boolean>(true);
  const inFlightHealthRef = useRef<Promise<void> | null>(null);
  const lastAppliedSeqRef = useRef<number>(0);

  const checkHealth = useCallback((): Promise<void> => {
    if (inFlightHealthRef.current) {
      return inFlightHealthRef.current;
    }

    const promise = (async () => {
      try {
        const res = await fetchHealth();
        if (mountedRef.current) {
          setHealth(res);
        }
      } catch {
        // Connectivity status transition (if not superseded by a newer sequence) is handled
        // via setConnectivityListener inside client.ts.
      } finally {
        inFlightHealthRef.current = null;
      }
    })();

    inFlightHealthRef.current = promise;
    return promise;
  }, []);

  const retryHealth = useCallback((): Promise<void> => {
    if (inFlightHealthRef.current) {
      return inFlightHealthRef.current;
    }
    if (mountedRef.current) {
      setStatus("connecting");
    }
    return checkHealth();
  }, [checkHealth]);

  useEffect(() => {
    mountedRef.current = true;
    lastAppliedSeqRef.current = 0;

    const handleConnectivity = ({ seq, reachable }: ConnectivityEvent) => {
      if (!mountedRef.current) {
        return;
      }
      if (seq < lastAppliedSeqRef.current) {
        return;
      }
      lastAppliedSeqRef.current = seq;
      if (reachable) {
        setStatus("connected");
      } else {
        setHealth(null);
        setStatus("offline");
      }
    };

    setConnectivityListener(handleConnectivity);
    void checkHealth();

    const intervalId = window.setInterval(() => {
      if (document.visibilityState !== "hidden") {
        void checkHealth();
      }
    }, HEALTH_POLL_INTERVAL_MS);

    const handleVisibilityChange = () => {
      if (document.visibilityState === "visible") {
        void checkHealth();
      }
    };

    document.addEventListener("visibilitychange", handleVisibilityChange);

    return () => {
      mountedRef.current = false;
      setConnectivityListener(null);
      window.clearInterval(intervalId);
      document.removeEventListener("visibilitychange", handleVisibilityChange);
    };
  }, [checkHealth]);

  return (
    <ConnectionContext.Provider value={{ status, health, checkHealth, retryHealth }}>
      {children}
    </ConnectionContext.Provider>
  );
}

export function useConnectionStatus(): ConnectionContextValue {
  const ctx = useContext(ConnectionContext);
  if (!ctx) {
    throw new Error("useConnectionStatus must be used within a ConnectionProvider");
  }
  return ctx;
}
