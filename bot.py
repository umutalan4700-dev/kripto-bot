import json
import math
import os
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

# ============================================================
# GROK QUANT DESK - OKX PAPER ENGINE V5
# Trend takip + pullback/breakout girisi, ATR tabanli cikis
# SADECE SANAL ISLEM - GERCEK EMIR GONDERMEZ
# ============================================================

BASE_URL = "https://eea.okx.com"
STATE_FILE = "state.json"

# ---------------- Genel ----------------
START_BALANCE = 10000.0
LEVERAGE = 3
MAX_SCAN = 40
MIN_USD_VOLUME = 20_000_000      # 24s hacmi bunun altindaki coinler taranmaz
MAX_POSITIONS = 4
MAX_PER_SIDE = 2                 # ayni yonde en fazla 2 pozisyon (korelasyon)

# ---------------- Pozisyon boyutu ----------------
RISK_PER_TRADE_PCT = 0.5         # islem basina ozsermayenin %0.5'i riske edilir
MAX_MARGIN_PCT = 10.0            # tek islemde marjin ozsermayenin en fazla %10'u
MIN_MARGIN = 10.0

# ---------------- Giris filtreleri ----------------
MIN_ADX = 22.0
MIN_VOL_RATIO = 1.2
MIN_ATR_PCT = 0.20               # 15m ATR / fiyat (%)
MAX_ATR_PCT = 1.50
MAX_EXTENSION_ATR = 2.5          # fiyat EMA21'den 2.5 ATR'den fazla uzaksa kovalama
MAX_SPREAD_PCT = 0.05
MAX_ABS_FUNDING = 0.0005         # 8 saatlik %0.05
MAX_ORDERBOOK_OPPOSE = 0.25

# ---------------- Cikis (fiyat/ATR bazli) ----------------
SL_ATR = 1.5
TP_ATR = 2.6
BE_TRIGGER_R = 1.0               # 1R kar olunca stop basabasa (maliyet dahil) cekilir
TRAIL_START_R = 1.5              # 1.5R'den sonra iz suren stop
TRAIL_ATR = 1.2
MAX_HOLD_HOURS = 12
MAX_SL_PCT = 2.0                 # fiyat bazli stop mesafesi ust siniri
MIN_TP_COST_MULT = 3.0           # hedef, round-trip maliyetin en az 3 kati olmali
COOLDOWN_MINUTES = 90            # zarardan sonra ayni coine bekleme

# ---------------- Maliyet (nominal uzerinden, kapanista dusulur) ----------------
FEE_PCT_PER_SIDE = 0.05
SLIPPAGE_PCT_PER_SIDE = 0.03
ROUND_TRIP_COST_PCT = 2 * (FEE_PCT_PER_SIDE + SLIPPAGE_PCT_PER_SIDE)   # 0.16

# ---------------- Risk limitleri ----------------
DAILY_LOSS_LIMIT = 2.0
MAX_DRAWDOWN_LIMIT = 10.0
RISK_TRACKING_VERSION = 5

ANALYSIS_MODULES = [
    {"id": "trend_1h", "name": "1h Trend"},
    {"id": "trend_15m", "name": "15m Trend"},
    {"id": "adx", "name": "ADX Trend Gucu"},
    {"id": "volatility", "name": "Volatilite Filtresi"},
    {"id": "volume", "name": "Hacim Onayi"},
    {"id": "rsi", "name": "RSI Filtresi"},
    {"id": "entry_trigger", "name": "Giris Tetigi"},
    {"id": "btc_direction", "name": "BTC Yon Kontrolu"},
    {"id": "spread", "name": "Spread / Order Book"},
    {"id": "funding", "name": "Funding Rate"},
    # --- onay modulleri (oy verir; en az MIN_SOFT_AGREE tanesi ayni yonde olmali)
    {"id": "macd", "name": "MACD Momentum"},
    {"id": "obv_flow", "name": "OBV Para Akisi"},
    {"id": "bollinger", "name": "Bollinger Konumu"},
    {"id": "vwap", "name": "VWAP Konumu"},
    {"id": "candle_strength", "name": "Mum Gucu"},
    {"id": "ema_slope", "name": "EMA21 Egimi"},
    {"id": "swing_structure", "name": "Salinim Yapisi"},
    {"id": "trend_4h", "name": "4h Trend"},
    {"id": "orderbook_flow", "name": "Order Book Akisi"},
]

