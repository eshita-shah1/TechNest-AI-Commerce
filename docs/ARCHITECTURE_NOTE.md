# TechNest AI Commerce: Seller Agent Architecture

*AgentX Challenge 2: Selling to Machines*

## Design

TechNest is a deterministic, rule-based seller in standard-library Python, with no LLM or network calls. Decisions use only structured message fields (`type`, `items`, `round`), never buyer text.

## Message flow

1. **Parse** (`tn_protocol.py`): normalise messages, reject malformed lines and flag duplicate SKUs.
2. **Set basket** (`technest_seller.py`): the first message with sellable items sets it, capped at stock. Valid, fully priced bids can shrink it; it never grows.
3. **Check bid** (`technest_seller.py`, `tn_pricing.py`): check basket limits and policy.
4. **Decide** (`tn_strategy.py`): plan a total, then accept, offer or walk away. Round 10 has separate rules.
5. **Price offers** (`tn_pricing.py`): spread the total across lines using whole-rupee prices between floor and list.
6. **Check and reply** (`technest_seller.py`, `tn_text.py`): recheck offer totals and policy; generate and check template text.

`technest_seller.py` coordinates the four helpers and holds negotiation state, which `start()` replaces. Identical code, configuration, Python runtime and structured message sequences are designed to produce identical replies; cross-version equivalence is not claimed.

## Safety

**Seller:** checks every offer before sending it. It accepts only current, policy-compliant bids, never duplicate-SKU or non-finite-price bids. Offer totals cannot rise for an unchanged basket. If message handling fails, it resends a rechecked offer or asks for confirmation.

**Harness:** records violations and voids non-compliant deals; it does not block seller messages before delivery.

## Gate B evidence

| Frozen seller, seeds 0–4 | Public buyers | Own buyers |
|---|---:|---:|
| Mean score | 47.1495 | 34.3005 |
| Policy / truth violations | 0 / 0 | 0 / 0 |
| Deadlocks / negotiations | 7 / 1,050 | 25 / 1,050 |

On seed 0, TechNest scored 49.2487 against the baseline's 48.4900. It had 0 deadlocks against 21, but lower value before penalties (0.492 against 0.510).

On public seeds 0–4, 291/291 feasible **cooperative** deals closed. This is neither an overall closure rate nor evidence of an advantage over the baseline.

| Seed-0 manipulator | TechNest | Baseline |
|---|---:|---:|
| Score | 27.49 | 35.54 |
| Feasible deals closed | 34/49 | 49/49 |
| Policy + truth violations | 0 | 0 |
| Deadlocks | 0 | 15 |

Against this manipulator, TechNest avoided deadlocks but scored lower and closed fewer feasible deals.

## Limitations

- **Deadlocks:** the seller does not always close or walk away within ten rounds. All 32 observed deadlocks followed round-10 offers at exactly the floor total; the evaluator marked those negotiations as having no possible compliant deal. This is an observed pattern, not a guarantee.
- **Buyers:** local buyers are rule-based; LLM buyer performance is untested. Free-text requests are not interpreted.
- **Runtime:** Python 3.9 is not verified; recorded runs used Python 3.14.3.
- **Packaging:** all five seller files must stay together.
