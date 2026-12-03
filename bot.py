
import json
import os
import time
import urllib.request
from datetime import datetime, timezone

# ============================================================
# GROK QUANT DESK — OKX PAPER ENGINE
# 16 teknik kontrol | 3 zaman dilimi | Risk yonetimi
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

MIN_SCORE = 75.0
MIN_VOLUME_RATIO = 1.0
MIN_VOTES = 12

DAILY_LOSS_LIMIT = 2.0

ESTIMATED_ROUND_TRIP_COST_NOTIONAL_PCT = 0.14
ESTIMATED_COST_ON_MARGIN_PCT = (
    ESTIMATED_ROUND_TRIP_COST_NOTIONAL_PCT * LEVERAGE
)

RISK_TRACKING_VERSION = 2

# Gercek analiz kontrolleri. Arayuz bu listeyi dinamik okuyabilir.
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
    {"id": "volatility", "name": "Volatilite Filtresi"}
]


def now():
    return datetime.now(timezone.utc).astimezone().strftime("%H:%M:%S")


def today():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def api_get(path):
    url = BASE_URL + path
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "GROK-QUANT-DESK/2.1"}
    )

    with urllib.request.urlopen(request, timeout=20) as response:
        result = json.loads(response.read().decode("utf-8"))

    if result.get("code") != "0":
        raise RuntimeError(result.get("msg", "OKX API error"))

    return result.get("data", [])


def load_state():
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, "r", encoding="utf-8") as file:
            state = json.load(file)
    else:
        state = {}

    state.setdefault("balance", START_BALANCE)
    state.setdefault("wins", 0)
    state.setdefault("losses", 0)
    state.setdefault("positions", [])
    state.setdefault("logs", [])
    state.setdefault("candles", {})
    state.setdefault("history", [START_BALANCE])

    if not isinstance(state["positions"], list):
        raise RuntimeError("state.json positions alani hatali.")

    if not isinstance(state["logs"], list):
        raise RuntimeError("state.json logs alani hatali.")

    if not isinstance(state["candles"], dict):
        state["candles"] = {}

    if not isinstance(state["history"], list):
        state["history"] = [float(state["balance"])]

    return state


def save_state(state):
    temp_file = STATE_FILE + ".tmp"

    with open(temp_file, "w", encoding="utf-8") as file:
        json.dump(state, file, indent=2, ensure_ascii=False)

    os.replace(temp_file, STATE_FILE)


def add_log(state, action, symbol, reason, pnl=""):
    state["logs"].insert(0, {
        "time": now(),
        "action": action,
        "symbol": symbol,
        "reason": str(reason)[:180],
        "pnl": pnl
    })

    state["logs"] = state["logs"][:50]


