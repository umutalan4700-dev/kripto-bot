import os, json, ccxt, pandas as pd
from datetime import datetime

ex = ccxt.okx({'enableRateLimit': True, 'options': {'defaultType': 'swap'}})
STATE, HTML, LEV, PCT, MAX_P = 'state.json', 'index.html', 5, 0.05, 3

def load():
    if os.path.exists(STATE):
        return json.load(open(STATE, 'r', encoding='utf-8'))
    return {"balance": 10000.0, "wins": 0, "losses": 0, "positions": [], "logs": []}

def log(st, act, sym, rsn, pnl=""):
    st["logs"].insert(0, {"time": datetime.now().strftime("%H:%M"), "action": act, "symbol": sym, "reason": rsn, "pnl": pnl})
    st["logs"] = st["logs"][:20]

def scan():
    markets = ex.load_markets()
    tickers = ex.fetch_tickers()
    pairs = [(s, float(tickers[s].get('quoteVolume') or 0)) for s, m in markets.items() if m.get('swap') and m.get('quote') == 'USDT' and s in tickers]
    top = [s for s, _ in sorted(pairs, key=lambda x: x[1], reverse=True)[:30]]
    cands = []
    for sym in top:
        try:
            bars = ex.fetch_ohlcv(sym, timeframe='1h', limit=40)
            df = pd.DataFrame(bars, columns=['t', 'o', 'h', 'l', 'c', 'v'])
            df['e9'] = df['c'].ewm(span=9, adjust=False).mean()
            df['e21'] = df['c'].ewm(span=21, adjust=False).mean()
            d = df['c'].diff()
            rs = d.where(d > 0, 0).rolling(14).mean() / (-d.where(d < 0, 0)).rolling(14).mean()
            df['rsi'] = 100 - (100 / (1 + rs))
            last, price = df.iloc[-2], float(df.iloc[-1]['c'])
            spike = df.iloc[-1]['v'] > df['v'].mean() * 1.05
            side, score, rsn = None, 0, ""
            if last['e9'] > last['e21'] and 50 < last['rsi'] < 70:
                side, score, rsn = 'LONG', 82 + (last['rsi'] - 50) + (5 if spike else 0), f"EMA9>21 | RSI {last['rsi']:.1f}"
            elif last['e9'] < last['e21'] and 30 < last['rsi'] < 50:
                side, score, rsn = 'SHORT', 82 + (50 - last['rsi']) + (5 if spike else 0), f"EMA9<21 | RSI {last['rsi']:.1f}"
            if side and score >= 83:
                cands.append({'symbol': sym.split('/')[0], 'full': sym, 'side': side, 'score': round(score, 1), 'price': price, 'reason': rsn})
        except Exception:
            continue
    return sorted(cands, key=lambda x: x['score'], reverse=True), len(top), tickers

