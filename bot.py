import json
import os
from datetime import datetime
import ccxt

STATE = 'state.json'
HTML = 'index.html'
LEV = 10
PCT = 0.02
MAX_P = 5

ex = ccxt.okx({
    'enableRateLimit': True,
    'options': {'defaultType': 'swap'}
})


def load():
    if os.path.exists(STATE):
        with open(STATE, 'r', encoding='utf-8') as f:
            st = json.load(f)
        st.setdefault('balance', 10000.0)
        st.setdefault('wins', 0)
        st.setdefault('losses', 0)
        st.setdefault('positions', [])
        st.setdefault('logs', [])
        st.setdefault('history', [st.get('balance', 10000.0)])
        return st
    return {
        'balance': 10000.0,
        'wins': 0,
        'losses': 0,
        'positions': [],
        'logs': [],
        'history': [10000.0]
    }


def save_state(st):
    st['history'].append(round(st['balance'], 6))
    st['history'] = st['history'][-100:]
    with open(STATE, 'w', encoding='utf-8') as f:
        json.dump(st, f, indent=2, ensure_ascii=False)


def log(st, act, sym, rsn, pnl=''):
    st['logs'].insert(0, {
        'time': datetime.now().strftime('%H:%M:%S'),
        'action': act,
        'symbol': sym,
        'reason': rsn,
        'pnl': pnl
    })
    st['logs'] = st['logs'][:25]


def update_html(st):
    if not os.path.exists(HTML):
        return
    try:
        with open(HTML, 'r', encoding='utf-8') as f:
            content = f.read()
        marker = '/*BOT_STATE*/'
        payload = f'/*BOT_STATE*/ window.BOT_STATE = {json.dumps(st, ensure_ascii=False)}; /*/BOT_STATE*/'
        if marker in content and '/*/BOT_STATE*/' in content:
            start = content.index(marker)
            end = content.index('/*/BOT_STATE*/') + len('/*/BOT_STATE*/')
            content = content[:start] + payload + content[end:]
            with open(HTML, 'w', encoding='utf-8') as f:
                f.write(content)
    except Exception:
        pass


def manage_positions(st, tickers):
    remaining = []
    for pos in st['positions']:
        sym = pos['symbol']
        full = pos['full']
        side = pos['side']
        entry = float(pos['entry'])
        margin = float(pos['margin'])
        locked = bool(pos.get('lock', False))

        t = tickers.get(full) or tickers.get(sym)
        curr = float(t['last']) if t and t.get('last') else float(pos.get('curr', entry))
        pos['curr'] = curr

        if entry <= 0:
            remaining.append(pos)
            continue

        raw_pct = ((curr - entry) / entry) if side == 'LONG' else ((entry - curr) / entry)
        lev_pct = raw_pct * LEV
        pnl = margin * lev_pct
        pos['pnl'] = round(pnl, 4)

        if lev_pct >= 0.03 and not locked:
            pos['lock'] = True
            log(st, 'LOCK', sym, 'Stop maliyete cekildi', '')
            remaining.append(pos)
            continue

        if locked and lev_pct <= 0.002:
            st['balance'] += margin + pnl
            st['wins'] += 1
            log(st, 'PROFIT', sym, 'Sifir risk kapandi', f'+${max(pnl, 0):.2f}')
            continue

        if lev_pct >= 0.06:
            st['balance'] += margin + pnl
            st['wins'] += 1
            log(st, 'SELL', sym, 'Hedef kar alindi', f'+${pnl:.2f}')
            continue

        if lev_pct <= -0.04:
            st['balance'] += max(margin + pnl, 0.0)
            st['losses'] +=