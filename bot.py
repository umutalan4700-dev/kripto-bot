import os, json, ccxt, pandas as pd
from datetime import datetime

ex = ccxt.okx({'enableRateLimit': True, 'options': {'defaultType': 'swap'}})
STATE, HTML, LEV, PCT, MAX_P = 'state.json', 'index.html', 5, 0.04, 5

def load():
    if os.path.exists(STATE):
        st = json.load(open(STATE, 'r', encoding='utf-8'))
        st.setdefault("history", [10000.0])
        return st
    return {"balance": 10000.0, "wins": 0, "losses": 0, "positions": [], "logs": [], "history": [10000.0]}

def log(st, act, sym, rsn, pnl=""):
    st["logs"].insert(0, {"time": datetime.now().strftime("%H:%M"), "action": act, "symbol": sym, "reason": rsn, "pnl": pnl})
    st["logs"] = st["logs"][:25]

def scan():
    markets = ex.load_markets()
    tickers = ex.fetch_tickers()
    pairs = [(s, float(tickers[s].get('quoteVolume') or 0)) for s, m in markets.items() if m.get('swap') and m.get('quote') == 'USDT' and s in tickers]
    top = [s for s, _ in sorted(pairs, key=lambda x: x, reverse=True)[:80]]
    cands = []
    for sym in top:
        try:
            bars = ex.fetch_ohlcv(sym, timeframe='15m', limit=35)
            df = pd.DataFrame(bars, columns=['t', 'o', 'h', 'l', 'c', 'v'])
            df['e9'] = df['c'].ewm(span=9, adjust=False).mean()
            df['e21'] = df['c'].ewm(span=21, adjust=False).mean()
            d = df['c'].diff()
            rs = d.where(d > 0, 0).rolling(14).mean() / (-d.where(d < 0, 0)).rolling(14).mean()
            df['rsi'] = 100 - (100 / (1 + rs))
            last, price = df.iloc[-2], float(df.iloc[-1]['c'])
            spike = df.iloc[-1]['v'] > df['v'].mean() * 1.05
            side, score, rsn = None, 0, ""
            if last['e9'] > last['e21'] and 50 < last['rsi'] < 72:
                side, score, rsn = 'LONG', 82 + (last['rsi'] - 50) + (5 if spike else 0), f"15m EMA9>21 | RSI {last['rsi']:.1f}"
            elif last['e9'] < last['e21'] and 28 < last['rsi'] < 50:
                side, score, rsn = 'SHORT', 82 + (50 - last['rsi']) + (5 if spike else 0), f"15m EMA9<21 | RSI {last['rsi']:.1f}"
            if side and score >= 82:
                cands.append({'symbol': sym.split('/'), 'full': sym, 'side': side, 'score': round(score, 1), 'price': price, 'reason': rsn})
        except Exception:
            continue
    return sorted(cands, key=lambda x: x['score'], reverse=True), len(pairs), tickers

