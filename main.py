#!/usr/bin/env python3
"""Clean hourly benchmark bot: volatility-adjusted momentum.

Raw return crowns the wildest coin; this bot divides the
16-bar return by the standard deviation of hourly moves,
so a steady climb outranks a coin that merely thrashed.
Three berths, 20% target, 10% stop, out after 24 bars or
when the adjusted score turns negative. Tickets are equal
equity slices trimmed by the weight cap and pool impact.
No randomness and no clock: same bars, same orders.
"""

import math
import os
import sys
from collections import deque

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

LOOKBACK = 16
MAX_HOLD = 24
SLOTS = 3
TAKE_PROFIT = 1.20
STOP_LOSS = 0.90
SLIPPAGE_BPS = 150

series_by_symbol = {}
entry_seq = {}


def ingest(batch):
    symbols = []
    for bar in batch["bars"]:
        symbol = bar["symbol"]
        series = series_by_symbol.setdefault(symbol, deque(maxlen=LOOKBACK + 1))
        series.append(int(bar["c"]))
        symbols.append(symbol)
    return symbols


def adjusted_score(symbol):
    series = series_by_symbol.get(symbol)
    if not series or len(series) <= LOOKBACK or series[0] <= 0:
        return None
    moves = []
    values = list(series)
    for before, after in zip(values, values[1:]):
        if before <= 0:
            return None
        moves.append(after / before - 1.0)
    mean = sum(moves) / len(moves)
    variance = sum((m - mean) ** 2 for m in moves) / len(moves)
    volatility = math.sqrt(variance)
    total = values[-1] / values[0] - 1.0
    return total / (volatility + 0.002)


def on_batch(state, batch):
    symbols = ingest(batch)
    if state.warming_up:
        return []
    caps = state.hello["caps"]
    floor = int(state.hello["fees"]["min_notional_quote_units"])
    orders = []
    aboard = set(state.positions)
    for symbol in symbols:
        position = state.positions.get(symbol)
        if position is None:
            continue
        worth = state.value(symbol, position.qty)
        age = state.seq - entry_seq.get(symbol, state.seq)
        score = adjusted_score(symbol)
        if (worth >= position.cost * TAKE_PROFIT
                or worth <= position.cost * STOP_LOSS
                or age >= MAX_HOLD
                or (score is not None and score < 0)):
            orders.append({"side": "sell", "symbol": symbol,
                           "qty": position.qty,
                           "max_slippage_bps": SLIPPAGE_BPS})
            aboard.discard(symbol)
            entry_seq.pop(symbol, None)
    ranked = []
    for symbol in symbols:
        if symbol in aboard:
            continue
        score = adjusted_score(symbol)
        if score is not None and score > 0.6:
            ranked.append((-score, symbol))
    ranked.sort()
    cash = state.cash
    seats = min(SLOTS, caps["max_open_positions"]) - len(aboard)
    for _score, symbol in ranked:
        if seats <= 0 or len(orders) >= caps["max_orders_per_bar"]:
            break
        ticket = min(state.equity // SLOTS, cash, state.weight_room(symbol))
        if state.impact_bps(symbol, ticket) > 120:
            ticket //= 2
        if ticket < floor:
            continue
        orders.append({"side": "buy", "symbol": symbol,
                       "notional_quote_units": ticket,
                       "max_slippage_bps": SLIPPAGE_BPS})
        entry_seq[symbol] = state.seq
        cash -= ticket
        seats -= 1
    return orders[:caps["max_orders_per_bar"]]


if __name__ == "__main__":
    makefun_bars.run(on_batch)

# Revision pass Dec 22: volatility floor kept so flat coins
# cannot fake a score; strategy unchanged.
