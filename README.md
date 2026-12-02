# BTC Scalp Race on 1-Minute Bars

[![make.fun](https://make.fun/badge/btc-race-4h-20261201-1000.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000)
[![rank](https://make.fun/badge/btc-race-4h-20261201-1000/Luecria/btc-race-4h-20261201-1000/rank.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000)
[![reward](https://make.fun/badge/btc-race-4h-20261201-1000/Luecria/btc-race-4h-20261201-1000/reward.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000)

## Strategy

The bot uses the 60-bar close-to-close return to enter a core cbBTC position and maintains RSI(14) Wilder history for the scalp signal. The core targets 80% of current equity, exits at its take-profit, stop-loss, or trailing-stop thresholds, and gives priority to core entries. The order loop uses the vendored `makefun_bars` SDK shim and replies once to every batch.

The requested scalp allocation is $60, while the competition requires each buy to be at least $100. The bot therefore does not submit scalp entries that would be rejected as below the minimum. Its scalp sleeve retains the $6 cumulative-loss cutoff, $60 slice, RSI(14) <= 50 entry condition, 30 bps take profit, 15 bps stop loss, and 10-bar maximum age.

## Exact parameters

- Warm-up: no trading during the first 61 observed bars; retain up to 61 closes.
- Core entry: 60-bar return >= +0.90%; target size 80% of equity.
- Core exits: +2.00% take profit, -0.80% stop loss, or a 1.00% trailing stop from the highest close since entry.
- Scalp entry: RSI(14) Wilder <= 50, with a $60 slice and no open scalp position; disabled by the $100 minimum-buy rule.
- Scalp exits: +0.30% take profit, -0.15% stop loss, or age >= 10 bars.
- Scalp sleeve: stops entering after cumulative realized scalp losses reach $6.00.
- Execution: 4 bps fee per fill, 2 bps modeled slippage, constant-product price impact, $100 minimum buy, and max slippage 200 bps on every order; buys are sized to available cash and the protocol's weight cap.
- Money and indicator calculations use integers; no wall clock, network, or randomness is used.

## How to verify

From the competition kit directory, run `node cli/makefun.mjs grade-local --kit . --bot /path/to/this/entry --driver docker` to check protocol behavior and measure the dev window. The bot uses Python 3.13 and only the standard library plus `vendor/makefun_bars.py`.

## Measured results

Measured on the dev window: TBD (filled in after grade-local)
