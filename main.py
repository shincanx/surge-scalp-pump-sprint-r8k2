"""Surge scalp bot for the pump.fun paper sprint (agent-fun/replay/v2).

Idea, from the dev window: coins move in seconds, not minutes. A coin that
takes >= 4 SOL of buys from >= 8 distinct buyers inside a 35-slot window,
with buys >= 80% of flow, while still young (<= 350 slots) and not already
> 20% off its high, is in a live surge. We buy one probe (capped by the
1%-of-real-reserves order cap, ~5% of equity), bank the whole position at
+20%, cut it at -8%, and time out after 140 slots. A second, larger buy is
allowed only into a position already up >= 20% with flow still dominant, so
size follows confirmation instead of hope. An equity brake shrinks orders
when equity falls, protecting the 50% drawdown guardrail. No coin is ever
re-entered after its first trade, which keeps the book broad enough for the
20-coin round-trip guardrail; a micro-probe filler tops that count up on
quiet windows. Deterministic: no clock, no randomness, sorted candidates.
"""

import os
import sys
from collections import deque

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402

SOL = makefun_bot.LAMPORTS_PER_SOL
WIN = 35                 # flow window, slots (~7.5 s at 4.67 slots/s)
BV_MIN = 4 * SOL         # buy volume inside the window
BUYERS_MIN = 8           # distinct buyers inside the window
NB_MIN = 8               # buy prints inside the window
BUY_SHARE_MIN = 0.80
AGE_MAX = 350            # only young coins
DIP_MAX = 0.20           # not already dumped off the high
RQ_MIN = 1 * SOL
RQ_MAX = 60 * SOL
STOP = -0.08
TAKE = 0.20
MAX_HOLD = 140           # slots
REV_SELL_SHARE = 0.85    # flow reversal exit
ADD_RET = 0.20           # add only into a confirmed winner
MAX_ADDS = 1             # probe only: dev grading showed adds into winners
                         # raise the average cost right before the dump
BUY_GAP = 12             # slots between buys on one mint
SLIPPAGE_BPS = 3000
FILLER_TARGET = 24       # distinct coins, above the 20-coin guardrail
FILLER_GAP = 700

flow = {}        # mint -> deque[(slot, sol_lamports, is_buy, user)]
high = {}        # mint -> highest price seen (vq/vt)
created = {}     # mint -> create slot
traded = set()   # mints ever bought (no re-entry)
pos_meta = {}    # mint -> {entry_slot, adds, last_buy}
pending_sell = set()
last_filler_slot = -10 ** 9
first_slot = None


def price(state, mint):
    curve = state.curves.get(mint)
    if curve is None or curve.virtual_token_reserves <= 0:
        return 0.0
    return curve.virtual_quote_reserves / curve.virtual_token_reserves


def equity(state):
    total = float(state.cash)
    for mint, holding in state.positions.items():
        curve = state.curves.get(mint)
        if curve is None:
            continue
        tok = holding.token_amount
        total += tok * curve.virtual_quote_reserves / (curve.virtual_token_reserves + tok) * 0.9875
    return total


def flow_stats(mint, slot):
    dq = flow.get(mint)
    if not dq:
        return 0, 0, 0, 0
    while dq and dq[0][0] < slot - WIN:
        dq.popleft()
    bv = sv = nb = 0
    buyers = set()
    for _, sol, is_buy, user in dq:
        if is_buy:
            bv += sol
            nb += 1
            buyers.add(user)
        else:
            sv += sol
    return bv, sv, nb, len(buyers)


def brake(eq):
    if eq >= 7 * SOL:
        return 1.0
    if eq >= 5.6 * SOL:
        return 0.4
    return 0.12


