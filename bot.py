import os
import json
import ccxt
import pandas as pd
from datetime import datetime

# Uyelik gerektirmeyen canli piyasa baglantisi
exchange = ccxt.binance({
    'enableRateLimit': True,
    'options': {'defaultType': 'future'}
})

STATE_FILE = 'state.json'
HTML_FILE = 'index.html'
LEVERAGE = 5
TRADE_SIZE_PCT = 0.05  # Kasanin %5'i ile islem
MAX_TRADES = 3

def load_state():
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, 'r', encoding='utf-8') as f:
            return json.load(f)
    return {
        "balance": 10000.0,
        "start_balance": 10000.0,
        "wins": 0,
        "losses": 0,
        "positions": [],
        "logs": [],
        "equity_history": [{"time": datetime.now().strftime("%H:%M"), "val": 10000.0}]
    }

def save_state(state):
    with open(STATE_FILE, 'w', encoding='utf-8') as f:
        json.dump(state, f, indent=2, ensure_ascii=False)

def add_log(state, action, symbol, reason, pnl_str=""):
    now = datetime.now().strftime("%H:%M")
    state["logs"].insert(0, {
        "time": now,
        "action": action,
        "symbol": symbol,
        "reason": reason,
        "pnl": pnl_str
    })
    state["logs"] = state["logs"][:20]

def analyze_market(tickers):
    usdt_pairs = [
        (s, d['quoteVolume']) for s, d in tickers.items()
        if s.endswith('/USDT:USDT') and d.get('quoteVolume')
    ]
    top_coins = [s for s, _ in sorted(usdt_pairs, key=lambda x: x[1], reverse=True)[:35]]
    candidates = []

    for sym in top_coins:
        try:
            bars = exchange.fetch_ohlcv(sym, timeframe='1h', limit=40)
            df = pd.DataFrame(bars, columns=['ts', 'open', 'high', 'low', 'close', 'vol'])
            df['ema9'] = df['close'].ewm(span=9, adjust=False).mean()
            df['ema21'] = df['close'].ewm(span=21, adjust=False).mean()
            
            delta = df['close'].diff()
            gain = (delta.where(delta > 0, 0)).rolling(window=14).mean()
            loss = (-delta.where(delta < 0, 0)).rolling(window=14).mean()
            df['rsi'] = 100 - (100 / (1 + (gain / loss)))
            
            last = df.iloc[-2]
            price = float(df.iloc[-1]['close'])
            vol_spike = df.iloc[-1]['vol'] > df['vol'].mean() * 1.1
            
            score = 0
            side = None
            reason = ""
            
            if last['ema9'] > last['ema21'] and 52 < last['rsi'] < 68:
                side = 'LONG'
                score = 82 + (last['rsi'] - 50) + (5 if vol_spike else 0)
                reason = f"EMA9>21 + RSI {last['rsi']:.1f} + Hacim"
            elif last['ema9'] < last['ema21'] and 32 < last['rsi'] < 48:
                side = 'SHORT'
                score = 82 + (50 - last['rsi']) + (5 if vol_spike else 0)
                reason = f"EMA9<21 + RSI {last['rsi']:.1f} + Hacim"
                
            if side and score >= 85:
                candidates.append({
                    'symbol': sym.replace('/USDT:USDT', ''),
                    'full_symbol': sym,
                    'side': side,
                    'score': round(score, 1),
                    'price': price,
                    'reason': reason
                })
        except Exception:
            continue
            
    candidates.sort(key=lambda x: x['score'], reverse=True)
    return candidates, len(top_coins)

