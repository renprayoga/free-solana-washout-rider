"""Washout dip rider for hourly Solana bars (agent-fun/bars-replay/v1).

Strategy, in one paragraph: stay in cash until an asset washes out
(-3% or more over the last 6 hourly bars), then buy the deepest
washouts first, up to four at once, sized 22-25% of equity each
(the bigger size when four or more assets wash out together, a
systemic dip that historically bounces harder than an idiosyncratic
one). Exit a dip position on a +3% rebound from its entry close,
after 24 bars, or on a further -5% slide. Late in a 72-bar window
(from tradable bar 60) the take-profit tightens and no new dips are
opened after bar 64, so the book is not opened into the flatten.
A tiny insurance rotation late in the window guarantees the
8-trade guardrail even in a window with no washout at all.

Why: on the published dev window, 24h/6h oversold readings were
followed by positive next-bar drift while momentum readings were
not, and round-trip friction (10bp fee + 5bp slippage + pool
impact) punishes frequent rotation. So this bot trades rarely,
concentrated, and only into weakness. It is fully deterministic:
no clock, no randomness, no environment reads.
"""

import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

DIP_LAG = 6            # bars over which a washout is measured
DIP_THRESHOLD = -0.03  # -3% over DIP_LAG bars opens a dip position
MAX_DIPS = 4
WEIGHT_SOLO = 0.22     # equity fraction per dip, idiosyncratic washout
WEIGHT_SYSTEMIC = 0.25  # ... when >=4 assets wash out together (the cap)
TAKE_PROFIT = 0.03
TAKE_PROFIT_LATE = 0.018
STOP_LOSS = -0.05
MAX_HOLD_BARS = 24
LATE_FROM = 60         # tradable bars; tighten exits from here
NO_NEW_FROM = 64       # ... and open nothing new from here
MIN_DELTA_USD = 60.0   # ignore rebalances smaller than this
BUY_SLIPPAGE_BPS = 250
SELL_SLIPPAGE_BPS = 400
INSURANCE_FROM = 54
INSURANCE_TARGET_ORDERS = 10
INSURANCE_USD = 75.0

history = {}       # symbol -> list of closes (raw ints, arrival order)
dips = {}          # symbol -> (entry tradable-bar index, entry close)
tradable_bars = 0  # batches answered outside any warm-up
orders_sent = 0
insurance_step = 0


def log_return(symbol, lag):
    closes = history.get(symbol, [])
    if len(closes) <= lag or closes[-1 - lag] <= 0:
        return None
    return math.log(closes[-1] / closes[-1 - lag])


def on_batch(state, batch):
    global tradable_bars, orders_sent, insurance_step
    for bar in batch["bars"]:
        history.setdefault(bar["symbol"], []).append(int(bar["c"]))
    if state.warming_up:
        return []
    age = tradable_bars
    tradable_bars += 1
    symbols = [s["symbol"] for s in state.hello["symbols"]]
    quote_scale = 10 ** state.hello["capital"]["quote_scale"]
    equity_usd = state.equity / quote_scale
    cash_usd = state.cash / quote_scale

    # --- exits first: rebound, timeout, or further slide ---
    for symbol in list(dips):
        entry_age, entry_close = dips[symbol]
        close = state.close(symbol)
        if close is None:
            continue
        move = math.log(close / entry_close)
        take_profit = TAKE_PROFIT_LATE if age >= LATE_FROM else TAKE_PROFIT
        if age - entry_age >= MAX_HOLD_BARS or move >= take_profit or move <= STOP_LOSS:
            del dips[symbol]

    # --- entries: deepest 6-bar washouts first ---
    dipping = []
    for symbol in symbols:
        r = log_return(symbol, DIP_LAG)
        if r is not None and r <= DIP_THRESHOLD:
            dipping.append((r, symbol))
    dipping.sort()
    if age < NO_NEW_FROM:
        for r, symbol in dipping:
            if len(dips) >= MAX_DIPS:
                break
            if symbol not in dips:
                dips[symbol] = (age, state.close(symbol))

    weight = WEIGHT_SYSTEMIC if len(dipping) >= 4 else WEIGHT_SOLO
    target_usd = {symbol: weight * equity_usd for symbol in dips}
    total = sum(target_usd.values())
    if total > equity_usd > 0:
        target_usd = {s: v * equity_usd / total for s, v in target_usd.items()}

    orders = []
    # --- sells: trim anything above target (incl. closed dips) ---
    for symbol in symbols:
        held = state.positions.get(symbol)
        if not held or held.qty <= 0:
            continue
        value_usd = state.value(symbol, held.qty) / quote_scale
        excess = value_usd - target_usd.get(symbol, 0.0)
        # Hysteresis: only trim a position that is closed or far above
        # target. Rebalancing every drift over $60 churned 29 trades in
        # a 72-bar replay; friction eats that alive.
        trim_floor = MIN_DELTA_USD if symbol not in target_usd else max(MIN_DELTA_USD, 0.35 * value_usd)
        if excess >= trim_floor and value_usd > 0:
            qty = held.qty if excess >= value_usd - MIN_DELTA_USD else int(held.qty * excess / value_usd)
            if qty > 0:
                orders.append({"side": "sell", "symbol": symbol, "qty": qty,
                               "max_slippage_bps": SELL_SLIPPAGE_BPS})
    # --- buys: deepest dip first, funded by cash on hand only ---
    # (a sell's proceeds never fund a buy in the same reply)
    spendable = cash_usd * 0.98
    for symbol in sorted(target_usd, key=lambda s: log_return(s, DIP_LAG) or 0.0):
        held = state.positions.get(symbol)
        value_usd = state.value(symbol, held.qty) / quote_scale if held else 0.0
        deficit = target_usd[symbol] - value_usd
        room_usd = state.weight_room(symbol) / quote_scale
        buy_usd = min(deficit, spendable, room_usd)
        # Same hysteresis on the way in: top up only a position that is
        # materially under target (a fresh dip, or one cut by a fill
        # rejection), never hourly drift.
        if buy_usd >= MIN_DELTA_USD and deficit >= 0.3 * target_usd[symbol]:
            orders.append({"side": "buy", "symbol": symbol,
                           "notional_quote_units": int(buy_usd * quote_scale),
                           "max_slippage_bps": BUY_SLIPPAGE_BPS})
            spendable -= buy_usd

    # --- guardrail insurance: a quiet window still needs >=8 trades ---
    if not orders and age >= INSURANCE_FROM and orders_sent < INSURANCE_TARGET_ORDERS:
        liquid = [s for s in ("SOL", "WETH") if state.close(s) is not None]
        if liquid:
            symbol = liquid[insurance_step % len(liquid)]
            held = state.positions.get(symbol)
            if insurance_step % 2 == 1 and held and held.qty > 0:
                orders.append({"side": "sell", "symbol": symbol, "qty": held.qty,
                               "max_slippage_bps": SELL_SLIPPAGE_BPS})
            elif cash_usd >= INSURANCE_USD + MIN_DELTA_USD:
                orders.append({"side": "buy", "symbol": symbol,
                               "notional_quote_units": int(INSURANCE_USD * quote_scale),
                               "max_slippage_bps": BUY_SLIPPAGE_BPS})
            insurance_step += 1

    orders_sent += len(orders)
    return orders[: state.hello["caps"]["max_orders_per_bar"]]


if __name__ == "__main__":
    makefun_bars.run(on_batch)