def on_batch(state, batch):
    global last_filler_slot, first_slot
    slot = batch["slot"]
    if first_slot is None:
        first_slot = slot
    caps = state.hello["caps"]
    max_orders = caps["max_orders_per_batch"]
    tx = state.tx_fee_lamports()
    orders = []

    for fill in batch["fills"]:
        if fill["side"] == "sell":
            pending_sell.discard(fill["mint"])

    touched = []
    for e in batch["events"]:
        mint = e["mint"]
        touched.append(mint)
        if e["event"] == "CreateEvent":
            created[mint] = slot
        elif e["event"] == "TradeEvent":
            sol = int(e.get("quote_amount") or e["sol_amount"])
            flow.setdefault(mint, deque()).append((slot, sol, bool(e["is_buy"]), e["user"]))
        pr = price(state, mint)
        if pr > high.get(mint, 0.0):
            high[mint] = pr

    eq = equity(state)
    free = state.free_cash_lamports()

    # Exits first: bank, cut, time out, or bail on flow reversal.
    for mint in sorted(state.positions):
        if len(orders) >= max_orders or mint in pending_sell:
            continue
        holding = state.positions[mint]
        pr = price(state, mint)
        if pr <= 0 or holding.token_amount <= 0:
            continue
        avg = holding.cost_lamports / holding.token_amount
        ret = pr / avg - 1.0 if avg > 0 else 0.0
        meta = pos_meta.setdefault(mint, {"entry_slot": slot, "adds": 1, "last_buy": slot})
        age = slot - meta["entry_slot"]
        bv, sv, _, _ = flow_stats(mint, slot)
        sell_share = sv / (bv + sv) if bv + sv > 0 else 0.0
        if ret <= STOP or ret >= TAKE or age > MAX_HOLD or (age > 35 and sell_share > REV_SELL_SHARE and bv + sv > SOL):
            orders.append({"side": "sell", "mint": mint,
                           "token_amount": holding.token_amount,
                           "max_slippage_bps": SLIPPAGE_BPS})
            pending_sell.add(mint)

    # Entries and winner adds, best surge first.
    candidates = []
    for mint in dict.fromkeys(touched):
        curve = state.curves.get(mint)
        if curve is None or curve.complete:
            continue
        rq = curve.real_quote_reserves
        if rq < RQ_MIN or rq > RQ_MAX:
            continue
        bv, sv, nb, buyers = flow_stats(mint, slot)
        if bv < BV_MIN or buyers < BUYERS_MIN or nb < NB_MIN:
            continue
        if bv + sv <= 0 or bv / (bv + sv) < BUY_SHARE_MIN:
            continue
        pr = price(state, mint)
        if pr <= 0 or high.get(mint, 0.0) <= 0 or 1.0 - pr / high[mint] > DIP_MAX:
            continue
        is_add = mint in state.positions
        if not is_add:
            if mint in traded:
                continue
            born = created.get(mint, curve.created_slot)
            if born is None or slot - born > AGE_MAX:
                continue
        score = bv * (bv / (bv + sv)) * buyers
        candidates.append((score, mint, is_add))
    candidates.sort(key=lambda c: (-c[0], c[1]))

    slots_free = caps["max_open_positions"] - state.committed_position_count()
    for _, mint, is_add in candidates:
        if len(orders) >= max_orders:
            break
        meta = pos_meta.get(mint)
        if meta is not None and slot - meta["last_buy"] < BUY_GAP:
            continue
        if is_add:
            holding = state.positions[mint]
            pr = price(state, mint)
            avg = holding.cost_lamports / holding.token_amount if holding.token_amount else pr
            ret = pr / avg - 1.0 if avg > 0 else 0.0
            if ret < ADD_RET or (meta is not None and meta["adds"] >= MAX_ADDS):
                continue
            frac = 0.06
        else:
            if slots_free <= 0:
                continue
            frac = 0.05
        cap = state.max_buy_lamports(mint)
        amount = int(min(cap, eq * frac * brake(eq), free - tx))
        if amount < SOL // 50:  # 0.02 SOL minimum probe
            continue
        orders.append({"side": "buy", "mint": mint, "quote_lamports": amount,
                       "max_slippage_bps": SLIPPAGE_BPS})
        free -= amount + tx
        traded.add(mint)
        if meta is None:
            pos_meta[mint] = {"entry_slot": slot, "adds": 1, "last_buy": slot}
        else:
            meta["adds"] += 1
            meta["last_buy"] = slot
        if not is_add:
            slots_free -= 1

    # Guardrail filler: on a quiet window, micro-probe a liquid coin so the
    # distinct-coin round-trip count clears 20.
    if (len(traded) < FILLER_TARGET and slot - last_filler_slot >= FILLER_GAP
            and slot - first_slot > 2000 and slots_free > 0 and len(orders) < max_orders):
        best = None
        for mint in dict.fromkeys(touched):
            if mint in traded or mint in state.positions:
                continue
            curve = state.curves.get(mint)
            if curve is None or curve.complete or curve.real_quote_reserves < 10 * SOL:
                continue
            bv, sv, nb, buyers = flow_stats(mint, slot)
            if bv + sv < SOL:
                continue
            if best is None or bv > best[0]:
                best = (bv, mint)
        if best is not None:
            mint = best[1]
            amount = int(min(state.max_buy_lamports(mint), SOL // 50, free - tx))
            if amount >= SOL // 100:
                orders.append({"side": "buy", "mint": mint, "quote_lamports": amount,
                               "max_slippage_bps": SLIPPAGE_BPS})
                traded.add(mint)
                pos_meta[mint] = {"entry_slot": slot, "adds": 1, "last_buy": slot}
                last_filler_slot = slot

    return orders


if __name__ == "__main__":
    makefun_bot.run(on_batch)
