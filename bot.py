import os, json, time, ccxt, pandas as pd
from datetime import datetime

ex = ccxt.okx({'enableRateLimit': True, 'options': {'defaultType': 'swap'}})
STATE, LEV, PCT, MAX_P = 'state.json', 5, 0.08, 5
STOCKS = {'AAPL','ACN','ADBE','ADI','AMZN','AMD','BABA','COIN','CRCL','GOOGL','INTC','META','MSFT','MSTR','NFLX','NVDA','ORCL','PLTR','TSLA','ACU'}

def load():
    if os.path.exists(STATE):
        return json.load(open(STATE, 'r', encoding='utf-8'))
    return {"balance": 10000.0, "wins": 0, "losses": 0, "positions": [], "logs": []}

def log(st, act, sym, rsn, pnl=""):
    st["logs"].insert(0, {"time": datetime.now().strftime("%H:%M:%S"), "action": act, "symbol": sym, "reason": rsn, "pnl": pnl})
    st["logs"] = st["logs"][:30]

def is_crypto(sym, m):
    base = sym.split('/')[0]
    if base in STOCKS or m.get('info', {}).get('instFamily', '').endswith('-USD'):
        return False
    return m.get('swap') and m.get('quote') == 'USDT' and m.get('active', True)

def scan(full_scan=True, cached=[]):
    tickers = ex.fetch_tickers()
    if not full_scan and cached:
        return cached, tickers
    markets = ex.load_markets()
    pairs = [(s, float(tickers[s].get('quoteVolume') or 0)) for s, m in markets.items() if is_crypto(s, m) and s in tickers]
    top = [s for s, _ in sorted(pairs, key=lambda x: x[1], reverse=True)[:45]]
    cands = []
    for sym in top:
        try:
            bars = ex.fetch_ohlcv(sym, timeframe='5m', limit=30)
            df = pd.DataFrame(bars, columns=['t', 'o', 'h', 'l', 'c', 'v'])
            e9, e21 = df['c'].ewm(span=9, adjust=False).mean(), df['c'].ewm(span=21, adjust=False).mean()
            d = df['c'].diff()
            rsi = 100 - (100 / (1 + (d.where(d > 0, 0).rolling(14).mean() / (-d.where(d < 0, 0)).rolling(14).mean())))
            last_e9, last_e21, last_rsi, price = e9.iloc[-1], e21.iloc[-1], rsi.iloc[-1], float(df.iloc[-1]['c'])
            vol_ok = df['v'].iloc[-1] > df['v'].iloc[-10:-1].mean() * 0.8
            if vol_ok and last_e9 > last_e21 and 52 < last_rsi < 74:
                cands.append({'symbol': sym.split('/')[0], 'full': sym, 'side': 'LONG', 'score': round(80 + (last_rsi - 50), 1), 'price': price, 'reason': f"5M EMA9>21 RSI {last_rsi:.1f}"})
            elif vol_ok and last_e9 < last_e21 and 26 < last_rsi < 48:
                cands.append({'symbol': sym.split('/')[0], 'full': sym, 'side': 'SHORT', 'score': round(80 + (50 - last_rsi), 1), 'price': price, 'reason': f"5M EMA9<21 RSI {last_rsi:.1f}"})
        except Exception:
            continue
    return sorted(cands, key=lambda x: x['score'], reverse=True), tickers

def step(st, full_scan, cached):
    cands, tickers = scan(full_scan, cached)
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
    for c in cands:
        if len(st["positions"]) >= MAX_P or c["symbol"] in opens: continue
        m = st["balance"] * PCT
        if m < 10: break
        st["balance"] -= m
        st["positions"].append({"symbol": c["symbol"], "full": c["full"], "side": c["side"], "entry": c["price"], "curr": c["price"], "margin": m, "pnl": 0.0, "lock": False})
        log(st, "BUY", c["symbol"], f"{c['side']} {LEV}x ({c['reason']})")
    json.dump(st, open(STATE, 'w', encoding='utf-8'), indent=2)
    return cands

def main():
    st, cached, end_t = load(), [], time.time() + 810
    i = 0
    while time.time() < end_t:
        try:
            cached = step(st, i % 4 == 0, cached)
            i += 1
        except Exception:
            pass
        time.sleep(15)

if __name__ == "__main__":
    main()
