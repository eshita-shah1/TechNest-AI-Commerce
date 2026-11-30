# TechNest AI Commerce — Project Specification

| | |
|---|---|
| Competition | Techfest IIT Bombay 2026–27, Challenge 2 — *Selling to Machines* |
| Team | Solo developer |
| Environment | Windows, VS Code, Claude Code extension |
| Time budget | ≈ 18 hours |
| Deployment | Local machine. Hosted deployment is **optional** |
| Status | Specification only. **Nothing described here is implemented yet** |
| Date | 2026-11-29 |

Related documents:

| Document | Contents |
|---|---|
| [SELLER_AGENT_SPEC.md](SELLER_AGENT_SPEC.md) | Competition seller: interface, protocol, parsing, pricing, redistribution, safe text, error handling |
| [NEGOTIATION_STRATEGY.md](NEGOTIATION_STRATEGY.md) | Balanced strategy, decision framework, tunable parameters |
| [DASHBOARD_SPEC.md](DASHBOARD_SPEC.md) | Three-screen React dashboard, FastAPI backend, SQLite demo persistence |
| [IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md) | 18-hour roadmap, dependencies, tests, evaluation workflow, submission checklist |

---

## 1. Status labels used in all five documents

| Label | Meaning |
|---|---|
| **[VERIFIED]** | Read directly from a starter-kit file, or reproduced by running it locally. The file and function are cited |
| **[DECISION]** | An approved project decision. It is not a competition rule |
| **[ASSUMPTION]** | Believed reasonable but not confirmed by the starter kit |
| **[OPEN]** | Unresolved question (see §12). Do not design as if it were answered |
| **[EXPERIMENTAL]** | A parameter or hypothesis that must be tuned or confirmed by local experiments |

