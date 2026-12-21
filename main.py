#!/usr/bin/env python3
"""Regime-gated cross-sectional momentum bot, agent-fun/bars-replay/v1.

Design for a 72-bar forward window with no warmup history, long-only,
max 2500 bps per position, 10 bps fee + 5 bps slippage + pool impact
per fill, orders filling at the next bar's open.  The prize rule is
beating an equal-weight buy-and-hold of all 7 symbols, so the bot is
built around the two ways to beat it: be near-fully invested in the
strongest symbols when the market trend is up, and be in cash when it
is down.  Everything between is sized by trend strength, not binary.

Exact rules (deterministic, pure stdlib, no network/random/clock):
  * Regime = median 18h return across all symbols (no risk before
    19 closes exist).  Risk turns ON when regime > +1.2% and OFF when regime
    < -0.4%; between those bounds the previous state holds, so the
    bot does not whipsaw on noise around zero.
  * While ON, gross exposure = clip(40 * regime, 0.30, 0.98): a +1.2%
    regime invests 48% of equity, +2.45% or more invests 98%.
  * Symbols rank by score = 0.35*ret6 + 0.40*ret12 + 0.25*ret24.
    The top 4 are held at equal weight capped at 24.5% of equity.
    A held symbol still ranked in the top 6 keeps its slot
    (hysteresis), so rank noise does not force round trips.
  * Decisions every 3 bars after 19 closes; a symbol trades only when
    |target - current| > 5% of equity (deadband vs 15+ bps costs).
  * Risk exits every bar: sell a position down 4.5% from average cost
    or 6.0% from its highest close since entry, then ban that symbol
    for 12 bars.  If the median 6h return falls below -3.5%, sell
    everything and turn risk OFF immediately (crash exit).
  * Guardrail insurance: at least 8 trades are required.  If fewer
    than 4 trades have filled by bar 48, buy the 4 strongest symbols
    at 3.5% of equity each as probes; if still under 8 trades at
    bar 60, sell probe positions (smallest first) until 8 is reached.
    In an active trend this never triggers; in a dead market it costs
    roughly 14% gross * ~30 bps round trip, about 4 USDC.
  * No new buys decided at bars 69-71 of the 72-bar window: they fill
    at the next open and would pay round-trip costs for <=2 bars.

Protocol: newline-delimited JSON on stdin (hello, batch..., done),
one reply per batch on stdout echoing seq.  Buys are sized by
notional_quote_units, sells by qty, integer decimal strings.
"""

import json
import math
import sys

REGIME_LOOKBACK = 18
ENTER_REGIME = 0.012
EXIT_REGIME = -0.004
EXPOSURE_SLOPE = 40.0
EXPOSURE_MIN = 0.30
EXPOSURE_MAX = 0.98
SCORE_WEIGHTS = ((6, 0.35), (12, 0.40), (24, 0.25))
TOP_N = 4
KEEP_RANK = 6
MAX_WEIGHT = 0.245
DECIDE_EVERY = 3
MIN_CLOSES = 19
DEADBAND = 0.05
STOP_LOSS = 0.045
TRAILING_STOP = 0.060
BAN_BARS = 12
CRASH_RET6 = -0.035
PROBE_BAR = 48
PROBE_WEIGHT = 0.035
PROBE_COUNT = 4
GUARANTEE_SELL_BAR = 60
MIN_TRADES = 8
LATE_NO_BUY_START = 69
WINDOW_BARS = 72
MAX_SLIPPAGE_BPS = 60
MIN_TRADE_USDC = 25.0


def median(values):
    ordered = sorted(values)
    n = len(ordered)
    if n == 0:
        return 0.0
    mid = n // 2
    if n % 2:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2.0


