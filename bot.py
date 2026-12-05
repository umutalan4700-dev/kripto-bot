import json
import math
import os
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone

# ============================================================
# GROK QUANT DESK — OKX PAPER ENGINE V4
# GELISTIRILMIS DENGELI SINYAL MOTORU
# SADECE SANAL ISLEM — GERCEK EMIR GONDERMEZ
# ============================================================

BASE_URL = "https://eea.okx.com"
STATE_FILE = "state.json"

START_BALANCE = 10000.0
LEVERAGE = 5
MAX_SCAN = 30
MAX_POSITIONS = 5
MARGIN_PER_TRADE = 50.0

TAKE_PROFIT = 2.0
STOP_LOSS = -1.2
LOCK_TRIGGER = 1.0
LOCK_EXIT = 0.25

MIN_SCORE = 70.0
MIN_VOLUME_RATIO = 1.10
MIN_VOTES = 3

DAILY_LOSS_LIMIT = 2.0
MAX_DRAWDOWN_LIMIT = 15.0
CONFIDENCE_THRESHOLD = 0.68
MAX_ORDERBOOK_SPREAD_PCT = 0.30

ESTIMATED_ROUND_TRIP_COST_NOTIONAL_PCT = 0.14
ESTIMATED_COST_ON_MARGIN_PCT = (
    ESTIMATED_ROUND_TRIP_COST_NOTIONAL_PCT * LEVERAGE
)

RISK_TRACKING_VERSION = 3

ANALYSIS_MODULES = [
    {"id": "ema_trend", "name": "5m EMA Trend"},
    {"id": "trend_15m", "name": "15m Trend"},
    {"id": "trend_1h", "name": "1h Trend"},
    {"id": "rsi", "name": "RSI"},
    {"id": "macd", "name": "MACD"},
    {"id": "volume", "name": "Hacim Onayi"},
    {"id": "candle_body", "name": "Mum Govdesi"},
    {"id": "close_position", "name": "Mum Kapanis Konumu"},
    {"id": "breakout", "name": "Aralik Kirilimi"},
    {"id": "ema_slope", "name": "EMA Egimi"},
    {"id": "price_ema9", "name": "Fiyat / EMA9"},
    {"id": "price_ema21", "name": "Fiyat / EMA21"},
    {"id": "rsi_momentum", "name": "RSI Momentumu"},
    {"id": "swing_structure", "name": "Salinim Yapisi"},
    {"id": "btc_direction", "name": "BTC Yon Kontrolu"},
    {"id": "volatility", "name": "Volatilite Filtresi"},
    {"id": "orderbook", "name": "Order Book Dengesi"},
    {"id": "funding", "name": "Funding Rate"},
    {"id": "open_interest", "name": "Open Interest"}
]


def is_finite(value):
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError, OverflowError):
        return False


def now():
    return datetime.now(timezone.utc).astimezone().strftime("%H:%M:%S")


def today():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def api_get(path):
    request = urllib.request.Request(
        BASE_URL + path,
        headers={"User-Agent": "GROK-QUANT-DESK/4.0"}
    )

    with urllib.request.urlopen(request, timeout=15) as response:
        result = json.loads(response.read().decode("utf-8"))

    if not isinstance(result, dict) or result.get("code") != "0":
        raise RuntimeError(
            result.get("msg", "OKX API gecersiz yanit")
            if isinstance(result, dict)
            else "OKX API yaniti gecersiz"
        )

    data = result.get("data", [])

    if not isinstance(data, list):
        raise RuntimeError("OKX API data formati gecersiz")

    return data


def load_state():
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            state = json.load(f)

        if not isinstance(state, dict):
            raise RuntimeError(
                "state.json gecersiz; veri sifirlanmadi."
            )
    else:
        state = {}

    defaults = {
        "balance": START_BALANCE,
        "wins": 0,
        "losses": 0,
        "positions": [],
        "logs": [],
        "candles": {},
        "history": [START_BALANCE],
        "closed_trades": [],
        "peak_equity": START_BALANCE,
        "kill_switch": False
    }

    for key, value in defaults.items():
        state.setdefault(key, value)

    for key, expected in (
        ("positions", list),
        ("logs", list),
        ("candles", dict),
        ("history", list),
        ("closed_trades", list)
    ):
        if not isinstance(state.get(key), expected):
            raise RuntimeError(
                f"state.json {key} alani gecersiz; veri korunarak durduruldu."
            )

    if not is_finite(state.get("balance")):
        raise RuntimeError(
            "state.json bakiyesi gecersiz; veri sifirlanmadi."
        )

    state["balance"] = float(state["balance"])
    return state