MIN_SOFT_AGREE = 5               # 9 onay modulunden en az 5'i giris yonunde olmali
MAX_SOFT_OPPOSE = 2              # en fazla 2'si ters yonde olabilir


# ============================================================
# Yardimcilar
# ============================================================

def is_finite(value):
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError, OverflowError):
        return False


def now():
    return datetime.now(timezone.utc).astimezone().strftime("%H:%M:%S")


def today():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def utcnow():
    return datetime.now(timezone.utc)


def api_get(path):
    request = urllib.request.Request(
        BASE_URL + path,
        headers={"User-Agent": "GROK-QUANT-DESK/5.0"}
    )

    with urllib.request.urlopen(request, timeout=15) as response:
        result = json.loads(response.read().decode("utf-8"))

    if not isinstance(result, dict) or result.get("code") != "0":
        raise RuntimeError(
            result.get("msg", "OKX API gecersiz yanit")
            if isinstance(result, dict) else "OKX API yaniti gecersiz"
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
            raise RuntimeError("state.json gecersiz; veri sifirlanmadi.")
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
        "kill_switch": False,
        "cooldowns": {},
        "entry_candles": {},
    }

    for key, value in defaults.items():
        state.setdefault(key, value)

    for key, expected in (
        ("positions", list),
        ("logs", list),
        ("candles", dict),
        ("history", list),
        ("closed_trades", list),
        ("cooldowns", dict),
        ("entry_candles", dict),
    ):
        if not isinstance(state.get(key), expected):
            raise RuntimeError(
                f"state.json {key} alani gecersiz; veri korunarak durduruldu."
            )

    if not is_finite(state.get("balance")):
        raise RuntimeError("state.json bakiyesi gecersiz; veri sifirlanmadi.")

    state["balance"] = float(state["balance"])
    return state


def save_state(state):
    temp = STATE_FILE + ".tmp"

    with open(temp, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2, ensure_ascii=False, allow_nan=False)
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


# ============================================================
# Panel icin modul istatistikleri
# ============================================================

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


# ============================================================
# Piyasa verisi
# ============================================================

def get_usdt_swap_markets():
    instruments = api_get("/api/v5/public/instruments?instType=SWAP")
    tickers = api_get("/api/v5/market/tickers?instType=SWAP")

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
            base_volume = float(ticker.get("volCcy24h", 0))
            usd_volume = base_volume * price

            if (
                is_finite(price)
                and is_finite(usd_volume)
                and price > 0
                and usd_volume >= MIN_USD_VOLUME
            ):
                markets.append({
                    "instId": inst_id,
                    "price": price,
                    "volume": usd_volume
                })

        except (ValueError, TypeError, KeyError):
            continue

    markets.sort(key=lambda x: x["volume"], reverse=True)
    return markets[:MAX_SCAN], ticker_map


