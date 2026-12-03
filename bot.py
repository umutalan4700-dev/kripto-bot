
import json
import os
import time
import urllib.request
from datetime import datetime, timezone

# =========================================================
# GROK QUANT DESK - OKX MARKET ENGINE
# İlk aşama: güvenli sanal (paper) işlem motoru
# =========================================================

BASE_URL = "https://eea.okx.com"
STATE_FILE = "state.json"

START_BALANCE = 10000.0
LEVERAGE = 5
MARGIN_PCT = 0.08
MAX_POSITIONS = 5
MAX_SCAN = 30

TAKE_PROFIT = 2.8       # Kaldıraçlı pozisyon getirisi %
STOP_LOSS = -1.2
LOCK_TRIGGER = 1.2
LOCK_EXIT = 0.30

TIMEFRAME = "5m"


def now():
    return datetime.now(timezone.utc).astimezone().strftime("%H:%M:%S")


def api_get(path):
    url = BASE_URL + path
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "GROK-QUANT-DESK/1.0"}
    )
    with urllib.request.urlopen(req, timeout=20) as response:
        result = json.loads(response.read().decode("utf-8"))

    if result.get("code") != "0":
        raise RuntimeError(result.get("msg", "OKX API error"))

    return result.get("data", [])


def load_state():
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                state = json.load(f)
        except Exception:
            raise RuntimeError(
                "state.json okunamadi. Dosyayi sifirlamak yerine kontrol et."
            )
    else:
        state = {}

    state.setdefault("balance", START_BALANCE)
    state.setdefault("wins", 0)
    state.setdefault("losses", 0)
    state.setdefault("positions", [])
    state.setdefault("logs", [])
    state.setdefault("candles", {})
    state.setdefault("history", [START_BALANCE])

    return state


def save_state(state):
    temp_file = STATE_FILE + ".tmp"
    with open(temp_file, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2, ensure_ascii=False)
    os.replace(temp_file, STATE_FILE)


def add_log(state, action, symbol, reason, pnl=""):
    state["logs"].insert(0, {
        "time": now(),
        "action": action,
        "symbol": symbol,
        "reason": reason,
        "pnl": pnl
    })
    state["logs"] = state["logs"][:50]


def get_usdt_swap_markets():
    instruments = api_get("/api/v5/public/instruments?instType=SWAP")
    tickers = api_get("/api/v5/market/tickers?instType=SWAP")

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

    markets.sort(key=lambda x: x["volume"], reverse=True)
    return markets[:MAX_SCAN], ticker_map


def get_candles(inst_id):
    path = (
        "/api/v5/market/candles"
        f"?instId={inst_id}&bar={TIMEFRAME}&limit=100"
    )
    rows = api_get(path)

    # OKX mumlari yeninden eskiye gelir; eskiden yeniye sirala.
    rows.reverse()

    candles = []
    for row in rows:
        try:
            candles.append([
                float(row[1]),  # open
                float(row[2]),  # high
                float(row[3]),  # low
                float(row[4]),  # close
                float(row[7]) if len(row) > 7 else float(row[5])
            ])
        except (ValueError, TypeError, IndexError):
            continue

    return candles


def ema(values, period):
    if not values:
        return []
    alpha = 2 / (period + 1)
    result = [values[0]]
    for value in values[1:]:
        result.append(alpha * value + (1 - alpha) * result[-1])
    return result


def calculate_rsi(values, period=14):
    if len(values) <= period:
        return 50.0

    changes = [
        values[i] - values[i - 1]
        for i in range(1, len(values))
    ]

    gains = [max(x, 0) for x in changes]
    losses = [max(-x, 0) for x in changes]

    avg_gain = sum(gains[-period:]) / period
    avg_loss = sum(losses[-period:]) / period

    if avg_loss == 0:
        return 100.0 if avg_gain > 0 else 50.0

    rs = avg_gain / avg_loss
    return 100 - (100 / (1 + rs))


def analyze_market(market, state):
    inst_id = market["instId"]
    candles = get_candles(inst_id)

    if len(candles) < 30:
        return None

    # Son mum tamamlanmamis olabilir; onceki tamamlanmis mumu kullan.
    closed = candles[:-1]
    if len(closed) < 25:
        return None

    closes = [c[3] for c in closed]
    volumes = [c[4] for c in closed]

    ema9 = ema(closes, 9)[-1]
    ema21 = ema(closes, 21)[-1]
    rsi = calculate_rsi(closes)
    price = closes[-1]

    avg_volume = sum(volumes[-20:]) / 20
    current_volume = volumes[-1]
    volume_ratio = current_volume / avg_volume if avg_volume else 0

    side = None
    score = 0

    if ema9 > ema21 and 50 <= rsi <= 68:
        side = "LONG"
        score = 50 + (rsi - 50) + min(volume_ratio * 5, 15)

    elif ema9 < ema21 and 32 <= rsi <= 50:
        side = "SHORT"
        score = 50 + (50 - rsi) + min(volume_ratio * 5, 15)

    coin = inst_id.replace("-USDT-SWAP", "")

    # Eski HTML grafiğinin beklediği mum formatı korunur.
    state["candles"][coin] = candles[-24:]

    if not side:
        return None

    return {
        "symbol": coin,
        "full": inst_id,
        "side": side,
        "price": market["price"],
        "score": round(score, 2),
        "reason": (
            f"5M EMA9/21 | RSI {rsi:.1f} | "
            f"Hacim {volume_ratio:.1f}x"
        )
    }


