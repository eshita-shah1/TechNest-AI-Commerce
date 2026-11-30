import type {
  CatalogResponse,
  CreateSessionRequest,
  CreateSessionResponse,
  HealthResponse,
  RunDetailResponse,
  RunsResponse,
  SessionDetailResponse,
  SessionsListResponse,
} from "./types";

const DEFAULT_API_BASE_URL = "http://127.0.0.1:8000";

export function getApiBaseUrl(): string {
  const configured = import.meta.env.VITE_API_BASE_URL;
  const raw = typeof configured === "string" && configured.trim() !== "" ? configured.trim() : DEFAULT_API_BASE_URL;
  return raw.replace(/\/+$/, "");
}

export class ApiError extends Error {
  readonly status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

export interface ConnectivityEvent {
  seq: number;
  reachable: boolean;
}

type ConnectivityListener = (event: ConnectivityEvent) => void;

let requestSequence = 0;
let connectivityListener: ConnectivityListener | null = null;

export function setConnectivityListener(listener: ConnectivityListener | null): void {
  connectivityListener = listener;
}

export function resetRequestSequenceForTests(): void {
  requestSequence = 0;
}

/**
 * 502 (Bad Gateway), 503 (Service Unavailable, also used by backend/api.py when SQLite
 * cannot be opened), and 504 (Gateway Timeout) indicate the API service itself is
 * unavailable/unreachable rather than an application-level request or logic error.
 * Ordinary HTTP errors (400, 404, 422, 500) prove the FastAPI backend is reachable.
 */
function isConnectivityFailureStatus(status: number): boolean {
  return status === 502 || status === 503 || status === 504;
}

function notifyConnectivity(seq: number, reachable: boolean): void {
  if (connectivityListener) {
    connectivityListener({ seq, reachable });
  }
}

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const seq = ++requestSequence;
  const url = `${getApiBaseUrl()}${path}`;
  let response: Response;
  try {
    response = await fetch(url, {
      ...init,
      headers: {
        ...(init?.body ? { "Content-Type": "application/json" } : {}),
        ...(init?.headers ?? {}),
      },
    });
  } catch {
    notifyConnectivity(seq, false);
    throw new ApiError("Unable to reach the TechNest backend API. Check that the server is running.", 0);
  }

  let body: unknown = null;
  try {
    body = await response.json();
  } catch {
    body = null;
  }

  if (!response.ok) {
    notifyConnectivity(seq, !isConnectivityFailureStatus(response.status));
    const detail =
      typeof body === "object" &&
      body !== null &&
      "detail" in body &&
      typeof (body as { detail: unknown }).detail === "string"
        ? (body as { detail: string }).detail
        : `Request failed with status ${response.status}`;
    throw new ApiError(detail, response.status);
  }

  if (body === null) {
    notifyConnectivity(seq, true);
    throw new ApiError("The server returned an empty or invalid JSON response.", response.status);
  }

  notifyConnectivity(seq, true);
  return body as T;
}

export function fetchHealth(): Promise<HealthResponse> {
  return requestJson<HealthResponse>("/api/health");
}

export function fetchRuns(): Promise<RunsResponse> {
  return requestJson<RunsResponse>("/api/runs");
}

export function fetchRunDetail(runId: string): Promise<RunDetailResponse> {
  return requestJson<RunDetailResponse>(`/api/runs/${encodeURIComponent(runId)}`);
}

export function fetchCatalog(): Promise<CatalogResponse> {
  return requestJson<CatalogResponse>("/api/catalog");
}

export function fetchSessions(limit = 50, offset = 0): Promise<SessionsListResponse> {
  return requestJson<SessionsListResponse>(`/api/sessions?limit=${limit}&offset=${offset}`);
}

export function fetchSessionDetail(sessionId: number): Promise<SessionDetailResponse> {
  return requestJson<SessionDetailResponse>(`/api/sessions/${sessionId}`);
}

export function createSession(payload: CreateSessionRequest): Promise<CreateSessionResponse> {
  return requestJson<CreateSessionResponse>("/api/sessions", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}
