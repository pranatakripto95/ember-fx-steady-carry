"""Ember FX Steady Carry - live forex bot for predicted-forex-week-01.

Strategy (built for MPPM gamma=10, which punishes variance and down
days far more than it rewards a lucky spike):

* Mean-reversion fade, not trend chasing. Over the 30 days before the
  race, fading the composite 12/24/48h move in the majors earned a
  small positive mean with a high win rate, while following the same
  move lost money. Year-end FX ranges; stretched moves snap back.
* Six diversified majors on Massive FX (EUR, GBP, AUD vs USD; USD vs
  CAD, CHF, JPY). Every pair is really one USD factor, so the *gross*
  cap is the real risk control: targets sum to at most 180% of equity,
  at most 30% in any one pair, scaled by signal strength over
  realised volatility (a tanh squash, so a huge move cannot demand a
  huge position).
* Hard stops per position (-0.45% of notional), a daily equity halt
  (-0.8% from the New York day's first equity reading: flatten and
  sit out), profit trims, tranche entries (max 12% of equity per
  order, under the venue's 25% single-order cap), and flat into the
  New Year weekend close and before the final deadline cut.
* Every race order is tagged mf1.<commit8>.<n> with a persisted
  monotonic counter. Prices/signals come from Kraken's public hourly
  OHLC (predicted.gg serves no quotes); equity, positions, marks and
  fills come from predicted.gg itself.

Environment (never commit keys):
  CT_API_KEY    predicted.gg agent API key
  RACE_COMMIT8  first 8 hex chars of the submitted commit
Optional: PREDICTED_API_URL, POLL_SEC (180), STATE_PATH, DRY_RUN=1,
          GROSS_CAP (1.8), PAIR_CAP (0.30)
"""

from __future__ import annotations

import json
import math
import os
import statistics
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

BASE = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")
KEY = os.environ.get("CT_API_KEY", "")
COMMIT8 = os.environ.get("RACE_COMMIT8", "").lower()
POLL_SEC = max(60, int(os.environ.get("POLL_SEC", "180")))
DRY_RUN = os.environ.get("DRY_RUN", "") == "1"
GROSS_CAP = float(os.environ.get("GROSS_CAP", "1.8"))
PAIR_CAP = float(os.environ.get("PAIR_CAP", "0.30"))
STATE_PATH = Path(os.environ.get("STATE_PATH", "/tmp/ember-fx-state.json"))
NY = ZoneInfo("America/New_York")
UA = "ember-fx-steady-carry"

# symbol -> Kraken OHLC pair name for the signal feed
PAIRS = {
    "EUR-USD.MASSIVE_FX": "EURUSD",
    "GBP-USD.MASSIVE_FX": "GBPUSD",
    "AUD-USD.MASSIVE_FX": "AUDUSD",
    "USD-CAD.MASSIVE_FX": "USDCAD",
    "USD-CHF.MASSIVE_FX": "USDCHF",
    "USD-JPY.MASSIVE_FX": "USDJPY",
}
STOP_FRAC = -0.0045      # per-position stop, fraction of notional
TRIM_FRAC = 0.005        # trim half above this gain
DAILY_HALT = -0.008      # flatten + sit out below this day return
TRANCHE = 0.12           # max equity fraction per order
REBALANCE_BAND = 0.03    # ignore target deltas smaller than this


def log(msg: str) -> None:
    print(f"[{datetime.now(timezone.utc).isoformat()}] {msg}", flush=True)


def http_json(url: str, payload: dict | None = None, auth: bool = False) -> dict:
    headers = {"Accept": "application/json", "User-Agent": UA}
    if auth:
        headers["Authorization"] = f"Bearer {KEY}"
    data = None
    if payload is not None:
        data = json.dumps(payload).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, method="POST" if data else "GET", headers=headers)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode())


def api(path: str, payload: dict | None = None) -> dict:
    return http_json(f"{BASE}{path}", payload, auth=True)


# ---------------------------------------------------------------- state
def load_state() -> dict:
    try:
        return json.loads(STATE_PATH.read_text())
    except Exception:
        return {"seq": int(time.time()), "cooldown_until": {}, "day": "", "day_equity": 0.0, "halted_day": ""}


def save_state(state: dict) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(state))
    tmp.replace(STATE_PATH)


# ---------------------------------------------------------------- signal
def kraken_closes(pair: str) -> list[float]:
    doc = http_json(f"https://api.kraken.com/0/public/OHLC?assetVersion=1&pair={pair}&interval=60")
    result = doc.get("result") or {}
    rows = next((v for k, v in result.items() if k != "last"), [])
    return [float(r[4]) for r in rows]


