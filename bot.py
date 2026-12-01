import os
import json
import time
import subprocess
from datetime import datetime, timezone, timedelta
import ccxt
import pandas as pd

STATE_FILE = "state.json"
LEV = 5
PCT = 0.08
MAX_P = 5
TOP_N = 60
CYCLE_SECONDS = 60
MAX_RUN_SECONDS = 50 * 60
DEMO_MODE = True

TR_TZ = timezone(timedelta(hours=3))
STOCKS = {"AAPL", "ACN", "ADBE", "ADI", "AMZN", "AMD"}


def now_tr():
    return datetime.now(TR_TZ).strftime("%H:%M:%S")


def create_exchange():
    ex = ccxt.okx({
        "apiKey": os.environ.get("OKX_API_KEY", ""),
        "secret": os.environ.get("OKX_SECRET_KEY", ""),
        "password": os.environ.get("OKX_PASSPHRASE", ""),
        "enableRateLimit": True,
        "options": {"defaultType": "swap"},
    })
    if DEMO_MODE and hasattr(ex, "set_sandbox_mode"):
        try:
            ex.set_sandbox_mode(True)
        except Exception:
            pass
    return ex


def load_state():
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        data.setdefault("balance", 10000.0)
        data.setdefault("wins", 0)
        data.setdefault("losses", 0)
        data.setdefault("positions", [])
        data.setdefault("logs", [])
        return data
    return {
        "balance": 10000.0,
        "wins": 0,
        "losses": 0,
        "positions": [],
        "logs": [],
    }


def save_state(st):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(st, f, indent=2, ensure_ascii=False)


def add_log(st, action, symbol, reason, pnl=""):
    st["logs"].insert(0, {
        "time": now_tr(),
        "action": action,
        "symbol": symbol,
        "reason": reason,
        "pnl": pnl,
    })
    st["logs"] = st["logs"][:40]


def is_crypto_swap(sym, market):
    coin = str(sym).split("/")[0].upper()
    if coin in STOCKS:
        return False
    return bool(market.get("swap")) and market.get("quote") == "USDT" and market.get("active", True)


def scan_markets(ex, markets):
    tickers = ex.fetch_tickers()
    universe = []

    for sym, market in markets.items():
        if not is_crypto_swap(sym, market) or sym not in tickers:
            continue
        t = tickers[sym]
        last_price = float(t.get("last") or 0)
        if last_price <= 0:
            continue
        vol = float(t.get("quoteVolume") or 0)
        chg = abs(float(t.get("percentage") or 0))
        score = max(vol, 1.0) * (1.0 + chg)
        universe.append((sym, score))

    universe.sort(key=lambda x: x[1], reverse=True)
    cands = []

    for sym, _ in universe[:TOP_N]:
        try:
            bars = ex.fetch_ohlcv(sym, timeframe="5m", limit=35)
            if not bars or len(bars) < 22:
                continue
            df = pd.DataFrame(bars, columns=["ts", "o", "h", "l", "c", "v"])
            e9 = float(df["c"].ewm(span=9, adjust=False).mean().iloc[-1])
            e21 = float(df["c"].ewm(span=21, adjust=False).mean().iloc[-1])
            last_close = float(df["c"].iloc[-1])
            coin = sym.split("/")[0]

            if e9 > e21:
                strength = ((e9 - e21) / e21) * 100.0
                cands.append({
                    "symbol": coin,
                    "full": sym,
                    "side": "LONG",
                    "price": last_close,
                    "score": strength,
                })
            elif e9 < e21:
                strength = ((e21 - e9) / e21) * 100.0
                cands.append({
                    "symbol": coin,
                    "full": sym,
                    "side": "SHORT",
                    "price": last_close,
                    "score": strength,
                })
        except Exception:
            continue

    cands.sort(key=lambda x: x["score"], reverse=True)
    return cands, tickers, len(universe)


def pull_latest_state():
    try:
        subprocess.run(["git", "pull", "--rebase", "--autostash"], check=True)
    except Exception as e:
        print("Git pull uyarisi:", e)


def push_state():
    try:
        subprocess.run(["git", "config", "user.name", "github-actions[bot]"], check=True)
        subprocess.run(["git", "config", "user.email", "github-actions[bot]@users.noreply.github.com"], check=True)
        subprocess.run(["git", "add", STATE_FILE], check=True)
        status = subprocess.run(["git", "status", "--porcelain"], capture_output=True, text=True, check=True)
        if status.stdout.strip():
            subprocess.run(["git", "commit", "-m", f"Bot update {now_tr()}"], check=True)
            subprocess.run(["git", "push"], check=True)
    except Exception as e:
        print("Git push hatasi:", e)


def step(ex