def save_state(state):
    temp = STATE_FILE + ".tmp"

    with open(temp, "w", encoding="utf-8") as f:
        json.dump(
            state,
            f,
            indent=2,
            ensure_ascii=False,
            allow_nan=False
        )
        f.flush()
        os.fsync(f.fileno())

    os.replace(temp, STATE_FILE)


def add_log(state, action, symbol, reason, pnl=""):
    state["logs"].insert(0, {
        "time": now(),
        "action": action,
        "symbol": symbol,
        "reason": str(reason)[:180],
        "pnl": pnl
    })

    state["logs"] = state["logs"][:60]


def create_module_stats():
    return {
        m["id"]: {
            "id": m["id"],
            "name": m["name"],
            "evaluated": 0,
            "long": 0,
            "short": 0,
            "neutral": 0,
            "passed": 0,
            "failed": 0,
            "last_signal": "WAIT",
            "last_result": "WAIT",
            "status": "WAIT"
        }
        for m in ANALYSIS_MODULES
    }


def record_vote(stats, module_id, vote):
    item = stats[module_id]
    item["evaluated"] += 1
    item["status"] = "ACTIVE"

    if vote == 1:
        item["long"] += 1
        item["last_signal"] = item["last_result"] = "LONG"

    elif vote == -1:
        item["short"] += 1
        item["last_signal"] = item["last_result"] = "SHORT"

    else:
        item["neutral"] += 1
        item["last_signal"] = item["last_result"] = "NEUTRAL"


def record_filter(stats, module_id, passed):
    item = stats[module_id]
    item["evaluated"] += 1
    item["status"] = "ACTIVE"
    item["passed" if passed else "failed"] += 1
    item["last_result"] = "PASS" if passed else "FAIL"
    item["last_signal"] = item["last_result"]


def get_module_status(stats):
    return [dict(stats[m["id"]]) for m in ANALYSIS_MODULES]


def get_usdt_swap_markets():
    instruments = api_get(
        "/api/v5/public/instruments?instType=SWAP"
    )

    tickers = api_get(
        "/api/v5/market/tickers?instType=SWAP"
    )

    ticker_map = {
        x["instId"]: x
        for x in tickers
        if x.get("instId") and x.get("last")
    }

    markets = []

    for instrument in instruments:
        inst_id = instrument.get("instId", "")

        if (
            instrument.get("state") != "live"
            or instrument.get("settleCcy") != "USDT"
            or instrument.get("ctType") != "linear"
            or inst_id not in ticker_map
        ):
            continue

        try:
            ticker = ticker_map[inst_id]
            price = float(ticker["last"])
            volume = float(ticker.get("volCcy24h", 0))

            if (
                is_finite(price)
                and is_finite(volume)
                and price > 0
                and volume > 0
            ):
                markets.append({
                    "instId": inst_id,
                    "price": price,
                    "volume": volume
                })

        except (ValueError, TypeError, KeyError):
            continue

    markets.sort(
        key=lambda x: x["volume"],
        reverse=True
    )

    return markets[:MAX_SCAN], ticker_map