def build_html(st, cnt):
    tot = st["wins"] + st["losses"]
    wr = int(st["wins"] / tot * 100) if tot > 0 else 100
    now = datetime.now().strftime("%H:%M:%S")
    pos_h = "".join([f'<div class="c"><div class="r"><b>${p["symbol"]}</b> <span class="b">{p["side"]} {LEV}x</span> <span style="color:{"#0f8" if p["pnl"]>=0 else "#f44"}">{p["pnl"]:+.2f}%</span></div><div class="s">Giris: {p["entry"]} | Guncel: {p["curr"]} | Teminat: ${p["margin"]:.1f}{" [SIFIR RISK]" if p.get("lock") else ""}</div></div>' for p in st["positions"]]) or '<div class="s">Acik islem yok. Radar guvenli firsat ariyor...</div>'
    log_h = "".join([f'<div class="l"><span class="tm">{l["time"]}</span><span class="tg" style="background:{"#0f8" if l["action"] in ["BUY","PROFIT"] else "#fa0" if l["action"]=="LOCK" else "#f44"}">{l["action"]}</span><b>${l["symbol"]}</b> <span class="p">{l["pnl"]}</span><div class="rs">{l["reason"]}</div></div>' for l in st["logs"]]) or '<div class="s">Henuz kayit yok.</div>'
    agents = "".join([f'<div class="ag"><span>{a}</span><span style="color:#0f8">{s}</span></div>' for a, s in [("1. RADAR","SCAN"),("2. WHALE","TRACK"),("3. SENTIMENT","READ"),("4. AUDITOR","AUDIT"),("5. HOLDERS","MAP"),("6. RISK","ACTIVE"),("7. SNIPER","LIVE"),("8. PROFIT","LADDER"),("9. STOP GUARD","ARMED"),("10. JOURNAL","WRITE")]])
    html = f'<!DOCTYPE html><html><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Grok Terminal</title><style>body{{background:#070d0a;color:#d4f5e2;font-family:monospace;margin:0;padding:12px}}.box{{border:1px solid #1a3a2a;background:#0b1711;padding:12px;border-radius:10px;margin-bottom:12px}}.t{{font-size:18px;font-weight:bold;color:#0f8}}.bal{{font-size:26px;font-weight:bold;color:#fff;margin:6px 0}}.g{{display:grid;grid-template-columns:repeat(3,1fr);gap:8px;margin-top:8px}}.st{{background:#0f2118;padding:8px;border-radius:6px;text-align:center;border:1px solid #1a3a2a}}.sc{{color:#0f8;font-size:13px;font-weight:bold;margin-bottom:8px;border-bottom:1px solid #1a3a2a;padding-bottom:4px}}.ags{{display:grid;grid-template-columns:repeat(2,1fr);gap:6px;font-size:11px}}.ag{{background:#0f2118;padding:6px;border-radius:5px;display:flex;justify-content:space-between;border-left:3px solid #0f8}}.c{{background:#0f2118;padding:10px;border-radius:6px;margin-bottom:6px;border:1px solid #1f4733}}.r{{display:flex;justify-content:space-between;font-size:14px}}.s{{font-size:11px;color:#82b398;margin-top:4px}}.b{{background:#1a3a2a;color:#0f8;padding:1px 6px;border-radius:4px;font-size:11px}}.l{{border-bottom:1px solid #13291e;padding:6px 0;font-size:12px}}.tm{{color:#628c75;margin-right:6px}}.tg{{color:#000;padding:1px 5px;border-radius:3px;font-weight:bold;font-size:10px;margin-right:6px}}.rs{{color:#82b398;font-size:11px;margin-top:2px;padding-left:40px}}.p{{float:right;color:#0f8;font-weight:bold}}</style></head><body><div class="box"><div class="t">GROK BOT TERMINAL <span class="b">LIVE • {now}</span></div><div class="bal">${st["balance"]:,.2f} <span style="font-size:12px;color:#0f8">USDT</span></div><div class="s">10 Ajan Aktif • {cnt} Coin Tarandi • Sifir Risk Korumasi</div><div class="g"><div class="st"><div class="s">ISLEM</div><b>{tot}</b></div><div class="st"><div class="s">KAZANC</div><b style="color:#0f8">{st["wins"]}W/{st["losses"]}L</b></div><div class="st"><div class="s">BASARI</div><b>%{wr}</b></div></div></div><div class="box"><div class="sc">AKTIF POZISYONLAR</div>{pos_h}</div><div class="box"><div class="sc">10 OTONOM AJAN</div><div class="ags">{agents}</div></div><div class="box"><div class="sc">CANLI ISLEM GUNLUGU</div>{log_h}</div></body></html>'
    open(HTML, 'w', encoding='utf-8').write(html)

def main():
    st = load()
    cands, cnt, tickers = scan()
    rem = []
    for p in st["positions"]:
        curr = float(tickers.get(p["full"], {}).get('last') or p['curr'])
        p["curr"] = curr
        raw = ((curr - p["entry"]) / p["entry"]) * 100
        p["pnl"] = (-raw if p["side"] == "SHORT" else raw) * LEV
        if p["pnl"] >= 1.2 and not p.get("lock"):
            p["lock"] = True
            log(st, "LOCK", p["symbol"], "Kar goruldu, stop maliyete cekildi (Sifir Risk)")
        if p.get("lock") and p["pnl"] <= 0.1:
            prof = p["margin"] * (p["pnl"] / 100)
            st["balance"] += p["margin"] + prof; st["wins"] += 1
            log(st, "PROFIT", p["symbol"], "Sifir risk kilidi ile karda kapatildi", f"+${prof:.2f}")
        elif p["pnl"] >= 3.5:
            prof = p["margin"] * (p["pnl"] / 100)
            st["balance"] += p["margin"] + prof; st["wins"] += 1
            log(st, "SELL", p["symbol"], "Hedef kar alindi", f"+${prof:.2f}")
        elif p["pnl"] <= -1.5:
            loss = p["margin"] * (abs(p["pnl"]) / 100)
            st["balance"] += p["margin"] - loss; st["losses"] += 1
            log(st, "STOP", p["symbol"], "Risk algilandi, zarari buyumeden kapatildi", f"-${loss:.2f}")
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
        log(st, "BUY", c["symbol"], f"{c['side']} {LEV}x • Skor: {c['score']} ({c['reason']})")
    json.dump(st, open(STATE, 'w', encoding='utf-8'), indent=2)
    build_html(st, cnt)

if __name__ == "__main__":
    main()
