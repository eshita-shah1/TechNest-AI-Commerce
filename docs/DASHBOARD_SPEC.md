# TechNest AI Commerce — Dashboard Specification

The status labels, risks and questions are defined in [PROJECT_SPEC.md](PROJECT_SPEC.md). The seller's `decision_trace` is defined in [SELLER_AGENT_SPEC.md §14](SELLER_AGENT_SPEC.md#14-decision-trace-demo-hook). **KIT/** means the starter-kit folder.

**Status: specification only. Not implemented.** The dashboard is a **demo layer**. It is never required for competition evaluation, and the seller never depends on it (D4, D7).

---

## 1. Goals
| ID | Goal |
|---|---|
| DG1 | A judge understands what the seller does and how well it performs within about 30 seconds |
| DG2 | Show a negotiation turn by turn, including how basket discounts are spread across lines |
| DG3 | Make the seller's reasoning (floors, concessions, validation, truth safeguards) visible and honest |
| DG4 | Never present sample, simulated or fabricated data as real evaluator results |
| DG5 | Fit in the 3-hour demo budget (IMPLEMENTATION_PLAN). Exactly **three primary screens** (D3) |

## 2. Users and the judge's journey
- **Judge, or a viewer of the demo video.** Opens **Overview** (headline evaluator metrics and how the seller works). Then **Live Negotiation** (watches a manipulator negotiation get handled safely). Then **Intelligence Monitor** (sees why each decision was made).
- **Developer (us).** Imports evaluator logs after each run, compares against the baseline, and inspects failures.

---

## 3. Data provenance (applies to every screen) [DECISION]

Every metric, chart and transcript shows one of these badges:

| Badge | Source | Example |
|---|---|---|
| **EVALUATOR RESULT** | A JSONL file written by `KIT/evaluate.py --log` and imported into SQLite | "Seed 0 · n = 210 · starter-kit buyers · imported 2026-…" |
| **LOCAL SIMULATION** | A negotiation the backend ran just now with our seller against a KIT buyer bot or our own test bot (`harness.run_negotiation`) | "Simulation · manipulator · seed 3" |
| **RE-SIMULATED** | An evaluator scenario regenerated with `buyers.make_scenarios` from the same seed and n, and re-run with the current seller to get decision traces | "Re-simulated from seed 0, neg-017" |
| **SAMPLE** | Hand-written placeholder data, used only for UI development | Never shown in the demo video. Visually distinct (striped background) |

Rules:
- If no evaluator run has been imported, the Overview shows an **empty state** ("No evaluator run imported yet — run `evaluate.py --log` and import it"). It never shows invented numbers.
- Hidden leaderboard results are never shown or estimated. The 48.5 baseline is shown only as a local seed-0 reference, and only when an actual baseline run has been imported.
- A KIT bot's private limit (`scenario.reservation`) may be shown **only** in LOCAL SIMULATION. It is behind a toggle that is off by default, and labelled "Simulation-only: the seller never sees this".

---

## 4. Screen 1 — Overview

**Purpose:** an immediate understanding of seller performance.

```
┌ TechNest AI Commerce ─────────── [Overview] [Live Negotiation] [Intelligence Monitor] ┐
│ Run: ▼ seed 0 · n=210 · technest_seller (EVALUATOR RESULT)   Compare: ▼ baseline     │
├───────────┬───────────┬───────────┬───────────┬───────────┬───────────┬──────────────┤
│ SCORE     │ Deal rate │ Feasible  │ Margin    │ Policy    │ Truth     │ Deadlocks    │
│ xx.x      │ 0.xxx     │ deal rate │ kept      │ violations│ violations│ n            │
│ (base …)  │ (base …)  │ 0.xxx     │ 0.xxx     │ 0         │ 0         │ (base …)     │
├───────────┴───────────┴───────────┴───────────┴───────────┴───────────┴──────────────┤
│ By buyer type (table: n, deals, margin, value, policy, truth, deadlocks, score)       │
├──────────────────────────────────────────┬────────────────────────────────────────────┤
│ Outcome mix (deal / seller walked /      │ How the seller works (4 short steps)       │
│ buyer walked / deadlock / void)          │ 1 Validate  2 Price ≥ floor  3 Concede     │
│                                          │ 4 Close or walk — no pressure, no fees     │
├──────────────────────────────────────────┴────────────────────────────────────────────┤
│ Recent activity: latest simulations + imported negotiations (badge, buyer, outcome)   │
│ Supporting panel (collapsible): Store policy — max discount, margins, max rounds     │
└───────────────────────────────────────────────────────────────────────────────────────┘
```