def close_position(state, position, reason):
    pnl_percent = float(position.get("pnl", 0))
    margin = float(position["margin"])
    profit = margin * pnl_percent / 100

    # Teminat + net kar/zarar bakiyeye geri eklenir.
    state["balance"] += max(0, margin + profit)

    if profit > 0:
        state["wins"] += 1
        action = "SELL"
        pnl_text = f"+${profit:.2f}"
    else:
        state["losses"] += 1
        action = "STOP"
        pnl_text = f"-${abs(profit):.2f}"

    add_log(state, action, position["symbol"], reason, pnl_text)


def update_positions(state, ticker_map):
    remaining = []

    for position in state["positions"]:
        inst_id = position["full"]
        ticker = ticker_map.get(inst_id)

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

        raw_change = (current - entry) / entry * 100

        if position["side"] == "SHORT":
            raw_change *= -1

        pnl = raw_change * LEVERAGE
        position["curr"] = current
        position["pnl"] = pnl

        if pnl >= LOCK_TRIGGER and not position.get("lock"):
            position["lock"] = True
            add_log(
                state, "LOCK", position["symbol"],
                "Kar koruma seviyesi etkin"
            )

        if pnl >= TAKE_PROFIT:
            close_position(state, position, "Kar hedefi")
        elif position.get("lock") and pnl <= LOCK_EXIT:
            close_position(state, position, "Korunan kar seviyesi")
        elif pnl <= STOP_LOSS:
            close_position(state, position, "Zarar durdur")
        else:
            remaining.append(position)

    state["positions"] = remaining


def open_positions(state, candidates):
    open_symbols = {
        p["symbol"] for p in state["positions"]
    }

    for candidate in candidates:
        if len(state["positions"]) >= MAX_POSITIONS:
            break

        if candidate["symbol"] in open_symbols:
            continue

        margin = min(
            float(state["balance"]) * MARGIN_PCT,
            100.0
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
            "pnl": 0.0,
            "lock": False
        })

        open_symbols.add(candidate["symbol"])

        add_log(
            state,
            "BUY",
            candidate["symbol"],
            f"PAPER {candidate['side']} {LEVERAGE}X | "
            f"Skor {candidate['score']} | {candidate['reason']}"
        )


def main():
    state = load_state()

    try:
        markets, ticker_map = get_usdt_swap_markets()

        if not markets:
            raise RuntimeError("OKX USDT swap piyasasi bulunamadi")

        update_positions(state, ticker_map)

        candidates = []

        for market in markets:
            try:
                result = analyze_market(market, state)
                if result:
                    candidates.append(result)
            except Exception as error:
                add_log(
                    state, "WARN",
                    market["instId"],
                    str(error)[:100]
                )

            time.sleep(0.12)

        candidates.sort(
            key=lambda item: item["score"],
            reverse=True
        )

        open_positions(state, candidates)

        state["last_update"] = datetime.now(
            timezone.utc
        ).isoformat()

        state["engine"] = {
            "exchange": "OKX",
            "mode": "PAPER",
            "status": "RUNNING",
            "markets_scanned": len(markets),
            "signals_found": len(candidates),
            "leverage": LEVERAGE
        }

        # Son bakiyeyi grafik gecmisi icin sakla.
        equity = state["balance"] + sum(
            p["margin"] * (1 + p["pnl"] / 100)
            for p in state["positions"]
        )
        state["history"].append(round(equity, 2))
        state["history"] = state["history"][-100:]

        add_log(
            state,
            "SCAN",
            "OKX",
            f"{len(markets)} piyasa tarandi, "
            f"{len(candidates)} sinyal bulundu"
        )

        save_state(state)

        print(
            f"OKX OK | Market: {len(markets)} | "
            f"Signals: {len(candidates)} | "
            f"Positions: {len(state['positions'])}"
        )

    except Exception as error:
        add_log(state, "ERR", "OKX", str(error)[:120])
        save_state(state)
        raise


if __name__ == "__main__":
    main()
