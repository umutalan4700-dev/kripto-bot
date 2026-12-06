#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
GROK QUANT DESK V5 - MOMENTUM HUNTER
OKX USDT perpetual PAPER trading engine.
Gerçek emir göndermez.
"""

import json
import math
import os
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

# ================= CONFIG =================

BASE_URL = os.getenv("OKX_BASE_URL", "https://eea.okx.com").rstrip("/")
STATE_FILE = Path("state_v5.json")

START_BALANCE = 10000.0
LEVERAGE = 3.0
MARGIN_PER_TRADE = 50.0
MAX_POSITIONS = 3
MAX_SCAN = 30

SCAN_INTERVAL_SECONDS = int(
    os.getenv("SCAN_INTERVAL_SECONDS", "30")
)

DAILY_LOSS_LIMIT_PCT = 2.0
MAX_DRAWDOWN_LIMIT_PCT = 12.0

ROUND_TRIP_COST_NOTIONAL_PCT = 0.14

TAKE_PROFIT_MARGIN_PCT = 4.0
STOP_LOSS_MARGIN_PCT = -2.5
TRAIL_ARM_MARGIN_PCT = 2.5
TRAIL_GIVEBACK_MARGIN_PCT = 1.0

MIN_SIGNAL_SCORE = 72.0
MIN_VOLUME_RATIO = 1.25
MAX_SPREAD_PCT = 0.20

MIN_ATR_PCT = 0.08
MAX_ATR_PCT = 1.80

MIN_DAILY_QUOTE_VOLUME = 5000000.0

CANDLE_LIMIT = 100
HTTP_TIMEOUT = 15
REQUEST_PAUSE = 0.10
STATE_VERSION = 5


# ================= UTILITIES =================

def finite(x):
    try:
        return math.isfinite(float(x))
    except (TypeError, ValueError, OverflowError):
        return False


def utc_now():
    return datetime.now(timezone.utc)


def iso_now():
    return utc_now().isoformat()


def day_key():
    return utc_now().strftime("%Y-%m-%d")


def safe_float(value, default=0.0):
    try:
        result = float(value)
        return result if math.isfinite(result) else default
    except (TypeError, ValueError, OverflowError):
        return default


def api_get(path):
    request = urllib.request.Request(
        BASE_URL + path,
        headers={
            "User-Agent": "GROK-QUANT-DESK-V5-PAPER"
        }
    )

    with urllib.request.urlopen(
        request,
        timeout=HTTP_TIMEOUT
    ) as response:
        payload = json.loads(
            response.read().decode("utf-8")
        )

    if (
        not isinstance(payload, dict)
        or payload.get("code") != "0"
    ):
        message = (
            payload.get("msg", "Invalid OKX response")
            if isinstance(payload, dict)
            else "Invalid response"
        )
        raise RuntimeError(f"OKX API error: {message}")

    data = payload.get("data", [])

    if not isinstance(data, list):
        raise RuntimeError("Unexpected OKX data format")

    time.sleep(REQUEST_PAUSE)

    return data


def log(state, event, symbol, message, value=None):
    state["logs"].insert(0, {
        "time": iso_now(),
        "event": str(event),
        "symbol": str(symbol),
        "message": str(message)[:240],
        "value": value
    })

    state["logs"] = state["logs"][:300]


# ================= STATE =================

def default_state():
    return {
        "version": STATE_VERSION,
        "balance": START_BALANCE,
        "wins": 0,
        "losses": 0,
        "positions": [],
        "closed_trades": [],
        "logs": [],
        "equity_history": [],
        "peak_equity": START_BALANCE,
        "kill_switch": False,
        "daily_halted": False,
        "risk_day": day_key(),
        "daily_start_equity": START_BALANCE,
        "oi_previous": {},
        "last_scan": None
    }


def load_state():
    if not STATE_FILE.exists():
        return default_state()

    with STATE_FILE.open("r", encoding="utf-8") as f:
        state = json.load(f)

    if not isinstance(state, dict):
        raise RuntimeError(
            "state_v5.json is invalid; refusing to reset it."
        )

    required_lists = (
        "positions",
        "closed_trades",
        "logs",
        "equity_history"
    )

    for key in required_lists:
        if not isinstance(state.get(key), list):
            raise RuntimeError(
                f"state_v5.json field {key} is invalid."
            )

    if not isinstance(state.get("oi_previous", {}), dict):
        state["oi_previous"] = {}

    if not finite(state.get("balance")):
        raise RuntimeError("Invalid balance in state_v5.json.")

    defaults = default_state()

    for key, value in defaults.items():
        state.setdefault(key, value)

    state["balance"] = float(state["balance"])
    state["version"] = STATE_VERSION

    return state


def save_state(state):
    tmp = STATE_FILE.with_suffix(".tmp")

    with tmp.open("w", encoding="utf-8") as f:
        json.dump(
            state,
            f,
            indent=2,
            ensure_ascii=False,
            allow_nan=False
        )

        f.flush()
        os.fsync(f.fileno())

    os.replace(tmp, STATE_FILE)


# ================= INDICATORS =================

def ema(values, period):
    if (
        len(values) < period
        or not all(finite(v) for v in values)
    ):
        return []

    alpha = 2.0 / (period + 1.0)

    result = [float(values[0])]

    for value in values[1:]:
        result.append(
            alpha * float(value)
            + (1.0 - alpha) * result[-1]
        )

    return result


def rsi(values, period=14):
    if len(values) <= period:
        return 50.0

    changes = [
        values[i] - values[i - 1]
        for i in range(1, len(values))
    ]

    gains = [max(x, 0.0) for x in changes]
    losses = [max(-x, 0.0) for x in changes]

    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period

    for i in range(period, len(gains)):
        avg_gain = (
            avg_gain * (period - 1) + gains[i]
        ) / period

        avg_loss = (
            avg_loss * (period - 1) + losses[i]
        ) / period

    if avg_loss == 0:
        return 100.0 if avg_gain > 0 else 50.0

    value = 100.0 - 100.0 / (
        1.0 + avg_gain / avg_loss
    )

    return value if finite(value) else 50.0


def macd(values):
    fast = ema(values, 12)
    slow = ema(values, 26)

    if not fast or not slow:
        return 0.0, 0.0

    line = [
        a - b for a, b in zip(fast, slow)
    ]

    signal = ema(line, 9)

    return (
        (line[-1], signal[-1])
        if signal
        else (0.0, 0.0)
    )


def atr(candles, period=14):
    if len(candles) <= period:
        return 0.0

    true_ranges = []

    for i in range(1, len(candles)):
        cur = candles[i]
        prev = candles[i - 1]

        true_ranges.append(max(
            cur["high"] - cur["low"],
            abs(cur["high"] - prev["close"]),
            abs(cur["low"] - prev["close"])
        ))

    return sum(true_ranges[-period:]) / period


def trend_direction(candles):
    if len(candles) < 30:
        return 0

    closes = [c["close"] for c in candles]

    e9 = ema(closes, 9)
    e21 = ema(closes, 21)

    if not e9 or not e21:
        return 0

    if e9[-1] > e21[-1] and closes[-1] > e9[-1]:
        return 1

    if e9[-1] < e21[-1] and closes[-1] < e9[-1]:
        return -1

    return 0
    # ================= MARKET DATA =================

def get_markets():
    instruments = api_get(
        "/api/v5/public/instruments?instType=SWAP"
    )

    tickers = api_get(
        "/api/v5/market/tickers?instType=SWAP"
    )

    ticker_map = {
        x.get("instId"): x
        for x in tickers
        if x.get("instId")
        and safe_float(x.get("last")) > 0
    }

    markets = []

    for inst in instruments:
        inst_id = inst.get("instId", "")
        ticker = ticker_map.get(inst_id)

        if not ticker:
            continue

        if (
            inst.get("state") != "live"
            or inst.get("settleCcy") != "USDT"
        ):
            continue

        if inst.get("ctType") != "linear":
            continue

        price = safe_float(ticker.get("last"))
        contracts = safe_float(ticker.get("vol24h"))
        ct_val = safe_float(inst.get("ctVal"))
        ct_val_ccy = inst.get("ctValCcy", "")

        if contracts > 0 and ct_val > 0:
            quote_volume = contracts * ct_val

            if ct_val_ccy != "USDT":
                quote_volume *= price
        else:
            quote_volume = (
                safe_float(ticker.get("volCcy24h"))
                * price
            )

        if (
            price > 0
            and quote_volume >= MIN_DAILY_QUOTE_VOLUME
        ):
            markets.append({
                "instId": inst_id,
                "price": price,
                "quote_volume": quote_volume
            })

    markets.sort(
        key=lambda x: x["quote_volume"],
        reverse=True
    )

    return markets[:MAX_SCAN], ticker_map


def get_candles(inst_id, bar):
    safe_id = urllib.parse.quote(inst_id, safe="")

    rows = api_get(
        f"/api/v5/market/candles?instId={safe_id}"
        f"&bar={bar}&limit={CANDLE_LIMIT}"
    )

    rows.reverse()
    result = []

    for row in rows:
        try:
            if len(row) < 9 or str(row[8]) != "1":
                continue

            candle = {
                "ts": int(row[0]),
                "open": float(row[1]),
                "high": float(row[2]),
                "low": float(row[3]),
                "close": float(row[4]),
                "volume": float(row[7] or row[6] or row[5])
            }

            vals = [
                candle[k]
                for k in (
                    "open", "high", "low",
                    "close", "volume"
                )
            ]

            if not all(finite(v) for v in vals):
                continue

            if min(
                candle["open"],
                candle["high"],
                candle["low"],
                candle["close"]
            ) <= 0:
                continue

            if candle["high"] < max(
                candle["open"],
                candle["close"],
                candle["low"]
            ):
                continue

            if candle["low"] > min(
                candle["open"],
                candle["close"],
                candle["high"]
            ):
                continue

            if candle["volume"] < 0:
                continue

            result.append(candle)

        except (
            ValueError,
            TypeError,
            IndexError,
            OverflowError
        ):
            continue

    return result


def get_orderbook(inst_id):
    safe_id = urllib.parse.quote(inst_id, safe="")

    rows = api_get(
        f"/api/v5/market/books?instId={safe_id}&sz=10"
    )

    if (
        not rows
        or not rows[0].get("bids")
        or not rows[0].get("asks")
    ):
        return None

    bids = rows[0]["bids"]
    asks = rows[0]["asks"]

    bid = safe_float(bids[0][0])
    ask = safe_float(asks[0][0])

    bid_qty = sum(
        safe_float(x[1]) for x in bids
    )

    ask_qty = sum(
        safe_float(x[1]) for x in asks
    )

    mid = (
        (bid + ask) / 2
        if bid > 0 and ask > 0
        else 0
    )

    if (
        bid <= 0
        or ask <= bid
        or mid <= 0
        or bid_qty + ask_qty <= 0
    ):
        return None

    return {
        "spread_pct": (ask - bid) / mid * 100,
        "imbalance": (
            (bid_qty - ask_qty)
            / (bid_qty + ask_qty)
        )
    }


def get_funding(inst_id):
    safe_id = urllib.parse.quote(inst_id, safe="")

    rows = api_get(
        f"/api/v5/public/funding-rate?instId={safe_id}"
    )

    return (
        safe_float(rows[0].get("fundingRate"))
        if rows else None
    )


def get_open_interest(inst_id):
    safe_id = urllib.parse.quote(inst_id, safe="")

    rows = api_get(
        f"/api/v5/public/open-interest"
        f"?instType=SWAP&instId={safe_id}"
    )

    return (
        safe_float(rows[0].get("oi"))
        if rows else None
    )


def get_btc_direction():
    try:
        candles = get_candles(
            "BTC-USDT-SWAP",
            "1H"
        )

        return trend_direction(candles)

    except Exception as exc:
        print(
            f"[WARN] BTC trend unavailable: {exc}"
        )

        return 0


# ================= SIGNAL ENGINE =================

def group_average(votes):
    return (
        sum(votes) / len(votes)
        if votes else 0.0
    )


def analyze_market(market, btc_dir, state):
    inst_id = market["instId"]

    c5 = get_candles(inst_id, "5m")
    c15 = get_candles(inst_id, "15m")
    c1h = get_candles(inst_id, "1H")

    if (
        len(c5) < 45
        or len(c15) < 30
        or len(c1h) < 30
    ):
        return None

    closes = [c["close"] for c in c5]
    highs = [c["high"] for c in c5]
    lows = [c["low"] for c in c5]
    volumes = [c["volume"] for c in c5]

    price = safe_float(market["price"])

    if price <= 0:
        return None

    e9 = ema(closes, 9)
    e21 = ema(closes, 21)

    if not e9 or not e21:
        return None

    rsi_now = rsi(closes)
    rsi_prev = rsi(closes[:-3])

    macd_line, macd_signal = macd(closes)

    average_volume = sum(
        volumes[-21:-1]
    ) / 20

    volume_ratio = (
        volumes[-1] / average_volume
        if average_volume > 0 else 0
    )

    current_atr = atr(c5)

    atr_pct = (
        current_atr / closes[-1] * 100
        if closes[-1] > 0 else 0
    )

    if not (
        MIN_ATR_PCT <= atr_pct <= MAX_ATR_PCT
    ):
        return None

    if volume_ratio < MIN_VOLUME_RATIO:
        return None

    d15 = trend_direction(c15)
    d1h = trend_direction(c1h)

    ema_dir = (
        1 if e9[-1] > e21[-1]
        else -1 if e9[-1] < e21[-1]
        else 0
    )

    candle = c5[-1]

    body = candle["close"] - candle["open"]

    candle_range = (
        candle["high"] - candle["low"]
    )

    close_position = (
        (candle["close"] - candle["low"])
        / candle_range
        if candle_range > 0 else 0.5
    )

    prev_high = max(highs[-21:-1])
    prev_low = min(lows[-21:-1])

    rsi_vote = (
        1 if 52 <= rsi_now <= 69
        else -1 if 31 <= rsi_now <= 48
        else 0
    )

    macd_vote = (
        1
        if macd_line > macd_signal and macd_line > 0
        else -1
        if macd_line < macd_signal and macd_line < 0
        else 0
    )

    rsi_momentum = (
        1 if rsi_now > rsi_prev + 2
        else -1 if rsi_now < rsi_prev - 2
        else 0
    )

    candle_vote = (
        1 if body > 0
        else -1 if body < 0
        else 0
    )

    close_vote = (
        1 if close_position >= 0.68
        else -1 if close_position <= 0.32
        else 0
    )

    breakout_vote = (
        1 if closes[-1] > prev_high
        else -1 if closes[-1] < prev_low
        else 0
    )

    volume_vote = (
        candle_vote
        if volume_ratio >= MIN_VOLUME_RATIO
        else 0
    )

    groups = {
        "trend": group_average([
            d15, d1h, ema_dir
        ]),

        "momentum": group_average([
            rsi_vote,
            macd_vote,
            rsi_momentum
        ]),

        "price_action": group_average([
            candle_vote,
            close_vote,
            breakout_vote
        ]),

        "volume": float(volume_vote),

        "market_context": float(btc_dir)
    }

    long_groups = sum(
        v >= 0.50 for v in groups.values()
    )

    short_groups = sum(
        v <= -0.50 for v in groups.values()
    )

    side = (
        "LONG" if long_groups >= 3
        else "SHORT" if short_groups >= 3
        else None
    )

    if side is None:
        return None

    direction = 1 if side == "LONG" else -1

    if d15 != direction or d1h != direction:
        return None

    if btc_dir == -direction:
        return None

    confidence = sum(
        max(0.0, direction * v)
        for v in groups.values()
    ) / len(groups)

    score = confidence * 100

    if score < MIN_SIGNAL_SCORE:
        return None

    if direction * groups["momentum"] < 0.34:
        return None

    book = get_orderbook(inst_id)

    if (
        not book
        or book["spread_pct"] > MAX_SPREAD_PCT
    ):
        return None

    imbalance = book["imbalance"]

    if direction == 1 and imbalance < -0.15:
        return None

    if direction == -1 and imbalance > 0.15:
        return None

    funding = None
    oi = None

    try:
        funding = get_funding(inst_id)
    except Exception:
        pass

    try:
        oi = get_open_interest(inst_id)
    except Exception:
        pass

    if funding is not None:
        if direction == 1 and funding > 0.0015:
            score -= 5

        elif direction == -1 and funding < -0.0015:
            score -= 5

    previous_oi = state["oi_previous"].get(inst_id)

    oi_change_pct = None

    if (
        oi is not None
        and previous_oi
        and safe_float(previous_oi) > 0
    ):
        oi_change_pct = (
            oi / safe_float(previous_oi) - 1
        ) * 100

    if oi is not None:
        state["oi_previous"][inst_id] = oi

    if score < MIN_SIGNAL_SCORE:
        return None

    return {
        "symbol": inst_id.replace("-USDT-SWAP", ""),
        "instId": inst_id,
        "side": side,
        "entry": price,
        "score": round(score, 2),
        "confidence": round(confidence, 4),
        "rsi": round(rsi_now, 1),
        "volume_ratio": round(volume_ratio, 2),
        "atr_pct": round(atr_pct, 3),
        "spread_pct": round(book["spread_pct"], 4),
        "orderbook_imbalance": round(imbalance, 3),
        "funding_rate": funding,
        "open_interest": oi,
        "oi_change_pct": (
            round(oi_change_pct, 3)
            if oi_change_pct is not None
            else None
        ),
        "groups": {
            k: round(v, 3)
            for k, v in groups.items()
        },
        "reason": (
            f"{side} | score {score:.1f}"
            f" | RSI {rsi_now:.1f}"
            f" | volume {volume_ratio:.2f}x"
            f" | BTC {btc_dir}"
        )
    }
    # ================= PAPER ACCOUNTING =================

def position_unrealized_profit(position, current_price):
    entry = safe_float(position["entry"])
    margin = safe_float(position["margin"])

    if entry <= 0 or current_price <= 0:
        return 0.0, 0.0

    direction = (
        1 if position["side"] == "LONG"
        else -1
    )

    price_change_pct = (
        direction * (current_price / entry - 1) * 100
    )

    gross_margin_pnl_pct = (
        price_change_pct * LEVERAGE
    )

    estimated_cost_margin_pct = (
        ROUND_TRIP_COST_NOTIONAL_PCT * LEVERAGE
    )

    net_margin_pnl_pct = (
        gross_margin_pnl_pct - estimated_cost_margin_pct
    )

    return (
        margin * net_margin_pnl_pct / 100,
        net_margin_pnl_pct
    )


def equity(state, ticker_map=None):
    total = safe_float(state["balance"])

    for p in state["positions"]:
        ticker = (ticker_map or {}).get(
            p["instId"], {}
        )

        current = safe_float(
            ticker.get("last"),
            p.get("current", p["entry"])
        )

        profit, _ = position_unrealized_profit(
            p, current
        )

        total += safe_float(p["margin"]) + profit

    return total


def close_position(state, position, profit, pnl_pct, reason):
    margin = safe_float(position["margin"])

    state["balance"] += margin + profit

    won = profit > 0

    state["wins" if won else "losses"] += 1

    trade = {
        "closed_at": iso_now(),
        "symbol": position["symbol"],
        "side": position["side"],
        "entry": position["entry"],
        "exit": position.get(
            "current", position["entry"]
        ),
        "margin": margin,
        "profit_usdt": round(profit, 4),
        "pnl_margin_pct": round(pnl_pct, 4),
        "score": position.get("score"),
        "confidence": position.get("confidence"),
        "reason": reason
    }

    state["closed_trades"].append(trade)

    state["closed_trades"] = (
        state["closed_trades"][-2000:]
    )

    log(
        state,
        "CLOSE_WIN" if won else "CLOSE_LOSS",
        position["symbol"],
        reason,
        round(profit, 4)
    )


def update_positions(state, ticker_map):
    remaining = []

    for p in state["positions"]:
        ticker = ticker_map.get(p["instId"])

        current = (
            safe_float(ticker.get("last"))
            if ticker else 0
        )

        if current <= 0:
            remaining.append(p)
            continue

        p["current"] = current

        profit, pnl_pct = position_unrealized_profit(
            p, current
        )

        p["unrealized_profit"] = round(profit, 4)
        p["pnl_margin_pct"] = round(pnl_pct, 4)

        p["best_pnl_margin_pct"] = max(
            safe_float(
                p.get("best_pnl_margin_pct"),
                pnl_pct
            ),
            pnl_pct
        )

        reason = None

        if pnl_pct <= STOP_LOSS_MARGIN_PCT:
            reason = "Stop loss"

        elif pnl_pct >= TAKE_PROFIT_MARGIN_PCT:
            reason = "Take profit"

        else:
            if pnl_pct >= TRAIL_ARM_MARGIN_PCT:
                p["trailing_active"] = True

            if (
                p.get("trailing_active")
                and p["best_pnl_margin_pct"] - pnl_pct
                >= TRAIL_GIVEBACK_MARGIN_PCT
            ):
                reason = "Trailing profit protection"

        if reason:
            close_position(
                state,
                p,
                profit,
                pnl_pct,
                reason
            )
        else:
            remaining.append(p)

    state["positions"] = remaining


def open_positions(state, candidates):
    open_ids = {
        p["instId"]
        for p in state["positions"]
    }

    for candidate in candidates:
        if len(state["positions"]) >= MAX_POSITIONS:
            break

        if candidate["instId"] in open_ids:
            continue

        margin = min(
            MARGIN_PER_TRADE,
            safe_float(state["balance"])
        )

        if margin < 10:
            break

        state["balance"] -= margin

        state["positions"].append({
            "symbol": candidate["symbol"],
            "instId": candidate["instId"],
            "side": candidate["side"],
            "entry": candidate["entry"],
            "current": candidate["entry"],
            "margin": margin,
            "score": candidate["score"],
            "confidence": candidate["confidence"],
            "opened_at": iso_now(),
            "best_pnl_margin_pct": (
                -ROUND_TRIP_COST_NOTIONAL_PCT * LEVERAGE
            ),
            "trailing_active": False
        })

        open_ids.add(candidate["instId"])

        log(
            state,
            "PAPER_OPEN",
            candidate["symbol"],
            candidate["reason"],
            candidate["score"]
        )


# ================= RISK MANAGEMENT =================

def refresh_daily_risk(state):
    today = day_key()

    if state.get("risk_day") != today:
        state["risk_day"] = today
        state["daily_start_equity"] = equity(state)
        state["daily_halted"] = False

        log(
            state,
            "RISK_RESET",
            "ACCOUNT",
            "New UTC day; daily risk baseline reset"
        )


def risk_checks(state, current_equity):
    start = max(
        1.0,
        safe_float(
            state.get(
                "daily_start_equity",
                current_equity
            )
        )
    )

    daily_change = (
        (current_equity - start) / start * 100
    )

    if daily_change <= -DAILY_LOSS_LIMIT_PCT:
        if not state.get("daily_halted"):
            log(
                state,
                "DAILY_HALT",
                "ACCOUNT",
                f"Daily loss limit reached: {daily_change:.2f}%"
            )

        state["daily_halted"] = True

    peak = max(
        safe_float(
            state.get("peak_equity"),
            START_BALANCE
        ),
        current_equity
    )

    state["peak_equity"] = peak

    drawdown = (
        (peak - current_equity) / peak * 100
        if peak > 0 else 0
    )

    if (
        drawdown >= MAX_DRAWDOWN_LIMIT_PCT
        and not state.get("kill_switch")
    ):
        state["kill_switch"] = True

        log(
            state,
            "KILL_SWITCH",
            "ACCOUNT",
            f"Maximum drawdown reached: {drawdown:.2f}%"
        )

    return (
        state["daily_halted"] or state["kill_switch"],
        daily_change,
        drawdown
    )


# ================= DASHBOARD =================

def print_dashboard(
    state,
    scanned,
    signals,
    current_equity,
    daily_change,
    drawdown,
    btc_dir
):
    open_profit = sum(
        safe_float(p.get("unrealized_profit"))
        for p in state["positions"]
    )

    closed = state["closed_trades"]

    total_closed_profit = sum(
        safe_float(t.get("profit_usdt"))
        for t in closed
    )

    win_rate = (
        sum(
            1 for t in closed
            if safe_float(t.get("profit_usdt")) > 0
        ) / len(closed) * 100
        if closed else 0.0
    )

    btc_text = (
        "LONG" if btc_dir == 1
        else "SHORT" if btc_dir == -1
        else "NEUTRAL"
    )

    print("\n" + "=" * 76)
    print("GROK QUANT DESK V5 | PAPER MODE | NO REAL ORDERS")
    print("=" * 76)

    print(f"Time: {iso_now()}")

    print(
        f"Markets scanned: {scanned} "
        f"| Qualified signals: {len(signals)} "
        f"| BTC 1H: {btc_text}"
    )

    print(
        f"Balance: ${state['balance']:.2f} "
        f"| Equity: ${current_equity:.2f} "
        f"| Open positions: "
        f"{len(state['positions'])}/{MAX_POSITIONS}"
    )

    print(
        f"Open PnL: ${open_profit:.2f} "
        f"| Closed PnL: ${total_closed_profit:.2f}"
    )

    print(
        f"Closed trades: {len(closed)} "
        f"| Win rate: {win_rate:.1f}% "
        f"| Daily: {daily_change:.2f}% "
        f"| Drawdown: {drawdown:.2f}%"
    )

    print("-" * 76)

    for p in state["positions"]:
        print(
            f"OPEN {p['side']:5} {p['symbol']:14} "
            f"entry={p['entry']:.8g} "
            f"now={p['current']:.8g} "
            f"PnL={p.get('pnl_margin_pct', 0):+.2f}% margin"
        )

    for c in signals[:8]:
        print(
            f"SIGNAL {c['side']:5} {c['symbol']:14} "
            f"score={c['score']:.1f} "
            f"vol={c['volume_ratio']:.2f}x "
            f"RSI={c['rsi']:.1f} "
            f"spread={c['spread_pct']:.3f}%"
        )

    print("=" * 76)


# ================= MAIN SCAN =================

def run_once(state):
    refresh_daily_risk(state)

    markets, ticker_map = get_markets()

    if not markets:
        raise RuntimeError(
            "No eligible live USDT linear swaps returned by OKX."
        )

    update_positions(state, ticker_map)

    current_equity = equity(state, ticker_map)

    halted, daily_change, drawdown = risk_checks(
        state,
        current_equity
    )

    btc_dir = get_btc_direction()

    candidates = []

    for market in markets:
        try:
            signal = analyze_market(
                market,
                btc_dir,
                state
            )

            if signal:
                candidates.append(signal)

        except Exception as exc:
            log(
                state,
                "SCAN_WARNING",
                market["instId"],
                str(exc)
            )

    candidates.sort(
        key=lambda x: (
            x["score"],
            x["volume_ratio"],
            abs(x["orderbook_imbalance"])
        ),
        reverse=True
    )

    if not halted:
        open_positions(state, candidates)

    else:
        log(
            state,
            "ENTRY_BLOCKED",
            "ACCOUNT",
            "Risk limit active; no new paper positions"
        )

    current_equity = equity(state, ticker_map)

    state["last_scan"] = iso_now()

    state["equity_history"].append({
        "time": iso_now(),
        "equity": round(current_equity, 2)
    })

    state["equity_history"] = (
        state["equity_history"][-2000:]
    )

    print_dashboard(
        state,
        len(markets),
        candidates,
        current_equity,
        daily_change,
        drawdown,
        btc_dir
    )

    save_state(state)


# ================= ENGINE =================

def main():
    state = load_state()

    log(
        state,
        "ENGINE_START",
        "SYSTEM",
        "V5 PAPER engine started"
    )

    save_state(state)

    print(
        "Starting GROK QUANT DESK V5 - PAPER ONLY"
    )

    print(
        "No API key is used. "
        "No real orders can be submitted."
    )

    print("Press Ctrl+C to stop.\n")

    while True:
        started = time.time()

        try:
            run_once(state)

        except KeyboardInterrupt:
            raise

        except Exception as exc:
            log(
                state,
                "ENGINE_ERROR",
                "SYSTEM",
                repr(exc)
            )

            save_state(state)

            print(f"[ERROR] {exc}")

        elapsed = time.time() - started

        wait_for = max(
            1,
            SCAN_INTERVAL_SECONDS - int(elapsed)
        )

        print(
            f"Next scan in about {wait_for} seconds..."
        )

        try:
            time.sleep(wait_for)

        except KeyboardInterrupt:
            break

    log(
        state,
        "ENGINE_STOP",
        "SYSTEM",
        "Stopped by user"
    )

    save_state(state)

    print("Engine stopped. Paper state saved.")


if __name__ == "__main__":
    try:
        main()

    except KeyboardInterrupt:
        print("\nStopped safely.")