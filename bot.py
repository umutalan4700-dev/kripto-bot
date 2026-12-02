import os, json, time, urllib.request, pandas as pd
from datetime import datetime
from zoneinfo import ZoneInfo

STATE, LEV, PCT, MAX_POS = 'state.json', 5, 0.08, 5

def get_json(url):
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read().decode())

def load():
    if os.path.exists(STATE):
        try: return json.load(open(STATE, 'r', encoding='utf-8'))
        except Exception: pass
    return {"balance": 10000.0, "wins": 0, "losses": 0, "positions": [], "logs": [], "candles": {}}

def log(st, act, sym, rsn, pnl=""):
    t = datetime.now(ZoneInfo("Europe/Berlin")).strftime("%H:%M:%S")
    st["logs"].insert(0, {"time": t, "action": act, "symbol": sym, "reason": rsn, "pnl": pnl})
    st["logs"] = st["logs"][:35]

def get_markets():
    data = get_json("https://gateio.ws")
    tickers = {x['contract']: float(x['last']) for x in data if float(x.get('last', 0)) > 0}
    ranked = sorted([x for x in data if float(x.get('volume_24h_usd', 0)) > 500000], key=lambda x: abs(float(x.get('change_percentage', 0))), reverse=True)[:20]
    return tickers, ranked
def fetch_bars(sym):
    bars = get_json(f"https://gateio.ws{sym}&interval=5m&limit=24")
    return [[float(b['o']), float(b['h']), float(b['l']), float(b['c']), float(b.get('v', 1))] for b in bars]

def scan(st, ranked):
    st.setdefault("candles", {})
    try: st["candles"]["BTC"] = fetch_bars("BTC_USDT")
    except Exception: pass
    cands = []
    for item in ranked:
        sym = item['contract']
        coin = sym.replace('_USDT', '')
        try:
            ohlc = fetch_bars(sym)
            if len(ohlc) < 22: continue
            st["candles"][coin] = ohlc
            closes = pd.Series([b[3] for b in ohlc])
            e9 = closes.ewm(span=9, adjust=False).mean().iloc[-1]
            e21 = closes.ewm(span=21, adjust=False).mean().iloc[-1]
            d = closes.diff()
            gain = d.where(d > 0, 0).rolling(14).mean().iloc[-1]
            loss = (-d.where(d < 0, 0)).rolling(14).mean().iloc[-1] or 1e-9
            rsi = 100 - (100 / (1 + (gain / loss)))
            price = float(closes.iloc[-1])
            side = 'LONG' if e9 >= e21 else 'SHORT'
            cands.append({'symbol': coin, 'full': sym, 'side': side, 'score': round(80 + abs(rsi - 50), 1), 'price': price, 'reason': f"5M {side} RSI {rsi:.1f}"})
        except Exception: continue
    return sorted(cands, key=lambda x: x['score'], reverse=True)

def step(st, full_scan, cached):
    tickers, ranked = get_markets()
    cands = scan(st, ranked) if (full_scan or not cached) else cached
    rem = []
    for p in st["positions"]:
        cs = p["symbol"]
        sym = p.get("full") or f"{cs}_USDT"
        curr = tickers.get(sym, p["curr"])
        p["curr"] = curr
        raw = ((curr - p["entry"]) / p["entry"]) * 100
        p["pnl"] = (-raw if p["side"] == "SHORT" else raw) * LEV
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
        else: rem.append(p)
    st["positions"] = rem
    opens = [p["symbol"] for p in st["positions"]]
    for c in cands:
        if len(st["positions"]) >= MAX_POS: break
        if c["symbol"] in opens: continue
        m = st["balance"] * PCT
        if m < 10: break
        st["balance"] -= m
        opens.append(c["symbol"])
        st["positions"].append({"symbol": c["symbol"], "full": c["full"], "side": c["side"], "entry": c["price"], "curr": c["price"], "margin": m, "pnl": 0.0, "lock": False})
        log(st, "BUY", c["symbol"], f"{c['side']} {LEV}x ({c['reason']})")
    json.dump(st, open(STATE, 'w', encoding='utf-8'), indent=2)
    return cands

def main():
    st = load()
    try:
        tickers, _ = get_markets()
        log(st, "SYS", "GATE", f"7/24 Motor ({len(tickers)} parite)")
    except Exception as e:
        log(st, "ERR", "API", str(e)[:45])
        json.dump(st, open(STATE, 'w', encoding='utf-8'), indent=2)
        return
    cached, end_t, i = [], time.time() + 180, 0
    while time.time() < end_t:
        try:
            cached = step(st, i % 3 == 0, cached)
            i += 1
        except Exception as e:
            log(st, "ERR", "STEP", str(e)[:45])
            json.dump(st, open(STATE, 'w', encoding='utf-8'), indent=2)
        time.sleep(5)

if __name__ == "__main__":
    main()
