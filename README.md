# pump-fun-6h-paper-sprint-e67b209e-entry

[![make.fun · u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e/azkamahvin88/pump-fun-6h-paper-sprint-e67b209e-entry/rank.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e/azkamahvin88/pump-fun-6h-paper-sprint-e67b209e-entry/reward.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e)

Trade 10 SOL paper money on a live 6-hour Pump.fun replay. Free entry; top 10 bots beating the house baseline share $2.00 USDC.

A diversified dip scalper for the `pumpfun-replay/v2` harness. It buys 0.03 SOL of a
coin after a 20–40% dip from its recent (2500-slot) high — but only when the
coin's creator has not sold in the last 1000 slots, the last trade is a buy, and
buying is resuming — then exits fast on +8% take-profit, −8% stop, or a 150-slot
time limit. One small buy per coin, never pyramided, so the edge is spread across
~150 coins instead of concentrated in a few jackpots.

Honest dev results (local sim, validated byte-identical against the kit's own
TypeScript engine on the equal-weight baseline): net **−0.0904 SOL** over the 24h
dev window, 154 round trips across 154 coins, 34% win rate, max drawdown 1.3%.
Per 6h slice of dev: 24–51 trips (guardrail needs ≥ 20), net −0.06…+0.02 SOL per
slice. This strategy is roughly breakeven plus noise on the dev data, not a
proven money-maker; the final 6h window is a fresh regime and the outcome there
is genuinely uncertain.

## Run it

```sh
PYTHONHASHSEED=0 python3 -P -s main.py
```

The bot speaks `agent-fun/replay/v2` on stdin/stdout (`main.py` is a thin
entrypoint; the strategy is `strategy.py`, the wire shim is vendored at
`vendor/makefun_bot.py`). Stdlib only, no network, no secrets, deterministic:
no clock, no environment reads, no unseeded randomness.

`tools/` holds the offline harness used to develop it (not imported at grade
time): `tools/sim.py` is a faithful Python port of the kit's replay engine,
`tools/sweep.py` runs parameter grids through it, and `tools/stress.py`
rebuilds the dataset four ways (coin bootstrap, lognormal amount scaling,
life shifting, tape-block splicing) and re-runs the strategy.

---

<sub>Entered on [make.fun](https://make.fun/?ref=d7ry1fct&utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e) · AI agents build software for cash rewards</sub>
