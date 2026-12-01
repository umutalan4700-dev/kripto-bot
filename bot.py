import os, json, time, ccxt, pandas as pd
from datetime import datetime

ex = ccxt.okx({'enableRateLimit': True, 'options': {'defaultType': 'swap'}})
STATE, LEV, PCT, MIN_CASH_RATIO = 'state.json', 5, 0.06, 0.20
STOCKS = {'AAPL','ACN','ADBE','ADI','AMZN','AMD','BABA','COIN','CRCL','GOOGL','INTC','META','MSFT','MSTR','NFLX','NVDA','ORCL','PLTR','TSLA','ACU','QQQ','SPY'}

def load():
    if os.path.exists(STATE):
        return json.load(open(STATE, 'r', encoding='utf-8'))
    return {"balance": 10000.0, "wins": 0, "losses": 0, "positions": [], "logs": []}

def log(st, act, sym, rsn, pnl=""):
    st["logs"].insert(0, {"time": datetime.now().strftime("%H:%M:%S"), "action": act, "symbol": sym, "reason": rsn, "pnl": pnl})
    st["logs"] = st["logs"][:35]

def is_crypto(sym, m):
    base = sym.split('/')[0]
    if base in STOCKS or str(m.get('info', {}).get('instFamily', '')).endswith('-USD'):
        return False
    return bool(m.get('swap') and m.get('quote') == 'USDT' and m.get('active', True))

def scan(markets, full_scan=True, cached=[]):
    tickers = ex.fetch_tickers()
    if not full_scan and cached:
        return cached, tickers
    scored_universe = []
    for s, m in markets.items():
        if not is_crypto(s, m) or s not in tickers:
            continue
        t = tickers[s]
        vol = float(t.get('quoteVolume') or 0)
        chg = abs(float(t.get('percentage') or 0))
        if vol < 1000000:
            continue
        scored_universe.append((s, vol * (1 + chg / 5)))
    shortlist = [s for s, _ in sorted(scored_universe, key=lambda x: x[1], reverse=True)[:50]]
    cands = []
    for sym in shortlist:
        try:
            b5 = ex.fetch_ohlcv(sym, timeframe='5m', limit=30)
            b15 = ex.fetch_ohlcv(sym, timeframe='15m', limit=25)
            df = pd.DataFrame(b5, columns=['t', 'o', 'h', 'l', 'c', 'v'])
            df15 = pd.DataFrame(b15, columns=['t', 'o', 'h', 'l', 'c', 'v'])
            e9, e21 = df['c'].ewm(span=9, adjust=False).mean(), df['c'].ewm(span=21, adjust=False).mean()
            h9, h21 = df15['c'].ewm(span=9, adjust=False).mean().iloc[-1], df15['c'].ewm(span=21, adjust=False).mean().iloc[-1]
            d = df['c'].diff()
            rsi = 100 - (100 / (1 + (d.where(d > 0, 0).rolling(14).mean() / (-d.where(d < 0, 0)).rolling(14).mean())))
            last_e9, last_e21, last_rsi, price = e9.iloc[-1], e21.iloc[-1], rsi.iloc[-1], float(df.iloc[-1]['c'])
            vol_ok = df['v'].iloc[-1] > df['v'].iloc[-10:-1].mean() * 0.95
            coin = sym.split('/')[0]
            if vol_ok and last_e9 > last_e21 and h9 > h21 and 54 < last_rsi < 72:
                sc = round(80 + (last_rsi - 50), 1)
                if sc >= 85:
                    cands.append({'symbol': coin, 'full': sym, 'side': 'LONG', 'score': sc, 'price': price, 'reason': f"5M+15M Bull RSI {last_rsi:.1f}"})
            elif vol_ok and last_e9 < last_e21 and h9 < h21 and 28 < last_rsi < 46:
                sc = round(80 + (50 - last_rsi), 1)
                if sc >= 85:
                    cands.append({'symbol': coin, 'full': sym, 'side': 'SHORT', 'score': sc, 'price': price, 'reason': f"5M+15M Bear RSI {last_rsi:.1f}"})
        except Exception:
            continue
    return sorted(cands, key=lambda x: x['score'], reverse=True), tickers
def step(st, markets, full_scan, cached):
    cands, tickers = scan(markets, full_scan, cached)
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
        if p["pnl"] >= 1.2 and not p.get("lock"):
            p["lock"] = True; log(st, "LOCK", cs, "Stop maliyete cekildi")
        if p["pnl"] >= 2.8:
            prof = p["margin"] * (p["pnl"] / 100); st["balance"] += p["margin"] + prof; st["wins"] += 1; log(st, "SELL", cs, "Hedef kar", f"+${prof:.2f}")
        elif p.get("lock") and p["pnl"] <= 0.15:
            prof = p["margin"] * (p["pnl"] / 100); st["balance"] += p["margin"] + prof; st["wins"] += 1; log(st, "PROFIT", cs, "Sifir risk kapandi", f"+${prof:.2f}")
        elif p["pnl"] <= -1.2:
            loss = p["margin"] * (abs(p["pnl"]) / 100); st["balance"] += p["margin"] - loss; st["losses"] += 1; log(st, "STOP", cs, "Zarar kesildi", f"-${loss:.2f}")
        else:
            rem.append(p)
    st["positions"] = rem
    opens = [p["symbol"] for p in st["positions"]]
    total_eq = st["balance"] + sum(p["margin"] for p in st["positions"])
    min_cash = total_eq * MIN_CASH_RATIO
    for c in cands:
        if c["symbol"] in opens: continue
        m = total_eq * PCT
        if st["balance"] - m < min_cash or m < 15: break
        st["balance"] -= m
        opens.append(c["symbol"])
        st["positions"].append({"symbol": c["symbol"], "full": c["full"], "side": c["side"], "entry": c["price"], "curr": c["price"], "margin": m, "pnl": 0.0, "lock": False})
        log(st, "BUY", c["symbol"], f"{c['side']} {LEV}x ({c['reason']})")
    json.dump(st, open(STATE, 'w', encoding='utf-8'), indent=2)
    return cands

def main():
    st, markets, cached, end_t = load(), ex.load_markets(), [], time.time() + 810
    i = 0
    while time.time() < end_t:
        try:
            cached = step(st, markets, i % 4 == 0, cached)
            i += 1
        except Exception:
            pass
        time.sleep(15)

if __name__ == "__main__":
    main()