def create_module_stats():
    stats = {}

    for module in ANALYSIS_MODULES:
        stats[module["id"]] = {
            "id": module["id"],
            "name": module["name"],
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

    return stats


def record_vote(module_stats, module_id, vote):
    item = module_stats[module_id]

    item["evaluated"] += 1
    item["status"] = "ACTIVE"

    if vote == 1:
        item["long"] += 1
        item["last_signal"] = "LONG"
        item["last_result"] = "LONG"

    elif vote == -1:
        item["short"] += 1
        item["last_signal"] = "SHORT"
        item["last_result"] = "SHORT"

    else:
        item["neutral"] += 1
        item["last_signal"] = "NEUTRAL"
        item["last_result"] = "NEUTRAL"


def record_filter(module_stats, module_id, passed):
    item = module_stats[module_id]

    item["evaluated"] += 1
    item["status"] = "ACTIVE"

    if passed:
        item["passed"] += 1
        item["last_result"] = "PASS"
    else:
        item["failed"] += 1
        item["last_result"] = "FAIL"

    item["last_signal"] = item["last_result"]


def get_module_status(module_stats):
    result = []

    for module in ANALYSIS_MODULES:
        item = module_stats[module["id"]]
        result.append(dict(item))

    return result


def get_usdt_swap_markets():
    instruments = api_get(
        "/api/v5/public/instruments?instType=SWAP"
    )

    tickers = api_get(
        "/api/v5/market/tickers?instType=SWAP"
    )

    ticker_map = {
        item["instId"]: item
        for item in tickers
        if item.get("last")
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

        ticker = ticker_map[inst_id]

        try:
            price = float(ticker["last"])
            volume = float(ticker.get("volCcy24h", 0))
        except (ValueError, TypeError):
            continue

        if price <= 0 or volume <= 0:
            continue

        markets.append({
            "instId": inst_id,
            "price": price,
            "volume": volume
        })

    markets.sort(
        key=lambda item: item["volume"],
        reverse=True
    )

    return markets[:MAX_SCAN], ticker_map


def get_candles(inst_id, timeframe):
    path = (
        "/api/v5/market/candles"
        f"?instId={inst_id}&bar={timeframe}&limit=100"
    )

    rows = api_get(path)

    time.sleep(0.12)

    rows.reverse()
    candles = []

    for row in rows:
        try:
            if len(row) > 8 and str(row[8]) != "1":
                continue

            candles.append({
                "time": int(row[0]),
                "open": float(row[1]),
                "high": float(row[2]),
                "low": float(row[3]),
                "close": float(row[4]),
                "volume": (
                    float(row[7])
                    if len(row) > 7
                    else float(row[5])
                )
            })

        except (ValueError, TypeError, IndexError):
            continue

    return candles


def ema(values, period):
    if len(values) < period:
        return []

    alpha = 2.0 / (period + 1.0)
    result = [values[0]]

    for value in values[1:]:
        result.append(
            alpha * value + (1 - alpha) * result[-1]
        )

    return result


def calculate_rsi(values, period=14):
    if len(values) <= period:
        return 50.0

    changes = [
        values[index] - values[index - 1]
        for index in range(1, len(values))
    ]

    gains = [max(change, 0) for change in changes]
    losses = [max(-change, 0) for change in changes]

    avg_gain = sum(gains[-period:]) / period
    avg_loss = sum(losses[-period:]) / period

    if avg_loss == 0:
        return 100.0 if avg_gain > 0 else 50.0

    rs = avg_gain / avg_loss
    return 100 - (100 / (1 + rs))


def calculate_macd(values):
    fast = ema(values, 12)
    slow = ema(values, 26)

    if not fast or not slow:
        return 0.0, 0.0

    macd_line = [
        fast[index] - slow[index]
        for index in range(len(values))
    ]

    signal_line = ema(macd_line, 9)

    if not signal_line:
        return 0.0, 0.0

    return macd_line[-1], signal_line[-1]


def calculate_atr(candles, period=14):
    if len(candles) <= period:
        return 0.0

    true_ranges = []

    for index in range(1, len(candles)):
        current = candles[index]
        previous = candles[index - 1]

        true_range = max(
            current["high"] - current["low"],
            abs(current["high"] - previous["close"]),
            abs(current["low"] - previous["close"])
        )

        true_ranges.append(true_range)

    return sum(true_ranges[-period:]) / period


def timeframe_direction(candles):
    if len(candles) < 30:
        return 0

    closes = [candle["close"] for candle in candles]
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
        candles = get_candles("BTC-USDT-SWAP", "1H")
        return timeframe_direction(candles)
    except Exception:
        return 0


def save_market_candles(state, inst_id, candles):
    """Grafik verisini sinyal olusmasini beklemeden kaydet."""
    if len(candles) < 2:
        return

    coin = inst_id.replace("-USDT-SWAP", "")

    state["candles"][coin] = [
        [
            item["open"],
            item["high"],
            item["low"],
            item["close"],
            item["volume"]
        ]
        for item in candles[-60:]
    ]


def analyze_market(market, state, btc_direction, module_stats):
    inst_id = market["instId"]

    candles_5m = get_candles(inst_id, "5m")

    # Mumlar sinyal olmasa bile grafik icin saklanir.
    save_market_candles(state, inst_id, candles_5m)

    candles_15m = get_candles(inst_id, "15m")
    candles_1h = get_candles(inst_id, "1H")

    if (
        len(candles_5m) < 35
        or len(candles_15m) < 30
        or len(candles_1h) < 30
    ):
        return None

    closes = [item["close"] for item in candles_5m]
    highs = [item["high"] for item in candles_5m]
    lows = [item["low"] for item in candles_5m]
    volumes = [item["volume"] for item in candles_5m]

    price = closes[-1]

    if price <= 0:
        return None

    fast_ema = ema(closes, 9)
    slow_ema = ema(closes, 21)

    if not fast_ema or not slow_ema:
        return None

    rsi = calculate_rsi(closes)
    macd, macd_signal = calculate_macd(closes)

    avg_volume = sum(volumes[-21:-1]) / 20
    volume_ratio = (
        volumes[-1] / avg_volume
        if avg_volume > 0 else 0
    )

    atr = calculate_atr(candles_5m)
    atr_percent = (atr / price) * 100

    # 16. Volatilite uygunlugu: yon oyu degil, risk filtresi.
    volatility_ok = 0.05 <= atr_percent <= 2.0
    record_filter(module_stats, "volatility", volatility_ok)

    previous_high = max(highs[-21:-1])
    previous_low = min(lows[-21:-1])

    candle = candles_5m[-1]
    candle_range = candle["high"] - candle["low"]
    body = candle["close"] - candle["open"]

    close_position = (
        (candle["close"] - candle["low"]) / candle_range
        if candle_range > 0 else 0.5
    )

    direction_15m = timeframe_direction(candles_15m)
    direction_1h = timeframe_direction(candles_1h)

    votes = []

    # 1. 5m EMA trend
    votes.append(
        1 if fast_ema[-1] > slow_ema[-1]
        else -1 if fast_ema[-1] < slow_ema[-1]
        else 0
    )

    # 2. 15m trend
    votes.append(direction_15m)

    # 3. 1h trend
    votes.append(direction_1h)

    # 4. RSI
    votes.append(
        1 if 52 <= rsi <= 68
        else -1 if 32 <= rsi <= 48
        else 0
    )

    # 5. MACD
    votes.append(
        1 if macd > macd_signal and macd > 0
        else -1 if macd < macd_signal and macd < 0
        else 0
    )

    # 6. Hacim onayi
    votes.append(
        1 if volume_ratio >= MIN_VOLUME_RATIO and body > 0
        else -1 if volume_ratio >= MIN_VOLUME_RATIO and body < 0
        else 0
    )

    # 7. Mum govdesi
    votes.append(
        1 if body > 0
        else -1 if body < 0
        else 0
    )

    # 8. Mum kapanis konumu
    votes.append(
        1 if close_position >= 0.70
        else -1 if close_position <= 0.30
        else 0
    )

    # 9. Onceki aralik kirilimi
    votes.append(
        1 if price > previous_high
        else -1 if price < previous_low
        else 0
    )

    # 10. EMA egimi
    votes.append(
        1 if fast_ema[-1] > fast_ema[-4]
        else -1 if fast_ema[-1] < fast_ema[-4]
        else 0
    )

    # 11. Fiyat EMA9 ustunde mi?
    votes.append(
        1 if price > fast_ema[-1]
        else -1 if price < fast_ema[-1]
        else 0
    )

    # 12. Fiyat EMA21 ustunde mi?
    votes.append(
        1 if price > slow_ema[-1]
        else -1 if price < slow_ema[-1]
        else 0
    )

    # 13. RSI momentumu
    previous_rsi = calculate_rsi(closes[:-3])

    votes.append(
        1 if rsi > previous_rsi + 1
        else -1 if rsi < previous_rsi - 1
        else 0
    )

    # 14. Son salinim yapisi
    recent_highs = highs[-6:]
    recent_lows = lows[-6:]

    votes.append(
        1 if (
            recent_highs[-1] > recent_highs[0]
            and recent_lows[-1] > recent_lows[0]
        )
        else -1 if (
            recent_highs[-1] < recent_highs[0]
            and recent_lows[-1] < recent_lows[0]
        )
        else 0
    )

    # 15. BTC yonu
    votes.append(btc_direction)

    # Ilk 15 kontrolun gercek sonucunu kaydet.
    vote_module_ids = [
        "ema_trend",
        "trend_15m",
        "trend_1h",
        "rsi",
        "macd",
        "volume",
        "candle_body",
        "close_position",
        "breakout",
        "ema_slope",
        "price_ema9",
        "price_ema21",
        "rsi_momentum",
        "swing_structure",
        "btc_direction"
    ]

    for module_id, vote in zip(vote_module_ids, votes):
        record_vote(module_stats, module_id, vote)

    # Volatilite uygun degilse yeni sinyal arama.
    if not volatility_ok:
        return None

    bullish_votes = sum(1 for vote in votes if vote == 1)
    bearish_votes = sum(1 for vote in votes if vote == -1)

    side = None
    vote_count = 0

    if bullish_votes >= MIN_VOTES:
        side = "LONG"
        vote_count = bullish_votes

    elif bearish_votes >= MIN_VOTES:
        side = "SHORT"
        vote_count = bearish_votes

    if side is None:
        return None

    score = round((vote_count / 16) * 100, 2)

    if side == "LONG" and (
        direction_15m != 1 or direction_1h != 1
    ):
        return None

    if side == "SHORT" and (
        direction_15m != -1 or direction_1h != -1
    ):
        return None

    if side == "LONG" and btc_direction == -1:
        return None

    if side == "SHORT" and btc_direction == 1:
        return None

    if score < MIN_SCORE:
        return None

    if volume_ratio < MIN_VOLUME_RATIO:
        return None

    coin = inst_id.replace("-USDT-SWAP", "")

    return {
        "symbol": coin,
        "full": inst_id,
        "side": side,
        "price": market["price"],
        "score": score,
        "votes": vote_count,
        "volume_ratio": round(volume_ratio, 2),
        "rsi": round(rsi, 1),
        "reason": (
            f"16 kontrol: {vote_count}/16"
            f" | RSI {rsi:.1f}"
            f" | Hacim {volume_ratio:.1f}x"
            f" | 15m/1h onayli"
        )
    }


def calculate_equity(state):
    equity = float(state["balance"])

    for position in state["positions"]:
        margin = float(position.get("margin", 0))
        pnl = float(position.get("pnl", 0))
        equity += margin * (1 + pnl / 100)

    return equity


def start_daily_risk_tracking(state):
    current_day = today()

    if (
        state.get("risk_day") != current_day
        or state.get("risk_tracking_version") != RISK_TRACKING_VERSION
        or "daily_start_equity" not in state
    ):
        state["risk_day"] = current_day
        state["daily_start_equity"] = calculate_equity(state)
        state["daily_halted"] = False
        state["risk_tracking_version"] = RISK_TRACKING_VERSION

        add_log(
            state,
            "INFO",
            "RISK",
            "Gunluk baslangic ozsermayesi kaydedildi"
        )


def daily_risk_check(state):
    equity = calculate_equity(state)

    start_equity = float(
        state.get("daily_start_equity", equity)
    )

    if start_equity <= 0:
        return True

    daily_change = (
        (equity - start_equity) / start_equity
    ) * 100

    if daily_change <= -DAILY_LOSS_LIMIT:
        if not state.get("daily_halted"):
            add_log(
                state,
                "HALT",
                "RISK",
                f"Gunluk zarar limiti: {daily_change:.2f}%"
            )

        state["daily_halted"] = True

    return bool(state.get("daily_halted"))


def close_position(state, position, reason):
    pnl_percent = float(position.get("pnl", 0))
    margin = float(position["margin"])

    profit = margin * pnl_percent / 100

    state["balance"] += max(0, margin + profit)

    if profit > 0:
        state["wins"] += 1
        action = "SELL"
        pnl_text = f"+${profit:.2f}"
    else:
        state["losses"] += 1
        action = "STOP"
        pnl_text = f"-${abs(profit):.2f}"

    add_log(
        state,
        action,
        position["symbol"],
        reason,
        pnl_text
    )


def update_positions(state, ticker_map):
    remaining = []

    for position in state["positions"]:
        ticker = ticker_map.get(position.get("full"))

        if not ticker:
            remaining.append(position)
            continue

        try:
            current = float(ticker["last"])
            entry = float(position["entry"])
        except (ValueError, TypeError, KeyError):
            remaining.append(position)
            continue

        if entry <= 0:
            remaining.append(position)
            continue

        raw_change = ((current - entry) / entry) * 100

        if position.get("side") == "SHORT":
            raw_change *= -1

        pnl = raw_change * LEVERAGE

        cost = float(position.get("estimated_cost_pct", 0))
        pnl -= cost

        position["curr"] = current
        position["pnl"] = pnl

        if pnl >= LOCK_TRIGGER and not position.get("lock"):
            position["lock"] = True

            add_log(
                state,
                "LOCK",
                position["symbol"],
                "Kar koruma seviyesi etkin"
            )

        if pnl >= TAKE_PROFIT:
            close_position(
                state,
                position,
                "Kar hedefi"
            )

        elif position.get("lock") and pnl <= LOCK_EXIT:
            close_position(
                state,
                position,
                "Korunan kar seviyesi"
            )

        elif pnl <= STOP_LOSS:
            close_position(
                state,
                position,
                "Zarar durdur"
            )

        else:
            remaining.append(position)

    state["positions"] = remaining


def open_positions(state, candidates):
    open_symbols = {
        position["symbol"]
        for position in state["positions"]
    }

    for candidate in candidates:
        if len(state["positions"]) >= MAX_POSITIONS:
            break

        if candidate["symbol"] in open_symbols:
            continue

        margin = min(
            MARGIN_PER_TRADE,
            float(state["balance"])
        )

        if margin < 10:
            break

        state["balance"] -= margin

        state["positions"].append({
            "symbol": candidate["symbol"],
            "full": candidate["full"],
            "side": candidate["side"],
            "entry": candidate["price"],
            "curr": candidate["price"],
            "margin": margin,
            "pnl": -ESTIMATED_COST_ON_MARGIN_PCT,
            "lock": False,
            "estimated_cost_pct": ESTIMATED_COST_ON_MARGIN_PCT
        })

        open_symbols.add(candidate["symbol"])

        add_log(
            state,
            "BUY",
            candidate["symbol"],
            (
                f"PAPER {candidate['side']} {LEVERAGE}X"
                f" | Skor {candidate['score']}"
                f" | {candidate['reason']}"
            )
        )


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

        trading_halted = daily_risk_check(state)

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
            key=lambda item: item["score"],
            reverse=True
        )

        if not trading_halted:
            open_positions(state, candidates)
        else:
            add_log(
                state,
                "HALT",
                "RISK",
                "Gunluk limit nedeniyle yeni islem acilmadi"
            )

        state["last_update"] = datetime.now(
            timezone.utc
        ).isoformat()

        # Her tarama sonrasi gercek modul istatistikleri.
        state["module_status"] = get_module_status(module_stats)

        active_modules = sum(
            1 for item in state["module_status"]
            if item["evaluated"] > 0
        )

        state["engine"] = {
            "exchange": "OKX",
            "mode": "PAPER",
            "status": "RUNNING",
            "markets_scanned": len(markets),
            "signals_found": len(candidates),
            "leverage": LEVERAGE,
            "analysis_modules": len(ANALYSIS_MODULES),
            "modules_evaluated": active_modules,
            "daily_halted": trading_halted,
            "btc_direction": (
                "LONG" if btc_direction == 1
                else "SHORT" if btc_direction == -1
                else "NEUTRAL"
            )
        }

        equity = calculate_equity(state)

        state["history"].append(round(equity, 2))
        state["history"] = state["history"][-100:]

        add_log(
            state,
            "SCAN",
            "OKX",
            (
                f"{len(markets)} piyasa tarandi"
                f" | {len(candidates)} guclu sinyal"
                f" | BTC: {state['engine']['btc_direction']}"
            )
        )

        save_state(state)

        print(
            "OKX PAPER OK"
            f" | Market: {len(markets)}"
            f" | Signals: {len(candidates)}"
            f" | Positions: {len(state['positions'])}"
            f" | Modules: {active_modules}/{len(ANALYSIS_MODULES)}"
            f" | Equity: {equity:.2f}"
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