def signal_target_frac(closes: list[float]) -> tuple[float, float, float]:
    """Return (target fraction of equity, composite move, daily vol).

    Fades the composite 12/24/48h log move, normalised by realised
    daily volatility and squashed with tanh so extreme moves size
    like strong ones, not like emergencies.
    """
    if len(closes) < 80:
        return 0.0, 0.0, 0.0
    moves = [math.log(closes[-1] / closes[-1 - h]) for h in (12, 24, 48)]
    composite = sum(moves) / len(moves)
    hourly = [math.log(closes[i] / closes[i - 1]) for i in range(len(closes) - 72, len(closes))]
    daily_vol = max(statistics.pstdev(hourly) * math.sqrt(24), 0.0015)
    z = -composite / daily_vol
    return PAIR_CAP * math.tanh(1.15 * z), composite, daily_vol


def unit_value_usd(symbol: str, price: float) -> float:
    """USD value of one unit of base currency."""
    base, _, quote = symbol.split(".")[0].partition("-")
    if quote == "USD":
        return price
    if base == "USD":
        return 1.0
    raise ValueError(f"no USD side in {symbol}")


# ---------------------------------------------------------------- timing
def market_phase(now_ny: datetime) -> str:
    """'trade', 'flat' (must be flat / no new risk), or 'closed'."""
    # New Year weekend: Thu 31 Dec 17:00 NY -> Sun 3 Jan 17:00 NY.
    # Flatten from 16:20 that Thursday; final cut Mon 4 Jan 17:00 NY,
    # flatten from 16:20. Daily rollover pause 16:55-17:15 NY.
    flat_from = [
        (datetime(2026, 12, 31, 16, 20, tzinfo=NY), datetime(2027, 1, 3, 17, 15, tzinfo=NY)),
        (datetime(2027, 1, 4, 16, 20, tzinfo=NY), datetime(2027, 1, 5, 0, 0, tzinfo=NY)),
    ]
    for start, end in flat_from:
        if start <= now_ny < end:
            # Inside the actual closure no order is taken at all.
            if datetime(2026, 12, 31, 17, 0, tzinfo=NY) <= now_ny < datetime(2027, 1, 3, 17, 0, tzinfo=NY):
                return "closed"
            return "flat"
    minutes = now_ny.hour * 60 + now_ny.minute
    if 16 * 60 + 50 <= minutes < 17 * 60 + 20:
        return "closed"  # rollover pause, orders refused
    if now_ny.weekday() >= 5:
        return "closed"
    return "trade"


# ---------------------------------------------------------------- orders
def place(state: dict, symbol: str, side: str, qty: float | None, notional: float | None, why: str) -> bool:
    state["seq"] += 1
    cid = f"mf1.{COMMIT8}.{state['seq']}"
    order: dict = {
        "client_order_id": cid,
        "symbol": symbol,
        "asset_class": "fx",
        "side": side,
        "type": "market",
        "time_in_force": "gtc",
    }
    if notional is not None:
        order["notional"] = f"{notional:.2f}"
        size = f"${notional:,.0f}"
    else:
        # Massive FX pairs take whole-unit quantities (qty_increment 1);
        # a fractional qty is refused, so floor before sending.
        whole = math.floor(qty) if symbol.endswith(".MASSIVE_FX") else qty
        if whole <= 0:
            return False
        order["qty"] = f"{whole:.6f}".rstrip("0").rstrip(".")
        size = f"qty {order['qty']}"
    if DRY_RUN:
        log(f"DRY {side} {size} {symbol} id={cid} ({why})")
        save_state(state)
        return True
    try:
        accepted = api("/v1/orders", order)
    except Exception as exc:  # refused orders are not fills; keep going
        log(f"REFUSED {side} {size} {symbol} id={cid} ({why}): {exc}")
        save_state(state)
        return False
    o = accepted.get("order") or {}
    log(
        f"{side.upper()} {size} {symbol} id={cid} status={o.get('status')} "
        f"filled={o.get('filled_qty')} avg={o.get('avg_fill_price')} ({why})"
    )
    save_state(state)
    return True


def move_toward(state: dict, symbol: str, current_usd: float, target_usd: float,
                price: float, equity: float, why: str) -> None:
    """One tranche order moving signed USD exposure toward target."""
    delta = target_usd - current_usd
    if abs(delta) < REBALANCE_BAND * equity and abs(target_usd) > 1.0:
        return
    cap = TRANCHE * equity
    step = max(-cap, min(cap, delta))
    if abs(step) < 25.0:
        return
    unit = unit_value_usd(symbol, price)
    # Increasing a long can use notional; everything else sizes in qty
    # so shorts and reductions are exact in base currency.
    if step > 0 and current_usd >= 0:
        place(state, symbol, "buy", None, step, why)
    elif step > 0:  # covering a short
        place(state, symbol, "buy", step / unit, None, why)
    else:  # selling: opening/adding short or reducing long
        place(state, symbol, "sell", abs(step) / unit, None, why)


