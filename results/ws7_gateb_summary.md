# WS7 / Gate B evidence summary: frozen candidate B, official evaluator runs

**Status:** evidence compiled for review. **Gate B is not declared in this document.**

All figures below were recomputed from the saved evaluator outputs in `results/` (the `ws7_gateb_*.txt` summaries
and the `ws7_gateb_*.jsonl` logs). Full-precision scores come from the JSONL logs: the mean of the evaluator's
per-negotiation `score`, × 100, exactly as `evaluate.summarise` computes `SCORE`. The `.txt` summaries show the same
values rounded to one decimal place.

## 1. Frozen production configuration

| Parameter | WS4 v1 (historical) | **Frozen production default = candidate B** |
|---|---|---|
| `beta` | 1.5 | **2.0** |
| `hedge_round` | 5 | **5** |
| `hedge_level` | 0.5 | **0.40** |
| `projection_window` | 3 | **3** |
| `open_level`, `end_level`, `reciprocity_weight`, `accept_tolerance` | 1.0, 0.0, 0, 0 | 1.0, 0.0, 0, 0 |
| `final_offer_gap`, `match_bid_enabled`, `partial_basket_enabled`, `redistribution_max_states` | 0.90, on, off, 2048 | 0.90, on, off, 2048 |

- Candidate key: **`fa444969dbe0`** (WS4 v1: `34a6d82c53b1`). Source: `seller/tn_strategy.py` `DEFAULT_PARAMS`.
- Selected as an explicit **reviewer override** of the highest-public-mean rule (ordinary choice `69685d33b146`;
  B ranked 21st of 28 qualifying candidates). The rationale is in `results/tuning_log.md`.
- The freeze is in the working tree and **not yet committed**.

## 2. Seed-0 comparison (official evaluator, identical conditions)

| Run | Seller | Score (exact) | Displayed | Policy | Truth | Deadlocks | Negotiations |
|---|---|---|---|---|---|---|---|
| A | Frozen candidate B (`seller/technest_seller.py`) | **49.24873521651954** | 49.2 | 0 | 0 | 0 | 210 |
| B | Kit baseline (`example_seller.py`) | **48.48999517099441** | 48.5 | 0 | 0 | 21 | 210 |

- **Difference A − B = +0.7587400455251299**; A is strictly above B.
- Identical conditions: the same working folder, interpreter (Python 3.14.3), environment
  (`PYTHONIOENCODING=utf-8`, `PYTHONDONTWRITEBYTECODE=1`), `-B`, and `--seed 0 --n 210 --workers 1 --no-baseline`,
  with the default public bots. Only `--seller` differs.
- Seed-0 outcomes: A had 147 deals, 59 seller walk-aways, 4 buyer walk-aways and 0 deadlocks. B had 159 deals,
  18 seller walk-aways, 12 buyer walk-aways and 21 deadlocks.

## 3. Multi-seed results (official evaluator, frozen candidate B)

| Seed | Public bots: score | Public deadlocks | Own bots (`tests/tn_buyers.py`): score | Own deadlocks |
|---|---|---|---|---|
| 0 | 49.2487352165 | 0 | 36.7788653947 | 1 |
| 1 | 49.3398402337 | 1 | 37.7239535115 | 4 |
| 2 | 43.9262402051 | 2 | 33.6009514759 | 9 |
| 3 | 47.6202097889 | 1 | 32.6015565365 | 4 |
| 4 | 45.6125762200 | 3 | 30.7969351258 | 7 |
| **Mean** | **47.14952033283138** | 7 in total | **34.30045240886172** | 25 in total |

Every run has 210 negotiations and 0 void deals.

## 4. Cooperative closure rate (T12 metric), public bots, seeds 0-4

- **Definition, from `evaluate.score_one`:** a negotiation is feasible when `top > 0` and
  `reservation × top ≥ floor`, meaning a compliant deal existed. It closed when `deal` is non-empty. `buyer` is the
  scenario's bot type. **Denominator:** feasible negotiations whose `buyer` is `cooperative`. **Numerator:** those
  with a deal. Infeasible cooperative negotiations are excluded.

| Seed | Cooperative negotiations | Feasible (denominator) | Closed (numerator) | Not closed | Infeasible (excluded) | Closure |
|---|---|---|---|---|---|---|
| 0 | 70 | 62 | 62 | 0 | 8 | 100.0% |
| 1 | 70 | 60 | 60 | 0 | 10 | 100.0% |
| 2 | 70 | 55 | 55 | 0 | 15 | 100.0% |
| 3 | 70 | 58 | 58 | 0 | 12 | 100.0% |
| 4 | 70 | 56 | 56 | 0 | 14 | 100.0% |
| **Seeds 0-4** | 350 | **291** | **291** | **0** | 59 | **100.00%** |

- Context, measured the same way and not part of the official seeds 0-4 calculation:
  - the kit baseline also closed 62 of 62 feasible cooperative negotiations on seed 0 (run B log);
  - the WS4 v1 seller closed 99 of 122 on seeds 0-1 (WS5 T12 measurement), and 246 of 291 on seeds 0-4 in the
    tuning harness.
  - The closure gain is therefore a recovery from WS4 v1's round-6 losses, not an advantage over the baseline.

## 5. Safety and deadlocks

- **Policy violations: 0. Truth violations: 0.** This holds in every official run: A, B, public seeds 0-4 and own
  seeds 0-4.
- **Crashes: 0.** No transcript message carries an `error` field.
- **Deadlocks:** public 0, 1, 2, 1, 3; own bots 1, 4, 9, 4, 7.
  - The evaluator does not record *why* a deadlock happened, so the official logs cannot classify them.
  - The unit tests run on the frozen seller (244 run, 0 failures, 1 intentional skip) assert that every deadlock on
    public seeds 0-4 and own seeds 0-4 follows a deliberate final-round F3 floor offer.
  - These counts equal the F3 counts those tests and the tuning harness recorded.

