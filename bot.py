import os, json, time, subprocess, ccxt, pandas as pd
from datetime import datetime

ex = ccxt.okx({'enableRateLimit': True, 'options': {'defaultType': 'swap'}})
STATE, LEV, PCT, MAX_P = 'state.json', 5, 0.08, 6
STOCKS = {'AAPL','ACN','ADBE','ADI','AMZN','AMD','BABA','COIN','CRCL','GOOGL','INTC','META','MSFT','MSTR','NFLX','NVDA','ORCL','PLTR','TSLA','ACU','QQQ','SPY'}

def load():
    if os.path.exists(STATE):
        return json.load(open(STATE, 'r', encoding='utf-8'))
    return {"balance": 10000.0, "wins": 0, "losses": 0, "positions": [], "logs": []}

def log(st, act, sym, rsn, pnl=""):
    st["logs"].insert(0, {"time": datetime.now().strftime("%H:%M:%S"), "action": act, "symbol": sym, "reason": rsn, "pnl": pnl})
    st["logs"] = st["logs"][:35]

def is_crypto(sym, m):
    coin = str(sym).split('/')[0].upper()
    if coin in STOCKS or str(m.get('info', {}).get('instFamily', '')).endswith('-USD'):
        return False
    return bool(m.get('swap') and m.get('quote') == 'USDT' and m.get('active', True))

def scan(markets):
    tickers = ex.fetch_tickers()
    universe = []
    for s, m in markets.items():
        if not is_crypto(s, m) or s not in tickers:
            continue
        t = tickers[s]
        vol = float(t.get('quoteVolume') or 0)
        chg = abs(float(t.get('percentage') or 0))
        if vol < 100000:
            continue
        universe.append((s, vol * (1 + chg / 2)))
    universe.sort(key=lambda x: x[1], reverse=True)
    cands = []
    for sym, _ in universe[:180]:
        try:
            bars = ex.fetch_ohlcv(sym, timeframe='5m', limit=30)
            df = pd.DataFrame(bars, columns=['t', 'o', 'h', 'l', 'c', 'v'])
            e9, e21 = df['c'].ewm(span=9, adjust=False).mean(), df['c'].ewm(span=21, adjust=False).mean()
            d = df['c'].diff()
            rsi = 100 - (100 / (1 + (d.where(d > 0, 0).rolling(14).mean() / (-d.where(d < 0, 0)).rolling(14).mean())))
            last_e9, last_e21, prev_e9, prev_e21 = e9.iloc[-1], e21.iloc[-1], e9.iloc[-2], e21.iloc[-2]
            last_rsi, price = float(rsi.iloc[-1]), float(df['c'].iloc[-1])
            vol_ok = df['v'].iloc[-1] >= df['v'].iloc[-10:-1].mean() * 0.95
            trend_long = last_e9 >= last_e21 or (last_e9 - last_e21) >= (prev_e9 - prev_e21)
            trend_short = last_e9 <= last_e21 or (last_e21 - last_e9) >= (prev_e21 - prev_e9)
            coin = sym.split('/')[0]
            if vol_ok and trend_long and 50 < last_rsi < 76:
                cands.append({'symbol': coin, 'full': sym, 'side': 'LONG', 'score': round(80 + (last_rsi - 50), 1), 'price': price, 'reason': f"5M LONG RSI {last_rsi:.1f}"})
            elif vol_ok and trend_short and 24 < last_rsi < 50:
                cands.append({'symbol': coin, 'full': sym, 'side': 'SHORT', 'score': round(80 + (50 - last_rsi), 1), 'price': price, 'reason': f"5M SHORT RSI {last_rsi:.1f}"})
        except Exception:
            continue
    return sorted(cands, key=lambda x: x['score'], reverse=True), tickers

def push_state():
    try:
        subprocess.run(['git', 'add', STATE], check=True)
        subprocess.run(['git', 'commit', '-m', 'auto: update state.json'], check=True)
        subprocess.run(['git', 'push'], check=True)
    except Exception:
        pass

def step(st, markets):
    before = json.dumps(st, sort_keys=True)
    cands, tickers = scan(markets)
    rem = []
    for p in st["positions"]:
        cs = p["symbol"][0] if isinstance(p["symbol"], list) else str(p["symbol"]).split('/')[0]
        p["symbol"] = cs
        curr = float(tickers.get(p["full"], {}).get('last') or p['curr'])
        p["curr"], raw = curr, ((curr - p["entry"]) / p["entry"]) * 100
        p["pnl"] = (-raw if p["side"] == "SHORT" else raw) * LEV
        if cs in STOCKS:
            prof = p["margin"] * (p["pnl"] / 100); st["balance"] += p["margin"] + prof; log(st, "SELL", cs, "Hisse filtrelendi", f"{prof:+.2f}$")
            continue
        if p["pnl"] >= 1.5 and not p.get("lock"):
            p["lock"] = True; log(st, "LOCK", cs, "Kilit +0.5% tabanina cekildi")
        if p["pnl"] >= 3.2:
            prof = p["margin"] * (p["pnl"] / 100); st["balance"] += p["margin"] + prof; st["wins"] += 1; log(st, "SELL", cs, "Hedef kar", f"+${prof:.2f}")
        elif p.get("lock") and p["pnl"] <= 0.5:
            prof = p["margin"] * (p["pnl"] / 100); st["balance"] += p["margin"] + prof; st["wins"] += 1; log(st, "PROFIT", cs, "Kilitli kar alindi", f"+${prof:.2f}")
        elif p["pnl"] <= -1.2:
            loss = p["margin"] * (abs(p["pnl"]) / 100); st["balance"] += p["margin"] - loss; st["losses"] += 1; log(st, "STOP", cs, "Zarar kesildi", f"-${loss:.2f}")
        else:
            rem.append(p)
    st["positions"] = rem
    opens = [p["symbol"] for p in st["positions"]]
    for c in cands:
        if len(st["positions"]) >= MAX_P or c["symbol"] in opens: continue
        m = st["balance"] * PCT
        if m < 10: break
        st["balance"] -= m
        st["positions"].append({"symbol": c["symbol"], "full": c["full"], "side": c["side"], "entry": c["price"], "curr": c["price"], "margin": m, "pnl": 0.0, "lock": False})
        log(st, "BUY", c["symbol"], f"{c['side']} {LEV}x ({c['reason']})")
    after = json.dumps(st, sort_keys=True)
    if before != after:
        json.dump(st, open(STATE, 'w', encoding='utf-8'), indent=2)
        push_state()

def main():
    st, markets = load(), ex.load_markets()
    while True:
        try:
            step(st, markets)
        except Exception:
            pass
        time.sleep(5)

if __name__ == "__main__":
    main()