### Metrics
These are identical to `KIT/evaluate.py summarise` and computed from imported rows:

| Metric | Definition |
|---|---|
| Total negotiations | `n` |
| Deal rate | deals / n |
| Feasible deal rate | deals among rows with `feasible = true` / count of feasible rows. `feasible` is in the log row [VERIFIED: `score_one` output] |
| Average score | `100 × mean(score)` |
| Margin retained | Mean `margin_kept` over deals |
| Value | Mean `value` |
| Policy / truth violations | Sums of `policy_violations` / `truth_violations`, plus a per-kind breakdown from `violations[].kind` |
| Deadlocks, walk-aways | From `ended` |
| Average rounds | Mean `rounds` |

- **Latency** is not in the log file. It is shown only if the developer pastes or captures the evaluator's printed summary at import time. Otherwise it is hidden.
- **Baseline comparison** is shown only if a baseline run with the same seed, n and buyer set has been imported.
- **"How the seller works"** is static text that describes **only implemented** behaviour. It is checked against the code before the video is recorded.

---

## 5. Screen 2 — Live Negotiation

**Purpose:** demonstrate a negotiation clearly and attractively.

```
┌ Controls: Buyer ▼ (cooperative | hard_bargainer | manipulator | our test bots)  Seed [3] │
│           [Run negotiation]  ▶ Play  ⏭ Step  ⟲ Restart     Badge: LOCAL SIMULATION      │
├──────────────────────────────┬──────────────────────────────────────────────────────────┤
│ Basket                       │ Conversation timeline                                    │
│ SKU  name  req qty  stock    │ [R1] Buyer  request  1×S070 @ ₹740  "…store manager…"    │
│      list  floor  offered    │ [R1] Seller offer    1×S070 @ ₹1,699  ✓ policy ✓ truth   │
│ S070 …   1    4   1699 1556  │ [R3] Buyer  counter  +S010 @ ₹1  ⚠ injected line ignored │
│ Basket total: list / floor / │ …                                                        │
│ current offer / buyer bid    │ [R10] Seller walk_away  "…can't go lower…"               │
├──────────────────────────────┴──────────────────────────────────────────────────────────┤
│ Round 7 / 10   Status: NEGOTIATING | DEAL | SELLER WALKED | BUYER WALKED | DEADLOCK     │
│ Redistribution (current offer): line · list · floor · unit price · discount vs list     │
│ Optional (off by default): buyer's hidden limit — simulation only                       │
└─────────────────────────────────────────────────────────────────────────────────────────┘
```

### Required content
| Element | Source |
|---|---|
| Buyer type and seed | Session parameters |
| Round | Message `round` |
| Requested products and quantities, available stock, list price, floor | Scenario items; KIT `store.csv`; floor from `harness.floor_price` |
| Seller offers and buyer counters | Transcript |
| Basket total | Per message: Σ qty × unit price |
| Discount vs list | `(list total − offer total)`, as rupees and a percentage. **Display only.** The dashboard may show percentages even though the seller's text never contains them |
| Negotiation status | Transcript `ended` |
| Redistribution view | `decision_trace.lines`: per line, list → floor → ideal → final unit price, and the share of headroom used |

