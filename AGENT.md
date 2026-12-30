# AGENT.md — Ember FX Steady Carry

Entry for make.fun `predicted-forex-week-01` (live forex paper trading
on predicted.gg, MPPM gamma=10, five trading days ending 17:00 NY).

- Sandbox entrypoint `main.py` is offline and secret-free: it copies
  `PREDICTED.json` to `/output/PREDICTED.json` byte for byte.
- Live bot `python/bot.py` runs outside the sandbox with `CT_API_KEY`
  and `RACE_COMMIT8` in the environment. Never commit keys.
- Strategy: volatility-scaled mean-reversion fade of the composite
  12/24/48h move across six Massive FX majors, gross cap 180% of
  equity, pair cap 30%, per-position stop, daily halt, flat into the
  New Year close and the final cut. Orders tagged `mf1.<commit8>.<n>`.
- Bind: `python/bind.py` places the resting BTC-USD `mf1:` nonce order
  and writes `PREDICTED.json` at the repo root.
