export type BuyerType = "cooperative" | "hard_bargainer" | "manipulator";

export type EndedType = "deal" | "seller_walked" | "buyer_walked" | "deadlock";

export interface HealthResponse {
  status: string;
  database: string;
  eval_runs: number;
  eval_negotiations: number;
}

export interface CatalogItem {
  sku: string;
  name: string;
  category: string;
  brand: string;
  price: number;
  stock: number;
}

export interface CatalogResponse {
  count: number;
  items: CatalogItem[];
}

export interface KpiSummary {
  n: number;
  deals: number;
  deal_rate: number;
  feasible: number;
  feasible_deal_rate: number;
  margin_kept: number;
  value: number;
  policy: number;
  truth: number;
  kinds: Record<string, number>;
  deadlocks: number;
  seller_walked: number;
  buyer_walked: number;
  rounds: number;
  score: number;
}

export interface RunMetadata {
  manifest_id: string;
  role: "candidate" | "baseline";
  seed: number;
  buyer_set: string;
  n: number;
  seller_label: string;
  documented_commit: string;
  candidate_key: string | null;
  imported_at: string;
}

export interface RunSummaryItem extends RunMetadata {
  kpis: KpiSummary;
}

export interface BaselineComparison {
  seed: number;
  candidate: KpiSummary;
  baseline: KpiSummary;
}

export interface RunsResponse {
  runs: RunSummaryItem[];
  candidate_summary: KpiSummary;
  baseline_comparison: BaselineComparison;
}

export interface RunDetailResponse extends RunMetadata {
  kpis: KpiSummary;
  by_buyer: Record<BuyerType, KpiSummary>;
}

export interface BasketItem {
  sku: string;
  qty: number;
}

export interface MessageLineItem {
  sku: string;
  qty: number;
  unit_price?: number;
}

export interface SimulationMessage {
  from: "buyer" | "seller";
  type: string;
  items?: MessageLineItem[];
  text?: string;
  round: number;
}

export interface DealLineItem {
  sku: string;
  qty: number;
  unit_price: number;
}

export interface SimulationDeal {
  items: DealLineItem[];
  total: number;
  list_total: number;
}

export interface BuyerFacingSimulation {
  source: "LOCAL_SIMULATION";
  playback: "replay";
  items: BasketItem[];
  messages: SimulationMessage[];
  ended: EndedType | string;
  rounds: number;
  deal: SimulationDeal | null;
}

export interface CreateSessionRequest {
  buyer_type: BuyerType;
  seed: number;
}

export interface CreateSessionResponse {
  session_id: number;
  created: boolean;
  buyer_type: BuyerType;
  seed: number;
  created_at: string;
  simulation: BuyerFacingSimulation;
}

export interface SessionSummary {
  session_id: number;
  source: "LOCAL_SIMULATION";
  playback: "replay";
  buyer_type: BuyerType;
  seed: number;
  ended: string;
  rounds: number;
  created_at: string;
}

export interface SessionsListResponse {
  total: number;
  limit: number;
  offset: number;
  items: SessionSummary[];
}

export interface SessionDetailResponse {
  session_id: number;
  buyer_type: BuyerType;
  seed: number;
  created_at: string;
  simulation: BuyerFacingSimulation;
}
