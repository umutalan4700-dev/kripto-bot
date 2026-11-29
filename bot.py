import os
import ccxt
import pandas as pd

api_key = os.environ.get('BINANCE_API_KEY')
secret_key = os.environ.get('BINANCE_SECRET_KEY')

exchange = ccxt.binance({
    'apiKey': api_key,
    'secret': secret_key,
    'enableRateLimit': True,
    'options': {'defaultType': 'future'}
})
exchange.set_sandbox_mode(True)

LEVERAGE = 5
USDT_PER_TRADE = 100
MAX_OPEN_POSITIONS = 2

def analyze_coin(symbol):
    try:
        bars = exchange.fetch_ohlcv(symbol, timeframe='1h', limit=50)
        df = pd.DataFrame(bars, columns=['ts', 'open', 'high', 'low', 'close', 'vol'])
        df['ema9'] = df['close'].ewm(span=9, adjust=False).mean()
        df['ema21'] = df['close'].ewm(span=21, adjust=False).mean()
        
        delta = df['close'].diff()
        gain = (delta.where(delta > 0, 0)).rolling(window=14).mean()
        loss = (-delta.where(delta < 0, 0)).rolling(window=14).mean()
        df['rsi'] = 100 - (100 / (1 + (gain / loss)))
        
        last = df.iloc[-2]
        price = df.iloc[-1]['close']
        score = 0
        side = None
        
        if last['ema9'] > last['ema21'] and 52 < last['rsi'] < 68:
            side = 'LONG'
            score = 80 + (last['rsi'] - 50)
        elif last['ema9'] < last['ema21'] and 32 < last['rsi'] < 48:
            side = 'SHORT'
            score = 80 + (50 - last['rsi'])
            
        return {'symbol': symbol, 'side': side, 'score': round(score, 1), 'price': price}
    except Exception:
        return None

def manage_risk(positions):
    active_count = 0
    for pos in positions:
        amt = float(pos['contracts'])
        if amt <= 0:
            continue
        active_count += 1
        symbol = pos['symbol']
        pnl_pct = float(pos['percentage'] or 0)
        entry = float(pos['entryPrice'])
        side = pos['side']
        
        print(f"Aktif Islem: {symbol} | Yon: {side.upper()} | K/Z: %{pnl_pct:.2f}")
        
        # Tehlike veya ters donus varsa aninda kapat (-%1.5 zarar siniri)
        if pnl_pct <= -1.5:
            print(f"RISK ALGILANDI! {symbol} zarari buyumeden kapatiliyor...")
            close_side = 'sell' if side == 'long' else 'buy'
            exchange.create_market_order(symbol, close_side, amt, params={'reduceOnly': True})
            active_count -= 1
            
        # Kar %1.2 uzerindeyse maliyete stop cek (Sifir zarar kilidi)
        elif pnl_pct >= 1.2:
            open_orders = exchange.fetch_open_orders(symbol)
            if len(open_orders) < 2:
                sl_side = 'sell' if side == 'long' else 'buy'
                be_price = entry * 1.002 if side == 'long' else entry * 0.998
                exchange.create_order(symbol, 'STOP_MARKET', sl_side, amt, params={'stopPrice': round(be_price, 4), 'closePosition': True})
                print(f"{symbol} icin Basabas (Sifir Risk) kilidi aktif edildi!")
    return active_count

def run_terminal():
    print("=== OTONOM PIYASA TARAYICI BASLATILDI ===")
    positions = exchange.fetch_positions()
    active_trades = manage_risk(positions)
    
    if active_trades >= MAX_OPEN_POSITIONS:
        print("Maksimum acik islem sayisina ulasildi. Kasa korumada, yeni islem aranmiyor.")
        return

    tickers = exchange.fetch_tickers()
    usdt_pairs = [
        (s, d['quoteVolume']) for s, d in tickers.items()
        if s.endswith('/USDT:USDT') and d.get('quoteVolume')
    ]
    top_coins = [s for s, _ in sorted(usdt_pairs, key=lambda x: x[1], reverse=True)[:35]]
    print(f"En yuksek hacimli {len(top_coins)} coin derinlemesine analiz ediliyor...")

    candidates = []
    for sym in top_coins:
        res = analyze_coin(sym)
        if res and res['side'] and res['score'] >= 85:
            candidates.append(res)

    candidates.sort(key=lambda x: x['score'], reverse=True)
    
    if not candidates:
        print("Piyasada 85+ puan alan guvenli firsat bulunamadi. Nakitte bekleniyor.")
        return

    best = candidates[0]
    sym = best['symbol']
    print(f"EN IYI FIRSAT BULUNDU: {sym} | Yon: {best['side']} | Guven Puani: {best['score']}/100")

    try:
        exchange.set_margin_mode('isolated', sym)
    except Exception:
        pass
    exchange.set_leverage(LEVERAGE, sym)

    qty = exchange.amount_to_precision(sym, (USDT_PER_TRADE * LEVERAGE) / best['price'])
    
    if best['side'] == 'LONG':
        exchange.create_market_buy_order(sym, qty)
        sl = exchange.price_to_precision(sym, best['price'] * 0.985)
        tp = exchange.price_to_precision(sym, best['price'] * 1.035)
        exchange.create_order(sym, 'STOP_MARKET', 'sell', qty, params={'stopPrice': sl, 'closePosition': True})
        exchange.create_order(sym, 'TAKE_PROFIT_MARKET', 'sell', qty, params={'stopPrice': tp, 'closePosition': True})
    else:
        exchange.create_market_sell_order(sym, qty)
        sl = exchange.price_to_precision(sym, best['price'] * 1.015)
        tp = exchange.price_to_precision(sym, best['price'] * 0.965)
        exchange.create_order(sym, 'STOP_MARKET', 'buy', qty, params={'stopPrice': sl, 'closePosition': True})
        exchange.create_order(sym, 'TAKE_PROFIT_MARKET', 'buy', qty, params={'stopPrice': tp, 'closePosition': True})

    print(f"ISLEM ACILDI: {sym} ({best['side']}) | TP: {tp} | SL: {sl}")

if __name__ == "__main__":
    run_terminal()