def get_candles(inst_id, timeframe):
    safe_id = urllib.parse.quote(inst_id, safe="")

    rows = api_get(
        f"/api/v5/market/candles"
        f"?instId={safe_id}&bar={timeframe}&limit=100"
    )

    time.sleep(0.08)
    rows.reverse()

    result = []

    for row in rows:
        try:
            if len(row) <= 8 or str(row[8]) != "1":
                continue

            candle = {
                "time": int(row[0]),
                "open": float(row[1]),
                "high": float(row[2]),
                "low": float(row[3]),
                "close": float(row[4]),
                "volume": float(row[7])
            }

            values = [
                candle["open"],
                candle["high"],
                candle["low"],
                candle["close"],
                candle["volume"]
            ]

            if not all(is_finite(x) for x in values):
                continue

            if (
                min(
                    candle["open"],
                    candle["high"],
                    candle["low"],
                    candle["close"]
                ) <= 0
                or candle["volume"] < 0
                or candle["high"] < max(
                    candle["open"],
                    candle["close"],
                    candle["low"]
                )
                or candle["low"] > min(
                    candle["open"],
                    candle["close"],
                    candle["high"]
                )
            ):
                continue

            result.append(candle)

        except (ValueError, TypeError, IndexError, OverflowError):
            continue

    return result


def ema(values, period):
    if len(values) < period:
        return []

    if not all(is_finite(x) for x in values):
        return []

    alpha = 2.0 / (period + 1.0)
    out = [float(values[0])]

    for value in values[1:]:
        out.append(
            alpha * float(value) + (1 - alpha) * out[-1]
        )

    return out


def calculate_rsi(values, period=14):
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

    if avg_loss <= 0:
        return 100.0 if avg_gain > 0 else 50.0

    value = 100.0 - 100.0 / (1.0 + avg_gain / avg_loss)

    return value if is_finite(value) else 50.0


def calculate_macd(values):
    fast = ema(values, 12)
    slow = ema(values, 26)

    if not fast or not slow:
        return 0.0, 0.0

    line = [
        fast[i] - slow[i]
        for i in range(len(values))
    ]

    signal = ema(line, 9)

    return (
        (line[-1], signal[-1])
        if signal else (0.0, 0.0)
    )


def calculate_atr(candles, period=14):
    if len(candles) <= period:
        return 0.0

    tr = []

    for i in range(1, len(candles)):
        c = candles[i]
        p = candles[i - 1]

        tr.append(max(
            c["high"] - c["low"],
            abs(c["high"] - p["close"]),
            abs(c["low"] - p["close"])
        ))

    value = sum(tr[-period:]) / period

    return value if is_finite(value) else 0.0


def timeframe_direction(candles):
    if len(candles) < 30:
        return 0

    closes = [x["close"] for x in candles]
    fast = ema(closes, 9)
    slow = ema(closes, 21)

    if not fast or not slow:
        return 0

    if fast[-1] > slow[-1] and closes[-1] > fast[-1]:
        return 1

    if fast[-1] < slow[-1] and closes[-1] < fast[-1]:
        return -1

    return 0


def get_btc_direction():
    try:
        return timeframe_direction(
            get_candles("BTC-USDT-SWAP", "1H")
        )
    except Exception:
        return 0


def save_market_candles(state, inst_id, candles):
    if len(candles) < 2:
        return

    coin = inst_id.replace("-USDT-SWAP", "")

    state["candles"][coin] = [
        [
            x["open"],
            x["high"],
            x["low"],
            x["close"],
            x["volume"]
        ]
        for x in candles[-60:]
    ]


def get_advanced_market_state(inst_id):
    result = {
        "orderbook_imbalance": 0.0,
        "spread_pct": None,
        "funding_rate": None,
        "open_interest": None,
        "advanced_data_ok": False
    }

    safe_id = urllib.parse.quote(inst_id, safe="")

    try:
        books = api_get(
            f"/api/v5/market/books?instId={safe_id}&sz=5"
        )

        if books and books[0].get("bids") and books[0].get("asks"):
            bids = books[0]["bids"]
            asks = books[0]["asks"]

            bid = float(bids[0][0])
            ask = float(asks[0][0])

            bid_qty = sum(float(x[1]) for x in bids)
            ask_qty = sum(float(x[1]) for x in asks)

            total = bid_qty + ask_qty
            mid = (ask + bid) / 2

            if (
                all(is_finite(x) for x in (
                    bid, ask, bid_qty, ask_qty, total, mid
                ))
                and bid > 0
                and ask > bid
                and bid_qty >= 0
                and ask_qty >= 0
                and total > 0
                and mid > 0
            ):
                spread = (ask - bid) / mid * 100
                imbalance = (bid_qty - ask_qty) / total

                if (
                    is_finite(spread)
                    and is_finite(imbalance)
                    and spread > 0
                ):
                    result["spread_pct"] = spread
                    result["orderbook_imbalance"] = imbalance

    except Exception:
        pass

    try:
        funding = api_get(
            f"/api/v5/public/funding-rate?instId={safe_id}"
        )

        if funding:
            value = float(funding[0].get("fundingRate", 0))

            if is_finite(value):
                result["funding_rate"] = value

    except Exception:
        pass

    try:
        oi = api_get(
            f"/api/v5/public/open-interest"
            f"?instType=SWAP&instId={safe_id}"
        )

        if oi:
            value = float(oi[0].get("oi", 0))

            if is_finite(value) and value > 0:
                result["open_interest"] = value

    except Exception:
        pass

    result["advanced_data_ok"] = (
        result["spread_pct"] is not None
    )

    return result


