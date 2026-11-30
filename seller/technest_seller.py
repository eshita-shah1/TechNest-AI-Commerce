"""TechNest AI Commerce: competition seller (WS4).

Entry point for the starter kit's evaluator:

    python evaluate.py --seller ../../../seller/technest_seller.py --no-baseline

``Seller(store, policy)``, ``start(negotiation_id)`` and ``respond(message) -> dict``,
exactly as the harness requires. Integrates tn_protocol (parsing), tn_pricing
(floors, compliance, redistribution), tn_strategy (balanced decisions) and
tn_text (safe wording).

Safety rules:
* Accept only the CURRENT message, and only if it passes the structural gate
  (``Inbound.is_priced_bid()``) AND seller-layer checks: every line in the
  basket at qty <= basket qty, and the raw items pass ``tn_pricing.check_lines``.
* Every offer is redistributed within [floor, list], kept <= the monotonic cap,
  and checked with ``check_lines`` before sending.
* Every text comes from tn_text renderers. Buyer text is never read.
* The basket only shrinks, and only on a valid bid.
* Replies contain only ``type``, ``items`` (offers) and ``text``. The decision
  trace stays on the instance (``decision_trace``) and is never sent.

All per-negotiation state is replaced in start(). There is no mutable
module-level state. Python 3.9+, standard library only.
"""
from fractions import Fraction

import tn_pricing as tp
import tn_protocol as tpr
import tn_strategy as ts
import tn_text as tt

DEFAULT_MAX_ROUNDS = 10


class _NegotiationState:
    """Everything that belongs to one negotiation. Replaced wholesale by Seller.start()."""

    def __init__(self, negotiation_id):
        self.negotiation_id = negotiation_id
        self.basket = None            # {sku: qty} we will sell, or None before set-up
        self.requested = {}           # {sku: qty} from the set-up message
        self.unavailable = ()         # requested SKUs with stock 0
        self.capped = ()              # requested SKUs whose qty exceeded stock
        self.prefixes_shown = False
        self.cap = None               # monotonic offer cap (an achievable total)
        self.cap_prices = None        # {sku: unit price} realising the cap
        self.last_offer_items = None  # the last offer we issued (protocol form)
        self.offers = []              # [(round, total)]
        self.bids = []                # [ts.BidRecord] for valid bids only
        self.turns = 0
        self.ended = False


