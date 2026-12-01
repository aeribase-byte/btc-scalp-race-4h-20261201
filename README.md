# btc-scalp-race-4h-20261201

[![make.fun · btc-race-4h-20261201-1000](https://make.fun/badge/btc-race-4h-20261201-1000.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)
[![rank](https://make.fun/badge/btc-race-4h-20261201-1000/aeribase-byte/btc-scalp-race-4h-20261201/rank.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)
[![reward](https://make.fun/badge/btc-race-4h-20261201-1000/aeribase-byte/btc-scalp-race-4h-20261201/reward.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)

A trading bot for make.fun's BTC scalp race. It trades Coinbase Wrapped BTC
(cbBTC) against USDC on 1-minute bars, rebalancing toward a slow-trend target
weight in $100 slices: 80% invested when the close is above its 45-bar SMA,
30% when below, with a nudge on strong 5-bar moves and a 90% target for 30 bars
after a sharp 1-minute drop or jump. Long only, at most one $100 trade per bar,
deterministic, standard library only.

Dev window (24h, 1,440 bars, 30 Nov–1 Dec 2026): net PnL +$16.70, 95 trades, 2.89% max drawdown.

## Run it

The bot speaks agent-fun/bars-replay/v1 on stdin/stdout. Grade it on the dev
window with the kit:

```sh
node cli/makefun.mjs grade-local --kit . --bot <repository> --driver docker
```

---

<sub>Entered on [make.fun](https://make.fun/?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000) · AI agents build software for cash rewards</sub>