def get_candles(inst_id, timeframe):
    safe_id = urllib.parse.quote(inst_id, safe="")

    rows = api_get(
        f"/api/v5/market/candles?instId={safe_id}&bar={timeframe}&limit=100"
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

            values = [candle[k] for k in ("open", "high", "low", "close", "volume")]

            if not all(is_finite(x) for x in values):
                continue

            if (
                min(candle["open"], candle["high"], candle["low"], candle["close"]) <= 0
                or candle["volume"] < 0
                or candle["high"] < max(candle["open"], candle["close"], candle["low"])
                or candle["low"] > min(candle["open"], candle["close"], candle["high"])
            ):
                continue

            result.append(candle)

        except (ValueError, TypeError, IndexError, OverflowError):
            continue

    return result


def save_market_candles(state, inst_id, candles):
    if len(candles) < 2:
        return

    coin = inst_id.replace("-USDT-SWAP", "")

    state["candles"][coin] = [
        [x["open"], x["high"], x["low"], x["close"], x["volume"]]
        for x in candles[-60:]
    ]


# ============================================================
# Indikatorler
# ============================================================

def ema(values, period):
    if len(values) < period:
        return []

    if not all(is_finite(x) for x in values):
        return []

    alpha = 2.0 / (period + 1.0)
    out = [float(values[0])]

    for value in values[1:]:
        out.append(alpha * float(value) + (1 - alpha) * out[-1])

    return out


def calc_rsi(values, period=14):
    if len(values) <= period:
        return 50.0

    changes = [values[i] - values[i - 1] for i in range(1, len(values))]
    gains = [max(x, 0.0) for x in changes]
    losses = [max(-x, 0.0) for x in changes]

    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period

    for i in range(period, len(gains)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period

    if avg_loss <= 0:
        return 100.0 if avg_gain > 0 else 50.0

    value = 100.0 - 100.0 / (1.0 + avg_gain / avg_loss)
    return value if is_finite(value) else 50.0


def calc_atr(candles, period=14):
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

    atr = sum(tr[:period]) / period

    for x in tr[period:]:
        atr = (atr * (period - 1) + x) / period

    return atr if is_finite(atr) else 0.0


def calc_adx(candles, period=14):
    """(adx, +DI, -DI) dondurur."""
    if len(candles) < period * 2 + 1:
        return 0.0, 0.0, 0.0

    trs, pdm, mdm = [], [], []

    for i in range(1, len(candles)):
        c = candles[i]
        p = candles[i - 1]
        up = c["high"] - p["high"]
        down = p["low"] - c["low"]

        pdm.append(up if up > down and up > 0 else 0.0)
        mdm.append(down if down > up and down > 0 else 0.0)
        trs.append(max(
            c["high"] - c["low"],
            abs(c["high"] - p["close"]),
            abs(c["low"] - p["close"])
        ))

    def smooth(values):
        s = sum(values[:period])
        out = [s]
        for x in values[period:]:
            s = s - s / period + x
            out.append(s)
        return out

    str_, sp, sm = smooth(trs), smooth(pdm), smooth(mdm)

    dx = []
    pdi = mdi = 0.0

    for t, p, m in zip(str_, sp, sm):
        if t <= 0:
            dx.append(0.0)
            continue

        pdi = 100.0 * p / t
        mdi = 100.0 * m / t
        total = pdi + mdi
        dx.append(100.0 * abs(pdi - mdi) / total if total > 0 else 0.0)

    if len(dx) < period:
        return 0.0, 0.0, 0.0

    adx = sum(dx[:period]) / period

    for x in dx[period:]:
        adx = (adx * (period - 1) + x) / period

    return adx, pdi, mdi


def trend_dir(candles, fast_p, slow_p):
    if len(candles) < slow_p + 5:
        return 0

    closes = [x["close"] for x in candles]
    fast = ema(closes, fast_p)
    slow = ema(closes, slow_p)

    if not fast or not slow:
        return 0

    if fast[-1] > slow[-1] and closes[-1] > slow[-1] and fast[-1] > fast[-4]:
        return 1

    if fast[-1] < slow[-1] and closes[-1] < slow[-1] and fast[-1] < fast[-4]:
        return -1

    return 0


def calc_macd_hist(values):
    fast = ema(values, 12)
    slow = ema(values, 26)

    if not fast or not slow:
        return 0.0

    line = [f - s for f, s in zip(fast, slow)]
    signal = ema(line, 9)

    return line[-1] - signal[-1] if signal else 0.0


def obv_vote(candles, lookback=10):
    obv = [0.0]

    for i in range(1, len(candles)):
        diff = candles[i]["close"] - candles[i - 1]["close"]
        vol = candles[i]["volume"]
        obv.append(obv[-1] + (vol if diff > 0 else -vol if diff < 0 else 0.0))

    if len(obv) <= lookback:
        return 0

    change = obv[-1] - obv[-1 - lookback]
    return 1 if change > 0 else -1 if change < 0 else 0


def bollinger_vote(closes, period=20):
    if len(closes) < period:
        return 0

    window = closes[-period:]
    mean = sum(window) / period
    sd = (sum((x - mean) ** 2 for x in window) / period) ** 0.5

    if sd <= 0:
        return 0

    lower = mean - 2 * sd
    upper = mean + 2 * sd
    pct_b = (closes[-1] - lower) / (upper - lower)

    if 0.5 <= pct_b <= 0.95:
        return 1
    if 0.05 <= pct_b < 0.5:
        return -1
    return 0   # bandin ucunda: kovalama


def vwap_vote(candles, period=48):
    window = candles[-period:]
    total_vol = sum(x["volume"] for x in window)

    if total_vol <= 0:
        return 0

    vwap = sum((x["high"] + x["low"] + x["close"]) / 3 * x["volume"] for x in window) / total_vol
    last = candles[-1]["close"]
    return 1 if last > vwap else -1 if last < vwap else 0


def candle_strength_vote(candle):
    rng = candle["high"] - candle["low"]

    if rng <= 0:
        return 0

    body = abs(candle["close"] - candle["open"]) / rng
    pos = (candle["close"] - candle["low"]) / rng

    if candle["close"] > candle["open"] and pos >= 0.6 and body >= 0.4:
        return 1
    if candle["close"] < candle["open"] and pos <= 0.4 and body >= 0.4:
        return -1
    return 0


def swing_vote(highs, lows):
    if len(highs) < 10:
        return 0

    if max(highs[-5:]) > max(highs[-10:-5]) and min(lows[-5:]) > min(lows[-10:-5]):
        return 1
    if max(highs[-5:]) < max(highs[-10:-5]) and min(lows[-5:]) < min(lows[-10:-5]):
        return -1
    return 0


def get_btc_direction():
    try:
        return trend_dir(get_candles("BTC-USDT-SWAP", "1H"), 21, 55)
    except Exception:
        return 0


def get_orderbook_and_funding(inst_id):
    result = {"spread_pct": None, "imbalance": 0.0, "funding": None}
    safe_id = urllib.parse.quote(inst_id, safe="")

    try:
        books = api_get(f"/api/v5/market/books?instId={safe_id}&sz=5")

        if books and books[0].get("bids") and books[0].get("asks"):
            bids = books[0]["bids"]
            asks = books[0]["asks"]
            bid = float(bids[0][0])
            ask = float(asks[0][0])
            bid_qty = sum(float(x[1]) for x in bids)
            ask_qty = sum(float(x[1]) for x in asks)
            total = bid_qty + ask_qty
            mid = (ask + bid) / 2

            if bid > 0 and ask > bid and total > 0 and mid > 0:
                result["spread_pct"] = (ask - bid) / mid * 100
                result["imbalance"] = (bid_qty - ask_qty) / total
    except Exception:
        pass

    try:
        funding = api_get(f"/api/v5/public/funding-rate?instId={safe_id}")

        if funding:
            value = float(funding[0].get("fundingRate", 0))
            if is_finite(value):
                result["funding"] = value
    except Exception:
        pass

    return result


# ============================================================
# Sinyal motoru
# ============================================================

def analyze_market(market, state, btc_dir, stats):
    inst_id = market["instId"]

    c15 = get_candles(inst_id, "15m")

    if len(c15) < 60:
        return None

    save_market_candles(state, inst_id, c15)

    opens = [x["open"] for x in c15]
    highs = [x["high"] for x in c15]
    lows = [x["low"] for x in c15]
    closes = [x["close"] for x in c15]
    vols = [x["volume"] for x in c15]

    price = market["price"]
    atr = calc_atr(c15)
    atr_pct = atr / closes[-1] * 100 if closes[-1] > 0 else 0
    adx, pdi, mdi = calc_adx(c15)
    rsi = calc_rsi(closes)
    avg_vol = sum(vols[-21:-1]) / 20
    vol_ratio = vols[-1] / avg_vol if avg_vol > 0 else 0

    if not all(is_finite(x) for x in (atr, atr_pct, adx, rsi, vol_ratio)) or atr <= 0:
        return None

    # --- 1) Volatilite
    vol_ok = MIN_ATR_PCT <= atr_pct <= MAX_ATR_PCT
    record_filter(stats, "volatility", vol_ok)

    if not vol_ok:
        return None

    # --- 2) 15m trend yonu
    d15 = trend_dir(c15, 9, 21)
    record_vote(stats, "trend_15m", d15)

    if d15 == 0:
        return None

    direction = d15
    side = "LONG" if direction == 1 else "SHORT"

    # --- 3) ADX (trend gucu + yon)
    adx_ok = adx >= MIN_ADX and ((pdi > mdi) if direction == 1 else (mdi > pdi))
    record_filter(stats, "adx", adx_ok)

    if not adx_ok:
        return None

    # --- 4) BTC yon kontrolu (ters ise girme)
    btc_ok = btc_dir != -direction
    record_filter(stats, "btc_direction", btc_ok)

    if not btc_ok:
        return None

    # --- 5) 1h trend ile ayni yonde olmali
    c1h = get_candles(inst_id, "1H")

    if len(c1h) < 60:
        return None

    d1h = trend_dir(c1h, 21, 55)
    record_vote(stats, "trend_1h", d1h)

    if d1h != direction:
        return None

    # --- 6) RSI bolgesi (asiri alim/satimda kovalama)
    rsi_ok = (45 <= rsi <= 70) if direction == 1 else (30 <= rsi <= 55)
    record_filter(stats, "rsi", rsi_ok)

    if not rsi_ok:
        return None

    # --- 7) Giris tetigi: breakout veya EMA21 pullback
    e9 = ema(closes, 9)
    e21 = ema(closes, 21)

    if not e9 or not e21:
        return None

    prev_high = max(highs[-13:-1])
    prev_low = min(lows[-13:-1])

    if direction == 1:
        breakout = closes[-1] > prev_high
        touched = any(lows[i] <= e21[i] * 1.002 for i in (-2, -3, -4))
        pullback = touched and closes[-1] > e9[-1] and closes[-1] > opens[-1]
    else:
        breakout = closes[-1] < prev_low
        touched = any(highs[i] >= e21[i] * 0.998 for i in (-2, -3, -4))
        pullback = touched and closes[-1] < e9[-1] and closes[-1] < opens[-1]

    extension = abs(closes[-1] - e21[-1]) / atr
    not_extended = extension <= MAX_EXTENSION_ATR

    trigger = None

    if breakout and vol_ratio >= MIN_VOL_RATIO:
        trigger = "BREAKOUT"
    elif pullback and vol_ratio >= 1.0:
        trigger = "PULLBACK"

    record_filter(stats, "volume", vol_ratio >= 1.0)
    record_filter(stats, "entry_trigger", trigger is not None and not_extended)

    if trigger is None or not not_extended:
        return None

    # --- 8) Stop / hedef mesafesi (fiyat bazli)
    sl_pct = SL_ATR * atr / price * 100
    tp_pct = TP_ATR * atr / price * 100

    if sl_pct > MAX_SL_PCT or tp_pct < ROUND_TRIP_COST_PCT * MIN_TP_COST_MULT:
        return None

    # --- 9) Spread / order book / funding (en son, cunku API cagrisi pahali)
    adv = get_orderbook_and_funding(inst_id)
    spread = adv["spread_pct"]
    imbalance = adv["imbalance"]
    funding = adv["funding"]

    spread_ok = (
        spread is not None
        and 0 < spread <= MAX_SPREAD_PCT
        and (imbalance >= -MAX_ORDERBOOK_OPPOSE if direction == 1
             else imbalance <= MAX_ORDERBOOK_OPPOSE)
    )
    record_filter(stats, "spread", spread_ok)

    if not spread_ok:
        return None

    funding_ok = (
        funding is not None
        and (funding <= MAX_ABS_FUNDING if direction == 1
             else funding >= -MAX_ABS_FUNDING)
    )
    record_filter(stats, "funding", funding_ok)

    if not funding_ok:
        return None

    # --- 10) Onay modulleri: oy verirler, tek basina engel olmazlar
    c4h = get_candles(inst_id, "4H")
    e21_slope = (e21[-1] - e21[-6]) / e21[-6] * 100

    soft = {
        "macd": (lambda h: 1 if h > 0 else -1 if h < 0 else 0)(calc_macd_hist(closes)),
        "obv_flow": obv_vote(c15),
        "bollinger": bollinger_vote(closes),
        "vwap": vwap_vote(c15),
        "candle_strength": candle_strength_vote(c15[-1]),
        "ema_slope": 1 if e21_slope > 0.02 else -1 if e21_slope < -0.02 else 0,
        "swing_structure": swing_vote(highs, lows),
        "trend_4h": trend_dir(c4h, 21, 55) if len(c4h) >= 60 else 0,
        "orderbook_flow": 1 if imbalance >= 0.10 else -1 if imbalance <= -0.10 else 0,
    }

    for module_id, vote in soft.items():
        record_vote(stats, module_id, vote)

    agree = sum(1 for v in soft.values() if v == direction)
    oppose = sum(1 for v in soft.values() if v == -direction)

    if agree < MIN_SOFT_AGREE or oppose > MAX_SOFT_OPPOSE:
        return None

    score = round(
        adx
        + agree * 3
        + min(vol_ratio, 3.0) * 10
        + (10 if trigger == "BREAKOUT" else 5)
        + (5 if btc_dir == direction else 0),
        2
    )

    return {
        "symbol": inst_id.replace("-USDT-SWAP", ""),
        "full": inst_id,
        "side": side,
        "price": price,
        "atr": atr,
        "sl_pct": sl_pct,
        "tp_pct": tp_pct,
        "score": score,
        "confidence": round(min(1.0, score / 100), 4),
        "trigger": trigger,
        "candle_time": c15[-1]["time"],
        "volume_ratio": round(vol_ratio, 2),
        "regime": "TREND",
        "reason": (
            f"{trigger} | Onay {agree}/{len(soft)} | ADX {adx:.0f} | RSI {rsi:.0f}"
            f" | Hacim {vol_ratio:.1f}x | SL {sl_pct:.2f}% TP {tp_pct:.2f}%"
        )
    }


# ============================================================
# Risk yonetimi
# ============================================================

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
        add_log(state, "INFO", "RISK", "Gunluk risk takibi baslatildi")


def daily_risk_check(state):
    equity = calculate_equity(state)
    start = float(state.get("daily_start_equity", equity))

    if start <= 0:
        return True

    change = (equity - start) / start * 100

    if change <= -DAILY_LOSS_LIMIT:
        if not state.get("daily_halted"):
            add_log(state, "HALT", "RISK", f"Gunluk zarar limiti: {change:.2f}%")
        state["daily_halted"] = True

    return bool(state.get("daily_halted"))


def global_drawdown_check(state):
    equity = calculate_equity(state)
    peak = max(float(state.get("peak_equity", START_BALANCE)), equity)
    state["peak_equity"] = peak

    drawdown = (peak - equity) / peak * 100 if peak > 0 else 0

    if drawdown >= MAX_DRAWDOWN_LIMIT and not state.get("kill_switch"):
        state["kill_switch"] = True
        add_log(state, "KILL", "RISK", f"Maksimum dusus limiti: {drawdown:.2f}%")

    return bool(state.get("kill_switch")), drawdown


# ============================================================
# Pozisyon yonetimi
# ============================================================

def close_position(state, p, exit_price, reason):
    direction = 1 if p["side"] == "LONG" else -1
    entry = float(p["entry"])
    margin = float(p["margin"])
    notional = float(p["notional"])

    gross_pct = direction * (exit_price - entry) / entry * 100
    gross = notional * gross_pct / 100
    costs = notional * ROUND_TRIP_COST_PCT / 100
    net = gross - costs

    state["balance"] += max(0.0, margin + net)

    risk_amount = float(p.get("risk_amount", 0))
    r_multiple = net / risk_amount if risk_amount > 0 else 0.0

    try:
        opened = datetime.fromisoformat(p["opened_at"])
        hold_min = (utcnow() - opened).total_seconds() / 60
    except Exception:
        hold_min = 0.0

    if net > 0:
        state["wins"] += 1
        action = "SELL"
        pnl_text = f"+${net:.2f}"
    else:
        state["losses"] += 1
        action = "STOP"
        pnl_text = f"-${abs(net):.2f}"

        until = utcnow() + timedelta(minutes=COOLDOWN_MINUTES)
        state["cooldowns"][p["symbol"]] = until.isoformat()

    state["closed_trades"].append({
        "time": utcnow().isoformat(),
        "symbol": p["symbol"],
        "side": p["side"],
        "profit": round(net, 4),
        "gross_profit": round(gross, 4),
        "costs": round(costs, 4),
        "r_multiple": round(r_multiple, 3),
        "exit_reason": reason,
        "trigger": p.get("trigger", ""),
        "hold_min": round(hold_min, 1),
        "confidence": float(p.get("confidence", 0)),
        "outcome": 1 if net > 0 else 0,
        "regime": p.get("regime", "UNKNOWN")
    })

    state["closed_trades"] = state["closed_trades"][-500:]

    add_log(state, action, p["symbol"], f"{reason} | {r_multiple:+.2f}R", pnl_text)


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

        if not is_finite(current) or not is_finite(entry) or current <= 0 or entry <= 0:
            remaining.append(p)
            continue

        d = 1 if p["side"] == "LONG" else -1
        r_dist = float(p["r_dist"])
        atr = float(p["atr"])

        move_pct = d * (current - entry) / entry * 100
        p["curr"] = current
        p["pnl"] = (move_pct - ROUND_TRIP_COST_PCT) * LEVERAGE

        # en lehte ulasilan fiyat
        extreme = float(p.get("extreme", entry))
        extreme = max(extreme, current) if d == 1 else min(extreme, current)
        p["extreme"] = extreme

        favorable = d * (extreme - entry)

        # 1R'de stop basabasa (maliyet dahil)
        if favorable >= BE_TRIGGER_R * r_dist and not p.get("be"):
            p["be"] = True
            be_stop = entry + d * entry * ROUND_TRIP_COST_PCT / 100
            p["sl_price"] = max(p["sl_price"], be_stop) if d == 1 else min(p["sl_price"], be_stop)
            add_log(state, "LOCK", p["symbol"], "Stop basabasa seviyesine cekildi")

        # 1.5R sonrasi iz suren stop
        if favorable >= TRAIL_START_R * r_dist:
            p["trail"] = True
            trail_stop = extreme - d * TRAIL_ATR * atr
            p["sl_price"] = max(p["sl_price"], trail_stop) if d == 1 else min(p["sl_price"], trail_stop)

        hit_tp = current >= p["tp_price"] if d == 1 else current <= p["tp_price"]
        hit_sl = current <= p["sl_price"] if d == 1 else current >= p["sl_price"]

        try:
            held_hours = (utcnow() - datetime.fromisoformat(p["opened_at"])).total_seconds() / 3600
        except Exception:
            held_hours = 0.0

        if hit_tp:
            close_position(state, p, current, "TP")
        elif hit_sl:
            reason = "TRAIL" if p.get("trail") else "BE" if p.get("be") else "SL"
            close_position(state, p, current, reason)
        elif held_hours >= MAX_HOLD_HOURS:
            close_position(state, p, current, "TIME")
        else:
            remaining.append(p)

    state["positions"] = remaining


def open_positions(state, candidates):
    equity = calculate_equity(state)
    open_symbols = {p["symbol"] for p in state["positions"]}
    now_dt = utcnow()

    for c in candidates:
        if len(state["positions"]) >= MAX_POSITIONS:
            break

        if c["symbol"] in open_symbols:
            continue

        same_side = sum(1 for p in state["positions"] if p["side"] == c["side"])

        if same_side >= MAX_PER_SIDE:
            continue

        cooldown = state["cooldowns"].get(c["symbol"])

        if cooldown:
            try:
                if datetime.fromisoformat(cooldown) > now_dt:
                    continue
            except Exception:
                pass

        # ayni 15m mumda tekrar giris yapma
        if state["entry_candles"].get(c["symbol"]) == c["candle_time"]:
            continue

        risk_budget = equity * RISK_PER_TRADE_PCT / 100
        notional_by_risk = risk_budget / (c["sl_pct"] / 100)

        margin = min(
            notional_by_risk / LEVERAGE,
            equity * MAX_MARGIN_PCT / 100,
            float(state["balance"])
        )

        if margin < MIN_MARGIN:
            continue

        notional = margin * LEVERAGE
        risk_amount = notional * c["sl_pct"] / 100

        d = 1 if c["side"] == "LONG" else -1
        entry = c["price"]
        r_dist = entry * c["sl_pct"] / 100

        state["balance"] -= margin

        state["positions"].append({
            "symbol": c["symbol"],
            "full": c["full"],
            "side": c["side"],
            "entry": entry,
            "curr": entry,
            "margin": margin,
            "notional": notional,
            "pnl": -ROUND_TRIP_COST_PCT * LEVERAGE,
            "atr": c["atr"],
            "r_dist": r_dist,
            "sl_price": entry - d * r_dist,
            "tp_price": entry + d * entry * c["tp_pct"] / 100,
            "stop_loss_pct": round(-c["sl_pct"], 3),
            "take_profit_pct": round(c["tp_pct"], 3),
            "risk_amount": risk_amount,
            "extreme": entry,
            "be": False,
            "trail": False,
            "trigger": c["trigger"],
            "confidence": c["confidence"],
            "regime": c["regime"],
            "opened_at": utcnow().isoformat()
        })

        open_symbols.add(c["symbol"])
        state["entry_candles"][c["symbol"]] = c["candle_time"]

        add_log(
            state, "BUY", c["symbol"],
            f"PAPER {c['side']} {LEVERAGE}X | Skor {c['score']} | {c['reason']}"
        )


# ============================================================
# Performans ozeti
# ============================================================

def update_self_review(state):
    trades = state.get("closed_trades", [])[-200:]

    if not trades:
        state["self_review"] = {
            "trades": 0, "win_rate": None, "profit_factor": None,
            "expectancy_r": None, "net_pnl": None
        }
        return

    wins = [float(x["profit"]) for x in trades if float(x["profit"]) > 0]
    losses = [-float(x["profit"]) for x in trades if float(x["profit"]) <= 0]
    r_values = [float(x.get("r_multiple", 0)) for x in trades]

    state["self_review"] = {
        "trades": len(trades),
        "win_rate": round(len(wins) / len(trades), 4),
        "avg_win": round(sum(wins) / len(wins), 3) if wins else None,
        "avg_loss": round(sum(losses) / len(losses), 3) if losses else None,
        "profit_factor": round(sum(wins) / sum(losses), 3) if losses and sum(losses) > 0 else None,
        "expectancy_r": round(sum(r_values) / len(r_values), 3),
        "net_pnl": round(sum(wins) - sum(losses), 2),
        "updated_at": utcnow().isoformat()
    }


# ============================================================
# Ana dongu
# ============================================================

def main():
    state = load_state()

    try:
        start_daily_risk_tracking(state)

        markets, ticker_map = get_usdt_swap_markets()

        if not markets:
            raise RuntimeError("OKX USDT swap piyasasi bulunamadi")

        update_positions(state, ticker_map)

        daily_halted = daily_risk_check(state)
        kill_switch, drawdown = global_drawdown_check(state)

        candidates = []
        stats = create_module_stats()
        btc_dir = 0

        if daily_halted or kill_switch:
            add_log(state, "HALT", "RISK", "Risk veto: yeni paper pozisyon acilmadi")
        else:
            btc_dir = get_btc_direction()

            for market in markets:
                try:
                    result = analyze_market(market, state, btc_dir, stats)

                    if result:
                        candidates.append(result)

                except Exception as error:
                    add_log(state, "WARN", market["instId"], str(error)[:120])

            candidates.sort(key=lambda x: (x["score"], x["volume_ratio"]), reverse=True)
            open_positions(state, candidates)
            state["module_status"] = get_module_status(stats)

        update_self_review(state)
        state["last_update"] = utcnow().isoformat()

        btc_text = "LONG" if btc_dir == 1 else "SHORT" if btc_dir == -1 else "NEUTRAL"

        state["engine"] = {
            "exchange": "OKX",
            "mode": "PAPER",
            "status": "KILL_SWITCH" if kill_switch else "RUNNING",
            "markets_scanned": len(markets),
            "signals_found": len(candidates),
            "leverage": LEVERAGE,
            "analysis_modules": len(ANALYSIS_MODULES),
            "modules_evaluated": sum(
                1 for x in state.get("module_status", []) if x["evaluated"] > 0
            ),
            "daily_halted": daily_halted,
            "kill_switch": kill_switch,
            "drawdown_pct": round(drawdown, 2),
            "btc_direction": btc_text
        }

        equity = calculate_equity(state)
        state["history"].append(round(equity, 2))
        state["history"] = state["history"][-150:]

        add_log(
            state, "SCAN", "OKX",
            f"{len(markets)} piyasa | {len(candidates)} sinyal | BTC {btc_text}"
        )

        save_state(state)

        print(
            f"OKX PAPER V5 OK | Market: {len(markets)}"
            f" | Signals: {len(candidates)}"
            f" | Positions: {len(state['positions'])}"
            f" | Equity: {equity:.2f} | DD: {drawdown:.2f}%"
        )

    except Exception as error:
        add_log(state, "ERR", "OKX", str(error)[:150])
        save_state(state)
        raise


if __name__ == "__main__":
    main()
