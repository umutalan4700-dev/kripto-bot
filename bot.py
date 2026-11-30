import os, json, ccxt, pandas as pd
from datetime import datetime

ex = ccxt.okx({'enableRateLimit': True, 'options': {'defaultType': 'swap'}})
STATE, LEV, PCT, MAX_P = 'state.json', 5, 0.04, 5

def load():
    if os.path.exists(STATE):
        st = json.load(open(STATE, 'r', encoding='utf-8'))
        st.setdefault("history", [10000.0])
        return st
    return {"balance": 10000.0, "wins": 0, "losses": 0, "positions": [], "logs": [], "history": [10000.0]}

def log(st, act, sym, rsn, pnl=""):
    st["logs"].insert(0, {"time": datetime.now().strftime("%H:%M:%S"), "action": act, "symbol": sym, "reason": rsn, "pnl": pnl})
    st["logs"] = st["logs"][:30]

def scan():
    markets, tickers = ex.load_markets(), ex.fetch_tickers()
    pairs = [(s, float(tickers[s].get('quoteVolume') or 0)) for s, m in markets.items() if m.get('swap') and m.get('quote') == 'USDT' and s in tickers]
    top = [s for s, _ in sorted(pairs, key=lambda x: x[1], reverse=True)[:50]]
    cands = []
    for sym in top:
        try:
            bars = ex.fetch_ohlcv(sym, timeframe='15m', limit=35)
            df = pd.DataFrame(bars, columns=['t', 'o', 'h', 'l', 'c', 'v'])
            df['e9'], df['e21'] = df['c'].ewm(span=9, adjust=False).mean(), df['c'].ewm(span=21, adjust=False).mean()
            d = df['c'].diff()
            df['rsi'] = 100 - (100 / (1 + (d.where(d > 0, 0).rolling(14).mean() / (-d.where(d < 0, 0)).rolling(14).mean())))
            last, price = df.iloc[-2], float(df.iloc[-1]['c'])
            spike = df.iloc[-1]['v'] > df['v'].mean() * 1.05
            side, score, rsn = (None, 0, "")
            if last['e9'] > last['e21'] and 50 < last['rsi'] < 72:
                side, score, rsn = 'LONG', 82 + (last['rsi'] - 50) + (5 if spike else 0), f"15m EMA9>21 | RSI {last['rsi']:.1f}"
            elif last['e9'] < last['e21'] and 28 < last['rsi'] < 50:
                side, score, rsn = 'SHORT', 82 + (50 - last['rsi']) + (5 if spike else 0), f"15m EMA9<21 | RSI {last['rsi']:.1f}"
            if side and score >= 82:
                cands.append({'symbol': sym.split('/')[0], 'full': sym, 'side': side, 'score': round(score, 1), 'price': price, 'reason': rsn})
        except Exception: continue
    return sorted(cands, key=lambda x: x['score'], reverse=True), tickers

def main():
    st = load()
    cands, tickers = scan()
    rem, locked_val = [], 0.0
    for p in st["positions"]:
        cs = p["symbol"][0] if isinstance(p["symbol"], list) else str(p["symbol"]).split('/')[0]
        p["symbol"] = cs
        curr = float(tickers.get(p["full"], {}).get('last') or p['curr'])
        p["curr"], raw = curr, ((curr - p["entry"]) / p["entry"]) * 100
        p["pnl"] = (-raw if p["side"] == "SHORT" else raw) * LEV
        if p["pnl"] >= 1.0 and not p.get("lock"):
            p["lock"] = True; log(st, "LOCK", cs, "Kar goruldu, stop maliyete cekildi")
        if p.get("lock") and p["pnl"] <= 0.1:
            prof = p["margin"] * (p["pnl"] / 100); st["balance"] += p["margin"] + prof; st["wins"] += 1; log(st, "PROFIT", cs, "Sifir risk kilidi ile kapandi", f"+${prof:.2f}")
        elif p["pnl"] >= 2.5:
            prof = p["margin"] * (p["pnl"] / 100); st["balance"] += p["margin"] + prof; st["wins"] += 1; log(st, "SELL", cs, "Hedef kar alindi", f"+${prof:.2f}")
        elif p["pnl"] <= -1.2:
            loss = p["margin"] * (abs(p["pnl"]) / 100); st["balance"] += p["margin"] - loss; st["losses"] += 1; log(st, "STOP", cs, "Risk algilandi, zarari kesildi", f"-${loss:.2f}")
        else:
            locked_val += p["margin"] * (1 + p["pnl"] / 100); rem.append(p)
    st["positions"] = rem
    opens = [p["symbol"] for p in st["positions"]]
    for c in cands:
        if len(st["positions"]) >= MAX_P or c["symbol"] in opens: continue
        m = st["balance"] * PCT
        if m < 10: break
        st["balance"] -= m; locked_val += m
        st["positions"].append({"symbol": c["symbol"], "full": c["full"], "side": c["side"], "entry": c["price"], "curr": c["price"], "margin": m, "pnl": 0.0, "lock": False})
        log(st, "BUY", c["symbol"], f"{c['side']} {LEV}x • Skor:{c['score']} ({c['reason']})")
    te = round(st["balance"] + locked_val, 2)
    st["history"].append(te); st["history"] = st["history"][-30:]
    json.dump(st, open(STATE, 'w', encoding='utf-8'), indent=2)

if __name__ == "__main__":
    main()
