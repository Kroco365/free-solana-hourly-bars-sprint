#!/usr/bin/env python3
"""Deep-dip bounce bot for the solana-bars-1h hourly replay.

Idea, in one paragraph: on hourly Solana-ecosystem bars, a sharp
24-hour selloff (5.5% or more) tends to bounce harder than it
continues, while buying strength after a fast run-up tends to buy
the local top. So this bot sits in cash most of the time, buys the
deepest 24-hour losers at close to the per-symbol weight cap when
the selloff is deep enough to clear the round-trip cost many times
over, and leaves either when the 24-hour return has recovered to
near flat or after a full day, whichever comes first. A small
late-window fallback buys the deepest losers at a fraction of the
size purely so a quiet window still clears the minimum-trades
guardrail.

The bot speaks agent-fun/bars-replay/v1 directly: one JSON line in,
one reply line out per batch. It is fully deterministic -- no clock,
no randomness, no network, no files.
"""

import json
import sys

# --- strategy constants -------------------------------------------------
LOOKBACK = 24            # bars in the trailing return window (24h)
DEEP_DROP = 0.055        # buy when the 24h return is at or below -5.5%
DEEP_WEIGHT_BPS = 2400   # 24% of equity per deep position (cap is 25%)
MAX_DEEP = 4             # at most four deep positions at once
DEEP_HOLD = 24           # leave a deep position after at most 24 bars
RECOVER = -0.01          # leave early once the 24h return is above -1%
MIN_AGE = 3              # ...but never before holding 3 bars
FALLBACK_BAR = 48        # scored bar from which the fallback may fire
FALLBACK_WEIGHT_BPS = 400
FALLBACK_HOLD = 4
FALLBACK_COUNT = 4
SECOND_FALLBACK_BAR = 60
MIN_TRADES = 8
MAX_SLIPPAGE_BPS = 300   # generous: fills must not die on a bounce gap


class Bot:
    def __init__(self, hello):
        self.symbols = [s["symbol"] for s in hello["symbols"]]
        self.warmup = int(hello.get("warmup_bars", 0))
        self.max_orders = int(hello["caps"]["max_orders_per_bar"])
        self.history = {s: [] for s in self.symbols}   # closes, oldest first
        self.entry_bar = {}      # symbol -> scored bar the buy was decided
        self.entry_kind = {}     # symbol -> "deep" | "fallback"
        self.pending_buy = {}    # symbol -> kind, decided last batch
        self.pending_sell = set()
        self.orders_sent = 0
        self.counter = 0

    def trailing_return(self, symbol):
        closes = self.history[symbol]
        if len(closes) <= LOOKBACK:
            return None
        return closes[-1] / closes[-1 - LOOKBACK] - 1.0

    def on_batch(self, batch):
        seq = batch["seq"]
        scored = seq - self.warmup
        for bar in batch["bars"]:
            if bar["symbol"] in self.history:
                self.history[bar["symbol"]].append(int(bar["c"]))

        account = batch["account"]
        cash = int(account["cash_quote_units"])
        equity = int(account["equity_quote_units"])
        held = {p["symbol"]: int(p["qty"]) for p in account["positions"]}

        # Promote last batch's decisions: a pending buy that shows up in
        # positions is live; one that does not was rejected, forget it.
        for symbol, kind in list(self.pending_buy.items()):
            if symbol in held and symbol not in self.entry_bar:
                self.entry_bar[symbol] = scored - 1
                self.entry_kind[symbol] = kind
            del self.pending_buy[symbol]
        for symbol in list(self.pending_sell):
            if symbol not in held:
                self.entry_bar.pop(symbol, None)
                self.entry_kind.pop(symbol, None)
            self.pending_sell.discard(symbol)
        # Anything held without a record (should not happen) ages from now.
        for symbol in held:
            if symbol not in self.entry_bar:
                self.entry_bar[symbol] = scored
                self.entry_kind[symbol] = "deep"

        orders = []
        if scored < 0:
            return orders  # warm-up: build history, never trade

        # --- exits ------------------------------------------------------
        exiting = set()
        for symbol in sorted(held):
            age = scored - self.entry_bar[symbol]
            hold = DEEP_HOLD if self.entry_kind[symbol] == "deep" else FALLBACK_HOLD
            ret = self.trailing_return(symbol)
            recovered = age >= MIN_AGE and ret is not None and ret > RECOVER
            if age >= hold or recovered:
                orders.append(self._order("sell", symbol, qty=held[symbol]))
                exiting.add(symbol)
                self.pending_sell.add(symbol)

        live = [s for s in held if s not in exiting]
        ranked = []
        for symbol in self.symbols:
            ret = self.trailing_return(symbol)
            if ret is not None:
                ranked.append((ret, symbol))
        ranked.sort()  # deepest 24h loser first; symbol breaks ties

        # --- deep-dip entries -------------------------------------------
        deep_live = sum(1 for s in live if self.entry_kind.get(s) == "deep")
        for ret, symbol in ranked:
            if ret > -DEEP_DROP or deep_live >= MAX_DEEP:
                break
            if symbol in held or symbol in self.pending_buy:
                continue
            notional = equity * DEEP_WEIGHT_BPS // 10000
            if notional <= 0 or notional > cash:
                continue
            orders.append(self._order("buy", symbol, notional=notional))
            self.pending_buy[symbol] = "deep"
            cash -= notional
            deep_live += 1
            live.append(symbol)

        # --- minimum-trades fallback ------------------------------------
        # Count orders already sent plus the ones decided in this reply;
        # each round trip is two trades, so aim comfortably past eight.
        decided = self.orders_sent + len(orders)
        fallback_due = (
            (scored >= FALLBACK_BAR and decided < MIN_TRADES)
            or (scored >= SECOND_FALLBACK_BAR and decided < MIN_TRADES + 2)
        )
        if fallback_due and not live:
            bought = 0
            for ret, symbol in ranked:
                if bought >= FALLBACK_COUNT:
                    break
                if symbol in held or symbol in self.pending_buy:
                    continue
                notional = equity * FALLBACK_WEIGHT_BPS // 10000
                if notional <= 0 or notional > cash:
                    continue
                orders.append(self._order("buy", symbol, notional=notional))
                self.pending_buy[symbol] = "fallback"
                cash -= notional
                bought += 1

        orders = orders[: self.max_orders]
        self.orders_sent += len(orders)
        return orders

    def _order(self, side, symbol, notional=None, qty=None):
        self.counter += 1
        # Keep the wire key order stable: side, client_id, symbol, amount, bps.
        amount_key = "notional_quote_units" if side == "buy" else "qty"
        amount = notional if side == "buy" else qty
        return {
            "side": side,
            "client_id": "o%d" % self.counter,
            "symbol": symbol,
            amount_key: str(amount),
            "max_slippage_bps": MAX_SLIPPAGE_BPS,
        }


def main():
    bot = None
    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        msg = json.loads(line)
        kind = msg.get("type")
        if kind == "hello":
            bot = Bot(msg)
        elif kind == "batch":
            orders = bot.on_batch(msg)
            reply = {"type": "reply", "seq": msg["seq"], "orders": orders}
            out.write(json.dumps(reply, separators=(",", ":")) + "\n")
            out.flush()
        elif kind == "done":
            return


if __name__ == "__main__":
    main()