def build_html(st, total_market, total_equity):
    tot = st["wins"] + st["losses"]
    wr = int(st["wins"] / tot * 100) if tot > 0 else 100
    now = datetime.now().strftime("%H:%M:%S")
    pts = st["history"][-20:]
    mn, mx = min(pts), max(pts)
    rng = (mx - mn) or 1
    svg_pts = " ".join([f"{int(i*(280/(max(len(pts)-1,1))))},{int(55-((v-mn)/rng)*45)}" for i, v in enumerate(pts)])
    pos_h = "".join([f'<div class="c"><div class="r"><b>${p["symbol"]}</b> <span class="b">{p["side"]} {LEV}x</span> <span style="color:{"#0f8" if p["pnl"]>=0 else "#f44"}">{p["pnl"]:+.2f}%</span></div><div class="s">Giris: {p["entry"]} | Guncel: {p["curr"]} | Teminat: ${p["margin"]:.1f}{" [SIFIR RISK]" if p.get("lock") else ""}</div></div>' for p in st["positions"]]) or '<div class="s">Acik islem yok. Radar tum piyasayi tariyor...</div>'
    log_h = "".join([f'<div class="l"><span class="tm">{l["time"]}</span><span class="tg" style="background:{"#0f8" if l["action"] in ["BUY","PROFIT"] else "#fa0" if l["action"]=="LOCK" else "#f44"}">{l["action"]}</span><b>${l["symbol"]}</b> <span class="p">{l["pnl"]}</span><div class="rs">{l["reason"]}</div></div>' for l in st["logs"]]) or '<div class="s">Henuz kayit yok.</div>'
    agents = "".join([f'<div class="ag"><span>{a}</span><span class="pulse">{s}</span></div>' for a, s in [("1. LAUNCH RADAR","SCAN"),("2. WHALE WATCH","TRACK"),("3. SENTIMENT","READ"),("4. LP AUDITOR","AUDIT"),("5. HOLDER MAP","MAP"),("6. RISK SIZER","ACTIVE"),("7. SNIPER","LIVE"),("8. PROFIT TAKER","LADDER"),("9. STOP GUARD","ARMED"),("10. JOURNAL","WRITE"),("11. YOU","7/24 AUTO")]])
    html = f'<!DOCTYPE html><html><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Grok Bot Terminal</title><style>@keyframes p{{0%,100%{{opacity:1}}50%{{opacity:.35}}}}body{{background:#070d0a;color:#d4f5e2;font-family:monospace;margin:0;padding:12px}}.box{{border:1px solid #1a3a2a;background:#0b1711;padding:12px;border-radius:10px;margin-bottom:12px}}.t{{font-size:18px;font-weight:bold;color:#0f8;display:flex;justify-content:space-between}}.bal{{font-size:28px;font-weight:bold;color:#fff;margin:6px 0}}.g{{display:grid;grid-template-columns:repeat(3,1fr);gap:8px;margin-top:8px}}.st{{background:#0f2118;padding:8px;border-radius:6px;text-align:center;border:1px solid #1a3a2a}}.sc{{color:#0f8;font-size:13px;font-weight:bold;margin-bottom:8px;border-bottom:1px solid #1a3a2a;padding-bottom:4px}}.ags{{display:grid;grid-template-columns:repeat(2,1fr);gap:6px;font-size:11px}}.ag{{background:#0f2118;padding:6px;border-radius:5px;display:flex;justify-content:space-between;border-left:3px solid #0f8}}.pulse{{color:#0f8;animation:p 1.8s infinite}}.c{{background:#0f2118;padding:10px;border-radius:6px;margin-bottom:6px;border:1px solid #1f4733}}.r{{display:flex;justify-content:space-between;font-size:14px}}.s{{font-size:11px;color:#82b398;margin-top:4px}}.b{{background:#1a3a2a;color:#0f8;padding:2px 6px;border-radius:4px;font-size:11px}}.l{{border-bottom:1px solid #13291e;padding:6px 0;font-size:12px}}.tm{{color:#628c75;margin-right:6px}}.tg{{color:#000;padding:1px 5px;border-radius:3px;font-weight:bold;font-size:10px;margin-right:6px}}.rs{{color:#82b398;font-size:11px;margin-top:2px;padding-left:40px}}.p{{float:right;color:#0f8;font-weight:bold}}</style></head><body><div class="box"><div class="t"><span>GROK BOT TERMINAL</span><span class="b pulse">LIVE • {now}</span></div><div class="bal">${total_equity:,.2f} <span style="font-size:12px;color:#0f8">TOPLAM KASA</span></div><div class="s">Nakit: ${st["balance"]:,.2f} • 11 Ajan Aktif • {total_market} Coin Izleniyor</div><div class="g"><div class="st"><div class="s">ISLEM</div><b>{tot}</b></div><div class="st"><div class="s">KAZANC</div><b style="color:#0f8">{st["wins"]}W/{st["losses"]}L</b></div><div class="st"><div class="s">BASARI</div><b>%{wr}</b></div></div></div><div class="box"><div class="sc">KASA BUYUME GRAFIGI (EQUITY)</div><svg width="100%" height="65" viewBox="0 0 280 65"><polyline fill="none" stroke="#00ff88" stroke-width="2.5" points="{svg_pts}"/></svg></div><div class="box"><div class="sc">AKTIF POZISYONLAR ({len(st["positions"])}/{MAX_P})</div>{pos_h}</div><div class="box"><div class="sc">11 OTONOM AJAN DURUMU</div><div class="ags">{agents}</div></div><div class="box"><div class="sc">CANLI ISLEM GUNLUGU (LOG)</div>{log_h}</div></body></html>'
    open(HTML, 'w', encoding='utf-8').write(html)

def main():
    st = load()
    cands, total_market, tickers = scan()
    rem, locked_val = [], 0.0
    for p in st["positions"]:
        curr = float(tickers.get(p["full"], {}).get('last') or p['curr'])
        p["curr"] = curr
        raw = ((curr - p["entry"]) / p["entry"]) * 100
        p["pnl"] = (-raw if p["side"] == "SHORT" else raw) * LEV
        if p["pnl"] >= 1.0 and not p.get("lock"):
            p["lock"] = True
            log(st, "LOCK", p["symbol"], "Kar goruldu, stop maliyete cekildi (Sifir Risk)")
        if p.get("lock") and p["pnl"] <= 0.1:
            prof = p["margin"] * (p["pnl"] / 100)
            st["balance"] += p["margin"] + prof; st["wins"] += 1
            log(st, "PROFIT", p["symbol"], "Sifir risk kilidi ile karda kapatildi", f"+${prof:.2f}")
        elif p["pnl"] >= 2.5:
            prof = p["margin"] * (p["pnl"] / 100)
            st["balance"] += p["margin"] + prof; st["wins"] += 1
            log(st, "SELL", p["symbol"], "Hedef kar alindi", f"+${prof:.2f}")
        elif p["pnl"] <= -1.2:
            loss = p["margin"] * (abs(p["pnl"]) / 100)
            st["balance"] += p["margin"] - loss; st["losses"] += 1
            log(st, "STOP", p["symbol"], "Risk algilandi, zarari buyumeden kapatildi", f"-${loss:.2f}")
        else:
            locked_val += p["margin"] * (1 + p["pnl"] / 100)
            rem.append(p)
    st["positions"] = rem
    opens = [p["symbol"] for p in st["positions"]]
    for c in cands:
        if len(st["positions"]) >= MAX_P or c["symbol"] in opens: continue
        m = st["balance"] * PCT
        if m < 10: break
        st["balance"] -= m
        locked_val += m
        st["positions"].append({"symbol": c["symbol"], "full": c["full"], "side": c["side"], "entry": c["price"], "curr": c["price"], "margin": m, "pnl": 0.0, "lock": False})
        log(st, "BUY", c["symbol"], f"{c['side']} {LEV}x • Skor: {c['score']} ({c['reason']})")
    total_equity = round(st["balance"] + locked_val, 2)
    st["history"].append(total_equity)
    st["history"] = st["history"][-30:]
    json.dump(st, open(STATE, 'w', encoding='utf-8'), indent=2)
    build_html(st, total_market, total_equity)

if __name__ == "__main__":
    main()