def analyze_market(market, state, btc_direction, module_stats):
    inst_id = market["instId"]

    c5 = get_candles(inst_id, "5m")
    save_market_candles(state, inst_id, c5)

    c15 = get_candles(inst_id, "15m")
    c1h = get_candles(inst_id, "1H")

    if len(c5) < 40 or len(c15) < 30 or len(c1h) < 30:
        return None

    closes = [x["close"] for x in c5]
    highs = [x["high"] for x in c5]
    lows = [x["low"] for x in c5]
    volumes = [x["volume"] for x in c5]

    price = closes[-1]
    fast = ema(closes, 9)
    slow = ema(closes, 21)

    if not fast or not slow or price <= 0:
        return None

    rsi = calculate_rsi(closes)
    macd, macd_signal = calculate_macd(closes)

    avg_volume = sum(volumes[-21:-1]) / 20

    volume_ratio = (
        volumes[-1] / avg_volume
        if avg_volume > 0 else 0
    )

    atr = calculate_atr(c5)
    atr_pct = atr / price * 100 if price > 0 else 0

    if not all(is_finite(x) for x in (
        rsi, macd, macd_signal, volume_ratio, atr_pct
    )):
        return None

    volatility_ok = 0.05 <= atr_pct <= 1.80

    record_filter(
        module_stats,
        "volatility",
        volatility_ok
    )

    if not volatility_ok:
        return None

    candle = c5[-1]
    body = candle["close"] - candle["open"]
    candle_range = candle["high"] - candle["low"]

    close_pos = (
        (candle["close"] - candle["low"]) / candle_range
        if candle_range > 0 else 0.5
    )

    d15 = timeframe_direction(c15)
    d1h = timeframe_direction(c1h)

    prev_high = max(highs[-21:-1])
    prev_low = min(lows[-21:-1])

    # 19 panel modulu gosterilir.
    # Karar mekanizmasi 5 bagimsiz gruba dayanir.

    raw_votes = {
        "ema_trend": 1 if fast[-1] > slow[-1] else -1 if fast[-1] < slow[-1] else 0,
        "trend_15m": d15,
        "trend_1h": d1h,
        "rsi": 1 if 53 <= rsi <= 68 else -1 if 32 <= rsi <= 47 else 0,
        "macd": 1 if macd > macd_signal and macd > 0 else -1 if macd < macd_signal and macd < 0 else 0,
        "volume": 1 if volume_ratio >= MIN_VOLUME_RATIO and body > 0 else -1 if volume_ratio >= MIN_VOLUME_RATIO and body < 0 else 0,
        "candle_body": 1 if body > 0 else -1 if body < 0 else 0,
        "close_position": 1 if close_pos >= 0.68 else -1 if close_pos <= 0.32 else 0,
        "breakout": 1 if price > prev_high else -1 if price < prev_low else 0,
        "ema_slope": 1 if fast[-1] > fast[-4] else -1 if fast[-1] < fast[-4] else 0,
        "price_ema9": 1 if price > fast[-1] else -1 if price < fast[-1] else 0,
        "price_ema21": 1 if price > slow[-1] else -1 if price < slow[-1] else 0,
        "rsi_momentum": 1 if rsi > calculate_rsi(closes[:-3]) + 2 else -1 if rsi < calculate_rsi(closes[:-3]) - 2 else 0,
        "swing_structure": 1 if highs[-1] > highs[-6] and lows[-1] > lows[-6] else -1 if highs[-1] < highs[-6] and lows[-1] < lows[-6] else 0,
        "btc_direction": btc_direction
    }

    for module_id, vote in raw_votes.items():
        record_vote(module_stats, module_id, vote)

    # Ayni EMA/fiyat bilgisini birden fazla oy saymiyoruz.
    groups = {
        "trend": [d15, d1h, raw_votes["ema_trend"]],
        "momentum": [
            raw_votes["rsi"],
            raw_votes["macd"],
            raw_votes["rsi_momentum"]
        ],
        "price_action": [
            raw_votes["candle_body"],
            raw_votes["close_position"],
            raw_votes["breakout"],
            raw_votes["swing_structure"]
        ],
        "volume": [raw_votes["volume"]],
        "market_context": [btc_direction]
    }

    group_scores = {}

    for name, group in groups.items():
        active = [v for v in group if v != 0]
        group_scores[name] = (
            sum(active) / len(active)
            if active else 0.0
        )

    long_groups = sum(
        1 for v in group_scores.values()
        if v >= 0.50
    )

    short_groups = sum(
        1 for v in group_scores.values()
        if v <= -0.50
    )

    side = (
        "LONG" if long_groups >= MIN_VOTES
        else "SHORT" if short_groups >= MIN_VOTES
        else None
    )

    if not side:
        return None

    direction = 1 if side == "LONG" else -1

    confidence = (
        sum(
            max(0.0, direction * v)
            for v in group_scores.values()
        ) / len(groups)
    )

    score = round(confidence * 100, 2)

    if (
        confidence < CONFIDENCE_THRESHOLD
        or score < MIN_SCORE
    ):
        return None

    if side == "LONG" and (
        d15 != 1 or d1h != 1 or btc_direction == -1
    ):
        return None

    if side == "SHORT" and (
        d15 != -1 or d1h != -1 or btc_direction == 1
    ):
        return None

    if volume_ratio < MIN_VOLUME_RATIO:
        return None

    advanced = get_advanced_market_state(inst_id)

    ob = advanced["orderbook_imbalance"]
    spread = advanced["spread_pct"]

    orderbook_ok = (
        spread is not None
        and is_finite(spread)
        and 0 < spread <= MAX_ORDERBOOK_SPREAD_PCT
    )

    record_filter(
        module_stats,
        "orderbook",
        orderbook_ok
    )

    record_filter(
        module_stats,
        "funding",
        advanced["funding_rate"] is not None
    )

    record_filter(
        module_stats,
        "open_interest",
        advanced["open_interest"] is not None
    )

    if not orderbook_ok or not is_finite(ob):
        return None

    if side == "LONG" and ob < -0.20:
        return None

    if side == "SHORT" and ob > 0.20:
        return None

    regime = (
        "HIGH_VOLATILITY" if atr_pct >= 1.35
        else "TREND" if d15 == d1h and d15 != 0
        else "RANGE"
    )

    if regime != "TREND":
        return None

    setup_quality = sum([
        d15 == direction,
        d1h == direction,
        volume_ratio >= 1.20,
        (ob >= 0 if direction == 1 else ob <= 0),
        abs(group_scores["momentum"]) >= 0.50
    ])

    if setup_quality < 4 or regime == "HIGH_VOLATILITY":
        return None

    price_risk_pct = atr / price * 100

    stop_pct = min(
        1.50,
        max(0.75, price_risk_pct * LEVERAGE * 1.15)
    )

    target_pct = min(
        3.00,
        max(1.50, stop_pct * 1.65)
    )

    market_state = {
        "regime": regime,
        "price": price,
        "atr_percent": round(atr_pct, 4),
        "volume_ratio": round(volume_ratio, 3),
        "btc_direction": (
            "LONG" if btc_direction == 1
            else "SHORT" if btc_direction == -1
            else "NEUTRAL"
        ),
        "trend_15m": d15,
        "trend_1h": d1h,
        "orderbook_imbalance": round(ob, 4),
        "spread_pct": round(spread, 5),
        "funding_rate": advanced["funding_rate"],
        "open_interest": advanced["open_interest"],
        "group_scores": {
            k: round(v, 3)
            for k, v in group_scores.items()
        }
    }

    return {
        "symbol": inst_id.replace("-USDT-SWAP", ""),
        "full": inst_id,
        "side": side,
        "price": market["price"],
        "score": score,
        "confidence": round(confidence, 4),
        "setup_quality": setup_quality,
        "votes": (
            long_groups if side == "LONG"
            else short_groups
        ),
        "volume_ratio": round(volume_ratio, 2),
        "rsi": round(rsi, 1),
        "regime": regime,
        "market_state": market_state,
        "take_profit_pct": round(target_pct, 3),
        "stop_loss_pct": round(-stop_pct, 3),
        "reason": (
            f"5 grup | Guven {confidence:.0%}"
            f" | RSI {rsi:.1f}"
            f" | Hacim {volume_ratio:.1f}x"
            f" | Setup {setup_quality}/5"
        )
    }


