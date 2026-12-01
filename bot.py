import os, json, time, ccxt, pandas as pd
from datetime import datetime

STATE, LEV, PCT, MAX_POS = 'state.json', 5, 0.08, 5
STOCKS = {'AAPL','ACN','ADBE','ADI','AMZN','AMD','BABA','COIN','CRCL','GOOGL','INTC','META','MSFT','MSTR','NFLX','NVDA','ORCL','PLTR','TSLA','ACU','QQQ','SPY'}

def get_exchange():
    for name, opts in [
        ('okx', {'enableRateLimit': True, 'hostname': 'okx.com', 'options': {'defaultType': 'swap'}, 'headers': {'User-Agent': 'Mozilla/5.0'}}),
        ('bybit', {'enableRateLimit': True, 'options': {'defaultType': 'linear'}}),
        ('kucoinfutures', {'enableRateLimit': True}),
        ('gateio', {'enableRateLimit': True, 'options': {'defaultType': 'swap'}})
    ]:
        try:
            ex = getattr(ccxt, name)(opts)
            mk = ex.load_markets()
            if mk:
                return ex, mk, name.upper()
        except Exception:
            continue
    return None, {}, "NONE"
def load():
    if os.path.exists(STATE):
        try:
            return json.load(open(STATE, 'r', encoding='utf-8'))
        except Exception:
            pass
    return {"balance": 10000.0, "wins": 0, "losses": 0, "positions": [], "logs": []}

def log(st, act, sym, rsn, pnl=""):
    st["logs"].insert(0, {"time": datetime.now().strftime("%H:%M:%S"), "action": act, "symbol": sym, "reason": rsn, "pnl": pnl})
    st["logs"] = st["logs"][:35]

def is_crypto(sym, m):
    base = sym.split('/')[0]
    if base in STOCKS or str(m.get('info', {}).get('instFamily', '')).endswith('-USD'):
        return False
    return bool(m.get('swap') and m.get('quote') == 'USDT' and m.get('active', True))
def scan(ex, markets, full_scan=True, cached=[]):
    tickers = ex.fetch_tickers()
    if not full_scan and cached:
        return cached, tickers
    scored = []
    for s, m in markets.items():
        if not is_crypto(s, m) or s not in tickers:
            continue
        t = tickers[s]
        vol = float(t.get('quoteVolume') or 0)
        chg = abs(float(t.get('percentage') or 0))
        if vol < 100000:
            continue
        scored.append((s, vol * (1 + chg / 5)))
    shortlist = [s for s, _ in sorted(scored, key=lambda x: x[1], reverse=True)[:40]]
    cands = []
    for sym in shortlist:
        try:
            bars = ex.fetch_ohlcv(sym, timeframe='5m', limit=30)
            if not bars or len(bars) < 22:
                continue
            df = pd.DataFrame(bars, columns=['t', 'o', 'h', 'l', 'c', 'v'])
            e9 = df['c'].ewm(span=9, adjust=False).mean()
            e21 = df['c'].ewm(span=21, adjust=False).mean()
            d = df['c'].diff()
            gain = d.where(d > 0, 0).rolling(14).mean()
            loss = (-d.where(d < 0, 0)).rolling(14).mean().replace(0, 1e-9)
            rsi = 100 - (100 / (1 + (gain / loss)))
            last_e9, last_e21, last_rsi, price = e9.iloc[-1], e21.iloc[-1], rsi.iloc[-1], float(df.iloc[-1]['c'])
            coin = sym.split('/')[0]
            if last_e9 > last_e21 and 48 < last_rsi < 80:
                cands.append({'symbol': coin, 'full': sym, 'side': 'LONG', 'score': round(80 + (last_rsi - 48), 1), 'price': price, 'reason': f"5M EMA9>21 RSI {last_rsi:.1f}"})
            elif last_e9 < last_e21 and 20 < last_rsi < 52:
                cands.append({'symbol': coin, 'full': sym, 'side': 'SHORT', 'score': round(80 + (52 - last_rsi), 1), 'price': price, 'reason': f"5M EMA9<21 RSI {last_rsi:.1f}"})
        except Exception:
            continue
    return sorted(cands, key=lambda x: x['score'], reverse=True), tickers
def step(ex, st, markets, full_scan, cached):
    cands, tickers = scan(ex, markets, full_scan, cached)
    rem = []
    for p in st["positions"]:
        cs = p["symbol"][0] if isinstance(p["symbol"], list) else str(p["symbol"]).split('/')[0]
        p["symbol"] = cs
        t_data = tickers.get(p["full"]) or tickers.get(f"{cs}/USDT:USDT") or {}
        curr = float(t_data.get('last') or p['curr'])
        p["curr"] = curr
        raw = ((curr - p["entry"]) / p["entry"]) * 100
        p["pnl"] = (-raw if p["side"] == "SHORT" else raw) * LEV
        if cs in STOCKS:
            prof = p["margin"] * (p["pnl"] / 100)
            st["balance"] += p["margin"] + prof
            log(st, "SELL", cs, "Hisse filtrelendi", f"{prof:+.2f}$")
            continue
        if p["pnl"] >= 1.2 and not p.get("lock"):
            p["lock"] = True
            log(st, "LOCK", cs, "Stop maliyete cekildi")
        if p["pnl"] >= 2.8:
            prof = p["margin"] * (p["pnl"] / 100)
            st["balance"] += p["margin"] + prof
            st["wins"] += 1
            log(st, "SELL", cs, "Hedef kar", f"+${prof:.2f}")
        elif p.get("lock") and p["pnl"] <= 0.15:
            prof = p["margin"] * (p["pnl"] / 100)
            st["balance"] += p["margin"] + prof
            st["wins"] += 1
            log(st, "PROFIT", cs, "Sifir risk kapandi", f"+${prof:.2f}")
        elif p["pnl"] <= -1.2:
            loss = p["margin"] * (abs(p["pnl"]) / 100)
            st["balance"] += p["margin"] - loss
            st["losses"] += 1
            log(st, "STOP", cs, "Zarar kesildi", f"-${loss:.2f}")
        else:
            rem.append(p)
    st["positions"] = rem
    opens = [p["symbol"] for p in st["positions"]]
    for c in cands:
        if len(st["positions"]) >= MAX_POS:
            break
        if c["symbol"] in opens:
            continue
        m = st["balance"] * PCT
        if m < 10:
            break
        st["balance"] -= m
        opens.append(c["symbol"])
        st["positions"].append({"symbol": c["symbol"], "full": c["full"], "side": c["side"], "entry": c["price"], "curr": c["price"], "margin": m, "pnl": 0.0, "lock": False})
        log(st, "BUY", c["symbol"], f"{c['side']} {LEV}x ({c['reason']})")
    json.dump(st, open(STATE, 'w', encoding='utf-8'), indent=2)
    return cands

def main():
    st = load()
    ex, markets, src = get_exchange()
    if not ex:
        log(st, "ERR", "API", "Borsa baglantisi engellendi")
        json.dump(st, open(STATE, 'w', encoding='utf-8'), indent=2)
        return
    log(st, "SYS", src, f"7/24 Motor ({len(markets)} parite)")
    cached, end_t, i = [], time.time() + 180, 0
    while time.time() < end_t:
        try:
            cached = step(ex, st, markets, i % 3 == 0, cached)
            i += 1
        except Exception as e:
            log(st, "ERR", "STEP", str(e)[:45])
            json.dump(st, open(STATE, 'w', encoding='utf-8'), indent=2)
        time.sleep(5)

if __name__ == "__main__":
    main()

    