class Bot:
    def __init__(self):
        self.symbols = []
        self.price_scale = {}
        self.qty_scale = {}
        self.quote_scale = 6
        self.closes = {}
        self.warmup_bars = 0
        self.total_bars_seen = 0
        self.trading_bars_seen = 0
        self.risk_on = False
        self.peak_since_entry = {}
        self.banned_until = {}
        self.probe_symbols = set()
        self.trades_filled = 0
        self.order_counter = 0

    def on_hello(self, msg):
        self.quote_scale = int(msg["capital"]["quote_scale"])
        self.warmup_bars = int(msg.get("warmup_bars") or 0)
        for entry in msg["symbols"]:
            name = entry["symbol"]
            self.symbols.append(name)
            self.price_scale[name] = int(entry["price_scale"])
            self.qty_scale[name] = int(entry["qty_scale"])
            self.closes[name] = []

    def ret(self, symbol, lookback):
        closes = self.closes[symbol]
        if len(closes) <= lookback or closes[-1 - lookback] <= 0:
            return None
        return closes[-1] / closes[-1 - lookback] - 1.0

    def regime(self):
        # 18h only, never a shorter early substitute: a 12h median in
        # the first bars is one pump away from a false risk-on.
        values = [self.ret(s, REGIME_LOOKBACK) for s in self.symbols]
        values = [v for v in values if v is not None]
        return median(values) if len(values) == len(self.symbols) else 0.0

    def score(self, symbol):
        total = 0.0
        weight_sum = 0.0
        for lookback, weight in SCORE_WEIGHTS:
            value = self.ret(symbol, lookback)
            if value is not None:
                total += weight * value
                weight_sum += weight
        return total / weight_sum if weight_sum else 0.0

    def next_id(self, symbol):
        self.order_counter += 1
        return "o%d-%s" % (self.order_counter, symbol.lower())

    def buy_order(self, symbol, notional_usdc):
        units = int(notional_usdc * (10 ** self.quote_scale))
        return {
            "side": "buy",
            "client_id": self.next_id(symbol),
            "symbol": symbol,
            "notional_quote_units": str(units),
            "max_slippage_bps": MAX_SLIPPAGE_BPS,
        }

    def sell_order(self, symbol, qty_units):
        return {
            "side": "sell",
            "client_id": self.next_id(symbol),
            "symbol": symbol,
            "qty": str(int(qty_units)),
            "max_slippage_bps": MAX_SLIPPAGE_BPS,
        }

    def on_batch(self, msg):
        seq = int(msg["seq"])
        for bar in msg["bars"]:
            symbol = bar["symbol"]
            if symbol not in self.closes:
                continue
            close = int(bar["c"]) / (10 ** self.price_scale[symbol])
            if close > 0 and math.isfinite(close):
                self.closes[symbol].append(close)
        for fill in msg["fills"]:
            if fill["status"] == "filled":
                self.trades_filled += 1
        self.total_bars_seen += 1
        reply = {"type": "reply", "seq": seq, "orders": []}
        if self.total_bars_seen <= self.warmup_bars:
            return reply
        bar_index = self.trading_bars_seen
        self.trading_bars_seen += 1
        if bar_index == WINDOW_BARS - 1:
            # An order decided on the last bar can only fill after the
            # window ends; the harness flatten handles open positions.
            return reply

        account = msg["account"]
        unit = 10 ** self.quote_scale
        equity = int(account["equity_quote_units"]) / unit
        cash = int(account["cash_quote_units"]) / unit
        if equity <= 0:
            return reply
        positions = {}
        for pos in account["positions"]:
            qty_units = int(pos["qty"])
            if qty_units > 0:
                symbol = pos["symbol"]
                positions[symbol] = {
                    "qty_units": qty_units,
                    "qty": qty_units / (10 ** self.qty_scale[symbol]),
                    "cost": int(pos["cost_quote_units"]) / unit,
                }
        current_value = {}
        for symbol, pos in positions.items():
            closes = self.closes[symbol]
            current_value[symbol] = pos["qty"] * (closes[-1] if closes else 0.0)
        for symbol in list(self.peak_since_entry):
            if symbol not in positions:
                del self.peak_since_entry[symbol]
        for symbol in positions:
            closes = self.closes[symbol]
            if closes:
                prev = self.peak_since_entry.get(symbol, closes[-1])
                self.peak_since_entry[symbol] = max(prev, closes[-1])

        orders = []

        # Crash exit first: broad 6h collapse overrides everything.
        ret6_values = [self.ret(s, 6) for s in self.symbols]
        ret6_values = [v for v in ret6_values if v is not None]
        if positions and ret6_values and median(ret6_values) < CRASH_RET6:
            self.risk_on = False
            for symbol in sorted(positions):
                orders.append(self.sell_order(symbol,
                                              positions[symbol]["qty_units"]))
                self.banned_until[symbol] = bar_index + BAN_BARS
                self.peak_since_entry.pop(symbol, None)
            reply["orders"] = orders[:16]
            return reply

        # Per-position stops, checked every bar.
        stopped = []
        for symbol, pos in sorted(positions.items()):
            closes = self.closes[symbol]
            if not closes or pos["qty"] <= 0:
                continue
            price = closes[-1]
            avg_cost = pos["cost"] / pos["qty"]
            peak = self.peak_since_entry.get(symbol, price)
            if (avg_cost > 0 and price <= avg_cost * (1.0 - STOP_LOSS)) or \
                    (peak > 0 and price <= peak * (1.0 - TRAILING_STOP)):
                stopped.append(symbol)
        if stopped:
            for symbol in stopped:
                orders.append(self.sell_order(symbol,
                                              positions[symbol]["qty_units"]))
                self.banned_until[symbol] = bar_index + BAN_BARS
                self.peak_since_entry.pop(symbol, None)
            reply["orders"] = orders[:16]
            return reply

        # Guardrail probe buys in a market too quiet to trade.
        if bar_index == PROBE_BAR and self.trades_filled < PROBE_COUNT \
                and not positions:
            ranked = sorted(self.symbols,
                            key=lambda s: self.score(s), reverse=True)
            spendable = max(0.0, cash - 0.005 * equity)
            for symbol in ranked[:PROBE_COUNT]:
                notional = min(PROBE_WEIGHT * equity, spendable)
                if notional >= MIN_TRADE_USDC:
                    orders.append(self.buy_order(symbol, notional))
                    self.probe_symbols.add(symbol)
                    spendable -= notional
            reply["orders"] = orders[:16]
            return reply

        # Guardrail top-up sells: reach MIN_TRADES before the window ends.
        if bar_index == GUARANTEE_SELL_BAR and self.trades_filled < MIN_TRADES \
                and positions and not self.risk_on:
            needed = MIN_TRADES - self.trades_filled
            by_size = sorted(positions, key=lambda s: current_value[s])
            for symbol in by_size[:needed]:
                orders.append(self.sell_order(symbol,
                                              positions[symbol]["qty_units"]))
                self.probe_symbols.discard(symbol)
            if orders:
                reply["orders"] = orders[:16]
                return reply

        if bar_index % DECIDE_EVERY != 0:
            return reply
        if any(len(self.closes[s]) < MIN_CLOSES for s in self.symbols):
            return reply

        regime = self.regime()
        if not self.risk_on and regime > ENTER_REGIME:
            self.risk_on = True
        elif self.risk_on and regime < EXIT_REGIME:
            self.risk_on = False

        targets = {}
        if self.risk_on:
            gross = max(EXPOSURE_MIN, min(EXPOSURE_MAX,
                                          EXPOSURE_SLOPE * regime))
            ranked = sorted(
                (s for s in self.symbols
                 if bar_index >= self.banned_until.get(s, -1)),
                key=lambda s: self.score(s), reverse=True)
            selected = ranked[:TOP_N]
            for symbol in positions:
                if symbol in ranked[:KEEP_RANK] and symbol not in selected:
                    selected.append(symbol)
            if selected:
                weight = min(MAX_WEIGHT, gross / len(selected))
                targets = {s: weight for s in selected}

        # Sells first; buys use only cash already on hand.
        for symbol in sorted(positions):
            target_value = targets.get(symbol, 0.0) * equity
            excess = current_value[symbol] - target_value
            if excess > DEADBAND * equity and excess >= MIN_TRADE_USDC:
                pos = positions[symbol]
                frac = min(1.0, excess / current_value[symbol]) \
                    if current_value[symbol] > 0 else 1.0
                # Near-full exits sell the whole quantity: leaving a
                # dust remainder only earns a below-min-notional
                # rejection when the harness flattens at the end.
                if frac > 0.98:
                    frac = 1.0
                qty_units = int(pos["qty_units"] * frac)
                if qty_units > 0:
                    orders.append(self.sell_order(symbol, qty_units))

        if not (LATE_NO_BUY_START <= bar_index < WINDOW_BARS):
            spendable = max(0.0, cash - 0.005 * equity)
            for symbol in sorted(targets, key=lambda s: -self.score(s)):
                deficit = targets[symbol] * equity \
                    - current_value.get(symbol, 0.0)
                if deficit <= DEADBAND * equity or deficit < MIN_TRADE_USDC:
                    continue
                notional = min(deficit, spendable)
                if notional < MIN_TRADE_USDC:
                    continue
                orders.append(self.buy_order(symbol, notional))
                spendable -= notional

        reply["orders"] = orders[:16]
        return reply


def main():
    bot = Bot()
    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        kind = msg.get("type")
        if kind == "hello":
            bot.on_hello(msg)
        elif kind == "batch":
            reply = bot.on_batch(msg)
            out.write(json.dumps(reply, separators=(",", ":")) + "\n")
            out.flush()
        elif kind == "done":
            break


if __name__ == "__main__":
    main()