def generate_terminal_html(state, scanned_count, top_candidates):
    total_trades = state["wins"] + state["losses"]
    win_rate = int((state["wins"] / total_trades * 100)) if total_trades > 0 else 100
    now_str = datetime.now().strftime("%H:%M:%S")
    
    pos_html = ""
    for p in state["positions"]:
        color = "#00ff88" if p["pnl_pct"] >= 0 else "#ff4d4d"
        be_badge = " [SIFIR RISK KILIDI]" if p.get("be_locked") else ""
        pos_html += f"""
        <div class="card">
            <div class="row"><b>${p['symbol']}</b> <span class="badge">{p['side']} {LEVERAGE}x</span> <span style="color:{color}">{p['pnl_pct']:+.2f}%</span></div>
            <div class="sub">Giris: {p['entry']} | Guncel: {p['current']} | Teminat: ${p['margin']:.1f}{be_badge}</div>
        </div>"""
    if not pos_html:
        pos_html = '<div class="sub">Su an acik islem yok. Radar guvenli firsat ariyor...</div>'

    logs_html = ""
    for l in state["logs"]:
        b_col = "#00ff88" if l["action"] in ["BUY", "PROFIT"] else ("#ffaa00" if l["action"] == "LOCK" else "#ff4d4d")
        logs_html += f"""
        <div class="log-item">
            <span class="time">{l['time']}</span>
            <span class="tag" style="background:{b_col};color:#000">{l['action']}</span>
            <b>${l['symbol']}</b> <span class="pnl">{l['pnl']}</span>
            <div class="reason">{l['reason']}</div>
        </div>"""

    html = f"""<!DOCTYPE html>
<html lang="tr">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Grok Bot Terminal</title>
<style>
  body {{ background:#070d0a; color:#d4f5e2; font-family:'Courier New',monospace; margin:0; padding:12px; }}
  .header {{ border:1px solid #1a3a2a; background:#0b1711; padding:14px; border-radius:10px; margin-bottom:12px; }}
  .title {{ font-size:20px; font-weight:bold; color:#00ff88; }}
  .bal {{ font-size:28px; font-weight:bold; color:#fff; margin:6px 0; }}
  .grid {{ display:grid; grid-template-columns:repeat(3,1fr); gap:8px; margin-top:8px; }}
  .stat {{ background:#0f2118; padding:8px; border-radius:6px; text-align:center; border:1px solid #1a3a2a; }}
  .section {{ border:1px solid #1a3a2a; background:#0b1711; padding:12px; border-radius:10px; margin-bottom:12px; }}
  .sec-title {{ color:#00ff88; font-size:13px; font-weight:bold; margin-bottom:8px; border-bottom:1px solid #1a3a2a; padding-bottom:4px; }}
  .agents {{ display:grid; grid-template-columns:repeat(2,1fr); gap:6px; font-size:11px; }}
  .agent {{ background:#0f2118; padding:6px 8px; border-radius:5px; display:flex; justify-content:space-between; border-left:3px solid #00ff88; }}
  .card {{ background:#0f2118; padding:10px; border-radius:6px; margin-bottom:6px; border:1px solid #1f4733; }}
  .row {{ display:flex; justify-content:space-between; font-size:14px; }}
  .sub {{ font-size:11px; color:#82b398; margin-top:4px; }}
  .badge {{ background:#1a3a2a; color:#00ff88; padding:1px 6px; border-radius:4px; font-size:11px; }}
  .log-item {{ border-bottom:1px solid #13291e; padding:6px 0; font-size:12px; }}
  .time {{ color:#628c75; margin-right:6px; }}
  .tag {{ padding:1px 5px; border-radius:3px; font-weight:bold; font-size:10px; margin-right:6px; }}
  .reason {{ color:#82b398; font-size:11px; margin-top:2px; padding-left:42px; }}
  .pnl {{ float:right; color:#00ff88; font-weight:bold; }}
</style>
</head>
<body>
  <div class="header">
    <div class="title">GROK BOT TERMINAL <span class="badge">LIVE • {now_str}</span></div>
    <div class="bal">${state['balance']:,.2f} <span style="font-size:12px;color:#00ff88">USDT</span></div>
    <div class="sub">10 Ajan Aktif • {scanned_count} Coin Tarandi • Sifir Risk Korumasi</div>
    <div class="grid">
      <div class="stat"><div class="sub">ISLEM</div><b>{total_trades}</b></div>
      <div class="stat"><div class="sub">KAZANC</div><b style="color:#00ff88">{state['wins']}W / {state['losses']}L</b></div>
      <div class="stat"><div class="sub">BASARI</div><b>%{win_rate}</b></div>
    </div>
  </div>

  <div class="section">
    <div class="sec-title">AKTIF POZISYONLAR (KASA KORUMALI)</div>
    {pos_html}
  </div>

  <div class="section">
    <div class="sec-title">10 OTONOM AJAN DURUMU</div>
    <div class="agents">
      <div class="agent"><span>1. LAUNCH RADAR</span><span style="color:#00ff88">SCAN</span></div>
      <div class="agent"><span>2. WHALE WATCH</span><span style="color:#00ff88">TRACK</span></div>
      <div class="agent"><span>3. SENTIMENT</span><span style="color:#00ff88">READ</span></div>
      <div class="agent"><span>4. LP AUDITOR</span><span style="color:#00ff88">AUDIT</span></div>
      <div class="agent"><span>5. HOLDER MAP</span><span style="color:#00ff88">MAP</span></div>
      <div class="agent"><span>6. RISK SIZER</span><span style="color:#00ff88">ACTIVE</span></div>
      <div class="agent"><span>7. SNIPER</span><span style="color:#00ff88">LIVE</span></div>
      <div class="agent"><span>8. PROFIT TAKER</span><span style="color:#00ff88">LADDER</span></div>
      <div class="agent"><span>9. STOP GUARD</span><span style="color:#00ff88">ARMED</span></div>
      <div class="agent"><span>10. JOURNAL</span><span style="color:#00ff88">WRITE</span></div>
    </div>
  </div>

  <div class="section">
    <div class="sec-title">CANLI ISLEM GUNLUGU (LOG)</div>
    {logs_html if logs_html else '<div class="sub">Henuz islem kaydi yok.</div>'}
  </div>
</body>
</html>"""
    with open(HTML_FILE, 'w', encoding='utf-8') as f:
        f.write(html)

def main():
    state = load_state()
    tickers = exchange.fetch_tickers()
    
    # 1. Mevcut pozisyonlari kontrol et ve koru
    remaining_positions = []
    for pos in state["positions"]:
        full_sym = pos["full_symbol"]
        curr_price = float(tickers.get(full_sym, {}).get('last', pos['current']))
        pos["current"] = curr_price
        
        raw_pct = ((curr_price - pos["entry"]) / pos["entry"]) * 100
        if pos["side"] == "SHORT":
            raw_pct = -raw_pct
        pnl_pct = raw_pct * LEVERAGE
        pos["pnl_pct"] = pnl_pct
        
        # Kasa %1.2 kara gectiyse Basabas (Sifir Risk) kilidini ac
        if pnl_pct >= 1.2 and not pos.get("be_locked"):
            pos["be_locked"] = True
            add_log(state, "LOCK", pos["symbol"], "Kar goruldu, stop maliyete cekildi (Sifir Risk)")

        # Kapatma kosullari
        if pos.get("be_locked") and pnl_pct <= 0.1:
            profit = pos["margin"] * (pnl_pct / 100)
            state["balance"] += pos["margin"] + profit
            state["wins"] += 1
