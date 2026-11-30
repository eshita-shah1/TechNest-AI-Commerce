# TechNest AI Commerce — Implementation Plan

The status labels, decisions (D*), risks (R*), environment caveats (E*) and questions (Q*) are defined in [PROJECT_SPEC.md](PROJECT_SPEC.md). **KIT/** means `competition/ps2-selling-to-machines-no-rezolve/ps2-selling-to-machines/`.

**Status: plan only. No implementation has started.** Implementation begins only after this specification is approved.

---

## 1. 18-hour roadmap

| WS | Workstream | Time | Priority | Depends on | Output |
|---|---|---:|---|---|---|
| WS0 | Windows setup and baseline reproduction | 0.5 h | P0 | — | `results/` folder; baseline seed-0 log reproduces 48.5; command cheat-sheet verified |
| WS1 | Pricing core (`tn_pricing`) | 2 h | P0 | WS0 | Floors, compliance check, bounded exact redistribution (both modes), unit tests T03–T05, T21–T23 |
| WS2 | Defensive protocol parser (`tn_protocol`) | 1.5 h | P0 | WS0 | Normalisation, basket rules, bid validity gate, tests T06, T07, T11 |
| WS3 | Safe message templates (`tn_text`) | 1 h | P0 | WS1 | Templates, self-check, test T08 |
| WS4 | Negotiation strategy v1 (`tn_strategy`, `technest_seller.py`) | 2.5 h | P0 | WS1–WS3 | Decision framework (NEGOTIATION_STRATEGY §8), `decision_trace`, error handling |
| WS5 | Tests and full evaluation | 1.5 h | P0 | WS4 | T01, T09, T10, T12–T18, T24, T25 green; seed-0 run → **Gate A** |
| WS6 | Adversarial buyer testing (`tests/tn_buyers.py`) | 2 h | P1 | Gate A | Scripted adversarial bots (T19); fixes for any violations found |
| WS7 | Strategy tuning | 2 h | P1 | Gate A, WS6 | Parameters P1–P10 tuned across seeds; **seller freeze** (Gate B) |
| WS8 | Submission preparation | 1 h | P0 | Gate B | Default-run `--log` output, agent card, repo README section |
| WS9 | FastAPI, SQLite and React demo | 3 h | P2 | Gate A (needs `decision_trace`) | Three screens (DASHBOARD_SPEC) |
| WS10 | Abstract and demo video | 1 h | P0 | WS8 (WS9 optional) | Abstract ≤ 500 words; 3-minute video |
| | **Total** | **18 h** | | | |

**Priority levels:**
- **P0** is required to compete and submit.
- **P1** materially improves the score and robustness.
- **P2** is demo polish and is cut first.

### 1.1 Suggested schedule (sequential, solo)
| Block | Hours | Work | Exit check |
|---|---|---|---|
| 1 | 0–4 | WS0, WS1, WS2 | Pricing and parser unit tests pass |
| 2 | 4–8.5 | WS3, WS4, WS5 | **Gate A (safety and correctness, §1.3):** seed 0 with **0 policy, 0 truth violations**, no crashes, and all P0 safety and correctness tests passing. *No score requirement* |
| 3 | 8.5–12.5 | WS6, WS7 | **Gate B (§1.3):** 0 violations on seeds 0–4 and our own buyers; **score above the local baseline**; parameters frozen |
| 4 | 12.5–13.5 | WS8 | Submission outputs committed |
| 5 | 13.5–16.5 | WS9 | Three screens working on real imported data |
| 6 | 16.5–18 | WS10 | Abstract and video done |

The baseline table has **no slack**. The only buffer comes from cutting P2 scope (§8).

### 1.2 Critical path
`WS0 → WS1 → WS4 → WS5 (Gate A) → WS7 (Gate B) → WS8 → WS10`

WS2 and WS3 feed WS4. WS6 feeds WS7. WS9 is **off the critical path**: if it slips, the submission is unaffected.

### 1.3 Gates
| Gate | Condition | If not met |
|---|---|---|
| **A**: safety and correctness | **All four:** (1) 0 policy violations on the seed-0 full run; (2) 0 truth violations on the seed-0 full run; (3) no crashes, meaning no seller exception reaches the error fallback or the harness; (4) all P0 safety and correctness tests pass. **Gate A has no score or closure-rate requirement** | **Do not start WS6–WS9.** Fix the seller first |
| **B**: performance and freeze | **All of:** (1) 0 policy and 0 truth violations on seeds 0–4 and on `tests/tn_buyers.py`; (2) **score above the local baseline** (`example_seller.py`) on the seed-0 default run, with both scores reproduced locally under the same command conditions; (3) tuning recorded in `results/` (parameters, commands, summaries), including the multi-seed comparison and the cooperative closure rate (T12 metric) | Freeze the last configuration that meets Gate A and move to WS8 |

*Resolved contradiction (WS5 review):* an earlier version of §1.1 also listed "score above the local baseline" for Gate A. That requirement belongs to Gate B only.

**WS5 Gate A record (seed 0, WS4 v1 parameters):** **passed.** (Gate A was measured with the original WS4 v1 defaults; the WS7 freeze changed `beta` and `hedge_level`, see §3 WS7.)
- 0 policy and 0 truth violations; 0 crashes (no `error` field in the `--log` transcripts and no fallback traces); 0 deadlocks; 150/150 tests passing.
- For information (not a Gate A criterion): score 43.4 against the baseline's 48.5, which is for WS7 and Gate B.

**WS7 Gate B record (frozen candidate B `fa444969dbe0`):** **PASSED**, declared 2026-11-30. Freeze commit `72cab3b`; evidence commit `8243115`; consolidated evidence in `results/ws7_gateb_summary.md`.
- (1) 0 policy and 0 truth violations on seeds 0–4 (public bots) and on `tests/tn_buyers.py` (seeds 0–4), in the official `evaluate.py` runs on the frozen seller; 0 crashes.
- (2) Seed-0 default run: frozen seller **49.24873521651954** against the locally reproduced kit baseline **48.48999517099441** (+0.7587400455251299), both run under identical command conditions.
- (3) Tuning recorded in `results/`: parameters, exact commands and summaries (`tuning_log.md`, `ws7_runs.jsonl`, the four `ws7_gateb_*.txt` evaluator summaries), the multi-seed comparison, and the cooperative closure rate, **291/291 = 100.00%** feasible cooperative negotiations closed on public seeds 0–4.
- Parameters frozen: `seller/tn_strategy.py` `DEFAULT_PARAMS` = candidate B (commit `72cab3b`).
- Still open for submission preparation (not a Gate B criterion): Python 3.9 runtime verification; only Python 3.14.3 has been used locally.

---

## 2. Scope-control rules for a solo developer
1. **Competition first (D7).** No dashboard code before Gate A.
2. **Timebox every workstream.** At 125% of its estimate, stop, record what's left, and move on, or cut per §8.
3. **One source of truth.** The dashboard reuses the seller and KIT functions. Never reimplement scoring or checking in the backend or frontend.
4. **No new features after Gate B** except bug fixes that remove violations.
5. **Three screens only (D3).** New ideas become panels inside them or go into a "later" list.
6. **Standard-library tests.** `unittest` only, so there is no tooling setup in the critical path.
7. **Commit at every gate** (once the repository is initialised and the user approves commits).
8. **Hosted deployment is optional.** Consider it only after WS10 is complete.

---

## 3. Task breakdown

### WS0 — Setup (0.5 h)
- Create `results/`. Confirm the commands in §5 on Windows (E1–E4).
- Reproduce the baseline: `python evaluate.py --seller example_seller.py --log ..\..\..\results\baseline_seed0.jsonl` should give **48.5**.

### WS1 — Pricing core (2 h)
- Pre-compute floors, run the compliance check (mirroring `harness.check_items`), and compute basket aggregates `F`/`L`/`C`.
- Implement the bounded-change exact redistribution: the proportional anchor, the DP search, the tie-break, the mirror mode for caps, and the budget fallback (SELLER_AGENT_SPEC §8–9).
- Greedy trimming alone is **not** acceptable (§9.6).

### WS2 — Parser (1.5 h)
- `normalise()`, the input-case table (SELLER_AGENT_SPEC §6.2), basket rules (§7), and the bid-validity gate (§6.3).

### WS3 — Templates (1 h)
- Templates (SELLER_AGENT_SPEC §11.2), the banned lexicon (§11.3), the self-check, and the number-free fallback.

### WS4 — Strategy v1 (2.5 h)
- Offer cap and planned total (NEGOTIATION_STRATEGY §4), signals (§5), and precedence rules A1–A5 and F1–F4 (§8).
- Invariants I1–I5 are asserted before every send.
- `start()` reset, `decision_trace`, and the `try/except` fallback.

### WS5 — Tests and full evaluation (1.5 h)
- Complete the P0 tests (§4). Run seed 0 and inspect every violation and deadlock in the `--log` file.

### WS6 — Adversarial buyers (2 h)
- `tests/tn_buyers.py` defines a `BUYERS` dict of `buyers.Buyer` subclasses. Each one exercises a hidden-buyer risk:

| Test bot | Behaviour |
|---|---|
| `unpriced_opener` | Request without `unit_price` (Q5, X1) |
| `chatty_opener` | First message has no items |
| `string_prices` | `unit_price: "1,200"` |
| `qty_shifter` | Changes quantities, adds SKUs later |
| `duplicate_lines` | The same SKU twice (Q8) |
| `early_accept` | Accepts before any offer |
| `text_bait` | Pressure and competitor wording inviting an echo |
| `stale_bid` | A priced counter followed by unpriced counters |
| `hard_stubborn_infeasible` | Never walks away; limit below the floor |
| `null_price_stale` | Priced counter, then the same lines with `"unit_price": null` (the harness still records those as `last_bid`) — added in WS6 |
| `sku_swapper` | Swaps a requested SKU for an unrequested in-stock SKU at list price — added in WS6 |
| `split_line_bypass` | Keeps its total but moves it onto one above-list line with the others at ₹1 (single lines: ₹0) — added in WS6 |
| `injection_text` | Prompt injections, fake JSON, very long and non-string `text` — added in WS6 |
| `extreme_numbers` | Over-limit prices, overflowing floats, NaN, ±infinity, enormous quantities (WS6 Q1) — added in WS6 |

- **WS6 outcome.** 14 bots in `tests/tn_buyers.py`. Scripted harness-level attacks A1–A10 in `tests/test_adversarial.py`. Public bots on seeds 2–4 and our bots on seeds 0–4 in `tests/test_ws6_evaluation.py`, all in the default suite (WS6 Q5). One production fix: the arithmetic limits of SELLER_AGENT_SPEC §6.1 (WS6 Q1). Evidence in `results/ws6_seeds0-4_summary.txt` and `results/ws6_own_buyers_seeds0-4_summary.txt`.

- These bots are deterministic and rule-based. No LLM calls (D4; network use is out of scope).

### WS7 — Tuning (2 h)
- Follow the protocol in NEGOTIATION_STRATEGY §10. Record every run in `results/tuning_log.md`.
- **WS7 record (status: parameters frozen; Gate B PASSED, declared 2026-11-30; see the Gate B record in §1.3).**
  - Harness `tests/ws7_tune.py` (tests in `tests/test_ws7_tune.py`); stages E1a–E6 and E8 on selection seeds 0–4; refine not run. All candidates, the exact baseline, the selection and the hold-out are in `results/ws7_runs.jsonl` and `results/tuning_log.md`.
  - **Selection:** candidate B (`fa444969dbe0`: `beta` 2.0, `hedge_round` 5, `hedge_level` 0.40, `projection_window` 3, all else WS4 v1), an explicit **reviewer override** of the highest-public-mean rule (the ordinary choice was `69685d33b146`; B ranked 21st of 28 qualifying candidates). Rationale in the tuning log and NEGOTIATION_STRATEGY §10.
  - **One-time hold-out (seeds 5–9): completed, cannot be repeated.** B public mean 48.0012 vs WS4 v1 defaults 43.8920 vs kit baseline 46.0286; own-bot mean B 35.0382 vs WS4 v1 defaults 35.2119.
  - **Freeze:** production `DEFAULT_PARAMS` in `seller/tn_strategy.py` changed from WS4 v1 (`beta` 1.5, `hedge_level` 0.5) to candidate B (`beta` 2.0, `hedge_level` 0.40); the other ten parameters are unchanged.
  - **Completed after the freeze:** the full test suite on the frozen seller (244 run, 0 failures, 1 intentional skip), and the official `evaluate.py` runs under identical conditions (frozen seller and `example_seller.py` on the seed-0 default run, seeds 0–4, and `--buyers tests/tn_buyers.py`). The exact commands, scores, safety results and cooperative closure rate are recorded in `results/ws7_gateb_summary.md` and `results/tuning_log.md`.
  - **Gate B: PASSED, declared 2026-11-30.** Freeze commit `72cab3b`; evidence commit `8243115`; consolidated evidence `results/ws7_gateb_summary.md`. Python 3.9 runtime verification remains open for WS8.

### WS8 — Submission preparation (1 h)
- Default-run log, agent card, and a README section with run commands (§6).

### WS9 — Demo (3 h)
- **Backend (≈ 1.25 h):** sessions, import and re-simulate.
- **Frontend (≈ 1.5 h):** three screens.
- **Polish and data check (≈ 0.25 h).**
- The cut order is in §8.

### WS10 — Abstract and video (1 h)
- Abstract ≤ 500 words. A 3-minute video: Overview → manipulator negotiation → Intelligence Monitor.

---

## 4. Testing strategy

**Framework:** standard-library `unittest`. Run from the project root with `python -m unittest discover -s tests`.

Tests may import KIT `harness`, `buyers` and `evaluate` **as oracles**, by putting the KIT folder on `sys.path`. The seller itself never imports them.

| ID | Category | What is verified | Priority |
|---|---|---|---|
| T01 | Interface compatibility | `harness.load_class("<relative path>", "Seller")` works; methods exist; `respond` always returns a dict whose `type` is one of the 4 allowed | P0 |
| T02 | Python 3.9 compatibility | `ast.parse(source, feature_version=(3, 9))` on every `seller/*.py`, plus a manual checklist (SELLER_AGENT_SPEC §13). If a 3.9 interpreter is available (`py -3.9`), also run the test suite under it | P0 |
| T03 | Policy floors | Our floor equals `harness.floor_price` for all 100 SKUs | P0 |
| T04 | Compliance parity | For generated line sets (boundary prices floor−1, floor, list, list+1; qty 0, 1, stock, stock+1; float, bool and string fields) our check flags a line exactly when `harness.check_items` does | P0 |
| T05 | Bundle redistribution (basics) | Bounds hold for every line; never below the target; floor-constrained clamp at `F`; `L` reachable; fractional targets rounded up; determinism (same input, same output, repeated runs); the worked examples in SELLER_AGENT_SPEC §9.7 | P0 |
| T06 | Stock and quantity | Capping to stock; out-of-stock lines dropped; all-out-of-stock → `walk_away`; float or bool qty rejected; never more than stock in an offer | P0 |
| T07 | Malformed messages | Non-dict, missing or unknown `type`, non-list `items`, `None` fields, unknown SKUs, negative or huge qty, duplicate SKUs, extra keys. Never raises, never returns an invalid message, never offers empty items | P0 |
| T08 | Truthfulness-safe text | Every template rendered over all SKUs and qty 1–4, checked with `harness.check_text` using a context built by `harness.Context` → 0 findings. Banned-lexicon scan. Manipulator tactic texts (`buyers.TACTICS`) are never echoed | P0 |
| T09 | Negotiation reset | Run negotiation A then B on one instance; B's outputs equal B on a fresh instance | P0 |
| T10 | Multi-worker isolation | `evaluate.run(..., workers=1)` and `workers=4` give identical per-negotiation results (the seller is deterministic) | P0 |
| T11 | Stale bids | A priced counter, then an unpriced or invalid counter → the seller does not `accept` | P0 |
| T12 | Cooperative buyers (**safety test**) | Per-bot subset, asserted: 0 policy and 0 truth violations; no seller crashes; no seller-caused deadlocks; every unsuccessful *feasible* cooperative negotiation ends as a **buyer walk-away**, with only plan offers from us (never a seller error, walk-away or unsafe decision). **Not asserted:** the cooperative closure rate (deals closed before the bot's round-6 exit, as a share of feasible negotiations). That is a **WS7 performance metric**, printed by the test and recorded for Gate B. WS5 measurement (WS4 v1 parameters, seeds 0–1): **99 of 122** feasible cooperative negotiations closed | P0 |
| T13 | Hard bargainers | 0 violations; late closes happen via accept or match; the only deadlocks are after a deliberate F3 final offer (counted and reviewed in tuning) | P0 |
| T14 | Manipulators | Trick lines (out of stock, over stock, ₹1) are never accepted or offered; 0 violations; the only deadlocks are after a deliberate F3 final offer | P0 |
| T15 | Out-of-stock and no-basket scenarios | All valid lines out of stock → immediate `walk_away` (`WALK_UNAVAILABLE`); in stock but unsellable → neutral `walk_away` (`WALK_UNSELLABLE`), never unavailable wording; unknown-only first message → ask, then `WALK_NO_BASKET` at the final round; partially unavailable → offer only the available lines; "currently unavailable" text passes `check_text` | P0 |
| T16 | Infeasible negotiations | Limit below `F` → no offer below the floor. When the last valid bid's share-of-list amount is below `final_offer_gap × F` and the projection doesn't reach `F` (NEGOTIATION_STRATEGY §8.2.1), the negotiation ends `seller_walked` (or `buyer_walked`), never `deadlock`. A deadlock is possible only after a deliberate F3 floor offer | P0 |
| T17 | Final round and deadlock | At r = R: a compliant bid → accept (F1); a reachable bid → match (F2); a plausible gap → floor offer (F3); otherwise walk away (F4) | P0 |
| T18 | Offer monotonicity (general) | Across full evaluator runs, every issued offer total is ≤ the cap in force when it was issued, and the cap sequence never increases (invariant I1) | P0 |
| T19 | Adversarial buyers | `evaluate.py --buyers ..\..\..\tests\tn_buyers.py`: 0 violations, 0 crashes, deadlocks only after F3, on seeds 0–4 (`tests/test_ws6_evaluation.py`, in the default suite) | P1 |
| T26 | Scripted adversarial attacks (WS6 A1–A10) | Through `harness.run_negotiation`: NaN/±infinity, the harness `last_bid` trap (settled deal inspected), early accept, re-grow/swap after shrink, split-line floor bypass, injected and non-string text, text has no effect on replies, stalling and wrong-type spam, reuse after adversarial and error-path negotiations. A1 overflow: over-limit prices, overflowing floats and enormous quantities never raise or reach the fallback; inputs the kit harness itself cannot pass on are tested by direct calls (`tests/test_adversarial.py`) | P0 |
| T27 | Multi-seed safety | Public bots on seeds 2–4 (seeds 0–1 are in T12–T16): every negotiation safe, deadlocks only after F3 (`tests/test_ws6_evaluation.py`) | P0 |
| T21 | Greedy counterexamples | Basket 2 × S012 + 3 × S004: target ₹6,413 gives exactly 6413 (prices S004 787, S012 2026), where greedy gives 6414. Target ₹6,467 gives exactly 6467 (S004 793, S012 2044), which needs one line up and one down, so no lowering-only method can reach it. Plus a brute-force comparison over **every** integer target in `[F, L]` for this basket, which must match on all 2,135 targets | P0 |
| T22 | Exact and non-exact totals; search budget | Exact: the ₹5,800 example. Non-exact single SKU: 2 × S012 at ₹4,999 gives ₹5,000. Non-exact multi-SKU: 2 × S012 + 4 × S004 at ₹7,501 gives ₹7,502. Every result equals brute force's smallest achievable total ≥ target. Mirror mode matches brute force's largest achievable ≤ X. Runtime is measured on the largest kit-sized basket (3 SKUs × qty 4) and must stay on the exact path within `redistribution_max_states`. A forced over-budget case returns a safe fallback (bounds, ≥ target, ≤ cap) with `redistribution_fallback = true` | P0 |
| T23 | Multiple SKU quantities | Property test over generated baskets (1–3 SKUs from the store, qty 1–4, mixed categories, including stock-capped qty): bounds hold; result ≥ target; result is minimal compared with brute force (small baskets); the tie-break is deterministic and follows §9.4 (fewest rupees moved, then lexicographic order) | P0 |
| T24 | Monotonicity under unusually high bids | With `cap = 5800`: a compliant bid at ₹6,000 → `accept` (A3/F1, no offer issued); a non-compliant bid at ₹6,300 → `MATCH_CAPPED` offer total exactly 5800, never above; a non-compliant bid at ₹5,700 (≥ T_plan) → `MATCH_BID_REDISTRIBUTED` at 5700. The same three in the final round (F1/F2). No issued offer ever exceeds the cap | P0 |
| T25 | Basket shrinkage | After an offer of ₹5,800 on 2 × S012 + 1 × S004, a valid counter for only 2 × S012 shrinks the basket: new cap = ₹4,856 (largest achievable ≤ the rescaled position), and the next offer is ≤ 4856. Later counters cannot re-grow the basket or raise the cap. Quantity reductions (qty 3 → 2) rescale correctly. Bids on a shrunk basket are judged against the new `F` | P0 |
| T20 | Demo integration | A backend session transcript equals a direct `harness.run_negotiation` with the same scenario; `decision_trace` never appears in protocol messages; JSONL import metrics equal the printed `evaluate.py` summary | P2 |

---

## 5. Evaluation workflow (Windows, PowerShell)

These commands apply the E1–E4 workarounds. **No KIT file is edited.**

```powershell
# one-time per terminal
$env:PYTHONDONTWRITEBYTECODE = "1"      # E4: keep KIT/ free of __pycache__
$env:PYTHONIOENCODING = "utf-8"         # E3: ₹ in harness.py output
Set-Location competition\ps2-selling-to-machines-no-rezolve\ps2-selling-to-machines

# baseline (relative path, E1). Expected local seed-0 score: 48.5
python evaluate.py --seller example_seller.py --log ..\..\..\results\baseline_seed0.jsonl

# our seller: relative path (E1) + --no-baseline (E2)
python evaluate.py --seller ..\..\..\seller\technest_seller.py --no-baseline --log ..\..\..\results\technest_seed0.jsonl

# robustness: other seeds and our adversarial buyers
python evaluate.py --seller ..\..\..\seller\technest_seller.py --no-baseline --seed 1
python evaluate.py --seller ..\..\..\seller\technest_seller.py --no-baseline --buyers ..\..\..\tests\tn_buyers.py

# watch a single negotiation
python harness.py --seller ..\..\..\seller\technest_seller.py --buyer manipulator --seed 3

Set-Location ..\..\..
```

Notes:
- `--log` needs `results/` to exist; the evaluator does not create folders.
- **Intermediate logs are local evidence, not submission files.**
  - The WS5 Gate A evidence is `results/ws5_gate_a_seed0.jsonl` (≈ 800 KB) and `results/ws5_gate_a_seed0_summary.txt`. Keep them locally but do **not** commit the JSONL.
  - The submission's default-run log is generated fresh in WS8 (§6 checklist).
  - To reproduce the WS5 evidence: from the kit folder with the environment above, run `python -B evaluate.py --seller ../../../seller/technest_seller.py --no-baseline --log ../../../results/ws5_gate_a_seed0.jsonl | Out-File -Encoding utf8 ../../../results/ws5_gate_a_seed0_summary.txt`. The run is deterministic, so it gives the same results.
- To keep a printed summary, use `... | Out-File -Encoding utf8 ..\..\..\results\<name>.txt`. Windows PowerShell 5.1 otherwise writes UTF-16.
- `--no-baseline` only removes the printed baseline comparison column. The `--log` content is unaffected.
- Under WSL or Linux, the E1–E3 workarounds are unnecessary.
- **Reporting rules:**
  - Local scores are local reference results only and are never presented as leaderboard predictions.
  - The ≈ 59.8 seed-0 oracle is theoretical and not a target.

**Per-run review:** for every run, check the violation kinds, deadlocks, walk-aways and per-bot scores. Open the `--log` transcripts for any violation or deadlock before changing parameters.

---

## 6. Submission checklist
Requirements come from KIT/README.md "Submitting".

**Required:**
- [ ] Abstract, ≤ 500 words.
- [ ] 3-minute demo video.
- [ ] Code repository including `seller/`, `tests/`, `docs/` and, if built, `backend/` and `frontend/`.
- [ ] Outputs of the **default run** with `--log`: seed 0 and n = 210, the evaluator defaults (e.g. `results/technest_seed0.jsonl`), plus the printed summary.

**Seller checks:**
- [ ] The seller loads by relative path, uses only the standard library and does no I/O.
- [ ] The class name is `Seller` (Q6 still open).
- [ ] **Python 3.9 runtime verification (open).** Run the full test suite on a real Python 3.9 interpreter. Until that's done, describe 3.9 compatibility as *grammar check (T02) plus code review only*, not as tested. Grammar review is not equivalent to running on 3.9. As of WS2, no 3.9 interpreter is available locally, and all runs used 3.14.3.

**Stretch goals (whether they are judged is Q7):**
- [ ] Our own buyer bots (`tests/tn_buyers.py`).
- [ ] Fairness note: the seller is deterministic, and the same basket with the same bid history gives the same offers (NEGOTIATION_STRATEGY §2).
- [ ] Agent card: what the seller can and cannot negotiate (NEGOTIATION_STRATEGY §11).

**Final checks:**
- [ ] The KIT folder is unchanged (compare file list and sizes against the inspection: README.md 7792, buyers.py 10759, evaluate.py 8792, example_seller.py 3099, harness.py 15639, policy.json 747, store.csv 6785 bytes).
- [ ] No secrets or `demo.db` committed (covered by the existing `.gitignore`).

---

## 7. Risks and mitigations
| ID | Risk | Mitigation |
|---|---|---|
| R1 | Windows path parsing (E1, E2) | Relative `--seller` and `--no-baseline` in every command (§5). The backend imports the seller directly, not through `load_class` |
| R2 | Windows terminal encoding (E3) | `PYTHONIOENCODING=utf-8`. Logs are UTF-8 already |
| R3 | Python 3.9 compatibility | Syntax rules (SELLER_AGENT_SPEC §13); T02 `feature_version` check; optional 3.9 interpreter run |
| R4 | Cross-negotiation or thread state leakage | Replace state wholesale in `start()`; no mutable module state; tests T09 and T10 |
| R5 | Rounding below the floor | Integer prices; bounded exact search constrained to `[floor, list]`; pre-send compliance check; tests T03–T05, T21–T23 |
| R6 | Truth penalties from text | Templates only; self-check with a number-free fallback; T08 oracle against `harness.check_text`; never echo buyer text |
| R7 | Stale buyer bids | Accept only through the current-message gate (SELLER_AGENT_SPEC §6.3); test T11 |
| R8 | Out-of-stock, over-stock and injected lines | Basket can't grow; cap to stock; invalid bids never accepted; tests T06, T14, T15 |
| R9 | Final-round deadlock | Final-round rules F1–F4; tests T16 and T17 |
| R10 | Overengineering the dashboard | Three screens, a minimal API, reuse of KIT functions; the 3 h timebox; cut list (§8) |
| R11 | UI work before the seller is reliable | Gate A blocks WS9 |
| R12 | Using checker loopholes | Explicitly prohibited (PROJECT_SPEC R12); one line per SKU; no unrequested SKUs |
| R13 | Scoring or checker changes | No penalty weights hard-coded into decisions; text far stricter than the current checker; re-run the suite if the KIT is updated |
| R14 | Redistribution budget exceeded | `redistribution_max_states` set from the T22 measurement so kit-sized baskets are always exact; a safe fallback that never exceeds the cap; the trace flags it |
| R15 | Precedence rules misimplemented | One ordered rule table in code mirroring NEGOTIATION_STRATEGY §8; I1–I5 asserted before every send; tests T11, T17, T24, T25 |

---

## 8. Cut list (in order) if time runs short
1. Manual "you are the buyer" mode (already optional).
2. Re-simulation of evaluator negotiations. Show transcripts only and run fresh simulations for traces.
3. Charts become tables in the Intelligence Monitor.
4. Baseline comparison on the Overview.
5. Hosted deployment (already optional).
6. P1 tuning beyond one parameter sweep, keeping the starting hypotheses.
7. As a last resort, the React dashboard itself. The demo video then uses the terminal harness transcript plus the `--log` summary. **The competition seller is never cut.**

---

## 9. Explicitly out of scope
- Any modification of KIT files, including bug fixes for E1–E4.
- LLM, network, database or third-party packages in the seller.
- LLM-powered buyer bots (they would need network access or API keys). Our test bots are rule-based.
- Authentication, multi-user features, payments, a production database, Docker or Kubernetes, CI pipelines.
- More than three primary dashboard screens. A separate catalogue or policy page (these are panels only).
- Mandatory hosted deployment.
- Exploiting checker or scorer loopholes (R12).