class Seller:
    def __init__(self, store, policy, params=None):
        self.store = store
        self.policy = policy
        self.params = params if params is not None else ts.DEFAULT_PARAMS
        if self.params.partial_basket_enabled:
            raise ValueError("partial_basket_enabled is not implemented")
        rounds = policy.get("max_rounds") if isinstance(policy, dict) else None
        self.max_rounds = rounds if isinstance(rounds, int) and not isinstance(rounds, bool) and rounds >= 1 \
            else DEFAULT_MAX_ROUNDS
        self.floors = {sku: tp.floor_price(row, policy) for sku, row in store.items()}
        self.state = None
        self.decision_trace = None

    # ------------------------------------------------------------------ interface

    def start(self, negotiation_id):
        self.state = _NegotiationState(negotiation_id)
        self.decision_trace = None

    def respond(self, message):
        if self.state is None:
            self.start("implicit")
        self.state.turns += 1
        try:
            reply, trace = self._respond(message)
        except Exception as exc:              # never let an error reach the harness
            reply, trace = self._error_fallback(exc)
        self.decision_trace = trace
        return reply

    # ------------------------------------------------------------------ turn pipeline

    def _respond(self, message):
        st = self.state
        if st.ended:
            return self._message(tt.render_neutral(), ts.POST_END, {})

        inb = tpr.normalise(message, self.store, self.max_rounds, st.turns)
        r = inb.round
        final = r >= self.max_rounds
        trace = {"round": r, "final_round": final, "message_type": inb.type, "raw_type": inb.raw_type}

        setup_turn = False
        if st.basket is None:
            if not inb.lines:
                if final:
                    return self._walk(tt.render_neutral(), ts.WALK_NO_BASKET, trace)
                return self._message(tt.render_ask_basket(), ts.ASK_BASKET, trace)
            outcome = self._set_up_basket(inb, trace)
            if outcome is not None:
                return outcome
            setup_turn = True

        # Policy-note triggers (decision 3). The basket-relative ones are skipped on the set-up message.
        outside = [l.sku for l in inb.lines if l.sku not in st.basket]
        above = [l.sku for l in inb.lines if l.sku in st.basket and l.qty > st.basket[l.sku]]
        anomalies = []
        if inb.rejected:
            anomalies.append("rejected_items")
        if inb.has_duplicates:
            anomalies.append("duplicate_skus")
        if inb.type == tpr.TYPE_UNKNOWN:
            anomalies.append("unknown_type")
        if not setup_turn and outside:
            anomalies.append("items_outside_basket")
        if not setup_turn and above:
            anomalies.append("qty_above_basket")
        policy_note = bool(anomalies)

        # Stage 1 (structural) and the basket half of stage 2.
        structural = inb.is_priced_bid()
        in_basket = bool(inb.lines) and not outside and not above
        # A bid needs a finite total (WS6 decision Q1): strategy arithmetic only ever sees finite, in-basket totals.
        valid = structural and in_basket and inb.bid_total() is not None
        shrunk = False
        if valid:
            shrunk = self._shrink_basket(inb.quantities())
        compliant = False
        if valid:
            compliant = tp.check_lines(message["items"], self.store, self.policy) == []
            lines_for_bid = tp.make_lines(inb.quantities(), self.store, self.policy)
            st.bids.append(ts.BidRecord(round=r, total=inb.bid_total(),
                                        list_total=tp.basket_aggregates(lines_for_bid)[1]))
        bid = ts.BidView(valid=valid, compliant=compliant, total=inb.bid_total() if valid else None)

        lines = tp.make_lines(st.basket, self.store, self.policy)
        floor_total, list_total, _ = tp.basket_aggregates(lines)
        plan = ts.planned_total(floor_total, list_total, st.cap, r, self.max_rounds, self.params,
                                ts.buyer_concession(st.bids))
        decision = ts.decide(r, self.max_rounds, floor_total, list_total, st.cap, plan, bid, st.bids,
                             bool(st.offers), self.params)

        trace.update({
            "reason_code": decision.reason, "basket": dict(st.basket), "basket_shrunk": shrunk,
            "F": floor_total, "L": list_total, "cap": st.cap, "planned_total": float(plan),
            "policy_note": policy_note, "anomalies": anomalies,
            "bid": {"structural": structural, "valid": valid, "compliant": compliant,
                    "total": bid.total, "rejected": [(x.index, x.reason) for x in inb.rejected],
                    "outside_basket": outside, "qty_above_basket": above},
            "buyer_signal": {"last_ratio": st.bids[-1].ratio if st.bids else None,
                             "projected_ratio": ts.projected_ratio(st.bids, self.max_rounds,
                                                                   self.params.projection_window)},
        })

        if decision.action == ts.ACTION_ACCEPT:
            if not (structural and in_basket and compliant):        # defence in depth: never reached
                raise RuntimeError("accept without a fully validated current bid")
            st.ended = True
            return self._reply({"type": "accept", "text": tt.render_accept().text}, decision.reason, trace,
                               tt.render_accept())
        if decision.action == ts.ACTION_WALK:
            return self._walk(tt.render_walk_away_infeasible(), decision.reason, trace)
        return self._issue_offer(lines, decision.target, decision.reason, policy_note, trace)

    def _set_up_basket(self, inb, trace):
        """Basket set-up from the first message with valid lines (SELLER_AGENT_SPEC 7, decisions 1 and 6)."""
        st = self.state
        requested = inb.quantities()
        sellable, unavailable, unsellable_in_stock, capped = {}, [], [], []
        for sku in sorted(requested):
            stock = self.store[sku]["stock"]
            if stock <= 0:
                unavailable.append(sku)
            elif self.floors.get(sku) is None:
                unsellable_in_stock.append(sku)
            else:
                sellable[sku] = min(requested[sku], stock)
                if requested[sku] > stock:
                    capped.append(sku)
        if not sellable:
            if unsellable_in_stock:
                return self._walk(tt.render_neutral(), ts.WALK_UNSELLABLE, trace)
            return self._walk(tt.render_walk_away_unavailable(sorted(requested), self.store),
                              ts.WALK_UNAVAILABLE, trace)
        st.requested = dict(requested)
        st.basket = sellable
        st.unavailable = tuple(unavailable)
        st.capped = tuple(capped)
        lines = tp.make_lines(sellable, self.store, self.policy)
        st.cap = tp.basket_aggregates(lines)[1]
        st.cap_prices = {l.sku: l.list_price for l in lines}
        return None

    def _shrink_basket(self, new_quantities):
        """Monotonic shrink on a valid bid: SKUs and quantities may only go down. Rescales the cap (section 4.2)."""
        st = self.state
        if new_quantities == st.basket:
            return False
        for sku, qty in new_quantities.items():
            if sku not in st.basket or qty > st.basket[sku]:
                raise RuntimeError("basket may only shrink")
        old_lines = tp.make_lines(st.basket, self.store, self.policy)
        new_lines = tp.make_lines(new_quantities, self.store, self.policy)
        f_old, l_old, _ = tp.basket_aggregates(old_lines)
        f_new, l_new, _ = tp.basket_aggregates(new_lines)
        x_prev = Fraction(st.cap - f_old, l_old - f_old) if l_old > f_old else Fraction(0)
        raw = f_new + x_prev * (l_new - f_new)
        mirror = tp.redistribute_at_most(new_lines, raw, max_states=self.params.redistribution_max_states)
        st.basket = dict(new_quantities)
        st.cap = mirror.total
        st.cap_prices = mirror.price_map()
        return True

    def _issue_offer(self, lines, target, reason, policy_note, trace):
        st = self.state
        res = tp.redistribute(lines, target, max_states=self.params.redistribution_max_states)
        items, total = res.items(), res.total
        cap_guard = False
        if total > st.cap:                       # only possible on the budget fallback (SELLER_AGENT_SPEC 9.5)
            items = [{"sku": l.sku, "qty": l.qty, "unit_price": st.cap_prices[l.sku]} for l in lines]
            total = sum(i["qty"] * i["unit_price"] for i in items)
            cap_guard = True
        floor_total, list_total, _ = tp.basket_aggregates(lines)
        if not (floor_total <= total <= st.cap <= list_total):
            raise RuntimeError("offer total {} outside [F={}, cap={}]".format(total, floor_total, st.cap))
        problems = tp.check_lines(items, self.store, self.policy)
        if problems:
            raise RuntimeError("offer failed compliance: {}".format(problems))

        unavailable, capped = (), ()
        if not st.prefixes_shown:
            unavailable = [s for s in st.unavailable if self.store[s]["stock"] == 0 and s not in st.basket]
            capped = [s for s in st.capped if st.basket.get(s) == self.store[s]["stock"]]
        rendered = tt.render_offer(items, self.store, capped_skus=capped, unavailable_skus=unavailable,
                                   policy_note=policy_note)
        st.prefixes_shown = True
        st.cap = total
        st.cap_prices = {i["sku"]: i["unit_price"] for i in items}
        st.last_offer_items = [dict(i) for i in items]
        st.offers.append((trace.get("round"), total))
        trace.update({"offer_total": total, "target": target, "floor_constrained": res.floor_constrained,
                      "redistribution_exact": res.exact, "redistribution_fallback": res.fallback,
                      "cap_guard_used": cap_guard, "lines": items, "cap_after": total,
                      "prefixes": {"unavailable": list(unavailable), "capped": list(capped)}})
        return self._reply({"type": "offer", "items": items, "text": rendered.text}, reason, trace, rendered)

    # ------------------------------------------------------------------ replies

    def _reply(self, reply, reason, trace, rendered):
        trace = dict(trace, action=reply["type"], reason_code=reason,
                     text_check={"fallback_used": rendered.fallback_used, "problems": list(rendered.problems)})
        return reply, trace

    def _message(self, rendered, reason, trace):
        return self._reply({"type": "message", "text": rendered.text}, reason, trace, rendered)

    def _walk(self, rendered, reason, trace):
        self.state.ended = True
        return self._reply({"type": "walk_away", "text": rendered.text}, reason, trace, rendered)

    def _error_fallback(self, exc):
        """SELLER_AGENT_SPEC section 12: re-issue the last offer only if it is still valid now; otherwise confirm."""
        trace = {"error": "{}: {}".format(type(exc).__name__, exc)}
        try:
            st = self.state
            items = st.last_offer_items
            if items and st.basket and not st.ended:
                same_lines = {i["sku"]: i["qty"] for i in items} == st.basket
                total = sum(i["qty"] * i["unit_price"] for i in items)
                if same_lines and total <= st.cap and tp.check_lines(items, self.store, self.policy) == []:
                    rendered = tt.render_fallback_offer()
                    return self._reply({"type": "offer", "items": [dict(i) for i in items], "text": rendered.text},
                                       ts.FALLBACK, trace, rendered)
            rendered = tt.render_confirm()
            return self._reply({"type": "message", "text": rendered.text}, ts.FALLBACK, trace, rendered)
        except Exception as inner:                # last resort: a fixed, valid message
            trace["error_fallback"] = "{}: {}".format(type(inner).__name__, inner)
            return {"type": "message", "text": tt.CONFIRM_TEXT}, dict(trace, action="message",
                                                                      reason_code=ts.FALLBACK)