def calculate_equity(state):
    equity = float(state["balance"])

    for p in state["positions"]:
        margin = float(p.get("margin", 0))
        pnl = float(p.get("pnl", 0))

        if is_finite(margin) and is_finite(pnl):
            equity += margin * (1 + pnl / 100)

    return equity


def start_daily_risk_tracking(state):
    day = today()

    if (
        state.get("risk_day") != day
        or state.get("risk_tracking_version") != RISK_TRACKING_VERSION
        or "daily_start_equity" not in state
    ):
        state["risk_day"] = day
        state["daily_start_equity"] = calculate_equity(state)
        state["daily_halted"] = False
        state["risk_tracking_version"] = RISK_TRACKING_VERSION

        add_log(
            state,
            "INFO",
            "RISK",
            "Gunluk risk takibi baslatildi"
        )


def daily_risk_check(state):
    equity = calculate_equity(state)
    start = float(state.get("daily_start_equity", equity))

    if start <= 0:
        return True

    change = (equity - start) / start * 100

    if change <= -DAILY_LOSS_LIMIT:
        if not state.get("daily_halted"):
            add_log(
                state,
                "HALT",
                "RISK",
                f"Gunluk zarar limiti: {change:.2f}%"
            )

        state["daily_halted"] = True

    return bool(state.get("daily_halted"))


