import os
import json
import subprocess
from datetime import datetime
import ccxt
import pandas as pd

STATE_FILE = "state.json"
LEV = 5
PCT = 0.08
MAX_P = 3
TOP_N = 40
DEMO_MODE = True

STOCKS = {"AAPL", "ACN", "ADBE", "ADI", "AMZN", "AMD"}


def create_exchange():
    ex = ccxt.okx({
        "apiKey": os.environ.get("OKX_API_KEY", ""),
        "secret": os.environ.get("OKX_SECRET_KEY", ""),
        "password": os.environ.get("OKX_PASSPHRASE", ""),
        "enableRateLimit": True,
        "options": {"defaultType": "swap"},
    })
    if DEMO_MODE and hasattr(ex, "set_sandbox_mode"):
        ex.set_sandbox_mode(True)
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
        "time": datetime.now().strftime("%H:%M:%S"),
        "action": action,
        "symbol": symbol,
        "reason": reason,
        "pnl": pnl,
    })
    st["logs"] = st["logs"][:35]


def is_crypto(sym, market):
    coin = str(sym).split("/")[0].upper()
    if coin in STOCKS:
        return False
    return bool(market.get("swap")) and market.get("quote") == "USDT"


def scan_markets(ex, markets):
    tickers = ex.fetch_tickers()
    universe = []

    for sym, market in markets.items():
        if not is_crypto(sym, market) or sym not in tickers:
            continue
        t = tickers[sym]
        vol = float(t.get("quoteVolume") or 0)
        chg = abs(float(t.get("percentage") or 0))
        if vol < 50000:
            continue
        score = vol * (1 + chg / 2)
        universe.append((sym, score))

    universe.sort(key=lambda x: x[1], reverse=True)
    cands = []

    for sym, _ in universe[:TOP_N]:
        try:
            bars = ex.fetch_ohlcv(sym, timeframe="5m", limit=60)
            if not bars or len(bars) < 25:
                continue
            df = pd.DataFrame(bars, columns=["ts", "o", "h", "l", "c", "v"])
            e9 = df["c"].ewm(span=9, adjust=False).mean()
            e21 = df["c"].ewm(span=21, adjust=False).mean()

            diff = df["c"].diff()
            gain = diff.where(diff > 0, 0.0).rolling(14).mean()
            loss = (-diff.where(diff < 0, 0.0)).rolling(14).mean()
            rs = gain / loss.replace(0, 1e-9)
            rsi = 100 - (100 / (1 + rs))

            last_e9 = float(e9.iloc[-1])
            last_e21 = float(e21.iloc[-1])
            last_rsi = float(rsi.iloc[-1])
            avg_vol = float(df["v"].rolling(10).mean().iloc[-1] or 0)
            vol_ok = avg_vol <= 0 or float(df["v"].iloc[-1]) >= avg_vol * 0.7

            coin = sym.split("/")[0]
            trend_long = last_e9 >= last_e21
            trend_short = last_e9 <= last_e21

            if vol_ok and trend_long and 45 <= last_rsi <= 78:
                cands.append({"symbol": coin, "full": sym, "side": "LONG", "score": last_rsi})
            elif vol_ok and trend_short and 22 <= last_rsi <= 55:
                cands.append({"symbol": coin, "full": sym, "side": "SHORT", "score": 100 - last_rsi})
        except Exception:
            continue

    cands.sort(key=lambda x: x["score"], reverse=True)
    return cands, tickers


def push_state():
    try:
        subprocess.run(["git", "add", STATE_FILE], check=True)
        status = subprocess.run(["git", "status", "--porcelain"], capture_output=True, text=True, check=True)
        if status.stdout.strip():
            subprocess.run(["git", "commit", "-m", "Update bot state"], check=True)
            subprocess.run(["git", "push"], check=True)
    except Exception as e:
        print("Git push uyarisi:", e)


def step(ex, st, markets):
    cands, tickers = scan_markets(ex, markets)
    remaining = []

    for p in st.get("positions", []):
        sym_full = p.get("full")
        if not sym_full or sym_full not in tickers:
            remaining.append(p)
            continue

        curr = float(tickers[sym_full].get("last") or p.get("entry", 0))
        entry = float(p.get("entry", curr))
        margin = float(p.get("margin", 0))
        side = p.get("side", "LONG")

        raw_pct = ((curr - entry) / entry) * 100 * LEV if entry else 0.0
        pnl_pct = -raw_pct if side == "SHORT" else raw_pct
        p["curr"] = curr
        p["pnl"] = round(pnl_pct, 2)

        if pnl_pct >= 1.5 and not p.get("lock"):
            p["lock"] = True
            add_log(st, "LOCK", p["symbol"], "Stop maliyete cekildi", "")

        if pnl_pct >= 3.2:
            prof = round(margin * (pnl_pct / 100), 2)
            st["balance"] = round(st["balance"] + margin + prof, 4)
            st["wins"] += 1
            add_log(st, "PROFIT", p["symbol"], "Hedef alindi", f"+${prof}")
        elif p.get("lock") and pnl_pct <= 0.5:
            prof = round(margin * (pnl_pct / 100), 2)
            st["balance"] = round(st["balance"] + margin + prof, 4)
            st["wins"] += 1
            add_log(st, "SELL", p["symbol"], "Kilitli kar korundu", f"+${prof}")
        elif pnl_pct <= -1.2:
            loss = round(margin * (abs(pnl_pct) / 100), 2)
            st["balance"] = round(max(0.0, st["balance"] + margin - loss), 4)
            st["losses"] += 1
            add_log(st, "SELL", p["symbol"], "Stop calisti", f"-${loss}")
        else:
            remaining.append(p)

    st["positions"] = remaining
    open_syms = {p["symbol"] for p in st["positions"]}

    for c in cands:
        if len(st["positions"]) >= MAX_P or c["symbol"] in open_syms:
            continue
        margin = round(st["balance"] * PCT, 2)
        if margin < 10:
            break
        price = float(tickers[c["full"]].get("last") or 0)
        if price <= 0:
            continue
        st["balance"] = round(st["balance"] - margin, 4)
        st["positions"].append({
            "symbol": c["symbol"],
            "full": c["full"],
            "side": c["side"],
            "entry": price,
            "curr": price,
            "margin": margin,
            "pnl": 0.0,
            "lock": False,
        })
        open_syms.add(c["symbol"])
        add_log(st, "BUY", c["symbol"], f"{c['side']} sinyal", "")

    add_log(st, "SCAN", "BOT", f"{len(cands)} aday tarandi", "")
    save_state(st)
    push_state()


def main():
    ex = create_exchange()
    st = load_state()
    markets = ex.load_markets()
    step(ex, st, markets)


if __name__ == "__main__":
    main()