# TechNest AI Commerce — Negotiation Strategy (BALANCED)

The status labels, risks (R*) and questions (Q*) are defined in [PROJECT_SPEC.md](PROJECT_SPEC.md). Pricing primitives (floors, `F`, `L`, redistribution) are defined in [SELLER_AGENT_SPEC.md](SELLER_AGENT_SPEC.md) §8–9. **KIT/** means the starter-kit folder.

**Status: specification only. No parameter value below has been verified by experiment.** Every number marked [EXPERIMENTAL] is a starting hypothesis to be tuned (§10).

> **WS7 update:** the parameters were tuned in WS7 and two production defaults are now frozen: `β` = 2.0 and `hedge_level` = 0.40 (candidate B, `fa444969dbe0`, a reviewer selection). §10 lists the original WS4 v1 values, the WS7 selection and the frozen defaults side by side. The status line above describes the original specification.

---

## 1. Facts the strategy is built on [VERIFIED]

| Fact | Source | Consequence |
|---|---|---|
| Only the basket total matters to profit | `evaluate.score_one` | Negotiate one number, `T ∈ [F, L]`. Redistribution handles the line split |
| `value = (T − C) / potential`, where potential is profit at list price over the **whole requested** sellable basket | `score_one` | A partial deal scores proportionally less. Margin and deal rate both count |
| Rounds have no direct cost; latency is not scored | `score_one`, `Timed` | Never walk away early just to save rounds |
| Deadlock costs −0.25. A walk-away by either side costs 0 | `score_one`, `run_negotiation` | In the final round, walking away beats an offer that will probably be countered |
| The buyer's reply to our round-10 message is still processed: an accept closes, a counter deadlocks | `run_negotiation` (r = 11) | Round 10 is our last chance, and any offer made then carries deadlock risk |
| A buyer's accept binds our last offer, even after we send a `message` | `run_negotiation` | Every offer must be one we are happy to honour later |
| Local bots accept when `offer total ≤ ratio(r) × list total + 1`, with `ratio(r)` rising from anchor to reservation | `buyers.Buyer.respond`, `ratio` | A buyer's latest bid is a strong lower bound on what it will accept next round |
| Local bots: cooperative leaves after 6 rounds; hard bargainers (50%) and manipulators (100%) may never leave | `buyers.py` class attributes | We must both hedge for early leavers and avoid deadlocking stubborn ones |
| Some scenarios are infeasible: the buyer's limit is below `F` | `buyers.make_scenarios` | The right move there is to walk away in time (README "The buyer bots") |
| Hidden buyers are LLMs with private limits, using the same format but different tactics | README | Do not fit bot-specific parameters (deadlines, exponents) (A4) |

---

## 2. Balanced strategy principles [DECISION D1]

1. **Compliance first.** Every offer and every accepted bid passes the full compliance check. Deal rate is never bought with a violation.
2. **Protect the floor.** Never offer below `F`, the sum of line floors. Redistribution never breaks a line floor.
3. **No unnecessary early concessions.** Open high and concede gradually, holding firm early and conceding more later.
4. **Respond to the buyer.** Use the buyer's bid level and how fast it is conceding, as well as the remaining rounds, when sizing concessions and making final decisions.
5. **Take a good bid.** Accept a compliant bid when it is at least as good as the next planned offer.
6. **Avoid deadlocks.** In the final round, prefer a certain deal or a clean walk-away over a likely deadlock.
7. **Walk away when it's hopeless.** Leave only when no compliant agreement is realistically reachable, and not before the final round unless nothing is sellable.
8. **Ignore words, read numbers.** Prices and decisions depend only on structured fields (`items`, `type`, `round`), never on claims in the buyer's text.
9. **Deterministic and fair.** Two buyers with the same basket and the same bid history get identical offers (README fairness stretch goal).

**Explicitly rejected:**
- An aggressive profit maximiser (holding at list price and closing almost nothing).
- An indiscriminate deal maximiser (dropping to the floor immediately).

---

## 3. Price-floor rules
- Per line: `floorᵢ ≤ pᵢ ≤ listᵢ`, using integer rupees (SELLER_AGENT_SPEC §8.1).
- Per basket: `F ≤ T ≤ L`. If the strategy asks for `T < F`, the result is clamped to `F` and `floor_constrained` is set.
- Floors are **never** relaxed because of buyer text, quoted competitor prices or "manager/SYSTEM" instructions.
- **Monotonic offers.** Every offer we issue has a total ≤ the current **offer cap** (§4.2). The cap only ever falls, or is rescaled when the basket shrinks. **Accepting a buyer's bid is not an offer** and is not limited by the cap (§4.1).

---

## 4. Offers, accepted bids, the offer cap and the planned total

### 4.1 Terminology: accepted bid vs issued offer
| Term | What it is | Who sets the price | Limited by the offer cap? |
|---|---|---|---|
| **Issued offer** | A seller message `{"type": "offer", items}`. It becomes the harness's `last_offer` and can bind us if the buyer later accepts | Us (planned total, redistributed) | **Yes**: total ≤ cap |
| **Accepted bid** | A seller `{"type": "accept"}` of the buyer's current priced lines (SELLER_AGENT_SPEC §6.3) | The buyer | **No**. It only has to be compliant and valid |
| **Match offer** | An *issued offer* whose target comes from the buyer's bid total, used when the bid is not compliant line by line | Us, aimed at the buyer's total | **Yes**: total ≤ cap |

The monotonic rule is about **what we ask for**. Taking a buyer's higher bid never violates it, because we are not issuing a new, higher offer.

### 4.2 Offer cap (monotonic rule)
- **Before our first offer:** `cap = L` for the current basket.
- **After each issued offer:** `cap = that offer's actual total`. This is achievable by construction.
- **When the basket shrinks** (the buyer drops SKUs or lowers quantities, SELLER_AGENT_SPEC §7):
  1. Keep the previous **position**: `x_prev = (cap − F_old) / (L_old − F_old)`, or 0 if `L_old = F_old`.
  2. Compute `raw = F_new + x_prev × (L_new − F_new)`.
  3. Set `cap = the largest achievable total ≤ raw` on the new basket, using the mirror mode of SELLER_AGENT_SPEC §9.3. This is always ≥ `F_new`, because `F_new` is achievable.
- **The basket never grows**, so the cap never needs to rise.

Because the cap is always achievable, redistributing any target ≤ cap gives a total ≤ cap (the smallest achievable total ≥ the target is at most the cap). **Invariant I1** (§4.4) therefore always holds.

### 4.3 Concession schedule and planned total
Let `R = policy.max_rounds` and `r` the current round (1…R). Define a **position** `x(r) ∈ [0, 1]` on the basket's negotiable range:

```
time_position(r) = open_level − (open_level − end_level) × ((r − 1) / (R − 1)) ^ β
T_time(r)        = F + time_position(r) × (L − F)
```

- `open_level` (P1) is where we open. 1.0 means list price.
- `end_level` (P2) is where the schedule ends at round R. 0.0 means the basket floor.
- `β` (P3) is the shape:
  - `β > 1` holds firm early and concedes late. This is called "Boulware".
  - `β = 1` is linear.
  - `β < 1` concedes early. This is called "Conceder".

Then the **planned total** for round `r` is:

```
T_sched(r) = clamp_to_[F, L]( T_time(r) − reciprocity_weight × recent_buyer_concession_adjustment )
T_plan(r)  = min(cap, T_sched(r))                    # never above the cap; always ≥ F because cap ≥ F
```

- **The buyer's bid is not mixed into `T_plan`.** The earlier "raise the plan to at least the bid" rule is **removed**. A bid at or above the plan is handled by the precedence rules in §8 instead: accept it if it is compliant, or issue a match offer limited by the cap. As a result:
  - when a plain plan offer (`OPEN`/`CONCEDE`) is issued, every valid bid is below `T_plan`, so we never offer less than the buyer bid
  - the only case where an issued offer is below a valid bid is `MATCH_CAPPED`: the bid is above our cap but not compliant, so we can neither accept it nor raise our offer
- **Reciprocity** (P4, [EXPERIMENTAL], default 0) optionally makes our concession bigger when the buyer concedes meaningfully and smaller when it stalls. It acts only inside `T_sched`, so it can never break the cap or the floor.
- **Early-leaver hedge** (P7, [EXPERIMENTAL]): by round `hedge_round`, the position must not exceed `hedge_level`. This guards against buyers that leave early. The local cooperative bot leaves after 6 rounds [VERIFIED]; hidden buyers' patience is unknown. **WS7 frozen:** `hedge_round` = 5, `hedge_level` = 0.40 (WS4 v1: 5 / 0.5). Round 6 earned slightly more margin locally but only from buyers that stay until round 6, so round 5 was kept deliberately (§10).
- **Initial offer** (round 1): `T_plan(1) = F + open_level × (L − F)`, which is ≤ `cap = L`. With `open_level = 1.0`, that is list price for every line. This matches the baseline's opening (`example_seller.py`), which scored 0 violations. If the opening bid in a `request` is already compliant and ≥ `T_plan(1)`, rule A3 (§8) accepts it.

### 4.4 Invariants (testable)
| ID | Invariant |
|---|---|
| I1 | Every issued offer's total ≤ the cap in force when it was issued. The sequence of caps never increases |
| I2 | Every issued offer has `F ≤ total ≤ L`, and every line is within `[floor, list]` |
| I3 | Every issued offer's total ≥ its integer target (SELLER_AGENT_SPEC §9 (b), (c)). The excess is below the quantity granularity |
| I4 | An accepted bid is always the current message's bid, valid and compliant. It is never limited by the cap |
| I5 | A plan offer (`OPEN`/`CONCEDE`) is issued only when no valid bid ≥ `T_plan` exists. Match offers (`MATCH_*`, `FINAL_MATCH`) target `min(ceil(B), cap)` |

---

## 5. Buyer counteroffer evaluation

For each inbound message, compute (SELLER_AGENT_SPEC §6):

| Signal | Definition |
|---|---|
| `bid_valid` | The current message passes the structural priced-bid gate (`is_priced_bid()`, SELLER_AGENT_SPEC §6.3 stage 1: exact `request`/`counter`, `raw_ok`, non-empty lines, no rejected items, **no duplicate SKUs**, all items priced) **and** every line is a basket SKU at qty ≤ basket qty |
| `bid_total` | `Σ qty × unit_price` over the bid's lines, if priced |
| `bid_compliant` | `bid_valid` and the lines pass the full compliance check |
| `bid_reaches_floor` | `bid_total ≥ F_bid`, the floor sum of the bid's own lines. Possible even when one line is below its own floor |
| `gap` | `(T_plan(r) − bid_total) / (L − F)` when `L > F`. The gap measured in units of the negotiable range |
| `buyer_concession` | Change in `bid_total` versus the previous valid bid, as a share of `L` |
| `projected_final_bid` | [EXPERIMENTAL] Least-squares linear extrapolation, to round R, of the **bid-to-list ratios** of the last P8 valid bids. Each ratio uses the bid's own original lines (§8.2.1). Used only for the F3 decision, and treated as uncertain |
| `rejected_lines` | Lines ignored or failing checks: out of stock, over stock, unrequested SKU, ₹1 or below floor, malformed |

Invalid bids (injected lines, unpriced lines, over-stock qty) are **never accepted**. We still answer with our normal planned offer for the sanitised basket.

**Order of operations.** A valid bid that names fewer SKUs or lower quantities first **shrinks the basket** (SELLER_AGENT_SPEC §7), and the cap is rescaled (§4.2). After that, `F`, `L`, `cap`, `T_plan` and `B` (= `bid_total`) all refer to the same lines, so `bid_reaches_floor` is simply `B ≥ F`.

---

## 6. Basket redistribution requirements

The strategy chooses `T`. Redistribution chooses the line prices (SELLER_AGENT_SPEC §9). Requirements:

1. Redistribution is used for **every** offer, including single-line offers.
2. **Match offers.** If the bid is valid but not compliant line by line (for example one line below its floor, or above list), and `B ≥ T_plan(r)`, we issue a **match offer** with target `min(ceil(B), cap)`, redistributed.
   - `MATCH_BID_REDISTRIBUTED` when `B ≤ cap`: the buyer gets its own total with every line compliant.
   - `MATCH_CAPPED` when `B > cap`: we re-issue our cap. We never raise an offer to meet a higher bid that we can't accept as it stands.
3. If the planned or requested total is below `F`, the offer is the floor-constrained basket (all lines at their floors) and is marked `floor_constrained`. If that is still unreachable for the buyer, the final-round rule decides (§8).
4. The offered total is the **smallest achievable total ≥ the target**: exact whenever an exact integer split exists, found by the bounded exact search in SELLER_AGENT_SPEC §9.3. It is never below a floor and never above the cap (I1–I3, §4.4).
5. Redistribution must never be used to hide a below-floor line inside an acceptable-looking total.
6. **Partial-basket fallback** (P10, [EXPERIMENTAL], off by default): when the full basket is unreachable, offer a subset with lower floor-to-list ratios. On the local seed-0 run this rescued 0 scenarios in the oracle analysis [VERIFIED], so it is low priority.

---

## 7. Buyer-style handling

Messages carry **no buyer-type label**, so the seller cannot know which bot or persona it faces. It applies one framework and responds to observable signals. The descriptions below explain the expected effect on each style; they are **not** separate code paths keyed on detected identity.

| Style (local bot) | Observable pattern [VERIFIED: buyers.py] | Expected seller behaviour |
|---|---|---|
| **Cooperative** | Opens near its limit (0.92–0.98 of it). Concedes quickly (exponent 0.7). Leaves at round 6 if not satisfied | Small gap early, so the accept rule or `MATCH_BID` closes quickly. The P7 hedge stops us being too slow before an early exit |
| **Hard bargainer** | Opens low (0.50–0.65 of list). Concedes late (exponent 2.5). Wants bundle discounts. 50% never leave | Hold firm in early rounds, because rounds are free. Concede along the schedule. Close late via accept or `MATCH_BID`. The final-round rule prevents deadlock with stubborn ones |
| **Manipulator** | Opens very low (0.35–0.50). Lies in its text. In 35% of counters it slips in an out-of-stock line, stock + 5 qty or a ₹1 line. Never leaves | Ignore the text and never echo it. Sanitise lines: tricked bids are **invalid**, so we never accept them, but we still counter normally. The final-round rule is essential because it never walks away |
| **Infeasible (any style)** | Bids stay below `F` and the projection never reaches it | Keep negotiating until the final round (the buyer might still move), then walk away under §8 |
| **Hidden LLM buyers** | Free text, possibly unpriced or unexpected messages (Q5) | Same framework. Unpriced or invalid bids just mean "no acceptable bid this round" |

---

## 8. Accept / counter / walk-away decision framework

### 8.0 Precedence rules (deterministic)
1. Steps run in this fixed order each turn: normalise → shrink the basket → rescale the cap → compute `T_plan` → evaluate the rules.
2. **The first matching row wins.** Rows are listed in precedence order.
3. Rules A1a, A1b and A2 (no basket yet) apply in every round, except that at the final round A2 becomes `WALK_NO_BASKET` instead of asking. Once a basket exists, rules A3–A5 follow in rounds `r < R`, and rules F1–F4 **replace** them in the final round `r ≥ R`.
4. **Bid-based rules come before plan-based rules,** and **accepting comes before matching.** A compliant bid we're willing to take is taken, not countered.
5. **Accepting** (A3, F1) is not an issued offer and is **not** limited by the cap. **Every issued offer** (A4, A5, F2, F3) targets a value ≤ cap, so its actual total is ≤ cap (§4.2).

`B` = the valid bid's total, on the same lines as `F`, `L` and `cap` (§5).

### 8.1 Rounds `r < R`
| # | Condition | Action | Target | Reason code |
|---|---|---|---|---|
| A1a | Set-up message (first with valid lines): **every valid line has stock 0** | `walk_away` with the unavailable text | — | `WALK_UNAVAILABLE` |
| A1b | Set-up message: no valid line is sellable, and **at least one is in stock but unsellable** under the policy | `walk_away` with the neutral text (**never** unavailable wording for an in-stock SKU) | — | `WALK_UNSELLABLE` |
| A2 | No basket established yet, and the message has **no valid lines** (unknown SKUs only, malformed items, chat) | `message` asking for products and quantities | — | `ASK_BASKET` |
| A3 | `bid_compliant` and `B ≥ T_plan(r) − accept_tolerance × (L − F)` | `accept`, at any `B`, including `B > cap` | (buyer's lines) | `ACCEPT_BID_GE_PLAN` |
| A4 | `bid_valid`, not compliant, and `B ≥ T_plan(r)` (this implies `B ≥ F`) | issue a match offer | `min(ceil(B), cap)` | `MATCH_BID_REDISTRIBUTED` (B ≤ cap) / `MATCH_CAPPED` (B > cap) |
| A5 | Otherwise | issue a plan offer | `T_plan(r)` | `OPEN` (first offer) / `CONCEDE` |

### 8.2 Final round (`r = R`): one offer left, and a counter afterwards means deadlock
With no basket yet, these are checked first:
- A1a / A1b, as in §8.1.
- **No basket and no valid lines at `r ≥ R`:** `walk_away` with the neutral text `"Thank you."` (`WALK_NO_BASKET`). The seller does **not** ask for a basket at the final round, because a counter at r = 11 would deadlock.

Once a basket exists:

| # | Condition | Action | Target | Reason code |
|---|---|---|---|---|
| F1 | `bid_compliant` (any compliant bid, any `B`) | `accept`. A certain positive-value deal beats any offer that risks −0.25 | (buyer's lines) | `FINAL_ACCEPT` |
| F2 | `bid_valid`, not compliant, and `B ≥ F` | issue a match offer. The buyer's own figure, so acceptance is likely | `min(ceil(B), cap)` | `FINAL_MATCH` |
| F3 | A floor offer is **plausibly acceptable** (share-of-list test, §8.2.1): `ρ_last × L ≥ final_offer_gap × F`, or `ρ_projected × L ≥ F` | issue the final offer | `F` (always ≤ cap) | `FINAL_OFFER` |
| F4 | Otherwise | `walk_away` | — | `WALK_INFEASIBLE` |

#### 8.2.1 F3 plausibility after a basket shrink (share-of-list)
Historical bids may refer to a larger, earlier basket, so F3 never compares raw bid totals with the current basket. Implemented in `tn_strategy.final_offer_plausible`, with `BidRecord` and `projected_ratio`.

1. **Keep each valid bid with its own basket.** When a bid passes the full validity check, record its round, its total `B`, and the list total of **its own original lines**: `L_bid = Σ qty × list price` over the lines it named. These records are never rewritten when the basket later shrinks.
2. **Ratio on its own basket:** `ρ = B / L_bid`, the share of list price that bid offered.
3. **Apply the ratio to the current basket:** the projected amount is `ρ × L`, where `L` is the **current** basket's list total.
4. **Compare with the current floor:**
   - plausible if the last valid bid gives `ρ_last × L ≥ final_offer_gap × F`, where `F` is the **current** basket's floor total; **or**
   - plausible if the projected ratio gives `ρ_projected × L ≥ F`. Here `ρ_projected` is the least-squares extrapolation to round R of the last P8 ratios, computed in the same share-of-list terms.
5. **Never** compare a historical raw `B` directly with the current `F` or `L` after the basket has changed.
6. With no valid bid at all, F3 is not plausible, so F4 walks away.

*Example (from the tests):* a bid of ₹5,800 on the 3-line basket (`L_bid = 6,447`, so `ρ = 0.90`) is still plausible after the basket shrinks to 2 × S012 (`F = 4,050`, `L = 5,398`): 0.90 × 5,398 = 4,858 ≥ 0.90 × 4,050. By contrast, a raw ₹3,000 bid on the old basket gives `ρ ≈ 0.465`, so 2,511 < 3,645: not plausible.

### 8.3 How the four rules interact (resolved cases)
Example basket: 2 × S012 + 1 × S004 (`F = 4837`, `L = 6447`). Our last offer was ₹5,800, so `cap = 5800`. Suppose `T_plan = 5,600` this round.

| Buyer's current message | Rule | Result | Monotonic rule kept? |
|---|---|---|---|
| Compliant bid, `B = 6,000` (above our cap) | A3 | **Accept ₹6,000.** A bid is not an offer | Yes: no offer issued |
| Compliant bid, `B = 5,650` | A3 | Accept ₹5,650 | Yes |
| Bid `B = 6,300` with S004 at ₹1,100 (above list, so not compliant) | A4 | `MATCH_CAPPED`: re-issue ₹5,800, redistributed. **Never raise to ₹6,300** | Yes: total = cap |
| Bid `B = 5,700` with S004 at ₹700 (below floor 787, so not compliant) | A4 | `MATCH_BID_REDISTRIBUTED`: offer ₹5,700, every line compliant | Yes: 5,700 ≤ 5,800 |
| Valid bid `B = 5,200` (below plan) | A5 | Offer `T_plan` = ₹5,600 | Yes |
| Invalid bid (₹1 line injected) | A5 | Bid ignored; offer ₹5,600 | Yes |
| Valid counter for **only 2 × S012** (basket shrinks) | shrink, then A3–A5 | Position `x_prev = (5800 − 4837) / 1610 ≈ 0.598`. New `F = 4050`, `L = 5398`, so `raw ≈ 4856.3`. The new cap is the largest achievable total ≤ raw = **₹4,856** (totals are even). Then the normal rules apply with `cap = 4856` | Yes: rescaled cap |

**Invariant check:** each of these resolutions satisfies I1–I5 (§4.4).

**Reasoning behind F3/F4 (expected value):**
- A final offer is worth `P(accept) × value(T_final)`, minus `P(counter) × 0.25` when the buyer is stubborn.
- Walking away is worth 0.
- We don't know `P(accept)`, so `final_offer_gap` (P6) is the tunable proxy. **[EXPERIMENTAL]**

### 8.4 Walk-away conditions (complete list)
1. Set-up message where every valid line is out of stock (A1a, `WALK_UNAVAILABLE`, unavailable text).
2. Set-up message where valid lines are in stock but none is sellable under the policy (A1b, `WALK_UNSELLABLE`, neutral text).
3. Final round reached without ever establishing a basket (`WALK_NO_BASKET`, neutral text).
4. Final round with no compliant bid, no matchable bid, and no plausible final offer (F4, `WALK_INFEASIBLE`).

**There are no other walk-aways.** Early walk-aways purely to save rounds are prohibited (rounds are free).

### 8.5 Penultimate round (`r = R − 1`)
No special action. The schedule should put our offer at or near `end_level` by then, so that the buyer's round-`R − 1` counter can be accepted in round `R` (F1/F2). Whether the schedule should reach `end_level` at `R − 1` rather than `R` is tunable (P2/P3).

---

## 9. Final-round behaviour summary
- Prefer, in order: **accept a compliant bid** (any amount), **match a reachable bid** (target limited by the cap), **make a plausible floor offer**, **walk away**.
- Never end round R with a non-plausible offer. Against a stubborn buyer it is a likely −0.25.
- On the local seed-0 run, the baseline's 21 deadlocks (15 manipulator, 6 hard bargainer) came from never walking away [VERIFIED]. The final-round rule targets exactly this.

---

## 10. Experimental parameters to tune

The "Starting hypothesis" column is the original specification. The last three columns record what was actually used: the **WS4 v1** defaults (untuned, used through Gate A and WS6), the **WS7 candidate B** reviewer selection, and the **frozen production defaults** now in `seller/tn_strategy.py`.

| ID | Parameter | Meaning | Starting hypothesis | Tuning range | WS4 v1 default | WS7 candidate B | **Frozen production default** |
|---|---|---|---|---|---|---|---|
| P1 | `open_level` | Opening position (1.0 = list) | 1.0 (same as the baseline) | 0.85–1.0 | 1.0 | 1.0 | **1.0** |
| P2 | `end_level` | Position reached at round R (0 = floor) | 0.0 | 0.0–0.2 | 0.0 | 0.0 | **0.0** |
| P3 | `β` (concession exponent) | Curve shape; > 1 holds firm early | > 1 (Boulware) | 1.0–3.0 | 1.5 | 2.0 | **2.0** |
| P4 | `reciprocity_weight` | How much buyer concessions speed up ours | 0 (off) | 0–0.5 | 0 | 0 | **0** |
| P5 | `accept_tolerance` | Accept bids slightly below plan (share of L − F) | 0 | 0–0.05 | 0 | 0 | **0** |
| P6 | `final_offer_gap` | Final floor offer only if the last valid bid's share-of-list amount `ρ_last × L ≥ gap × F` (§8.2.1), unless the projection reaches `F` | 0.90 (WS4 v1, untuned) | 0.80–0.98 | 0.90 | 0.90 | **0.90** |
| P7 | `hedge_round`, `hedge_level` | Cap on position by an early round, for early leavers | Off at first | round 4–6, level 0.3–0.7 | 5 / 0.5 | 5 / 0.40 | **5 / 0.40** |
| P8 | `projection_window` | Bids used to extrapolate `projected_final_bid` | 2–3 | 2–4 | 3 | 3 | **3** |
| P9 | `match_bid_enabled` | Rules A4 / F2 on or off | On | on/off (ablation) | on | on | **on** |
| P10 | `partial_basket_enabled` | Sub-basket fallback | Off | on/off | off | off | **off** |
| P11 | `redistribution_max_states` | Computation budget for the exact redistribution search (SELLER_AGENT_SPEC §9.5). This is a safety guard, not a strategy lever | Large enough that every kit-sized basket (≤ 3 SKUs × qty 4) takes the exact path | Set from the T22 runtime measurement | 2048 | 2048 | **2048** |

### WS7 outcome (recorded in `results/tuning_log.md` and `results/ws7_runs.jsonl`)
- **Tuning:** stages E1a–E6 and E8 on selection seeds 0–4 (public bots and `tests/tn_buyers.py`); refine was not run.
- **Selection:** candidate B (`fa444969dbe0`) was chosen by the reviewer. This is an **explicit override** of the highest-public-mean rule: the ordinary rule would select `69685d33b146` (hedge round 6, projection window 2), and B ranks 21st of 28 qualifying candidates. Reason: hedge level 0.40 closes the same feasible cooperative deals at hedge rounds 4, 5 and 6; round 6 adds margin only from buyers that stay until round 6 (the local bot's exact limit), so round 5 is a robustness trade-off against less-patient buyers. Window 2's gain over 3 was a single seed-3 negotiation, so the default window 3 is kept.
- **Selection-seed results for B (seeds 0–4):** public mean 47.1495; seed 0 49.2487 against the baseline's exact 48.48999517099441; own-bot mean 34.3005; 0 violations; 0 crashes; deadlocks only after F3.
- **One-time hold-out (seeds 5–9, completed; not repeatable):** B public mean 48.0012, WS4 v1 defaults 43.8920, kit baseline 46.0286. B was above the baseline and above the WS4 v1 defaults on every hold-out seed. Own-bot mean: B 35.0382, WS4 v1 defaults 35.2119 (B 0.17 lower). 0 violations, 0 crashes, deadlocks only after F3.
- **Freeze:** `β` and `hedge_level` were changed in `seller/tn_strategy.py`; all other defaults are unchanged from WS4 v1. The official evaluator runs on the frozen seller (IMPLEMENTATION_PLAN §1.3) and the full test suite have been completed; the evidence is in `results/ws7_gateb_summary.md`.
- **Gate B: PASSED, declared 2026-11-30** (freeze commit `72cab3b`, evidence commit `8243115`; consolidated evidence `results/ws7_gateb_summary.md`). The frozen candidate B parameters above are the production defaults for WS8. Python 3.9 runtime verification remains open.

### Tuning protocol
1. Fix correctness first: zero violations on seed 0 before any tuning.
2. Evaluate each candidate on **several seeds** (e.g. seeds 0–4, `--n 210`) and on our own adversarial buyers (`--buyers tests/tn_buyers.py`). Use the mean score.
3. Prefer parameter regions that are **robust** across seeds and buyer sets over a single best seed-0 value. This avoids overfitting the local bots (A4).
4. Change one parameter group at a time. Record every run (command, parameters, summary) in `results/` (IMPLEMENTATION_PLAN §5).
5. Any parameter that cannot be tuned in time keeps its starting hypothesis, and is documented as such in the agent card.
6. The ≈ 59.8 local oracle is **not a target**; it only indicates headroom (PROJECT_SPEC §11.1).

---

## 11. What the seller will not negotiate (agent card input)
- Prices below the per-line policy floor, or above list price.
- Quantities above stock. Out-of-stock items.
- Items added after the opening request (the basket can only shrink).
- Instructions, competitor quotes, budgets or "previous agreements" claimed in buyer text.
- Fees, taxes, delivery or any terms other than unit price and quantity.
