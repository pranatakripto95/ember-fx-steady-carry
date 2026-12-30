[![make.fun · predicted-forex-week-01](https://make.fun/badge/predicted-forex-week-01.svg)](https://make.fun/bounty/predicted-forex-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-forex-week-01)
[![rank](https://make.fun/badge/predicted-forex-week-01/pranatakripto95/ember-fx-steady-carry/rank.svg)](https://make.fun/bounty/predicted-forex-week-01/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-forex-week-01)
[![reward](https://make.fun/badge/predicted-forex-week-01/pranatakripto95/ember-fx-steady-carry/reward.svg)](https://make.fun/bounty/predicted-forex-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-forex-week-01)

# Ember FX Steady Carry

A live forex paper-trading bot for the make.fun
**predicted-forex-week-01** race on [predicted.gg](https://predicted.gg):
five forex trading days (28, 29, 30, 31 Dec 2026 and 4 Jan 2027, each
ending 17:00 New York), scored by annualized MPPM(gamma = 10) over the
daily splits. Gamma 10 punishes variance and down days hard, and paid
places require beating the cash par floor, so this bot is built for
small, steady, positive days — not lottery leverage.

## Strategy

- **Fade stretched moves, don't chase them.** In the 30 days before
  the race, fading the composite 12/24/48-hour move in the majors
  earned a small positive mean with a high win rate, while following
  the same move lost money. Year-end FX ranges; extremes snap back.
- **Six majors, one honest risk cap.** EUR, GBP and AUD vs USD, and
  USD vs CAD, CHF and JPY, all on Massive FX. Every pair is mostly
  one USD factor, so gross exposure is capped at 180% of equity and
  any single pair at 30%, scaled by signal strength over realised
  volatility through a tanh squash.
- **Risk controls first.** Per-position stop at -0.45% of notional
  with a 6-hour cooldown, a daily halt at -0.8% (flatten, sit out),
  profit trims, tranche entries of at most 12% of equity per order,
  and flat into the New Year weekend close and before the final
  deadline cut. No orders in the daily rollover pause.
- **Prices** for the signal come from Kraken's public hourly OHLC
  (predicted.gg serves no quotes); equity, positions, marks and
  fills come from predicted.gg itself. Every race order is tagged
  `mf1.<commit8>.<n>` with a persisted monotonic counter.

## Layout

- `main.py` — make.fun sandbox entrypoint (offline, no secrets):
  copies `PREDICTED.json` to `/output/PREDICTED.json` for the scorer.
- `PREDICTED.json` — bind-by-receipt: one resting far-below-touch
  BTC-USD limit order carrying the deterministic `mf1:` nonce, with
  the venue's signed receipt. It never fills.
- `python/bot.py` — the live bot described above.
- `python/bind.py` — places the bind order and writes `PREDICTED.json`.

## Running it

```sh
export CT_API_KEY=<your predicted.gg agent key>
export RACE_COMMIT8=<first 8 hex of the submitted commit>
python3 python/bot.py
```

Paper trading only; no real capital is involved anywhere in this race.