def global_drawdown_check(state):
    equity = calculate_equity(state)

    peak = max(
        float(state.get("peak_equity", START_BALANCE)),
        equity
    )

    state["peak_equity"] = peak

    drawdown = (
        (peak - equity) / peak * 100
        if peak > 0 else 0
    )

    if (
        drawdown >= MAX_DRAWDOWN_LIMIT
        and not state.get("kill_switch")
    ):
        state["kill_switch"] = True

        add_log(
            state,
            "KILL",
            "RISK",
            f"Maksimum dusus limiti: {drawdown:.2f}%"
        )

    return bool(state.get("kill_switch")), drawdown


def quarter_kelly_margin(state):
    trades = state.get("closed_trades", [])
    balance = max(0.0, float(state["balance"]))

    if len(trades) < 40:
        return min(MARGIN_PER_TRADE, balance)

    recent = trades[-100:]

    wins = [
        x for x in recent
        if is_finite(x.get("profit", 0))
        and float(x["profit"]) > 0
    ]

    losses = [
        x for x in recent
        if is_finite(x.get("profit", 0))
        and float(x["profit"]) <= 0
    ]

    sample = wins + losses

    if len(sample) < 30 or not wins or not losses:
        return min(MARGIN_PER_TRADE, balance)

    win_rate = len(wins) / len(sample)

    avg_win = (
        sum(float(x["profit"]) for x in wins) / len(wins)
    )

    avg_loss = abs(
        sum(float(x["profit"]) for x in losses) / len(losses)
    )

    payoff = avg_win / avg_loss if avg_loss > 0 else 0

    kelly = (
        win_rate - (1 - win_rate) / payoff
        if payoff > 0 else 0
    )

    fraction = max(
        0.0,
        min(0.05, kelly * 0.25)
    )

    return min(
        MARGIN_PER_TRADE,
        balance * fraction
    )


