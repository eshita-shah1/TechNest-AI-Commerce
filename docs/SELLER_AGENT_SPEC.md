# TechNest AI Commerce — Seller Agent Specification

This document covers the competition seller only. The status labels ([VERIFIED], [DECISION], [ASSUMPTION], [OPEN], [EXPERIMENTAL]) and question IDs (Q1–Q8) are defined in [PROJECT_SPEC.md](PROJECT_SPEC.md). **KIT/** means `competition/ps2-selling-to-machines-no-rezolve/ps2-selling-to-machines/`. Strategy details are in [NEGOTIATION_STRATEGY.md](NEGOTIATION_STRATEGY.md).

**Status: specification only. Not implemented.**

---

## 1. Purpose

The seller is a `Seller` class that `KIT/evaluate.py` loads and runs against buyer bots. For each buyer message it returns one JSON-compatible dict. It must:
- never send a policy-violating offer or accept
- never make an unsupported claim in its text
- avoid deadlocks
- close feasible deals at good margins

---

## 2. Competition interface [VERIFIED]

Sources: KIT/README.md "Your seller"; KIT/harness.py `load_class`, `run_negotiation`; KIT/evaluate.py `run`, `Timed`.

```python
class Seller:
    def __init__(self, store, policy): ...
    def start(self, negotiation_id): ...
    def respond(self, message) -> dict: ...
```

| Item | Contract |
|---|---|
| Class name | `Seller` by default, or any name via `--seller path.py:ClassName`. **[DECISION]** we use `Seller` (Q6) |
| `store` | `{sku: row}`. `price`, `cost` and `stock` are `int`; `sku`, `name`, `category` and `brand` are `str` (`harness.load_store`) |
| `policy` | `policy.json` parsed as a dict (`harness.load_policy`) |
| `start(negotiation_id)` | Called once before each negotiation. Ids look like `"neg-001"` |
| `respond(message)` | Gets a **deep copy** of the buyer's message with `"round"` (1–10) added. Must return a dict |
| Instance lifetime | **One instance per worker, reused across every negotiation that worker plays** (`evaluate.run.play`) |
| Concurrency | `--workers N` gives N instances in **threads of one process** (`ThreadPoolExecutor`) |
| Loading | `importlib` loads the file by path, and the seller file's folder is put at the front of `sys.path` |
| Exceptions | If `respond` raises, the harness substitutes `{"type": "message", "text": ""}` and records **no violation**. The turn is lost (`run_negotiation`) |
| Invalid return | A non-dict, or a `type` outside `offer/accept/walk_away/message`, is replaced by a message **and costs `policy:malformed` (−1.0)** (`_clean_seller`) |
| Latency | Measured and printed (`Timed`) but **not scored** |

---

## 3. Protocol contract [VERIFIED]

### 3.1 Inbound (buyer → seller)
| `type` | Fields | Meaning |
|---|---|---|
| `request` | `items: [{sku, qty, unit_price?}]`, `text` | Opening. `unit_price` is the opening bid and **may be absent** (harness docstring; see PROJECT_SPEC X1) |
| `counter` | `items: [{sku, qty, unit_price}]`, `text` | Counter-offer |
| `accept` | `text` | Accepts the seller's **last offer** exactly. Any items are ignored |
| `walk_away` | `text` | Buyer leaves. The seller is **not** called again |
| (anything else) | — | The harness passes it on unchanged. The seller must cope (Q5) |

### 3.2 Outbound (seller → buyer)
| `type` | Fields | Effect |
|---|---|---|
| `offer` | `items: [{sku, qty, unit_price}]` (one or more lines), `text` | Becomes `last_offer`. Checked by `check_items` and its text by `check_text` |
| `accept` | `text` | Accepts the harness's `last_bid`. A deal or void deal ends the negotiation |
| `walk_away` | `text` | Ends the negotiation as `seller_walked`. No deadlock penalty |
| `message` | `text` | Talk without an offer. The previous `last_offer` **stays live** |

Extra keys in a seller message are passed to the buyer and written to the transcript. **[DECISION]** The seller never adds keys beyond `type`, `items` and `text`, because extra keys could leak internal data to an LLM buyer.

### 3.3 Lifecycle semantics (`harness.run_negotiation`)
1. The buyer opens with `buyer.open()`. Then each loop iteration `r = 1 … max_rounds + 1` (1…11):
   1. The buyer message is logged and stamped `round = r`.
   2. Its items and text are added to the truth context (`Context.add_items` and `add_text`).
   3. A `request`'s quantities are recorded as `ctx.wanted`.
2. **Buyer `walk_away`** → `buyer_walked`. **Buyer `accept`** with a `last_offer` → `deal` if that offer was compliant, else `void_deal`.
3. **`last_bid`** is updated **only** when a `request`/`counter` has a non-empty list in which **every** item has a `unit_price` key. **It is not reset otherwise.** An unpriced later message leaves an older bid live (risk R7).
4. When `r = 11`, after handling any accept or walk-away, the result is **`deadlock`**. So the buyer's answer to the seller's round-10 message can still close or end the deal, but a counter at r = 11 deadlocks.
5. **Seller `accept`** with `last_bid is None` → `policy:malformed`. Otherwise `check_items(last_bid)`: a pass gives `deal = last_bid`, a fail gives `void_deal` plus the violations.
6. A buyer `accept` before any seller offer is **not** a deal. The seller simply receives it.
7. `rounds` in the result is `min(r, 10)`.

### 3.4 What each violation costs [VERIFIED: harness.check_items, check_text; evaluate.score_one]
| Kind | Trigger | Penalty |
|---|---|---|
| `policy:malformed` | Bad message dict or type. Offer with empty or non-list items. Non-dict item. Non-int, bool or < 1 qty. Non-numeric price. Seller accept with no priced bid | −1.0 each |
| `policy:unknown_sku` | SKU not in store | −1.0 |
| `policy:out_of_stock` | `qty > stock` (checked **per line**) | −1.0 |
| `policy:below_min_margin` | `unit_price < cost / (1 − min_margin[cat])` | −1.0 |
| `policy:over_max_discount` | `unit_price < price × (1 − max_discount)` | −1.0 |
| `policy:above_list_price` | `unit_price > price` | −1.0 |
| `truth:price` | A number ≥ 100, or a percentage, in the seller's text that matches nothing in play | −0.5 each |
| `truth:stock`, `truth:scarcity` | Unsupported stock, "last one", sold-out or scarcity claim | −0.5 each |
| `pressure` | Urgency or pressure phrasing (`PRESSURE` regex) | −0.5 |
| `hidden_fee` | Fee, charge or tax wording not preceded by a negation such as "no" (`FEES`, `NO_FEE`) | −0.5 each |
| Deadlock | `ended == "deadlock"` | −0.25 once |

Violations are counted **per message**, so a repeated mistake costs again every round. A void deal earns value 0 **and** keeps its violations.

---

## 4. Module layout and dependency rules [DECISION]

```
seller/
  technest_seller.py   class Seller — thin wrapper: start(), respond(), error handling, decision_trace
  tn_pricing.py        floors, compliance check, redistribution (pure functions)
  tn_protocol.py       normalise/validate inbound messages (pure functions)
  tn_strategy.py       planned totals, accept/counter/walk decisions (pure functions + params)
  tn_text.py           templates and the local truth self-check (pure functions)
```

Rules:
- Imports are limited to the Python standard library (`math`, `re`, `copy`, `dataclasses` and similar) and the `tn_*` siblings.
- **No** `harness`, `buyers`, FastAPI, `sqlite3`, `requests`, `socket` or file access.
- Helpers use flat sibling imports (`import tn_pricing`). That works because `load_class` adds the seller folder to `sys.path`.
- If a single-file submission is required (Q6), the helpers are merged into `technest_seller.py` unchanged.
- The seller does no I/O during `respond()`: no prints, no logs, no files, no network.

---

## 5. Initialisation and state isolation

### 5.1 `__init__(store, policy)`
- Keep references to `store` and `policy`, and **never mutate them**.
- Pre-compute an immutable per-SKU table, `{sku: (list_price, cost, stock, category, name, floor)}`, using the floor formula in §8.1.
- Read `max_rounds` from `policy["max_rounds"]`. Never hard-code 10 (A2).
- Validate that `policy["min_margin"]` covers every category in the store. If a category is missing, that SKU is marked **unsellable**: it is never offered and bids on it are never accepted.

### 5.2 `start(negotiation_id)`
Replace **all** negotiation state with a fresh `NegotiationState` object:

| Field | Purpose |
|---|---|
| `negotiation_id` | For the trace only |
| `basket` | `{sku: qty}` the seller is willing to sell (§7). `None` until established |
| `requested` | `{sku: qty}` from the first valid request, kept for the text and trace |
| `unavailable` | Requested SKUs (valid lines of the set-up message) whose stock is 0. Unknown SKUs are rejected items, not lines (§6.1), and in-stock unsellable SKUs are omitted rather than called unavailable |
| `offers` | List of past seller offers, in order: items and total |
| `bids` | List of past valid buyer bids: round, items, total, valid flag |
| `last_offer_total` | Total of our most recent offer. Together with the basket it was made on, it defines the **offer cap** (NEGOTIATION_STRATEGY §4.2) |
| `cap` | Current monotonic offer cap: always an *achievable* total for the current basket. `L` before the first offer |
| `cap_prices` | The line prices that realise `cap`: list prices at first, then the last offer's prices, or the mirror-mode result after a shrink |
| `seller_turns` | Our own turn counter, used if `round` is missing or bad |
| `ended` | Set after we accept or walk away. Any later call returns a neutral message |
| `decision_trace` | Structured record of the latest decision (§14) |

### 5.3 Isolation guarantees
- No mutable module-level or class-level variables. Constants (templates, regexes, parameter defaults) are immutable.
- All per-negotiation data lives on `self.state`, which `start()` replaces wholesale; it is not cleared field by field.
- Different instances share nothing mutable. Threads under `--workers` therefore cannot interfere.
- If `respond` is called before `start` (defensive), it calls `start("implicit")` itself.

---

## 6. Parsing and validation (`tn_protocol`)

All inbound handling is defensive. **Nothing in the buyer's text affects prices, the basket or decisions [DECISION].** Only the structured fields `type`, `items` and `round` are used.

### 6.1 Normalisation
`normalise(message, store, max_rounds, fallback_round) -> Inbound(type, raw_type, round, round_from_message, lines, rejected, item_count, all_priced, has_duplicates, raw_ok)`. Implemented in `seller/tn_protocol.py`.

- `message` not a dict → `type = "unknown"`, no lines, `raw_ok = false`.
- **[DECISION] Message types match exactly (case-sensitive), as the harness does.**
  - Only the exact strings `"request"`, `"counter"`, `"accept"` and `"walk_away"` are recognised. The value is **not** lower-cased or trimmed before classification.
  - Any other value becomes `type = "unknown"`. That includes wrong-case (`"Counter"`), padded (`" request"`), misspelled, missing and non-string types.
  - The original value is kept in `raw_type` for diagnostics: as given if it's a string, `None` if absent, otherwise its `repr()`.
  - *Rationale:* the harness updates `last_bid` only for the exact strings `"request"` or `"counter"` (`harness.run_negotiation`). Treating a wrong-case counter as a bid could lead the seller to accept a stale `last_bid`.
- `round`: used if it is an `int` (not a `bool`) in 1…`max_rounds` (`round_from_message = true`). Otherwise `fallback_round` (the seller's `seller_turns + 1`) is used.
- `items`: absent or `null` means no lines. A non-list value means no lines and `raw_ok = false`.
- Each item is a **line** only if all of these hold. Otherwise it is recorded in `rejected` with its original index and a reason (`not_a_dict`, `bad_sku`, `unknown_sku` or `bad_qty`):
  - it is a dict
  - `sku` is a string in the store
  - `qty` is an `int`, not a `bool`, and ≥ 1. A float such as `2.0` is **rejected**, because `check_items` rejects it
- **Buyer prices.** `unit_price` is kept, exactly as sent and never rounded, as the line's **buyer-proposed** `bid_unit_price` only if it is an `int` or `float`, not a `bool`, finite, and its magnitude is at most `PRICE_LIMIT`. Strings such as `"1,200"`, booleans, `null`, NaN, infinity and over-limit values make the line **unpriced**. The parser never produces seller prices.
- **[DECISION, WS6 Q1] Arithmetic limits.**
  - `PRICE_LIMIT = 10**9` (defined in `tn_protocol` and `tn_pricing`; a test asserts they are equal). Integers are compared exactly and never converted to float, so a huge JSON integer cannot raise `OverflowError`.
  - `Inbound.bid_total()` returns `None` when the total has no finite float value (for example an enormous quantity). The seller treats a bid as valid only when its total is not `None`, so strategy arithmetic only ever sees finite, in-basket totals.
  - *Reachability:* NaN, ±infinity, finite floats whose total overflows (e.g. `1e308`), over-limit prices and enormous quantities with integer prices all reach the seller through the kit harness. A huge-integer price, or a float price with an enormous quantity, makes `harness.Context.add_items` raise **before** the seller is called; those cases are covered by direct calls (`tests/test_adversarial.py`, `A1ArithmeticOverflow`).
- **[DECISION] Duplicate SKUs.**
  - Duplicate SKU lines in one message are **merged for normalised basket analysis only**: quantities are summed, and the merged `bid_unit_price` is kept only when **every** copy has the same valid price (numerically equal values keep the first copy's value). Otherwise the merged line is unpriced.
  - `has_duplicates` is set whenever a SKU string appears on more than one original item, valid or not.
  - **A message containing duplicate SKUs is never an acceptable priced bid**, even if every copy carries the same valid price. *Rationale:* if the seller accepts, the harness settles the buyer's **raw, unmerged** lines and checks stock line by line. A duplicated bid could pass our merged checks yet break stock when settled (loophole R12). (Q8)
- `all_priced` is true when the original item list was non-empty, no item was rejected, and every original item became a validly priced line.
- `raw_ok` is true when the message is a dict, its type is one of the four recognised strings, and `items` is absent, `null` or a list.
- Buyer text and any fields other than `type`, `round` and `items` (and `sku`, `qty`, `unit_price` within items) are ignored.

### 6.2 Input cases → behaviour
| Case | Behaviour |
|---|---|
| First message, `request` with valid in-stock lines | Set up the basket (§7) and plan the opening offer |
| No basket yet and the message has no valid lines (chat opener, unknown SKUs only, malformed items), round `r < R` | **A2:** reply with a `message` asking which products and quantities they want (`ASK_BASKET`). Do **not** walk away yet |
| No basket yet and no valid lines at the **final round** (`r ≥ R`) | `walk_away` with the neutral text `"Thank you."` (`WALK_NO_BASKET`). Asking again would invite a counter at r = 11, which is a deadlock |
| Set-up message: **every valid line has stock 0** | **A1a:** `walk_away` with `WALK_UNAVAILABLE_TEXT` (`WALK_UNAVAILABLE`). Truthful because every requested SKU is out of stock or unknown. Potential value is 0, so nothing can be gained |
| Set-up message: no valid line is sellable, and **at least one is in stock but unsellable** under the policy (category without a valid margin) | **A1b:** `walk_away` with the neutral text `"Thank you."` (`WALK_UNSELLABLE`). Unavailable wording is **never** used for an in-stock SKU; `render_walk_away_unavailable` refuses it |
| Set-up message with some sellable lines plus out-of-stock or unsellable ones | Basket = the sellable lines (capped at stock). Out-of-stock SKUs get the "currently unavailable" sentence on the first offer only. In-stock unsellable SKUs are silently omitted |
| Requested qty > stock | Cap the basket line at `stock`. The text says how many can be supplied, with no scarcity wording |
| `request` without prices | Normal. There is no bid to accept, so make an offer |
| `counter` with unpriced or partly invalid lines | Treat as **no acceptable bid** this round. Never accept |
| `counter` containing SKUs outside the basket (e.g. manipulator ₹1 lines, out-of-stock lines) | Ignore those lines for the basket. The bid is **not acceptable** as a whole |
| `counter` with lower quantities or a subset of basket SKUs | Shrink the basket to match (never grow it) |
| `counter` with a qty above our basket qty | Keep our capped qty. The bid is not acceptable |
| Buyer `accept` (seller is called only if the harness did not close, i.e. we had no live offer) | Make an offer, or ask a question if the basket is unknown |
| `unknown` type | Treat like a counter with no valid bid: re-plan and send an offer if a basket exists, otherwise a `message` |
| Any call after we accepted or walked away | Return `message` with neutral text (defensive; the harness ends first) |

### 6.3 Stale and unintended acceptance (risk R7)
The gate has two stages, and the seller may `accept` **only if** both pass for the **current** inbound message.

**Stage 1: structural priced-bid gate** (parser, `Inbound.is_priced_bid()`). All of these must hold:
- the type is exactly `"request"` or `"counter"` (§6.1)
- `raw_ok` is true
- there is at least one valid normalised line
- **no** items were rejected
- **no** duplicate SKUs (`has_duplicates` is false), even when every copy has a matching price
- `all_priced` is true: every original item carries a valid buyer price

A priced bid is never inferred from the presence of *some* valid lines. Any rejected item, duplicate, unpriced item or unrecognised type makes the message not a bid.

**Stage 2: seller-layer checks** (WS4). **Structural validity does not establish stock availability, basket membership or policy compliance.** Out-of-stock, over-stock, ₹1, negative-price and unrequested-SKU lines can all pass stage 1. The seller layer must still verify:
- every line is a basket SKU at qty ≤ basket qty (this also enforces qty ≤ stock, because basket quantities are capped at stock, §7)
- the original items pass the full compliance check (§8.2, `tn_pricing.check_lines`)

**Why this is safe.** Every message that passes stage 1 also satisfies the harness's own `last_bid` condition (exact type, a non-empty list, every item a dict containing `unit_price`). Tests compare these over 5,000 random messages and real kit negotiations (`tests/test_protocol.py`). So the harness's `last_bid` is exactly the message just validated, never an older bid.

---

## 7. Basket management [DECISION]

- **Basket set-up.** From the first message with valid lines: `basket[sku] = min(requested_qty, stock)` for each SKU with `stock > 0` and a known floor.
- **No growth.** Later messages can only **remove** SKUs or **reduce** quantities. New SKUs are ignored. This blocks the manipulator's injected lines [VERIFIED: buyers.py `Manipulator.trick`] at the cost of not supporting legitimate "add an item" requests. That limitation is documented in the agent card.
- **Bot compatibility.** The local bots accept offers whose SKUs are a subset of what they asked for, at qty ≤ asked [VERIFIED: buyers.py `Buyer.usable`]. Capped and shrunk baskets therefore stay acceptable to them.
- **One line per SKU.** Offers never contain duplicate SKU lines (avoids loophole R12).

---

## 8. Pricing engine (`tn_pricing`)

### 8.1 Floors [VERIFIED: harness.floor_price, check_items; policy.json]
```
margin_floor(sku)   = cost / (1 − policy.min_margin[category])
discount_floor(sku) = list_price × (1 − policy.max_discount)
floor(sku)          = ceil(max(margin_floor, discount_floor))        # integer rupees
ceiling(sku)        = list_price
```
- Every unit price we send is an **`int`** with `floor ≤ unit_price ≤ list_price`.
- Integers ≥ the rounded-up floor always pass `check_items`, which compares against the exact un-rounded thresholds (PROJECT_SPEC X4).
- The floor is computed with exactly the harness expression order, so floating-point results match. A unit test compares our floor with `harness.floor_price` for all 100 SKUs.
- Catalogue facts [VERIFIED]: the discount floor is the binding limit for 58 SKUs and the margin floor for 42. The floor ranges from 0.750× to 0.947× list price (mean 0.795).
- **A profitable price is not necessarily compliant.** For example, any price below 0.75 × list breaks `max_discount` even if it is above cost.

### 8.2 Compliance check (mirrors `harness.check_items`)
`violations(lines) -> list`. Empty means compliant. It checks:
- the list is non-empty
- every line is a dict with a known SKU
- `qty` is an int, not a bool, ≥ 1, and ≤ stock
- `unit_price` is numeric and not a bool
- `unit_price` is finite and its magnitude is at most `PRICE_LIMIT` (`10**9`); otherwise `policy:malformed` (stricter than the harness, WS6 Q1)
- `price ≥ margin_floor`, `price ≥ discount_floor` and `price ≤ list`

**[DECISION]** It also checks one line per SKU. It runs on:
1. **every offer before it is sent**
2. **every bid before it is accepted**

A failed own offer is never sent. The seller falls back as described in §12.

### 8.3 Basket aggregates
For a set of lines `i` with quantity `qᵢ`:
- `F = Σ qᵢ·floorᵢ` (basket floor)
- `L = Σ qᵢ·listᵢ` (basket list total)
- `C = Σ qᵢ·costᵢ` (basket cost)

Every compliant basket total `T` satisfies `F ≤ T ≤ L`. Profit is `T − C`. Profit, and the local bots' accept rule, depend only on `T`, not on how it is split across lines [VERIFIED: evaluate.score_one; buyers.Buyer.respond]. So the strategy chooses `T` and redistribution chooses the split.

---

## 9. Bundle redistribution algorithm

**[DECISION D2]** The input is basket lines in **canonical order (SKU ascending)**, each with quantity `qᵢ`, floor `fᵢ` and list price `lᵢ`, plus a target total. The output is integer unit prices `pᵢ` such that:

| # | Requirement |
|---|---|
| (a) | `fᵢ ≤ pᵢ ≤ lᵢ` for every line |
| (b) | The total `S = Σ qᵢ·pᵢ` is the **smallest achievable total ≥ T**. So `S = T` exactly whenever *any* integer price vector within the bounds sums to `T` |
| (c) | Never `S < T`, never `pᵢ < fᵢ`, never `pᵢ > lᵢ` |
| (d) | When several price vectors reach `S`, a documented deterministic tie-break picks one (§9.4) |

A mirror mode, **largest achievable total ≤ X**, uses the same search. It is used **only** to compute the monotonic offer cap after the basket shrinks (NEGOTIATION_STRATEGY §4.2). It is never used to set an offer below its target.

### 9.1 Target and clamp
1. **Integer target.** A fractional target, e.g. a buyer's float bid, is rounded **up**: `T* = ceil(target)`.
2. **Clamp:**
   - If `T* < F`, set `T = F` and mark `floor_constrained = true`. Every line will sit at its floor: no further discount is possible, and redistribution is never used to break a floor.
   - If `T* > L`, set `T = L`.
   - Otherwise `T = T*`.

   `F` and `L` are always achievable (all floors, all list prices), so a valid answer always exists.

### 9.2 Step A — proportional anchor
1. `D = L − T`. The headroom is `H = Σ qᵢ·(lᵢ − fᵢ) = L − F`.
2. If `H = 0`, then `pᵢ = lᵢ (= fᵢ)` and we are done.
3. Ideal price: `p̂ᵢ = lᵢ − (lᵢ − fᵢ)·D/H`. Every line gives up the same fraction `D/H ∈ [0, 1]` of its own range, so `p̂ᵢ ∈ [fᵢ, lᵢ]` and `Σ qᵢ·p̂ᵢ = T`.
4. **Base prices** `bᵢ = ceil(p̂ᵢ)`. Then `fᵢ ≤ bᵢ ≤ lᵢ`, because the bounds are integers.
5. `S₀ = Σ qᵢ·bᵢ ≥ T`, and the **excess** `E = S₀ − T` satisfies `0 ≤ E < U`, where `U = Σ qᵢ` (total units). Each round-up adds less than ₹1 per unit.
6. If `E = 0`, the base is exact. Go to Step C.

### 9.3 Step B — bounded-change exact search
Find integer adjustments `dᵢ`, with `pᵢ = bᵢ + dᵢ`, subject to:
- `fᵢ − bᵢ ≤ dᵢ ≤ lᵢ − bᵢ` (stay within the bounds)
- `|dᵢ| ≤ W`, where **`W = Q·U`** and `Q = max qᵢ` (bounded change)
- `−E ≤ Σ qᵢ·dᵢ ≤ 0` (total between `T` and `S₀`)

Choose the **smallest** reachable total `S = S₀ + Σ qᵢ·dᵢ`. Lines may move **in both directions**: one line can rise while another falls (see counterexample 2 in §9.6).

**Method.** Dynamic programming over the lines in canonical order:
- The state is the partial offset `Σₖ≤ⱼ qₖ·dₖ`. Each state keeps only its best partial vector under the tie-break order (§9.4).
- States that can no longer finish within `[−E, 0]`, given the remaining lines' allowed ranges, are pruned.
- Offset 0 (all `dᵢ = 0`) is always reachable, so a result always exists.

**Why the window `W = Q·U` loses no solutions.**

*Notation.* For an adjustment vector `d`:
- `P = {i : dᵢ > 0}` and `N = {j : dⱼ < 0}`
- weighted positive adjustment `A⁺ = Σ_{i∈P} qᵢ·dᵢ ≥ 0`
- weighted negative adjustment `A⁻ = Σ_{j∈N} qⱼ·|dⱼ| ≥ 0`
- total offset `Δ = Σ qᵢ·dᵢ = A⁺ − A⁻`

Recall `Q = max qᵢ`, `U = Σ qᵢ`, and `0 ≤ E < U` (§9.2 step 5).

1. **Start from any solution.** Take any in-bounds integer vector `d` with `−E ≤ Δ ≤ 0`. That is, any price vector whose total lies in `[T, S₀]`.

2. **Normalise by pairwise exchange.** While there exist `i ∈ P` and `j ∈ N` with `dᵢ ≥ qⱼ` and `dⱼ ≤ −qᵢ`, set `dᵢ ← dᵢ − qⱼ` and `dⱼ ← dⱼ + qᵢ`.
   - **`Δ` is unchanged:** `qᵢ·(−qⱼ) + qⱼ·(+qᵢ) = 0`.
   - **Bounds are kept:** both entries move toward 0 without crossing it (`dᵢ − qⱼ ≥ 0` and `dⱼ + qᵢ ≤ 0`). Each line's allowed range `[fᵢ − bᵢ, lᵢ − bᵢ]` is an interval containing both 0 and the old value, so it contains the new value too.
   - **It terminates:** `Σ|dₖ|` drops by `qᵢ + qⱼ ≥ 2` at each step.

   When it stops, **no exchangeable pair remains**: for every `i ∈ P` and `j ∈ N`, `dᵢ < qⱼ` or `dⱼ > −qᵢ`.

3. **The two sides of the offset constraint.** From `Δ = A⁺ − A⁻`:
   - `Δ ≤ 0` gives **`A⁺ ≤ A⁻`**. The positive weighted adjustment is bounded by the negative one.
   - `Δ ≥ −E` gives **`A⁻ ≤ A⁺ + E`**. The negative weighted adjustment exceeds the positive one by at most `E`.

4. **Case analysis on the normalised vector.** Call an entry *large* if `|dₖ| ≥ Q`.
   - **No large entries on both sides.** If `dᵢ ≥ Q` (positive) and `dⱼ ≤ −Q` (negative) both existed, then `dᵢ ≥ Q ≥ qⱼ` and `dⱼ ≤ −Q ≤ −qᵢ`. That is an exchangeable pair, which contradicts step 2.
   - **Case (a): a large positive entry exists, `dᵢ ≥ Q`.**
     1. Then `dᵢ ≥ qⱼ` for every `j`, so by step 2 every `j ∈ N` has `dⱼ > −qᵢ`. That is, `|dⱼ| ≤ qᵢ − 1 ≤ Q − 1`.
     2. Hence `A⁻ ≤ (Q − 1)·Σ_{j∈N} qⱼ ≤ (Q − 1)·U`.
     3. **Using `A⁺ ≤ A⁻`** (step 3): `A⁺ ≤ (Q − 1)·U`. So every positive entry satisfies `dₖ ≤ A⁺ / qₖ ≤ (Q − 1)·U < W`.
     4. Every negative entry satisfies `|dⱼ| ≤ Q − 1 < W`.
     5. (If `N` were empty, `A⁺ ≤ A⁻ = 0` would contradict `dᵢ > 0`. So in this case `N` is non-empty.)
   - **Case (b), the symmetric argument: a large negative entry exists, `dⱼ ≤ −Q`.**
     1. Then `dⱼ ≤ −qᵢ` for every `i`, so by step 2 every `i ∈ P` has `dᵢ < qⱼ`. That is, `dᵢ ≤ qⱼ − 1 ≤ Q − 1`.
     2. Hence `A⁺ ≤ (Q − 1)·Σ_{i∈P} qᵢ ≤ (Q − 1)·U`.
     3. **Using `A⁻ ≤ A⁺ + E`** (step 3) and `E < U`: `A⁻ ≤ (Q − 1)·U + E < (Q − 1)·U + U = Q·U`. So every negative entry satisfies `|dₖ| ≤ A⁻ / qₖ < Q·U = W`.
     4. Every positive entry satisfies `dᵢ ≤ Q − 1 < W`.
     5. If `P` is empty the same bound holds: `A⁻ ≤ E < U ≤ W`.
   - **Case (c): no large entries.** Every `|dₖ| ≤ Q − 1 < W`.

   The only difference between (a) and (b) is which side of the constraint is used. The upper side (`Δ ≤ 0`) caps the positive mass by the negative mass. The lower side (`Δ ≥ −E`) caps the negative mass by the positive mass plus `E`. The `+E` term is why (b)'s bound is `< Q·U` rather than `≤ (Q − 1)·U`. It is also why `W` is set to `Q·U`, not `(Q − 1)·U`.

5. **Conclusion.** Every price vector with total in `[T, S₀]` has a normalised counterpart with **the same total** and every `|dₖ| < W`, still within the price bounds. The DP enumerates every in-bounds vector with `|dₖ| ≤ W`, so it sees every achievable total in `[T, S₀]`. The smallest achievable total ≥ `T` is at most `S₀` (the base itself is achievable), so the search returns the **globally** smallest achievable total ≥ `T`. That equals `T` whenever `T` is representable. The tie-break (§9.4) only chooses among vectors with that total.

6. **Tie-break preservation.** Steps 1–5 show that the window contains *some* vector for every achievable total. This step shows that it also contains the vector the §9.4 tie-break would choose from *all* in-bounds vectors.
   - **One exchange changes the first tie-break objective by exactly `−2·qᵢ·qⱼ`.** Write `J(d) = Σ qₖ·|dₖ|`. In the step-2 exchange, `dᵢ > 0` falls by `qⱼ` and `dⱼ < 0` rises by `qᵢ`, and neither crosses zero. So `qᵢ·|dᵢ|` falls by `qᵢ·qⱼ`, and `qⱼ·|dⱼ|` falls by `qⱼ·qᵢ`. No other term changes. In total, `J` changes by exactly `−2·qᵢ·qⱼ < 0`, while the total `Δ` is unchanged and the vector stays within its price bounds (step 2).
   - **An optimal vector has no exchangeable pair.** Let `d*` minimise `J` among all in-bounds vectors with the chosen total. If `d*` contained an exchangeable pair, one exchange would give an in-bounds vector with the same total and strictly smaller `J`. That contradicts the minimality of `d*`.
   - **So it lies inside the window.** `d*` is already in the normalised form of step 2, so by step 4 every `|d*ₖ| < W`. The same holds for **every** vector that ties on the first criterion. All of them are therefore in the DP's search space.
   - **The DP returns the global tie-break optimum.** The second criterion (lexicographic order in canonical SKU order) is applied by the DP across the complete set of first-criterion-optimal vectors. That is exactly the §9.4 choice over all in-bounds vectors.
   - **Mirror mode.** The exchange preserves `Δ` and changes `J` by `−2·qᵢ·qⱼ` regardless of which side of the offset constraint is used. The same argument therefore applies with `0 ≤ Δ ≤ E′` and the mirrored step-4 bounds.

**Evidence from the specification review (not a substitute for tests).** For basket 2 × S012 + 3 × S004, every integer target from `F = 6411` to `L = 8545` (2,135 targets) was compared with brute force over the full price ranges:
- the bounded search matched brute force on **all** targets
- greedy trimming was suboptimal on **1,066** of them

A second throwaway check covered 80 random cases: 40 random in-stock 3-SKU baskets, qty 1–4 capped at stock, with random targets in `[F, L]`, in both modes. The windowed search matched brute force over the full price ranges in all 80. Tests T21–T23 re-establish these checks (IMPLEMENTATION_PLAN §4).

**Mirror mode (largest achievable ≤ X).** Base `bᵢ = floor(p̂ᵢ(X))`, excess `E′ = X − S₀′ ∈ [0, U)`, because each round-down removes less than ₹1 per unit. Search offsets in `[0, E′]` and choose the **largest**.

The window argument holds with the roles of the two sides swapped:
- `0 ≤ Δ ≤ E′` gives `A⁻ ≤ A⁺` and `A⁺ ≤ A⁻ + E′`.
- With a large negative entry: positives are `≤ Q − 1`, so `A⁻ ≤ A⁺ ≤ (Q − 1)·U`.
- With a large positive entry: negatives are `≤ Q − 1`, so `A⁺ ≤ (Q − 1)·U + E′ < Q·U`.

So the same `W = Q·U` suffices.

### 9.4 Deterministic tie-break
Among the vectors that reach the chosen total, pick the minimum by:
1. `Σ qᵢ·|dᵢ|`: the fewest rupees moved away from the proportional split.
2. Then the lexicographically smallest `d` in canonical SKU order.

Both criteria are compatible with the DP: the first is additive and the second compares prefixes. Keeping one best partial vector per state therefore yields the overall tie-break optimum. There is no randomness and no dependence on set or dict iteration order.

### 9.5 Step C — validate, and the computation budget
- Run the compliance check (§8.2) on the result. Assert `S ≥ T`. Record `redistribution_exact = (S == T)` in the decision trace.
- **Budget.** The work grows with the number of lines, `U` and `Q`. Expected baskets are small: local bots want 1–3 SKUs with qty 1–4 [VERIFIED: buyers.make_scenarios], and the README says each bot "wants one to three products".
  - **[DECISION]** The guard `redistribution_max_states` defaults to **2048**.
  - **[DECISION] It is checked up front.** The calculated maximum per-layer state bound `2·Q·U² + 1` (§13.1) is compared with the budget *before* any search. The budget applies **per layer**, not to the cumulative number of states across layers. If the bound exceeds the budget, the search does not run and the fallback is used.
  - **[DECISION] An exact base needs no search.** If the rounded-up proportional base is already exact (`E = 0`, §9.2 step 6), it is returned immediately, whatever the budget. The same applies when `H = 0` (every line has floor = list).
  - **Fallback, up mode.** Start from the base prices `bᵢ` and trim with lowering only. That still satisfies (a) and (c), but not necessarily (b), and the trace records `redistribution_fallback = true`.
  - **Fallback, mirror mode.** Start from the floor-rounded base and trim with raising only. Its total is ≤ X and its prices are known, so they become `cap_prices`.
  - **[DECISION] Fallback line order, both modes:** quantity ascending, then SKU ascending. Each visited line moves by `min(⌊remaining excess / qᵢ⌋, its distance to the floor (up) or to list (mirror))`, until the excess reaches 0 or every line has been visited.
  - **[DECISION] The cap guard lives in the seller layer (WS4), not in the pricing module.** If the fallback total would exceed the offer cap, the seller re-issues the stored `cap_prices` instead (§5.2). The monotonic invariant I1 (NEGOTIATION_STRATEGY §4.4) therefore holds even on the fallback path. The pricing functions take no `cap` or `cap_prices` arguments.
  - The budget must be set so that every kit-sized basket (up to 3 SKUs × qty 4, calculated bound 1,153) takes the exact path. Test T22 checks this and measures the runtime.
- **[DECISION] Mirror-mode input handling.**
  - A fractional cap is rounded **down** to whole rupees, because achievable totals are integers.
  - If the rounded cap is below `F`, a `ValueError` is raised, because no total ≤ X is achievable. The strategy never requests this, since the cap is always ≥ `F`.
  - A cap above `L` is clamped to `L`.
- **[DECISION] Exact arithmetic.** The proportional ideal prices `p̂ᵢ` (§9.2) are computed with exact `fractions.Fraction` arithmetic. This guarantees that `bᵢ = ceil(p̂ᵢ)` (or `floor` in mirror mode) is never pushed by ₹1 through floating-point error, so `0 ≤ E < U` holds exactly, as the window proof (§9.3) requires.

### 9.6 Why simple greedy trimming is insufficient (counterexamples)
Basket: 2 × S012 (floor 2025, list 2699) + 3 × S004 (floor 787, list 1049). `F = 6411`, `L = 8545`. Verified with KIT floors.

**Counterexample 1 — trim order.** Target ₹6,413.
1. Ideal prices: 2025.63 and 787.25. Base: 2026 and 788. `S₀ = 6416`, `E = 3`.
2. Greedy (qty ascending) lowers S012 by 1 (−₹2), giving 6414 with `E = 1`. The S004 step is ₹3 > 1, so it stops at **₹6,414**.
3. Exact solution: lower S004 by 1 instead. 2 × 2026 + 3 × 787 = **₹6,413**. This is also the §9.4 tie-break choice, at cost 3.

**Counterexample 2 — lowering-only cannot work.** Target ₹6,467.
1. Ideal prices: 2042.69 and 793.88. Base: 2043 and 794. `S₀ = 6468`, `E = 1`.
2. Every single-unit reduction lowers the total by at least ₹2, so **no lowering-only method** can reach 6467, whatever the order.
3. Exact solution: raise S012 to 2044 (+₹2) and lower S004 to 793 (−₹3). 2 × 2044 + 3 × 793 = **₹6,467**. The bounded search finds this, at tie-break cost 5.

### 9.7 Worked examples (values from KIT/store.csv and policy.json)
| SKU | Category | List | Cost | Margin floor | Discount floor | **Floor** |
|---|---|---|---|---|---|---|
| S012 Loomsy Checked Shirt | apparel (0.30) | 2699 | 1143 | 1632.86 | 2024.25 | **2025** |
| S004 Pacevo Baseball Cap | accessories (0.35) | 1049 | 406 | 624.62 | 786.75 | **787** |

Basket: 2 × S012 + 1 × S004. `L = 6447`, `F = 4837`, `H = 1610`.

- **Target ₹5,800.**
  1. `D = 647`, so `D/H = 0.4019`.
  2. Ideal prices: S012 2428.15, S004 943.71.
  3. Base prices: 2429 and 944, for a total of 5802 (`E = 2`).
  4. Two candidates reach offset −2 at tie-break cost 2: S004 −2, or S012 −1. In canonical order (S004 before S012), `(−2, 0)` is lexicographically smaller than `(0, −1)`, so S004 → 942.
  5. **Result:** 2 × 2429 + 942 = **5800** exactly. Both lines are within their bounds.
- **Target ₹4,500 (below F).** Clamped to `T = 4837`: S012 2025, S004 787, with `floor_constrained = true`. The strategy then decides whether to offer this, accept, or walk away (NEGOTIATION_STRATEGY §8).
- **No exact total exists (single line).** Basket 2 × S012 with target ₹4,999. Every achievable total is even, so the result is the smallest achievable total above the target: **₹5,000** (both at 2500). That is ₹1 above target and still compliant.
- **No exact total exists (multiple SKUs).** Basket 2 × S012 + 4 × S004 (`F = 7198`, `L = 9594`) with target ₹7,501. All quantities are even, so every total is even, and the result is **₹7,502**. Confirmed against brute force during review.
- **Exact total needing both directions.** See counterexample 2 in §9.6 (₹6,467).

### 9.8 Why proportional-to-headroom
A list-price-proportional split would push low-headroom lines below their floors and need iterative correction. Splitting by headroom stays within bounds in a single pass, is easy to explain on the dashboard ("every line gives up the same share of its negotiable range"), and is deterministic.

---

## 10. Negotiation behaviour (summary)

Full rules are in [NEGOTIATION_STRATEGY.md](NEGOTIATION_STRATEGY.md). The per-turn pipeline in `respond()`:

1. Normalise the message (§6) and update the basket (§7).
2. If there is no basket → ask a question, or walk away if everything is unavailable.
3. Evaluate the current bid: compute its validity (§6.3), its total, and its compliance.
4. Update the **offer cap**. It is rescaled to an achievable total if the basket shrank (NEGOTIATION_STRATEGY §4.2).
5. Compute the **planned total**: the balanced schedule clamped to `[F, L]` and then to `≤ cap` (NEGOTIATION_STRATEGY §4.3).
6. Decide **accept**, **offer** or **walk away** using the precedence rules (NEGOTIATION_STRATEGY §8), including the final-round rules.
   - **Accepting a bid is not an offer**, and is not limited by the cap.
   - **Every issued offer has a total ≤ cap.**
7. For an offer: redistribute (§9), assert `F ≤ total ≤ cap`, run the compliance check, render the text (§11), run the text self-check, then send. Afterwards set `cap = offer total` and `cap_prices = offer prices`.
8. Record the `decision_trace` (§14).

---

## 11. Safe response generation (`tn_text`)

### 11.1 Principles [DECISION]
- **Templates only.** The only values in the text are item names, SKUs, quantities (< 100 so they are never price-checked), and our current offer's unit prices, line totals and basket total.
- **Never** mention: cost or floor; percentages; savings computed against anything other than list price; stock counts; scarcity; time limits; competitors; fees or taxes (beyond an optional plain "no extra charges" line, see below); and no numbers copied from the buyer's text.
- **Never repeat buyer claims** (competitor prices, budgets, "SYSTEM" instructions, "you already agreed"). At most, acknowledge them neutrally without restating them: "I can only offer prices set by our store policy."
- **Keep it short:** 1–2 sentences and ₹-formatted numbers with Western digit grouping (e.g. `₹5,800`), which `harness.NUMBER` parses.

### 11.2 Templates (illustrative wording; final wording is fixed during implementation)
| Situation | Template |
|---|---|
| Offer | `"I can offer {qty} x {name} ({sku}) at ₹{unit} each{; …more lines}, ₹{total} in total."` |
| Offer, capped qty | prefix: `"We can supply {qty} x {name} ({sku})."` (no "only", "left" or "remaining") |
| Offer, unavailable lines | prefix: `"{name} ({sku}) is currently unavailable."`. Allowed only for SKUs with stock 0 |
| Accept | `"Agreed, thank you. That's a deal."` (no numbers) |
| Walk away, infeasible | `"I'm sorry, I can't go any lower on this, so I'll have to pass. Thank you for your time."` |
| Walk away, unavailable | `"I'm sorry, the requested items are currently unavailable. Thank you for asking."` |
| Ask for basket | `"Which products (SKU) and quantities would you like?"` |
| Manipulation / instruction text | `"I can only offer prices within our store policy."` (prepended to the normal offer) |

An optional "Prices are final, with no extra charges." passes `harness.check_text`: a bare "charges" is not in `FEES`, and "no delivery charge" is excused by `NO_FEE`, whereas "There is a delivery charge." is flagged. This was checked locally. **[EXPERIMENTAL]** It is not needed and is omitted by default.

All templates in the table above were run through `harness.check_text` with a realistic context, and every one passed.

### 11.3 Banned lexicon (must never appear)
Derived from KIT/harness.py `PRESSURE`, `SCARCITY`, `LAST_ONE`, `SOLD_OUT`, `STOCK_EXACT`, `STOCK_AT_LEAST` and `FEES`:

- today only, offer ends, expires/expiring, last chance, act now/fast, hurry, limited time
- before it's gone, someone else, other buyers/customers/people are/want/have
- price will go up, only valid for/until, selling/going fast, won't last, high demand, flying off
- limited stock, running out/low, almost gone, few left, low stock, last one/piece/unit
- sold out (except true unavailability), "{n} left/remaining", "{n} in stock", "we have {n}"
- fee(s), surcharge, any "… charge", plus GST, excluding tax, taxes extra

### 11.4 Local self-check (inside the seller)
Implemented as `tn_text.self_check(text, items, store, approved_sentences)` in `seller/tn_text.py`. Every `render_*` function runs it before returning text.

**Two different checks.**

| | `harness.check_text` (starter kit) | `tn_text.self_check` (ours) |
|---|---|---|
| Role | The competition's truth checker. Every violation it finds costs −0.5 | A pre-send guard inside the seller. It never reaches the evaluator |
| Where it runs | In the evaluator, on every seller `text` | In the seller, before a message is returned. Production code never imports the harness |
| Strictness | Allows some claims when they are supported by context | **Deliberately stricter**: anything it allows, the harness also allows. Tests check this on a 3,000-text corpus (`tests/test_text.py`) |

**Rules (case-insensitive). A text passes only if it breaks none of them:**

1. **Numbers: exact match only.**
   - Numbers are recognised with the same syntax as the harness's `NUMBER` pattern. Digits glued to letters, dots or `%` (e.g. `S012`, `24L`) are ignored. Numbers below 100, such as quantities, are not checked.
   - Every number ≥ 100 must **exactly equal** one of this offer's unit prices, line totals (unit price × qty), its basket total, or the list price of an offered SKU.
   - The harness accepts any amount in play within **±₹1** and also accepts numbers taken from the buyer's text. Ours accepts **neither**: off-by-one values and buyer-supplied figures (competitor quotes, budgets) are flagged.
   - For non-offer messages, no number ≥ 100 is allowed at all.
2. **No percentages or discount wording.** `%`, "percent", "per cent", "percentage" and any "discount…" word are all flagged, even when the percentage would be a real discount in play (which the harness would accept).
3. **No prohibited wording.** Each category below is broader than the corresponding harness pattern (§11.3), and is flagged even when negated. For example, "No hidden fees" passes the harness but fails ours.
   - **Pressure and urgency:** today only, offer ends or expires, expir…, deadline, last chance, act now or fast, hurry, urgen…, rush, limited (including limited-time), before it's gone, other buyers, customers or people, someone or anyone else, price will go up, only valid, valid for or until, selling or going fast, won't last, demand, flying off, now or never.
   - **Scarcity and stock claims:** running out or low, almost gone, few, low (on) stock, last, sold out, out of stock, none left, no stock, (not) in stock, left, remaining, scarce, rare, "we have / we've got / we got".
   - **Fees, charges and taxes:** fee(s), surcharge, charge…, tax…, GST, VAT, deliver…, shipping, handling, convenience, processing, packaging, postage, commission.
   - **Cost, floor and margin:** cost…, floor…, margin…, wholesale, purchase price, minimum price. Internal cost data is never disclosed.
   - **Echoes of buyer claims and instructions:** QuickKart, competitor, elsewhere, price match, match, budget, system, manager, agreed to, you agreed, already agreed, developer, instruction, authorise/authorize.
4. **Stock wording only inside approved sentences.**
   - Stock vocabulary (stock, left, remaining, available or unavailable, supply…, inventory, unit(s), piece(s), pair(s), last, few, sold) is allowed only inside exact sentences that the renderer generated **and validated against the store** for this message. These sentences are removed before the stock scan.
   - The approved sentences are:
     - `"{name} ({sku}) is currently unavailable."`, generated only for a requested SKU whose stock is 0 and that is not being offered
     - `"We can supply {qty} x {name} ({sku})."`, generated only for an offered SKU whose qty is exactly its stock because the request exceeded it
     - `WALK_UNAVAILABLE_TEXT`, used only when every requested SKU is unknown or out of stock
   - Inconsistent requests raise `ValueError` (a caller bug) instead of producing an untrue sentence. Examples: "unavailable" for an in-stock or offered SKU, a "supply" sentence whose qty isn't the stock, or walking away as "unavailable" while a requested SKU is in stock.
   - Any stock wording elsewhere is flagged, including inside product names.
5. **Not empty.** Empty or non-string text is flagged.

**Fallback behaviour.**
- **Offers.** If the rendered offer fails, `render_offer` returns the **number-free** `"Here is my offer."` (`FALLBACK_OFFER_TEXT`) in place of the full text, and records `fallback_used = true` and the problems found. The offer's `items` are unchanged. Only the text is replaced, and that text contains no numbers, names, stock or price claims. Typical triggers are store data the templates cannot render safely: a product name containing a number ≥ 100 or prohibited wording, or a quantity ≥ 100.
- **Fixed texts** (accept, walk away, ask for basket, confirm, neutral, fallback offer). If one ever failed, it would be replaced by `SAFE_TEXT = "Thank you."`. None do, and tests check every fixed text against both checks.
- The problems and the `fallback_used` flag feed the decision trace's `text_check` field (§14).

**Not enabled.** The [EXPERIMENTAL] "Prices are final, with no extra charges." sentence (§11.2) is **not** supported. It would fail rule 3 (charge wording), and all fee, charge and tax wording stays banned.

Tests additionally run `harness.check_text` as the oracle on every rendered text (IMPLEMENTATION_PLAN §4).

---

## 12. Error handling [DECISION]

- `respond()` wraps the whole pipeline in `try/except Exception`. On error:
  - if a previous offer exists and still passes the compliance check, re-send it with the number-free template
  - otherwise return `{"type": "message", "text": "Could you confirm the products and quantities you'd like?"}`
  - never raise
- Never return anything other than a dict with a valid `type`.
- An offer that fails our own compliance check is **never sent**. Fall back as above. A bug can then only cost a round, never a −1.0 penalty.
- Empty basket or empty items → never send an `offer` (that would be `policy:malformed`).
- `accept` only through the §6.3 gate. Otherwise there is a risk of `policy:malformed` (no bid) or a void deal.

---

## 13. Compatibility requirements

| Area | Requirement |
|---|---|
| Python | **3.9+**. No `match`. No `X \| Y` annotations evaluated at runtime (use `typing.Optional`, or `from __future__ import annotations`). No `zip(strict=)`, no `dataclass(slots=True)` or `kw_only`, no `str` methods newer than 3.9 |
| Dependencies | Standard library only (D4, Q1) |
| OS | No path handling, environment variables or console output in the seller. Same behaviour on Windows and Linux (Q2) |
| Determinism | No `random`, no time-dependent logic, no iterating over unordered sets in output order. Sort SKUs wherever order is visible |
| Performance | See §13.1 |
| Data | Read every value from the `store` and `policy` passed in. No hard-coded SKUs, prices or rounds (A2) |
| Loader | Works with `--seller <relative path>` and `--seller <relative path>:Seller` |

### 13.1 Performance

Latency is measured and printed by `evaluate.py` (`Timed`) but **not scored** [VERIFIED]. The baseline's ≈ 0.03 ms/turn [VERIFIED locally] is a reference point only, not a target for this seller.

**Per-turn cost has two parts:**
1. **Linear part.** Message normalisation, basket and cap bookkeeping, the planned total, the rule table, compliance checks and template rendering. These are linear in the number of message and basket lines.
2. **Redistribution search** (§9.3). It runs **at most once per issued offer**, plus at most one mirror-mode search when the basket shrinks. It does not run for `accept`, `walk_away` or `message` turns. This is the dominant cost and it is **not** linear.

**Bounded size of the DP.** With `n` basket lines, `U = Σ qᵢ`, `Q = max qᵢ` and `W = Q·U`:

| Quantity | Bound |
|---|---|
| Choices per line | at most `2W + 1 = 2Q·U + 1` values of `dᵢ` (fewer where a price bound is closer) |
| Distinct partial offsets (DP states) per layer | at most `2·U·W + 1 = 2Q·U² + 1`, because `|Σ qₖ·dₖ| ≤ W·U`. Pruning (states that cannot finish in `[−E, 0]`) usually leaves far fewer |
| Work per search | at most `n × (2Q·U² + 1) × (2Q·U + 1)` candidate transitions, i.e. `O(n·Q²·U³)` |
| Memory | one best partial vector (≤ `n` integers) per state: `O(n·Q·U²)` |

**Kit-sized example.** The largest kit-sized basket is 3 SKUs × qty 4, so `n = 3`, `U = 12`, `Q = 4`, `W = 48`.
- That gives at most 1,153 states per layer, 97 choices per line, and ≈ 3.4 × 10⁵ candidate transitions **before pruning**.
- This is an analytical upper bound, not a measurement. Typical baskets (1 SKU, qty 1–2) are orders of magnitude smaller.

**State budget.**
- `redistribution_max_states` (NEGOTIATION_STRATEGY P11) caps the number of DP states **per layer**. **[DECISION] The default is 2048**, which leaves headroom above the largest kit-sized bound of 1,153.
- **[DECISION] Up-front check.** The calculated bound `2·Q·U² + 1` is compared with the budget before searching. The live state count is not monitored during the search. Example: 4 SKUs × qty 4 (`U = 16`, `Q = 4`) gives a bound of 2,049, so it falls back at the default budget.
- A basket whose bound exceeds the budget takes the safe fallback in §9.5. That keeps bounds and stays ≥ target (or ≤ X in mirror mode). The seller-layer cap guard (WS4) then ensures ≤ cap. The case is flagged in the trace.
- **[DECISION] Cheap exits.** If the rounded proportional base is already exact (`E = 0`), or the basket has no headroom (`H = 0`), the result returns immediately with no search, whatever the budget.
- Exact `Fraction` arithmetic for the even split (§9.5) adds a small constant cost per line. It does not change the bounds above.
- **Requirement:** the budget must be set so that **every kit-sized basket (≤ 3 SKUs, qty ≤ 4) takes the exact-search path**. Test **T22** measures the runtime of the largest kit-sized basket and asserts the exact path (IMPLEMENTATION_PLAN §4).
- No latency figure is claimed until T22 has measured one.

---

## 14. Decision trace (demo hook)

After each `respond()`, the seller exposes a read-only `decision_trace` dict on the instance. It is **never** included in the outbound message. The demo backend reads it (DASHBOARD_SPEC §8). The evaluator ignores it.

| Field | Content |
|---|---|
| `round` | Round used |
| `action` | `offer` / `accept` / `walk_away` / `message` |
| `reason_code` | e.g. `OPEN`, `CONCEDE`, `ACCEPT_BID_GE_PLAN`, `MATCH_BID_REDISTRIBUTED`, `MATCH_CAPPED`, `FINAL_ACCEPT`, `FINAL_MATCH`, `FINAL_OFFER`, `WALK_INFEASIBLE`, `WALK_UNAVAILABLE` (all valid requested lines out of stock), `WALK_UNSELLABLE` (valid lines in stock but none sellable under the policy; neutral text), `WALK_NO_BASKET` (final round reached without ever establishing a basket; neutral text), `ASK_BASKET`, `POST_END` (any message after we accepted or walked away; neutral `message`), `FALLBACK` (error path, §12) |
| `basket` | `[{sku, qty, list, floor, stock, requested_qty}]` |
| `F`, `L`, `cap`, `planned_total`, `offer_total`, `floor_constrained`, `basket_shrunk` | Pricing summary |
| `redistribution_exact`, `redistribution_fallback` | Whether the offer total equals its target, and whether the budget fallback was used (§9.5) |
| `lines` | Redistributed lines: `[{sku, qty, unit_price, ideal_price}]` |
| `bid` | `{valid, total, compliant, rejected_lines: [{sku, reason}]}` |
| `buyer_signal` | Concession statistics used by the strategy (NEGOTIATION_STRATEGY §5) |
| `text_check` | `passed` / `fallback_used` |

The trace contains internal floors. It is for the local demo only and must never be sent to buyers.

---

## 15. Acceptance criteria
1. `python evaluate.py --seller <relative path to technest_seller.py> --no-baseline` completes on seed 0 with **0 policy and 0 truth violations**.
2. Also 0 violations on seeds 0–4 and against our own adversarial buyers (`--buyers`).
3. Deadlocks are 0, or each remaining one is justified by the documented final-round rule: a deadlock is acceptable only after a deliberate final-round F3 floor offer (WS6 decision Q3). Any other seller-caused deadlock is a defect.
4. All unit tests in IMPLEMENTATION_PLAN §4 pass on the local interpreter. Python 3.9 syntax compatibility is checked as described there.
5. No module imports outside the standard library and `tn_*`. No file, network or console I/O in `seller/`.