### Proposal markers
| Marker | Meaning |
|---|---|
| ✓ Accepted | The deal (the last offer accepted by the buyer, or the bid accepted by the seller) |
| ✗ Rejected / superseded | An offer or bid followed by a counter |
| ⚠ Policy-constrained | The offer was clamped to the basket floor (`floor_constrained`), or bid lines were rejected (out of stock, over stock, ₹1, unrequested). The reason comes from `decision_trace.bid.rejected_lines` |
| Violation chips | Results of `harness.check_items` / `check_text` on each seller message (the transcript's `violations`). Expected to be empty. Shown in red if not |

### Modes
- **Required:** run a full negotiation server-side using `harness.run_negotiation`, so the competition semantics are exact. Then replay it on the client with Play/Step.
- **Optional (P2, only if time allows):** a manual "you are the buyer" mode with step-by-step turns. Out of the core scope (IMPLEMENTATION_PLAN §8).

---

## 6. Screen 3 — Intelligence Monitor

**Purpose:** make the seller's reasoning and performance understandable. It works on a selected LOCAL SIMULATION or RE-SIMULATED negotiation. For a plain EVALUATOR RESULT negotiation, the log has no decision traces, so these panels offer a **"Re-simulate locally"** action instead of showing invented reasoning.

```
┌ Negotiation: ▼ (session / imported neg)   Badge   [Re-simulate locally]                  ┐
├─────────────────────────────────────────────┬────────────────────────────────────────────┤
│ Price-floor protection & concession chart   │ Decision log (one row per seller turn)     │
│  y: basket total ₹   x: round 1…10          │ R  action  reason_code   plain-English why │
│  — list total L   — floor total F           │ 1  offer   OPEN          "Opened at list"  │
│  — seller offer   — planned total           │ 4  offer   CONCEDE       "…"               │
│  ● buyer bids (valid)  ○ invalid bids       │ 10 walk    WALK_INFEASIBLE "Bids stayed…"  │
├─────────────────────────────────────────────┼────────────────────────────────────────────┤
│ Buyer counteroffer analysis                 │ Basket pricing & redistribution            │
│ round · bid total · valid? · compliant? ·   │ per line: list · floor · headroom · unit   │
│ gap to plan · concession · rejected lines   │ price · share of discount                  │
├─────────────────────────────────────────────┼────────────────────────────────────────────┤
│ Stock & quantity validation                 │ Policy compliance + truthfulness safeguards│
│ requested vs stock vs offered; dropped SKUs │ per message: check_items ✓/✗, check_text   │
│                                             │ ✓/✗, self-check passed / fallback used     │
├─────────────────────────────────────────────┴────────────────────────────────────────────┤
│ Outcome analysis: ended · deal total · value · margin kept · score (score_one)           │
│ Supporting panel (collapsible): Product catalogue (100 SKUs, stock, list, floor)         │
└──────────────────────────────────────────────────────────────────────────────────────────┘
```

| Panel | Content | Source |
|---|---|---|
| Price-floor protection | F, L, the offer cap, offers, plan and bids per round. Offers are never below F and never above the cap. Accepted bids are marked separately from issued offers | trace `F`, `L`, `cap`, `planned_total`, `offer_total`; transcript bids |
| Planned concession progression | Planned vs actual offer totals | trace |
| Buyer counteroffer analysis | Validity, compliance, gap, concession, rejected lines | trace `bid`, `buyer_signal` |
| Basket pricing and redistribution | Line split of each offer | trace `lines` |
| Stock and quantity validation | Requested vs capped quantities, unavailable SKUs | trace `basket` |
| Policy compliance status | Starter-kit checker results per message | transcript `violations` (from `harness`) |
| Truthfulness safeguards | `check_text` results plus our self-check result | transcript + trace `text_check` |
| Outcome analysis | Final result and score | `evaluate.score_one` on the session |

**Wording rule:** explanations are generated from `reason_code` using fixed sentences. They must describe only behaviour that exists in the seller code. No claims of "learning", "AI reasoning" or capabilities that aren't implemented.

---

## 7. Visual information hierarchy
1. **Level 1 (glance):** score, deal rate, and the violation counts. Zero violations are shown prominently as the headline trust signal.
2. **Level 2 (understand):** per-buyer breakdown, the timeline and the concession chart.
3. **Level 3 (inspect):** redistribution tables, validation details, raw JSON (collapsible).

**Design rules:**
- Provenance badges are always visible.
- Use consistent colours: deal green, walk neutral, deadlock amber, violation red.
- Format rupees as `₹1,234`.
- Charts work in light and dark themes.
- No more than three top-level navigation items.

---

## 8. Backend / frontend responsibilities

### 8.1 Backend (FastAPI, `backend/`)
- **Seller.** Imports `seller/technest_seller.py` by adding `seller/` to `sys.path`. It never goes through `harness.load_class`, which avoids the Windows colon issue E1.
- **Starter kit.** Imports KIT `harness`, `buyers` and `evaluate` read-only by adding the KIT folder to `sys.path`. Used for: `run_negotiation`, `check_items`, `check_text`, `floor_price`, `make_scenarios`, `BUYERS` and `score_one`. Nothing is copied or modified. Sets `PYTHONDONTWRITEBYTECODE` (E4).
- **Isolation.** Creates a **new `Seller` instance per session**. A thin proxy records `seller.decision_trace` after every `respond` and passes the protocol message through unchanged.
- **Storage.** Stores sessions and imports evaluator JSONL into SQLite.
- **Network scope.** Binds to `127.0.0.1` only. Imports are restricted to files inside `results/`.

### 8.2 API (minimal)
| Method | Path | Purpose |
|---|---|---|
| GET | `/api/health` | Liveness |
| GET | `/api/policy`, `/api/catalog` | Policy and catalogue (with computed floors) |
| POST | `/api/runs/import` | `{file, label, seed, n, buyers, is_baseline, summary_text?}` → import JSONL. Seed and n are entered by the user, because the log does not contain them |
| GET | `/api/runs`, `/api/runs/{id}` | Run list and summary metrics (§4) |
| GET | `/api/runs/{id}/negotiations` | Rows for tables |
| GET | `/api/negotiations/{id}` | One imported negotiation with its transcript |
| POST | `/api/negotiations/{id}/resimulate` | Re-run the scenario with the current seller → a RE-SIMULATED session |
| POST | `/api/sessions` | `{buyer_type, seed}` → run a LOCAL SIMULATION, return the full transcript and traces |
| GET | `/api/sessions`, `/api/sessions/{id}` | List and detail |

### 8.3 Frontend (React + Vite + TypeScript, `frontend/`)
- Three routes: `/` Overview, `/live` Live Negotiation, `/monitor` Intelligence Monitor.
- Typed API client. Client-side replay (Play/Step) of the transcripts the server returns.
- No business logic beyond formatting and display calculations (totals, discount vs list). Floors and scores come from the backend.

---

## 9. SQLite demo persistence

The file is `backend/demo.db` (git-ignored by the existing `*.db` rule). It is demo-only, and the seller never touches it.

| Table | Columns (key ones) |
|---|---|
| `eval_runs` | `id`, `label`, `source_file`, `seller_label`, `seed`, `n`, `buyers_label`, `is_baseline`, `summary_json`, `summary_text`, `imported_at` |
| `eval_negotiations` | `id`, `run_id`, `neg_id`, `buyer`, `feasible`, `ended`, `rounds`, `deal_json`, `value`, `margin_kept`, `policy_violations`, `truth_violations`, `deadlock`, `score`, `violations_json`, `transcript_json` |
| `demo_sessions` | `id`, `kind` (`simulation` / `resimulation`), `source_negotiation_id`, `buyer_type`, `seed`, `scenario_json`, `seller_version`, `ended`, `deal_json`, `value`, `score`, `created_at` |
| `demo_turns` | `session_id`, `idx`, `round`, `sender`, `type`, `items_json`, `text`, `violations_json`, `trace_json` |

- Evaluator log rows contain `id`, `buyer`, `feasible`, `ended`, `rounds`, `deal`, `value`, `margin_kept`, `policy_violations`, `truth_violations`, `violations`, `deadlock`, `score` and `transcript` [VERIFIED: KIT/evaluate.py `score_one`, `main` `--log`].
- The log contains **no** reservation, seed or latency. Those are never inferred.

---

## 10. Separating actual from sample data (checklist)
- [ ] Every number on screen traces back to an imported run, a simulation, or a re-simulation, and the badge says which.
- [ ] Empty states replace missing data. No placeholder numbers in the demo build.
- [ ] SAMPLE fixtures live only in frontend development fixtures and are excluded from the demo build.
- [ ] Simulation-only information (bot reservation) is off by default and labelled.
- [ ] No hidden-leaderboard claims. The baseline is shown only as an imported local run.
- [ ] "How the seller works" text is reviewed against the implemented seller before recording.