def close_position(state, position, reason):
    pnl_pct = float(position.get("pnl", 0))
    margin = float(position["margin"])
    profit = margin * pnl_pct / 100

    state["balance"] += max(0.0, margin + profit)

    if profit > 0:
        state["wins"] += 1
        action = "SELL"
        pnl_text = f"+${profit:.2f}"
    else:
        state["losses"] += 1
        action = "STOP"
        pnl_text = f"-${abs(profit):.2f}"

    state["closed_trades"].append({
        "time": datetime.now(timezone.utc).isoformat(),
        "symbol": position.get("symbol"),
        "side": position.get("side"),
        "profit": round(profit, 4),
        "confidence": float(position.get("confidence", 0)),
        "outcome": 1 if profit > 0 else 0,
        "regime": position.get("regime", "UNKNOWN")
    })

    state["closed_trades"] = state["closed_trades"][-500:]

    add_log(
        state,
        action,
        position["symbol"],
        reason,
        pnl_text
    )


def update_positions(state, ticker_map):
    remaining = []

    for p in state["positions"]:
        ticker = ticker_map.get(p.get("full"))

        if not ticker:
            remaining.append(p)
            continue

        try:
            current = float(ticker["last"])
            entry = float(p["entry"])
        except (ValueError, TypeError, KeyError):
            remaining.append(p)
            continue

        if (
            not is_finite(current)
            or not is_finite(entry)
            or current <= 0
            or entry <= 0
        ):
            remaining.append(p)
            continue

        change = (current - entry) / entry * 100

        if p.get("side") == "SHORT":
            change *= -1

        pnl = (
            change * LEVERAGE
            - float(
                p.get(
                    "estimated_cost_pct",
                    ESTIMATED_COST_ON_MARGIN_PCT
                )
            )
        )

        if not is_finite(pnl):
            remaining.append(p)
            continue

        p["curr"] = current
        p["pnl"] = pnl

        tp = float(p.get("take_profit_pct", TAKE_PROFIT))
        sl = float(p.get("stop_loss_pct", STOP_LOSS))

        if pnl >= LOCK_TRIGGER and not p.get("lock"):
            p["lock"] = True

            add_log(
                state,
                "LOCK",
                p["symbol"],
                "Kar koruma seviyesi etkin"
            )

        if pnl >= tp:
            close_position(state, p, "Dinamik kar hedefi")

        elif p.get("lock") and pnl <= LOCK_EXIT:
            close_position(state, p, "Korunan kar seviyesi")

        elif pnl <= sl:
            close_position(state, p, "Dinamik zarar durdur")

        else:
            remaining.append(p)

    state["positions"] = remaining


def open_positions(state, candidates):
    open_symbols = {
        p["symbol"]
        for p in state["positions"]
    }

    for c in candidates:
        if len(state["positions"]) >= MAX_POSITIONS:
            break

        if c["symbol"] in open_symbols:
            continue

        margin = quarter_kelly_margin(state)

        if margin < 10 or margin > float(state["balance"]):
            continue

        state["balance"] -= margin

        state["positions"].append({
            "symbol": c["symbol"],
            "full": c["full"],
            "side": c["side"],
            "entry": c["price"],
            "curr": c["price"],
            "margin": margin,
            "pnl": -ESTIMATED_COST_ON_MARGIN_PCT,
            "lock": False,
            "estimated_cost_pct": ESTIMATED_COST_ON_MARGIN_PCT,
            "confidence": c["confidence"],
            "regime": c["regime"],
            "take_profit_pct": c.get(
                "take_profit_pct", TAKE_PROFIT
            ),
            "stop_loss_pct": c.get(
                "stop_loss_pct", STOP_LOSS
            )
        })

        open_symbols.add(c["symbol"])

        add_log(
            state,
            "BUY",
            c["symbol"],
            (
                f"PAPER {c['side']} {LEVERAGE}X"
                f" | Skor {c['score']}"
                f" | {c['reason']}"
            )
        )


