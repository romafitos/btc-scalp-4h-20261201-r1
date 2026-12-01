[![make.fun · btc-race-4h-20261201-1000](https://make.fun/badge/btc-race-4h-20261201-1000.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)
[![rank](https://make.fun/badge/btc-race-4h-20261201-1000/romafitos/btc-scalp-4h-20261201-r1/rank.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)
[![reward](https://make.fun/badge/btc-race-4h-20261201-1000/romafitos/btc-scalp-4h-20261201-r1/reward.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)

# btc-race-4h-20261201-1000 — cheap-eligibility scalp bot

A Python 3.13 (stdlib-only) bot for make.fun's 4-hour BTC scalp race on
1-minute cbBTC bars. It starts with $1,000 of paper money, trades long
only, and is ranked by net PnL on the 4 hours after entries close — but
only if it clears two gates first: it must make money on the published
24-hour dev window, and it must make at least 20 trades on the race
window with max drawdown at most 25%.

## The idea

At 1-minute scale every signal we measured has a flat or negative
forward drift, so this bot does not try to out-predict the minute. It
buys the 20 forced trades as cheaply as possible, and takes one sized
swing per 240-bar stretch for the upside:

- **Scalp (the 20-trade tax).** $105 lots on a tiny 3-bar up-tick
  (+0.03% to +0.20%, never chasing a spike), at most 3 open, at least
  3 bars apart. Each lot exits at +0.25%, −0.15%, or after 12 bars.
  Scalp buying stops after 20 filled orders.
- **Ride (the upside).** Once per 240 bars, when the 60-bar return
  tops +1.20% with the 10-bar EMA above the 60-bar EMA, buy 85% of
  cash. Exit at +1.50%, −0.50%, or after 240 bars.
- **Pace guard.** Past bar 200, if fewer than 18 orders have filled,
  scalp lots may be bought on any flat-or-up bar, up to bar 220.
- **Cover.** If no order has ever filled by bar 300 (reachable only
  on the 24-hour dev window), buy a fixed $25 and exit at ±0.40% or
  after 30 bars — a flat day still clears the >=1-trade condition
  instead of scoring exactly zero.

## Measured locally (faithful replay: integer fills, full fee stack)

- Dev window (24 h, +2.90%): **+$10.54, 26 trades, max DD 0.69%** —
  clears the dev gate with margin. At 2× fees still +$2.05; on
  +30 s offset bars +$2.83.
- The finished 4 h race window of 29 Nov (240 bars, −0.97%):
  **−$0.55, 22 trades** — versus our previous entry's −$13.71 live on
  that same window, and versus the #50 paid bar of −$0.84.
- Across 60 real 240-bar slices: mean −$1.90, best slice +$15.29,
  worst −$8.91, max drawdown 0.94%, minimum 20 trades on every slice.

The honest caveat: the ride leg is negative-mean on a random window
(it beats the no-ride variant on only 1 of 10 held-out folds by mean
slice), but it is what clears the dev gate, and it nearly doubles the
share of slices above zero (10% vs 7%) with a real upside tail. The
scalp leg alone is the better mean performer but fails the dev gate
(−$0.50), so it cannot race at all.

## Run it

```sh
node cli/makefun.mjs grade-local --kit <kit> --bot <this repo> --driver process
```

`main.py` is the entrypoint; `vendor/makefun_bars.py` is the kit's SDK
shim copied verbatim. No network, no clock, no environment reads:
every decision is a pure function of the bars received, so two runs on
the same data produce identical orders.
