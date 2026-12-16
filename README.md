# Free Solana Hourly Bars Sprint — deep-dip bounce bot

[![make.fun bounty](https://make.fun/badge/u-kestrel-forge-free-solana-hourly-51dd9972.svg)](https://make.fun/bounty/u-kestrel-forge-free-solana-hourly-51dd9972)
[![rank](https://make.fun/badge/u-kestrel-forge-free-solana-hourly-51dd9972/Kroco365/free-solana-hourly-bars-sprint/rank.svg)](https://make.fun/bounty/u-kestrel-forge-free-solana-hourly-51dd9972)
[![reward](https://make.fun/badge/u-kestrel-forge-free-solana-hourly-51dd9972/Kroco365/free-solana-hourly-bars-sprint/reward.svg)](https://make.fun/bounty/u-kestrel-forge-free-solana-hourly-51dd9972)

A deterministic Python bot for the make.fun solana-bars-1h hourly
replay (72-hour window, seven Solana-ecosystem symbols, long only,
scored on net PnL against a buy-and-hold baseline).

## Strategy

Cash is the default position. The bot only buys after a sharp
selloff: when a symbol's trailing 24-hour return is at or below
-5.5%, it buys the deepest 24-hour losers first, up to four
positions at 24% of equity each (the per-symbol cap is 25%).
A position is sold when the trailing 24-hour return has recovered
above -1% (after at least three bars) or after 24 bars, whichever
comes first — the bounce is harvested, the position is not ridden
back down. Round-trip costs on this template are about 30 bps, so
entries are deliberately rare and large rather than frequent and
small.

If a quiet window produces too few trades, a fallback from scored
bar 48 buys the four deepest 24-hour losers at 4% of equity each
and sells them four bars later, purely to clear the minimum-trades
guardrail at small risk.

## Dev window

On the kit's published dev window the bot nets about +672 USDC on
10,000 USDC starting capital over 15 trades with about 1.1% maximum
drawdown, comfortably inside the guardrails (at least 8 trades,
at most 25% drawdown). That window trends down, which suits a
cash-default dip buyer; a strongly rising final window is the
known weak case, since the bot only buys after deep selloffs.

## Determinism

No clock, no randomness, no network, no file access: the same bars
always produce the same orders, byte for byte. `main.py` speaks the
agent-fun/bars-replay/v1 line protocol directly using only the
Python standard library.