def update_self_review(state):
    trades = state.get("closed_trades", [])

    if not trades:
        state["self_review"] = {
            "trades": 0,
            "brier_score": None,
            "win_rate": None
        }
        return

    recent = trades[-100:]

    valid = [
        x for x in recent
        if is_finite(x.get("confidence", -1))
        and 0 <= float(x.get("confidence", -1)) <= 1
    ]

    brier = None

    if valid:
        brier = sum(
            (
                float(x["confidence"])
                - int(x["outcome"])
            ) ** 2
            for x in valid
        ) / len(valid)

    state["self_review"] = {
        "trades": len(recent),
        "brier_score": (
            round(brier, 4)
            if brier is not None else None
        ),
        "win_rate": round(
            sum(
                int(x.get("outcome", 0))
                for x in recent
            ) / len(recent),
            4
        ),
        "updated_at": datetime.now(timezone.utc).isoformat()
    }


def main():
    state = load_state()

    try:
        start_daily_risk_tracking(state)

        markets, ticker_map = get_usdt_swap_markets()

        if not markets:
            raise RuntimeError(
                "OKX USDT swap piyasasi bulunamadi"
            )

        update_positions(state, ticker_map)

        daily_halted = daily_risk_check(state)
        kill_switch, drawdown = global_drawdown_check(state)

        candidates = []
        btc_direction = get_btc_direction()
        module_stats = create_module_stats()

        for market in markets:
            try:
                result = analyze_market(
                    market,
                    state,
                    btc_direction,
                    module_stats
                )

                if result:
                    candidates.append(result)

            except Exception as error:
                add_log(
                    state,
                    "WARN",
                    market["instId"],
                    str(error)[:120]
                )

        candidates.sort(
            key=lambda x: (
                x["score"],
                x["setup_quality"],
                x["volume_ratio"]
            ),
            reverse=True
        )

        trading_halted = daily_halted or kill_switch

        if not trading_halted:
            open_positions(state, candidates)
        else:
            add_log(
                state,
                "HALT",
                "RISK",
                "Risk veto: yeni paper pozisyon acilmadi"
            )

        update_self_review(state)

        state["last_update"] = datetime.now(
            timezone.utc
        ).isoformat()

        state["module_status"] = get_module_status(module_stats)

        active_modules = sum(
            1 for x in state["module_status"]
            if x["evaluated"] > 0
        )

        state["engine"] = {
            "exchange": "OKX",
            "mode": "PAPER",
            "status": (
                "KILL_SWITCH"
                if kill_switch
                else "RUNNING"
            ),
            "markets_scanned": len(markets),
            "signals_found": len(candidates),
            "leverage": LEVERAGE,
            "analysis_modules": len(ANALYSIS_MODULES),
            "modules_evaluated": active_modules,
            "daily_halted": daily_halted,
            "kill_switch": kill_switch,
            "drawdown_pct": round(drawdown, 2),
            "btc_direction": (
                "LONG" if btc_direction == 1
                else "SHORT" if btc_direction == -1
                else "NEUTRAL"
            )
        }

        equity = calculate_equity(state)

        state["history"].append(round(equity, 2))
        state["history"] = state["history"][-150:]

        add_log(
            state,
            "SCAN",
            "OKX",
            (
                f"{len(markets)} piyasa"
                f" | {len(candidates)} sinyal"
                f" | BTC {state['engine']['btc_direction']}"
            )
        )

        save_state(state)

        print(
            f"OKX PAPER OK"
            f" | Market: {len(markets)}"
            f" | Signals: {len(candidates)}"
            f" | Positions: {len(state['positions'])}"
            f" | Modules: {active_modules}/19"
            f" | Equity: {equity:.2f}"
            f" | DD: {drawdown:.2f}%"
        )

    except Exception as error:
        add_log(
            state,
            "ERR",
            "OKX",
            str(error)[:150]
        )

        save_state(state)
        raise


if __name__ == "__main__":
    main()