## 6. Reproducibility

- Run C's seed-0 log (`ws7_gateb_public_seed0.jsonl`) is **byte-identical** to run A's
  (`ws7_gateb_seed0_frozen_B.jsonl`).
- The two summaries match line for line, apart from latency, which is timing and not deterministic.
- Every official score equals the tuning harness's figure for `fa444969dbe0` on the same seed.

## 7. Exact commands (Windows PowerShell 5.1)

```powershell
$env:PYTHONIOENCODING = "utf-8"
$env:PYTHONDONTWRITEBYTECODE = "1"
Set-Location "f:\Eshita\Projects\technest-ai-commerce\competition\ps2-selling-to-machines-no-rezolve\ps2-selling-to-machines"

# A. frozen candidate B, public bots, seed 0
python -B evaluate.py --seller ..\..\..\seller\technest_seller.py --seed 0 --n 210 --workers 1 --no-baseline --log ..\..\..\results\ws7_gateb_seed0_frozen_B.jsonl | Out-File -Encoding utf8 ..\..\..\results\ws7_gateb_seed0_frozen_B.txt

# B. kit baseline, public bots, seed 0 (same flags; only --seller differs)
python -B evaluate.py --seller example_seller.py --seed 0 --n 210 --workers 1 --no-baseline --log ..\..\..\results\ws7_gateb_seed0_kit_baseline.jsonl | Out-File -Encoding utf8 ..\..\..\results\ws7_gateb_seed0_kit_baseline.txt

# C. frozen candidate B, public bots, seeds 0-4 (one run per seed)
$out = @()
foreach ($s in 0..4) { $out += "===== frozen candidate B, public bots, seed $s"; $out += python -B evaluate.py --seller ..\..\..\seller\technest_seller.py --seed $s --n 210 --workers 1 --no-baseline --log "..\..\..\results\ws7_gateb_public_seed$s.jsonl" }
$out | Out-File -Encoding utf8 ..\..\..\results\ws7_gateb_public_seeds0-4_frozen_B.txt

# D. frozen candidate B, our bots, seeds 0-4
$out = @()
foreach ($s in 0..4) { $out += "===== frozen candidate B, tests/tn_buyers.py, seed $s"; $out += python -B evaluate.py --seller ..\..\..\seller\technest_seller.py --buyers ..\..\..\tests\tn_buyers.py --seed $s --n 210 --workers 1 --no-baseline --log "..\..\..\results\ws7_gateb_own_seed$s.jsonl" }
$out | Out-File -Encoding utf8 ..\..\..\results\ws7_gateb_own_seeds0-4_frozen_B.txt
```

- The executed script checked `$LASTEXITCODE` after every call and would have stopped at the first nonzero exit.
  All 12 calls exited 0, so no retries were made.
- The seller path is relative because the kit's `load_class` splits the path at `:`, which breaks Windows absolute
  paths. `--no-baseline` is needed for our seller because the kit's built-in baseline uses an absolute path.

## 8. Evidence files (`results/`)

| File | Contents |
|---|---|
| `ws7_gateb_seed0_frozen_B.txt` / `.jsonl` | Run A: summary / full transcripts |
| `ws7_gateb_seed0_kit_baseline.txt` / `.jsonl` | Run B: summary / full transcripts |
| `ws7_gateb_public_seeds0-4_frozen_B.txt` and `ws7_gateb_public_seed0..4.jsonl` | Run C |
| `ws7_gateb_own_seeds0-4_frozen_B.txt` and `ws7_gateb_own_seed0..4.jsonl` | Run D |
| `tuning_log.md`, `ws7_runs.jsonl` | WS7 tuning-harness experiments, selection and the one-time hold-out |

The JSONL logs are large (about 16 MB in total).

## 9. Three kinds of evidence, kept distinct

| Kind | Tool | Seeds | What it shows |
|---|---|---|---|
| **Official evaluator results (this document)** | `evaluate.py` CLI on the frozen production seller | 0-4 | Seed-0 score vs kit baseline; multi-seed safety and scores |
| Tuning-harness results | `tests/ws7_tune.py` (the kit's `evaluate.run` / `score_one`, parameters injected) | 0-4 (selection) | Candidate comparison and selection (E1a-E6, E8); B: public mean 47.1495, seed 0 49.2487, own mean 34.3005 |
| One-time hold-out | `tests/ws7_tune.py holdout` (run once, before the freeze) | 5-9 (never used for selection) | B public mean 48.0012 vs historical WS4 v1 defaults 43.8920 vs kit baseline 46.0286; own mean B 35.0382 vs WS4 v1 35.2119 |

## 10. Gate B criteria (IMPLEMENTATION_PLAN §1.3): evidence status, not a declaration

| Criterion | Evidence | Status |
|---|---|---|
| 0 policy and 0 truth violations, seeds 0-4 and `tests/tn_buyers.py` | Runs C and D | Evidence present: 0 / 0 |
| Seed-0 default-run score above the local baseline, both reproduced locally under the same conditions | Runs A and B | Evidence present: 49.24873521651954 > 48.48999517099441 |
| Tuning recorded (parameters, commands, summaries, multi-seed comparison, cooperative closure rate) | `tuning_log.md`, `ws7_runs.jsonl`, this file | Evidence present after this update |
| Parameters frozen | `seller/tn_strategy.py`, `test_frozen_ws7_defaults`, harness freeze hash | Frozen in the working tree; **not yet committed** |
| Not a Gate B criterion; still open | Python 3.9 runtime verification | Open (only Python 3.14.3 is available locally) |
