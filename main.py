"""cbBTC minute-bar scalper: ride the slow drift, buy the sharp moves.

The bot holds a target weight in Coinbase Wrapped BTC and walks toward it
in $100 slices, at most one trade a bar. The target comes from the slow
trend: 80% invested while the close sits above its 45-bar average, 30%
while it sits below, nudged 10 points by a strong 5-bar move, and lifted
to 90% for half an hour after a sharp one-minute drop (a sell-off that
tends to snap back) or jump (a move that tends to keep running). Staying
partly invested through flat stretches matters: the average flips often
when nothing is trending, and flipping to cash each time costs more than
the down-drift it avoids. After thirty trades the bot goes quiet and only
answers big gaps or fresh sharp moves, so a long window is not bled dry
by churn; in a four-hour race that budget is spent near the end, so the
trade count is already banked. Checked on the race's own 24-hour dev
window (30 Nov-1 Dec 2026): net +$16.70, 95 trades, 2.89% maximum
drawdown, no rejected orders, and two runs give identical orders.

Every number is an integer (prices, basis points, micro-USDC). No clock,
no network, no randomness: the same bars always give the same orders.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

SYMBOL = "CBBTC"

# --- tuning (basis points unless noted) ---
SMA_BARS = 45              # slow-trend average window
WEIGHT_ABOVE = 8000        # target weight while close is above the average
WEIGHT_BELOW = 3000        # target weight while close is below the average
WEIGHT_SPIKE = 9000        # target while a sharp-move timer is running
NUDGE_BARS = 5             # window for the fast nudge
NUDGE_MOVE = 10            # 5-bar move (bps) that triggers the nudge
NUDGE_SIZE = 1000          # size of the nudge, in weight bps
DIP_MOVE = -12             # 1-bar drop (bps) that starts the dip timer
JUMP_MOVE = 15             # 1-bar jump (bps) that starts the jump timer
SPIKE_BARS = 30            # how long a sharp-move timer lasts
SLICE = 100_000_000        # $100 per trade, the minimum notional
ACT_GAP = 500              # trade when the weight gap exceeds this
QUIET_GAP = 3000           # in quiet mode, only a gap this big trades
TRADE_BUDGET = 30          # trades before quiet mode
MAX_SLIP = 100             # 1% past the latest close; fills move ~6 bps


def _trunc_div(a, b):
    """Integer division truncated toward zero (deterministic for negatives)."""
    q = abs(a) // abs(b)
    return -q if (a < 0) != (b < 0) else q


class Scalper:
    """One bot instance: closes seen, trades sent, sharp-move timers."""

    def __init__(self):
        self.history = []      # closes seen so far, oldest first
        self.sent = 0          # orders returned so far (drives quiet mode)
        self.dip_left = 0      # bars left on the post-drop target raise
        self.jump_left = 0     # bars left on the post-jump target raise

    def _target(self, close):
        """Target weight in bps for this bar's close."""
        n = min(len(self.history), SMA_BARS)
        avg = sum(self.history[-n:]) // n
        weight = WEIGHT_ABOVE if close > avg else WEIGHT_BELOW
        if self.sent < TRADE_BUDGET and len(self.history) > NUDGE_BARS:
            earlier = self.history[-1 - NUDGE_BARS]
            move = _trunc_div((close - earlier) * 10000, earlier)
            if move > NUDGE_MOVE:
                weight += NUDGE_SIZE
            elif move < -NUDGE_MOVE:
                weight -= NUDGE_SIZE
        if self.dip_left > 0 or self.jump_left > 0:
            weight = max(weight, WEIGHT_SPIKE)
        return max(0, min(10000, weight))

    def _note_move(self, close):
        """Arm the sharp-move timers from the one-bar move just seen."""
        if not self.history:
            return
        prev = self.history[-1]
        move = _trunc_div((close - prev) * 10000, prev)
        if move <= DIP_MOVE:
            self.dip_left = SPIKE_BARS
        if move >= JUMP_MOVE:
            self.jump_left = SPIKE_BARS

    def _tick_timers(self):
        if self.dip_left > 0:
            self.dip_left -= 1
        if self.jump_left > 0:
            self.jump_left -= 1

    def on_batch(self, state, batch):
        bar = None
        for b in batch["bars"]:
            if b["symbol"] == SYMBOL:
                bar = b
        if bar is None or state.warming_up:
            return []
        close = int(bar["c"])
        self._note_move(close)
        self.history.append(close)
        self._tick_timers()

        held = state.positions.get(SYMBOL)
        held_qty = held.qty if held is not None else 0
        held_value = state.value(SYMBOL, held_qty) if held_qty else 0
        equity = state.equity if state.equity > 0 else 1
        current = held_value * 10000 // equity
        weight = self._target(close)
        gap = weight - current

        if self.sent >= TRADE_BUDGET:
            # Quiet mode: a trade needs a large gap, or a fresh sharp
            # move while the bot is still under the spike target.
            if (self.dip_left > 0 or self.jump_left > 0) and current < WEIGHT_SPIKE:
                return self._buy(state, held_value)
            if gap > QUIET_GAP:
                return self._buy(state, held_value)
            if -gap > QUIET_GAP:
                return self._sell(state, held_qty, held_value, close)
            return []
        if gap > ACT_GAP:
            return self._buy(state, held_value)
        if -gap > ACT_GAP:
            return self._sell(state, held_qty, held_value, close)
        return []

    def _buy(self, state, held_value):
        """One $100 buy, or nothing when the caps forbid it."""
        if state.cash < SLICE:
            return []
        if state.equity - held_value < SLICE:
            return []
        self.sent += 1
        return [{"side": "buy", "symbol": SYMBOL,
                 "notional_quote_units": SLICE,
                 "max_slippage_bps": MAX_SLIP}]

    def _sell(self, state, held_qty, held_value, close):
        """Sell $100 worth, or the whole position when that is smaller."""
        if held_qty <= 0:
            return []
        if held_value <= SLICE:
            qty = held_qty  # emptying the position: no minimum applies
        else:
            # Ceiling division so the slice is worth at least $100 at
            # the latest close, capped at what is held.
            spec = state.symbols[SYMBOL]
            scale = 10 ** (spec["qty_scale"] + spec["price_scale"])
            quote = 10 ** state.hello["capital"]["quote_scale"]
            qty = (SLICE * scale + close * quote - 1) // (close * quote)
            qty = min(qty, held_qty)
            if state.value(SYMBOL, qty) < SLICE:
                qty = held_qty
        if qty <= 0:
            return []
        self.sent += 1
        return [{"side": "sell", "symbol": SYMBOL, "qty": qty,
                 "max_slippage_bps": MAX_SLIP}]


def main():
    makefun_bars.run(Scalper().on_batch)


if __name__ == "__main__":
    main()