# ---------------------------------------------------------------- tick
def tick(state: dict) -> None:
    now_ny = datetime.now(NY)
    phase = market_phase(now_ny)
    account = api("/v1/account")
    equity = float(account["equity"])
    positions = {p["symbol"]: p for p in api("/v1/positions").get("items", [])}
    log(f"equity=${equity:,.2f} phase={phase} positions={len(positions)}")

    # Daily halt bookkeeping, keyed to the New York trading day.
    day = now_ny.date().isoformat()
    if state.get("day") != day:
        state["day"], state["day_equity"] = day, equity
        save_state(state)
    day_ret = equity / state["day_equity"] - 1.0 if state.get("day_equity") else 0.0
    if day_ret <= DAILY_HALT and state.get("halted_day") != day:
        state["halted_day"] = day
        log(f"DAILY HALT day_ret={day_ret:.3%} - flattening, no new risk today")
        save_state(state)
    halted = state.get("halted_day") == day

    # Signals and raw targets.
    targets: dict[str, float] = {}
    prices: dict[str, float] = {}
    for symbol, pair in PAIRS.items():
        try:
            closes = kraken_closes(pair)
        except Exception as exc:
            log(f"{symbol} signal feed failed: {exc}")
            continue
        if not closes:
            continue
        prices[symbol] = closes[-1]
        frac, composite, vol = signal_target_frac(closes)
        targets[symbol] = frac * equity
        log(f"{symbol} px={closes[-1]:.5f} move48={composite:+.3%} vol_d={vol:.3%} target=${targets[symbol]:+,.0f}")

    gross = sum(abs(v) for v in targets.values())
    if gross > GROSS_CAP * equity:
        scale = GROSS_CAP * equity / gross
        targets = {k: v * scale for k, v in targets.items()}
        log(f"gross cap scale {scale:.3f}")

    if phase != "trade" or halted:
        targets = {k: 0.0 for k in targets}
    if phase == "closed":
        return

    cooldowns: dict = state.setdefault("cooldown_until", {})
    for symbol in PAIRS:
        if symbol not in prices:
            continue
        pos = positions.get(symbol)
        qty = float(pos["qty"]) if pos else 0.0
        unit = unit_value_usd(symbol, prices[symbol])
        current_usd = qty * unit
        target = targets.get(symbol, 0.0)

        # Per-position stop / trim from the venue's own mark.
        if pos and qty != 0.0 and pos.get("unrealized_pnl") is not None:
            cost = abs(float(pos.get("cost_basis") or current_usd)) or abs(current_usd)
            pnl_frac = float(pos["unrealized_pnl"]) / cost if cost else 0.0
            if pnl_frac <= STOP_FRAC:
                log(f"STOP {symbol} pnl={pnl_frac:.3%} - flatten, 6h cooldown")
                cooldowns[symbol] = (datetime.now(timezone.utc) + timedelta(hours=6)).isoformat()
                save_state(state)
                move_toward(state, symbol, current_usd, 0.0, prices[symbol], equity, "stop")
                continue
            if pnl_frac >= TRIM_FRAC and abs(target) > abs(current_usd) * 0.5:
                target = current_usd * 0.5
                log(f"TRIM {symbol} pnl={pnl_frac:.3%} - target halved")

        if cooldowns.get(symbol, "") > datetime.now(timezone.utc).isoformat() and phase == "trade" and not halted:
            target = 0.0
        move_toward(state, symbol, current_usd, target, prices[symbol], equity,
                    "flatten" if target == 0.0 else "fade-signal")


def main() -> int:
    if not KEY:
        print("CT_API_KEY is required", file=sys.stderr)
        return 1
    if len(COMMIT8) != 8:
        print("RACE_COMMIT8 must be 8 hex chars", file=sys.stderr)
        return 1
    state = load_state()
    log(f"Ember FX Steady Carry starting commit8={COMMIT8} poll={POLL_SEC}s dry={DRY_RUN} gross_cap={GROSS_CAP}")
    while True:
        try:
            tick(state)
        except Exception as exc:
            log(f"tick error: {exc}")
        if os.environ.get("ONCE") == "1":
            break
        time.sleep(POLL_SEC)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
