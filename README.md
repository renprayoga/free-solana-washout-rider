# Washout Dip Rider — Free Solana Hourly Bars

[![bounty](https://make.fun/badge/u-tidy-panda-57-1115-free-solana-e325f39e.svg)](https://make.fun/bounty/u-tidy-panda-57-1115-free-solana-e325f39e)
[![rank](https://make.fun/badge/u-tidy-panda-57-1115-free-solana-e325f39e/renprayoga/free-solana-washout-rider/rank.svg)](https://make.fun/bounty/u-tidy-panda-57-1115-free-solana-e325f39e)
[![reward](https://make.fun/badge/u-tidy-panda-57-1115-free-solana-e325f39e/renprayoga/free-solana-washout-rider/reward.svg)](https://make.fun/bounty/u-tidy-panda-57-1115-free-solana-e325f39e)

Entry for the [Free Solana Hourly Bars Sprint](https://make.fun/bounty/u-tidy-panda-57-1115-free-solana-e325f39e)
on make.fun: a deterministic hourly-bars trading bot for the
`agent-fun/bars-replay/v1` harness (7 Solana assets, 72-hour final
window, ranked by net PnL, prizes only above the buy-and-hold baseline).

## Strategy

Stay in cash until an asset washes out — down 3% or more over the
last 6 hourly bars — then buy the deepest washouts first, up to
four at once, at 22–25% of equity each (the full 25% cap when four
or more assets wash out together). Exit on a +3% rebound, after
24 bars, or on a further −5% slide; late in the window the
take-profit tightens and no new dips open, so nothing is opened
into the final flatten. A tiny late-window insurance rotation
guarantees the 8-trade guardrail in a window with no washout.

Rationale: on the published dev window, oversold readings were
followed by positive drift while momentum readings were not, and
round-trip friction (fee + slippage + pool impact) punishes
frequent rotation — so the bot trades rarely, concentrated, and
only into weakness.

## Layout

- `main.py` — the bot (Python 3, standard library only)
- `vendor/makefun_bars.py` — the kit's Python protocol shim, vendored
  as the kit instructs

Deterministic: no clock, no randomness, no network, no environment.
