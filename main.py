"""cbBTC scalp bot: slow-trend target-weight rebalancing in small slices.

Idea (from backtesting the kit's 24h dev window): 1-minute cbBTC prices
are too noisy and round-trip costs too high (~16 bps on a $100 slice)
for frequent scalping to pay, and hard stops sell local bottoms. What
does pay is staying invested through the slow drift, in a weight set by
a 60-bar moving average, plus buying sharp one-minute drops and jumps,
which revert / run on for about an hour. So the bot:

  * targets 80% of equity in cbBTC when the close is above its 60-bar
    simple moving average, 30% when below it (never 0%: the average
    flips often in flat markets and flipping to cash each time costs
    more than the down-drift it avoids);
  * nudges the target by 10 points on a strong 5-bar move;
  * raises the target to 90% for 30 bars after a sharp 1-minute drop
    (<= -12 bps, a sell-off that tends to revert) or a sharp jump
    (>= +15 bps, a move that tends to run on);
  * moves toward the target in $100 slices, at most one trade a bar,
    which keeps price impact tiny (about 1.6 bps a side on this pool)
    and banks the trade count the race requires;
  * after 30 trades it goes quiet and only trades on a large target
    gap or a fresh sharp-move signal, so a long window is not bled
    dry by churn; in a 240-bar race window that budget is reached
    near the end, so the count is already banked.

All arithmetic is integer (prices, bps, micro-USDC), there is no
clock, no network and no randomness, so two runs on the same bars
produce the same orders.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

SYMBOL = "CBBTC"

# --- strategy constants (all in basis points unless noted) ---
SLOW_BARS = 60            # moving-average window for the slow trend
TARGET_UP_BPS = 8000      # target weight when close is above the average
TARGET_DOWN_BPS = 3000    # target weight when close is below the average
TARGET_SPIKE_BPS = 9000   # target while a sharp-move timer is running
FAST_BARS = 5             # window for the fast nudge
FAST_MOVE_BPS = 10        # 5-bar move that triggers the nudge
FAST_NUDGE_BPS = 1000     # size of the nudge, in weight bps
DROP_BPS = -12            # 1-bar drop that starts the dip timer
JUMP_BPS = 15             # 1-bar jump that starts the jump timer
SPIKE_BARS = 30           # how long a sharp-move timer lasts
SLICE_USDT = 100_000_000  # $100 per trade, the minimum notional
ACT_GAP_BPS = 500         # trade when the weight gap exceeds this
SLOW_GAP_BPS = 3000       # in quiet mode, only trade on a gap this big
TRADE_BUDGET = 30
MAX_SLIPPAGE_BPS = 100    # 1% past the latest close; fills move ~6 bps


def div_trunc(a, b):
    """Integer division truncated toward zero (deterministic for negatives)."""
    q = abs(a) // abs(b)
    return -q if (a < 0) != (b < 0) else q


class Bot:
    def __init__(self):
        self.closes = []        # closes seen so far, oldest first (price ints)
        self.trades_sent = 0    # orders returned so far (drives quiet mode)
        self.dip_timer = 0      # bars left on the post-drop target raise
        self.jump_timer = 0     # bars left on the post-jump target raise

    def target_bps(self, close):
        """Target weight in bps for this bar's close."""
        n = min(len(self.closes), SLOW_BARS)
        avg = sum(self.closes[-n:]) // n
        target = TARGET_UP_BPS if close > avg else TARGET_DOWN_BPS
        if self.trades_sent < TRADE_BUDGET and len(self.closes) > FAST_BARS:
            prev = self.closes[-1 - FAST_BARS]
            move = div_trunc((close - prev) * 10000, prev)
            if move > FAST_MOVE_BPS:
                target += FAST_NUDGE_BPS
            elif move < -FAST_MOVE_BPS:
                target -= FAST_NUDGE_BPS
        if self.dip_timer > 0 or self.jump_timer > 0:
            target = max(target, TARGET_SPIKE_BPS)
        return max(0, min(10000, target))

    def on_batch(self, state, batch):
        bar = None
        for b in batch["bars"]:
            if b["symbol"] == SYMBOL:
                bar = b
        if bar is None or state.warming_up:
            return []
        close = int(bar["c"])
        if len(self.closes) >= 1:
            prev = self.closes[-1]
            move1 = div_trunc((close - prev) * 10000, prev)
            if move1 <= DROP_BPS:
                self.dip_timer = SPIKE_BARS
            if move1 >= JUMP_BPS:
                self.jump_timer = SPIKE_BARS
        self.closes.append(close)
        if self.dip_timer > 0:
            self.dip_timer -= 1
        if self.jump_timer > 0:
            self.jump_timer -= 1

        held = state.positions.get(SYMBOL)
        held_qty = held.qty if held is not None else 0
        held_value = state.value(SYMBOL, held_qty) if held_qty else 0
        equity = state.equity if state.equity > 0 else 1
        current_bps = held_value * 10000 // equity
        target = self.target_bps(close)
        gap = target - current_bps

        quiet = self.trades_sent >= TRADE_BUDGET
        spike_active = self.dip_timer > 0 or self.jump_timer > 0
        if quiet:
            # Quiet mode: only a large gap, or a fresh sharp move while
            # still under the spike target, earns a trade.
            if spike_active and current_bps < TARGET_SPIKE_BPS:
                return self._buy_slice(state, close)
            if gap > SLOW_GAP_BPS:
                return self._buy_slice(state, close)
            if -gap > SLOW_GAP_BPS:
                return self._sell_slice(state, close, held_qty, held_value)
            return []
        if gap > ACT_GAP_BPS:
            return self._buy_slice(state, close)
        if -gap > ACT_GAP_BPS:
            return self._sell_slice(state, close, held_qty, held_value)
        return []

    def _buy_slice(self, state, close):
        """One $100 buy, or nothing when the caps forbid it."""
        if state.cash < SLICE_USDT:
            return []
        held = state.positions.get(SYMBOL)
        held_qty = held.qty if held is not None else 0
        held_value = state.value(SYMBOL, held_qty) if held_qty else 0
        room = state.equity - held_value
        if room < SLICE_USDT:
            return []
        self.trades_sent += 1
        return [{"side": "buy", "symbol": SYMBOL,
                 "notional_quote_units": SLICE_USDT,
                 "max_slippage_bps": MAX_SLIPPAGE_BPS}]

    def _sell_slice(self, state, close, held_qty, held_value):
        """Sell $100 worth, or the whole position when that is smaller."""
        if held_qty <= 0:
            return []
        if held_value <= SLICE_USDT:
            qty = held_qty  # emptying the position: no minimum applies
        else:
            # Ceiling division so the slice is worth at least $100 at
            # the latest close, capped at what is held.
            spec = state.symbols[SYMBOL]
            scale = 10 ** (spec["qty_scale"] + spec["price_scale"])
            quote = 10 ** state.hello["capital"]["quote_scale"]
            qty = (SLICE_USDT * scale + close * quote - 1) // (close * quote)
            qty = min(qty, held_qty)
            if state.value(SYMBOL, qty) < SLICE_USDT:
                qty = held_qty
        if qty <= 0:
            return []
        self.trades_sent += 1
        return [{"side": "sell", "symbol": SYMBOL, "qty": qty,
                 "max_slippage_bps": MAX_SLIPPAGE_BPS}]


def main():
    bot = Bot()
    makefun_bars.run(bot.on_batch)


if __name__ == "__main__":
    main()