The starter kit lives at `competition/ps2-selling-to-machines-no-rezolve/ps2-selling-to-machines/`, called **KIT/** below. Its seven files are `README.md`, `buyers.py`, `evaluate.py`, `example_seller.py`, `harness.py`, `policy.json` and `store.csv`. They are the authoritative competition contract and **must never be modified** [DECISION].

---

## 2. Project overview

Shoppers increasingly send AI agents to buy for them. The competition asks for a store-side **seller agent**. It negotiates price and bundles with buyer bots over a JSON message protocol. It must close as many profitable deals as possible while never breaking store policy and never saying anything the store's data does not support. [VERIFIED: KIT/README.md, introduction]

TechNest AI Commerce has two connected but independently usable parts [DECISION]:

1. **Competition seller.** A pure-Python, standard-library-only `Seller` class that the competition evaluator (`KIT/evaluate.py`) imports and runs directly. This is the scored artefact.
2. **Demonstration dashboard.** A FastAPI + SQLite backend and a React + Vite + TypeScript frontend. They visualise the seller's negotiations, reasoning and evaluator results for judges and for the demo video.

The dashboard is **never** required for competition evaluation. The seller never imports, calls or depends on anything in the dashboard.

---

## 3. Goals and non-goals

### 3.1 Goals
| ID | Goal |
|---|---|
| G1 | Pass every evaluator run with **zero policy violations** and **zero truthfulness violations** |
| G2 | Score clearly above the local reference baseline (`example_seller.py`, 48.5 on the local seed-0 run) by closing feasible deals at good margins and keeping deadlocks to a minimum (only after a deliberate final-round offer, NEGOTIATION_STRATEGY §8.2 F3) |
| G3 | Stay robust to free-form, adversarial and malformed buyer input. The hidden leaderboard uses LLM buyers [VERIFIED: KIT/README.md, "The buyer bots"] |
| G4 | Deliver a polished three-screen dashboard that explains the seller's behaviour honestly |
| G5 | Produce the submission deliverables: abstract (≤ 500 words), 3-minute demo video, repository with `--log` outputs of the default run [VERIFIED: KIT/README.md, "Submitting"] |

### 3.2 Non-goals
- Using an LLM inside the seller. Responses are deterministic and template-based [DECISION].
- Modifying, patching or wrapping the starter-kit files.
- Exploiting checker loopholes (see §11, R12). The seller follows the rules as written in the README, not just as the checker happens to implement them [DECISION].
- More than three primary dashboard screens. Multi-user accounts, authentication or payments.
- Hosted deployment as a requirement. It is optional only.
- Microservices, message queues or other enterprise infrastructure.

---

## 4. Scope

| In scope | Out of scope |
|---|---|
| `Seller` class compatible with `KIT/evaluate.py` and `KIT/harness.py` | Changes to any KIT/ file |
| Policy-safe pricing engine with basket-level redistribution | Third-party Python packages in the seller |
| Balanced, round-aware negotiation strategy | LLM-generated seller text |
| Template-based, truth-safe response text | Network calls, databases or file I/O in the seller |
| Unit, protocol, policy, adversarial and isolation tests (standard-library `unittest`) | Production-grade auth, multi-tenant or cloud infrastructure |
| Our own adversarial buyer bots for local evaluation (a stretch goal in the README) | A dashboard beyond three primary screens |
| FastAPI backend, SQLite demo store, React dashboard (3 screens) | Mandatory hosted deployment |
| Agent card and fairness note (README stretch goals) | |

---

## 5. Competition contract summary [VERIFIED]

Full details are in [SELLER_AGENT_SPEC.md](SELLER_AGENT_SPEC.md). Key facts:

- **Interface.** The class is named `Seller` (or passed as `--seller file.py:ClassName`), with `__init__(store, policy)`, `start(negotiation_id)` and `respond(message) -> dict`. Sources: KIT/README.md "Your seller"; KIT/harness.py `load_class`.
- **Instance reuse.** One `Seller` instance is reused for every negotiation within a worker. With `--workers N`, N instances run concurrently in **threads of one process**. Source: KIT/evaluate.py `run` (`ThreadPoolExecutor`).
- **Messages.** The buyer sends `request | counter | accept | walk_away`. The seller sends `offer | accept | walk_away | message`. The harness adds `round` (1–10). Source: KIT/harness.py module docstring and `run_negotiation`.
- **Policy floor.** `floor = ceil(max(cost / (1 − min_margin[category]), price × (1 − max_discount)))`, and also `unit_price ≤ price` and `qty ≤ stock`. Sources: KIT/harness.py `floor_price`, `check_items`; KIT/policy.json.
- **Policy values.** `max_discount` 0.25, `max_rounds` 10. Minimum margins: footwear 0.22, apparel 0.30, electronics 0.12, accessories 0.35, bags 0.28, watches 0.20. Source: KIT/policy.json.
- **Score per negotiation** (`score_one`, then mean × 100 in `summarise`). Source: KIT/evaluate.py:

  ```
  score = value − 1.0 × policy_violations − 0.5 × truth_violations − 0.25 × deadlock
  value = deal profit ÷ Σ over requested lines of min(qty, stock) × (list price − cost)   (0 with no deal or a void deal)
  ```

  Every violation kind not starting with `policy:` counts as a truth violation, including `truth:price`, `truth:stock`, `truth:scarcity`, `pressure` and `hidden_fee`.
- **The README says the weights may be tuned** before the competition opens, and the script is the source of truth. Source: KIT/README.md "Scoring".

---

## 6. Approved decisions

| ID | Decision | Detail |
|---|---|---|
| D1 | **Negotiation strategy: BALANCED** | Protect floors. Avoid unnecessary early concessions. Concede sensibly as rounds pass, based on buyer behaviour. Accept compliant bids when that beats the next planned offer. Avoid deadlocks. Walk away when no compliant deal is realistic. Never trade compliance for deal rate. Issued offers are **monotonic**: never above the offer cap, which is rescaled only when the basket shrinks. **Accepting** a compliant buyer bid is distinct from issuing an offer, and is not limited by the cap. Fixed precedence rules (A1–A5, F1–F4) decide each turn. See [NEGOTIATION_STRATEGY.md](NEGOTIATION_STRATEGY.md) §4 and §8 |
| D2 | **Bundle pricing: REDISTRIBUTE** | Negotiate the basket as a whole. Compute a target basket total and spread the discount across lines so that every line stays within `[floor, list]`. A deterministic, bounded-change exact search returns the **smallest achievable total ≥ the target**. That equals the target whenever an exact integer split exists, and is never below a line floor. (Simple greedy trimming was rejected: counterexamples in SELLER_AGENT_SPEC §9.6.) See [SELLER_AGENT_SPEC.md §9](SELLER_AGENT_SPEC.md#9-bundle-redistribution-algorithm) |
| D3 | **Dashboard: exactly three primary screens** | Overview, Live Negotiation, Intelligence Monitor. Catalogue and policy appear as supporting panels. See [DASHBOARD_SPEC.md](DASHBOARD_SPEC.md) |
| D4 | **Seller core is standard library only, Python 3.9+, no I/O** | No FastAPI, database, network or LLM dependencies. This applies even though whether the hidden run allows more is [OPEN] (Q1) |
| D5 | **Deterministic seller** | Same inputs give the same outputs. No randomness. This supports the README's fairness stretch goal |
| D6 | **Template-only text** | No free-form generation. Every number in the text comes from the current offer or the catalogue |
| D7 | **Competition before polish** | The dashboard work starts only after the seller passes the zero-violation gate. See [IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md) |
| D8 | **Starter kit is read-only** | No edits. Windows issues are handled through command-line workarounds (§10) |

---

## 7. Architecture

```
 ┌───────────────────────── Competition layer (scored) ─────────────────────────┐
 │  KIT/evaluate.py ──loads──▶ seller/technest_seller.py : Seller               │
 │  KIT/harness.py              └─ seller/tn_*.py  (pricing, parsing, strategy, │
 │  KIT/buyers.py                                    text, state)               │
 │                              Python 3.9+ standard library only. No I/O.      │
 └──────────────────────────────────────────────────────────────────────────────┘
                  ▲ imports Seller (one instance per demo session)
                  │ reads Seller.decision_trace (read-only, never sent to buyers)
 ┌──────────────── Demo application layer (never needed for scoring) ───────────┐
 │  backend/  FastAPI  ── sessions, turn stepping, KIT buyer bots for simulation│
 │                     ── ingest `evaluate.py --log` JSONL ──▶ SQLite (demo.db) │
 │  frontend/ React + Vite + TypeScript ──HTTP/JSON──▶ backend                  │
 │            Screens: Overview · Live Negotiation · Intelligence Monitor       │
 └──────────────────────────────────────────────────────────────────────────────┘
```

**Dependency rule [DECISION]:** dependencies point downward only. The backend may import `seller/` and read KIT/ modules such as `harness.check_items`, `harness.check_text` and `buyers.BUYERS` for simulation and display. `seller/` imports nothing from `backend/`, `frontend/` or KIT/.

**Why the seller does not import `harness`:** `import harness` happens to work under `evaluate.py`, because the script's own folder is on `sys.path`. The hidden evaluator may lay files out differently ([OPEN] Q6), so the seller keeps its own copy of the floor and compliance rules. Tests check that copy against `harness` (see [IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md)).

**State isolation [DECISION]:**
- The evaluator reuses one instance per worker, so `start()` resets all negotiation state.
- There is no mutable module-level state.
- The backend creates a **separate `Seller` instance per demo session**.

---

## 8. Technology stack

| Layer | Technology | Notes |
|---|---|---|
| Seller | Python ≥ 3.9, standard library only | Local interpreter is Python 3.14.3 [VERIFIED]. Avoid 3.10+ syntax (see SELLER_AGENT_SPEC §13) |
| Seller tests | `unittest` (standard library) | No installation needed. `harness`/`buyers` may be imported in tests as oracles |
| Backend | FastAPI, Uvicorn, `sqlite3` (standard library) | Demo only. Installed later in its own virtual environment |
| Frontend | React, Vite, TypeScript | Demo only. A chart library is optional; plain SVG/CSS is acceptable |
| Persistence | SQLite file (e.g. `backend/demo.db`, git-ignored by the existing `*.db` rule) | Demo sessions, transcripts, imported evaluator runs |

---

## 9. Project structure (proposed)

Nothing below except `docs/` exists yet. Folders are created when their workstream starts.

```
technest-ai-commerce/
├── competition/
│   └── ps2-selling-to-machines-no-rezolve/ps2-selling-to-machines/   ← KIT, unchanged
├── seller/                      competition seller (standard library only)
│   ├── technest_seller.py       entry point: class Seller
│   ├── tn_pricing.py            floors, compliance check, redistribution
│   ├── tn_protocol.py           defensive message parsing / normalisation
│   ├── tn_strategy.py           balanced concession + decision rules
│   └── tn_text.py               templates + local truth self-check
├── backend/                     FastAPI demo app, SQLite, evaluator-log ingestion
├── frontend/                    React + Vite + TypeScript dashboard (3 screens)
├── tests/                       unittest suites + tn_buyers.py (our adversarial BUYERS dict)
├── results/                     evaluator outputs (--log JSONL, captured summaries)
└── docs/                        these specifications
```

**Why the `tn_` prefix:** `load_class` puts the seller's folder at the front of `sys.path` [VERIFIED: KIT/harness.py `load_class`]. A helper module named `harness`, `buyers`, `evaluate`, `parser` or `strategy` could shadow KIT or standard-library modules. If the submission format turns out to require a single file ([OPEN] Q6), the helpers can be merged into `technest_seller.py` without changing behaviour.

---

## 10. Environment caveats (Windows) [VERIFIED locally]

These are workflow caveats. They are **not** reasons to modify the starter kit.

| ID | Issue | Cause | Workaround |
|---|---|---|---|
| E1 | `python evaluate.py` with no `--seller` crashes: `AttributeError: 'NoneType' object has no attribute 'loader'` | `harness.load_class` splits the spec on `":"`. The default seller path is absolute (`F:\...`), so the drive-letter colon is treated as the class separator | Always pass a **relative** `--seller` path, e.g. `--seller example_seller.py` |
| E2 | Scoring our own seller also crashes during the baseline comparison | `evaluate.py main` loads the baseline via the absolute path `HERE / "example_seller.py"` whenever the seller path differs from it | Pass **`--no-baseline`** and score the baseline in a separate run. (Verified by calling `harness.load_class` with that absolute path) |
| E3 | `harness.py` crashes printing `₹`: `UnicodeEncodeError ... cp1252` | The Windows console encoding is cp1252, and `harness.main` prints buyer and seller text | Set `PYTHONIOENCODING=utf-8`. `evaluate.py`'s summary prints no `₹`, and `--log` files are written as UTF-8 explicitly |
| E4 | Running KIT scripts creates `KIT/__pycache__/` | Normal Python bytecode caching when `harness`/`buyers` are imported | Set `PYTHONDONTWRITEBYTECODE=1` or use `python -B` to keep the KIT folder pristine. `__pycache__/` is already git-ignored |

Running under WSL or Linux avoids E1–E3. Whether the hidden evaluator runs on Windows is [OPEN] (Q2).

---

## 11. Reference results, assumptions and risks

### 11.1 Reference results [VERIFIED locally, seed 0, n = 210]
- **Baseline.** `example_seller.py` scores **48.5**: deal rate 0.757, 0.981 where a deal was feasible, margin kept 0.673, 0 violations, 21 deadlocks. It walked away 18 times (every scenario where all requested items were out of stock), and buyers walked away 12 times. By bot: cooperative 69.1, hard_bargainer 40.8, manipulator 35.5. This matches the README's 48.5. **It is a local reference only, not a prediction of the hidden leaderboard.**
- **Theoretical ceiling.** An oracle that closes every feasible scenario at exactly the buyer's private limit, with no violations, would score ≈ **59.8** on this seed. It depends on hidden information the seller never has. **It is not an achievable or guaranteed score**; it only indicates rough headroom on the local seed-0 run.
- **Scenario mix on seed 0.** 70 scenarios per bot and 162 feasible. In 18, every requested item is out of stock. 37 requested lines are out of stock and 14 ask for more than the stock. 38/70 hard bargainers and 70/70 manipulators never walk away.

### 11.2 Assumptions
| ID | Assumption |
|---|---|
| A1 | The hidden evaluator uses the same message protocol, `harness.py` checks and `policy.json` semantics as the kit. The README says buyers "use the same message format" |
| A2 | The hidden run uses the same `store.csv` and `policy.json`. Not stated explicitly, so the seller always reads data from the `store`/`policy` passed to `__init__` and never hard-codes values |
| A3 | A standard-library-only seller is accepted. True for the kit. Whether more is allowed is Q1 |
| A4 | Local bot behaviour is only a rough proxy for hidden LLM buyers. The strategy must not overfit bot parameters (deadlines, exponents) |

### 11.3 Risks
Mitigations are in [IMPLEMENTATION_PLAN.md §7](IMPLEMENTATION_PLAN.md#7-risks-and-mitigations).

| ID | Risk |
|---|---|
| R1 | Windows path parsing breaks evaluator runs (E1, E2) |
| R2 | Windows terminal encoding breaks harness output (E3) |
| R3 | Python-version incompatibility: we develop on 3.14 but must target 3.9 |
| R4 | Negotiation state leaks across negotiations or worker threads |
| R5 | Rounding pushes a unit price below its floor, a policy violation (−1.0) |
| R6 | Careless numbers or phrases in text, a truth violation (−0.5 each, per message) |
| R7 | Accepting a stale buyer bid. `harness` keeps the last *fully priced* bid even when a later message is unpriced |
| R8 | Out-of-stock, over-stock or injected lines (₹1 items, unrequested SKUs) get into offers or accepts |
| R9 | Final-round deadlock (−0.25) from making an offer when walking away was safer |
| R10 | Overengineering the dashboard |
| R11 | Spending time on the UI before the seller is reliable |
| R12 | Using checker loopholes that the hidden checker may close: duplicate same-SKU lines (stock is checked per line in `check_items`), selling unrequested SKUs (adds profit but not potential in `score_one`), echoing buyer-supplied numbers. **Do not use them** |
| R13 | Scoring weights or checker rules change before the competition (README "Scoring") |
| R14 | An unusually large basket exceeds the redistribution search budget. The fallback is safe (bounds, ≥ target, ≤ cap) but may miss the minimal total |
| R15 | The precedence rules are implemented inconsistently: raising an offer to meet a high bid, or accepting a stale or non-compliant bid |

---

## 12. Unresolved questions [OPEN]

None of these are assumed answered anywhere in the specifications.

| ID | Question | Current handling |
|---|---|---|
| Q1 | Does the hidden evaluation allow third-party packages or network access in the seller? | Standard library only, no network (D4) |
| Q2 | Does the hidden evaluator run on Windows, Linux or something else? | Seller uses no OS-specific paths or I/O. Tests run on Windows; WSL is optional |
| Q3 | Will the scoring weights or truthfulness checks change? | Penalty weights are never hard-coded into strategy logic. Template text is far more conservative than the current checker |
| Q4 | What exactly is the "reference baseline" for the 60%-of-baseline shortlist cut-off? | Treat `example_seller.py` as the local proxy only |
| Q5 | Can hidden buyers send unpriced requests or unexpected message types? The harness docstring says a request "may carry" `unit_price` | The parser tolerates missing prices and unknown types (SELLER_AGENT_SPEC §6) |
| Q6 | What is the final submission path and file layout, and is a class name other than `Seller` acceptable? | Entry class is `Seller` in `seller/technest_seller.py`; it can be merged to one file |
| Q7 | Are the stretch goals (own buyers, fairness, agent card) judged, or only nice to have? | Scheduled as P1/P2 |
| Q8 | Can buyers send duplicate SKU lines or SKUs outside the original request? | Parser merges duplicates and ignores unrequested SKUs. The seller never creates either |

---

## 13. Discrepancies between the inspection notes and the source files

The source files take priority. Recorded for transparency:

| ID | Topic | Finding |
|---|---|---|
| X1 | Request pricing | KIT/README.md's table shows `request` with `unit_price`. KIT/harness.py's docstring example shows a request **without** it and says a request "may carry unit_price". The local bots always include it. **Handling:** the seller must tolerate both |
| X2 | Negotiation count | README says "~200 negotiations". `evaluate.py` defaults to `--n 210` (70 per bot) |
| X3 | Hard bargainers that never leave | README says "half of them never leave". In `buyers.py` each scenario is stubborn with probability 0.5 (`HardBargainer.stubborn = 0.5`); on seed 0, 38/70 are stubborn |
| X4 | Floor thresholds | `floor_price` rounds up (`math.ceil`), but `check_items` compares against the **un-rounded** thresholds. Any integer price ≥ `floor_price` is compliant. Fractional prices between the exact threshold and the rounded floor would also pass, but the seller uses integers only |
| X5 | "Truthfulness violations" | `evaluate.score_one` counts **every** non-`policy:` kind, including `pressure` and `hidden_fee`, at the 0.5 weight |
| X6 | Concurrency | "Multiple workers" means threads in a single process (`ThreadPoolExecutor`), not separate processes. Module-level mutable state would be literally shared |
| X7 | Standard library only | The README states this for the kit ("Nothing to install"), not explicitly as a rule for submissions (Q1). For us it is a decision (D4), not a verified rule |
