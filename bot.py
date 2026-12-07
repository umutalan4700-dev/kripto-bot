#!/usr/bin/env python3
# GROK QUANT DESK — OKX PAPER ENGINE (standalone)
# Public market data only. This program NEVER submits real exchange orders.

from __future__ import annotations
import json, math, os, time, urllib.parse, urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

BASE_URL = os.getenv("OKX_BASE_URL", "https://www.okx.com")
STATE_FILE = Path(os.getenv("STATE_FILE", "state.json"))
START_BALANCE = 10_000.0
LEVERAGE = 5.0
MAX_SCAN = 30
MAX_POSITIONS = 5
MARGIN_PER_TRADE = 50.0
TAKE_PROFIT = 2.0       # leveraged PnL percent on margin, before costs
STOP_LOSS = -1.2
LOCK_TRIGGER = 1.0
LOCK_EXIT = 0.25
MIN_SCORE = 60.0
MIN_VOLUME_RATIO = 1.10
CONFIDENCE_THRESHOLD = 0.60
DAILY_LOSS_LIMIT = 2.0
MAX_DRAWDOWN_LIMIT = 15.0
MAX_ORDERBOOK_SPREAD_PCT = 0.30
ESTIMATED_ROUND_TRIP_COST_NOTIONAL_PCT = 0.14
RISK_TRACKING_VERSION = 3
HTTP_TIMEOUT = 15

MODULES = [
    ("ema_trend", "5m EMA Trend"), ("trend_15m", "15m Trend"),
    ("trend_1h", "1h Trend"), ("rsi", "RSI"), ("macd", "MACD"),
    ("volume", "Hacim Onayi"), ("candle_body", "Mum Govdesi"),
    ("close_position", "Mum Kapanis Konumu"), ("breakout", "Aralik Kirilimi"),
    ("ema_slope", "EMA Egimi"), ("price_ema9", "Fiyat / EMA9"),
    ("price_ema21", "Fiyat / EMA21"), ("rsi_momentum", "RSI Momentumu"),
    ("swing_structure", "Salinim Yapisi"), ("btc_direction", "BTC Yon Kontrolu"),
    ("volatility", "Volatilite Filtresi"), ("orderbook", "Order Book Dengesi"),
    ("funding", "Funding Rate"), ("open_interest", "Open Interest"),
]


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso_now() -> str:
    return utc_now().isoformat()


def finite(x: Any) -> bool:
    try:
        return math.isfinite(float(x))
    except (TypeError, ValueError):
        return False


def api(path: str, params: dict | None = None) -> dict:
    query = urllib.parse.urlencode(params or {})
    url = BASE_URL.rstrip("/") + path + ("?" + query if query else "")
    req = urllib.request.Request(url, headers={"User-Agent": "GrokQuantPaperBot/1.0", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as response:
        data = json.loads(response.read().decode("utf-8"))
    if not isinstance(data, dict) or data.get("code") not in (None, "0", 0):
        raise RuntimeError(f"OKX API error: {data.get('msg', 'invalid response') if isinstance(data, dict) else 'invalid JSON'}")
    return data


def log(state: dict, action: str, symbol: str, reason: str = "", pnl: str = "") -> None:
    state.setdefault("logs", []).insert(0, {
        "time": utc_now().strftime("%H:%M:%S"), "action": action,
        "symbol": symbol, "reason": str(reason)[:240], "pnl": pnl,
    })
    state["logs"] = state["logs"][:100]


def default_state() -> dict:
    return {
        "balance": START_BALANCE, "wins": 0, "losses": 0, "positions": [],
        "logs": [], "candles": {}, "history": [START_BALANCE], "closed_trades": [],
        "peak_equity": START_BALANCE, "kill_switch": False,
        "risk_day": utc_now().date().isoformat(), "daily_start_equity": START_BALANCE,
        "daily_halted": False, "risk_tracking_version": RISK_TRACKING_VERSION,
        "self_review": {"trades": 0, "brier_score": None, "win_rate": 0.0, "updated_at": None},
        "last_update": None, "module_status": [],
        "engine": {"exchange": "OKX", "mode": "PAPER", "status": "STARTING", "markets_scanned": 0,
                   "signals_found": 0, "leverage": LEVERAGE, "analysis_modules": len(MODULES),
                   "modules_evaluated": 0, "daily_halted": False, "kill_switch": False,
                   "drawdown_pct": 0.0, "btc_direction": "NEUTRAL"},
    }


def load_state() -> dict:
    if not STATE_FILE.exists():
        return default_state()
    try:
        loaded = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        if not isinstance(loaded, dict):
            raise ValueError("state root must be object")
        base = default_state()
        base.update(loaded)
        for key, default in default_state().items():
            if key not in base or base[key] is None:
                base[key] = default
        if not isinstance(base.get("positions"), list): base["positions"] = []
        if not isinstance(base.get("logs"), list): base["logs"] = []
        if not isinstance(base.get("candles"), dict): base["candles"] = {}
        if not isinstance(base.get("history"), list): base["history"] = []
        return base
    except Exception as exc:
        # Preserve corrupt input instead of overwriting it silently.
        backup = STATE_FILE.with_name("state.corrupt." + utc_now().strftime("%Y%m%d_%H%M%S") + ".json")
        STATE_FILE.replace(backup)
        state = default_state()
        log(state, "WARN", "STATE", f"Bozuk state yedeklendi: {backup.name}; yeni state olusturuldu ({exc})")
        return state


def save_state(state: dict) -> None:
    tmp = STATE_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    tmp.replace(STATE_FILE)


def ema(values: list[float], period: int) -> list[float]:
    if not values: return []
    alpha = 2.0 / (period + 1.0)
    out = [values[0]]
    for value in values[1:]: out.append(alpha * value + (1 - alpha) * out[-1])
    return out


def rsi(values: list[float], period: int = 14) -> float:
    if len(values) < period + 1: return 50.0
    gains, losses = [], []
    for a, b in zip(values[-period-1:-1], values[-period:]):
        delta = b - a
        gains.append(max(delta, 0.0)); losses.append(max(-delta, 0.0))
    avg_gain = sum(gains) / period; avg_loss = sum(losses) / period
    if avg_loss == 0: return 100.0 if avg_gain else 50.0
    rs = avg_gain / avg_loss
    return 100.0 - 100.0 / (1.0 + rs)


def candles(inst_id: str, bar: str, limit: int = 100) -> list[list[float]]:
    raw = api("/api/v5/market/candles", {"instId": inst_id, "bar": bar, "limit": str(limit)}).get("data", [])
    parsed = []
    for row in reversed(raw):
        try:
            # OKX row: ts, open, high, low, close, vol, volCcy, volCcyQuote, confirm
            parsed.append([float(row[1]), float(row[2]), float(row[3]), float(row[4]), float(row[5])])
        except (ValueError, TypeError, IndexError):
            continue
    return parsed


def direction_from_closes(rows: list[list[float]]) -> int:
    closes = [r[3] for r in rows]
    if len(closes) < 30: return 0
    e9, e21 = ema(closes, 9), ema(closes, 21)
    if e9[-1] > e21[-1] and closes[-1] > e9[-1]: return 1
    if e9[-1] < e21[-1] and closes[-1] < e9[-1]: return -1
    return 0


def make_module_stats() -> dict:
    return {mid: {"id": mid, "name": name, "evaluated": 0, "long": 0, "short": 0,
                  "neutral": 0, "passed": 0, "failed": 0, "last_signal": "WAIT",
                  "last_result": "WAIT", "status": "WAIT"} for mid, name in MODULES}


def module(stats: dict, mid: str, signal: int | str) -> None:
    item = stats[mid]; item["evaluated"] += 1
    if signal == 1: item["long"] += 1; item["last_signal"] = "LONG"
    elif signal == -1: item["short"] += 1; item["last_signal"] = "SHORT"
    elif signal == "PASS": item["passed"] += 1; item["last_signal"] = "PASS"
    elif signal == "FAIL": item["failed"] += 1; item["last_signal"] = "FAIL"
    else: item["neutral"] += 1; item["last_signal"] = "NEUTRAL"
    item["last_result"] = item["last_signal"]; item["status"] = "ACTIVE"


def score_signal(inst_id: str, c5: list, c15: list, c1h: list, btc_dir: int,
                 ticker: dict, stats: dict) -> dict | None:
    if min(len(c5), len(c15), len(c1h)) < 35: return None
    close = [r[3] for r in c5]; high = [r[1] for r in c5]; low = [r[2] for r in c5]
    vols = [r[4] for r in c5]
    price = close[-1]
    e9, e21 = ema(close, 9), ema(close, 21)
    d5 = 1 if e9[-1] > e21[-1] else -1 if e9[-1] < e21[-1] else 0
    d15, d1h = direction_from_closes(c15), direction_from_closes(c1h)
    r = rsi(close)
    macd_line = ema(close, 12)[-1] - ema(close, 26)[-1]
    macd_prev = ema(close[:-1], 12)[-1] - ema(close[:-1], 26)[-1]
    avgvol = sum(vols[-21:-1]) / max(1, len(vols[-21:-1]))
    vol_ratio = vols[-1] / avgvol if avgvol > 0 else 0
    candle_range = max(high[-1] - low[-1], price * 1e-9)
    body = (close[-1] - c5[-1][0]) / candle_range
    close_pos = (close[-1] - low[-1]) / candle_range
    prev_high, prev_low = max(high[-21:-1]), min(low[-21:-1])
    breakout = 1 if close[-1] > prev_high else -1 if close[-1] < prev_low else 0
    slope = (e9[-1] / e9[-5] - 1) if e9[-5] else 0
    atr = sum((x[1] - x[2]) for x in c5[-14:]) / 14
    atr_pct = atr / price * 100 if price else 99

    module(stats, "ema_trend", d5); module(stats, "trend_15m", d15); module(stats, "trend_1h", d1h)
    rsi_sig = 1 if 50 < r < 72 else -1 if 28 < r < 50 else 0
    module(stats, "rsi", rsi_sig)
    module(stats, "macd", 1 if macd_line > 0 and macd_line > macd_prev else -1 if macd_line < 0 and macd_line < macd_prev else 0)
    module(stats, "volume", 1 if vol_ratio >= MIN_VOLUME_RATIO and body > 0 else -1 if vol_ratio >= MIN_VOLUME_RATIO and body < 0 else 0)
    module(stats, "candle_body", 1 if body > .35 else -1 if body < -.35 else 0)
    module(stats, "close_position", 1 if close_pos > .7 else -1 if close_pos < .3 else 0)
    module(stats, "breakout", breakout)
    module(stats, "ema_slope", 1 if slope > .0005 else -1 if slope < -.0005 else 0)
    module(stats, "price_ema9", 1 if price > e9[-1] else -1)
    module(stats, "price_ema21", 1 if price > e21[-1] else -1)
    module(stats, "rsi_momentum", 1 if r > 55 else -1 if r < 45 else 0)
    struct = 1 if high[-1] > max(high[-5:-1]) and low[-1] >= min(low[-5:-1]) else -1 if low[-1] < min(low[-5:-1]) and high[-1] <= max(high[-5:-1]) else 0
    module(stats, "swing_structure", struct)
    module(stats, "btc_direction", btc_dir)
    module(stats, "volatility", "PASS" if 0.05 <= atr_pct <= 1.35 else "FAIL")

    # Optional market context; failures are neutral and never crash the scan.
    ob_signal = 0
    try:
        ob = api("/api/v5/market/books", {"instId": inst_id, "sz": "5"}).get("data", [{}])[0]
        bid = float(ob["bids"][0][0]); ask = float(ob["asks"][0][0])
        mid = (bid + ask) / 2
        spread = (ask - bid) / mid * 100 if mid else 99
        bid_sz = sum(float(x[1]) for x in ob.get("bids", [])); ask_sz = sum(float(x[1]) for x in ob.get("asks", []))
        imbalance = (bid_sz - ask_sz) / max(bid_sz + ask_sz, 1e-12)
        if spread <= MAX_ORDERBOOK_SPREAD_PCT: ob_signal = 1 if imbalance > .12 else -1 if imbalance < -.12 else 0
        module(stats, "orderbook", "PASS" if spread <= MAX_ORDERBOOK_SPREAD_PCT else "FAIL")
    except Exception:
        module(stats, "orderbook", "NEUTRAL")
    funding_signal = 0
    try:
        f = api("/api/v5/public/funding-rate", {"instId": inst_id}).get("data", [{}])[0]
        fr = float(f.get("fundingRate", 0))
        funding_signal = -1 if fr > .001 else 1 if fr < -.001 else 0
        module(stats, "funding", funding_signal)
    except Exception: module(stats, "funding", "NEUTRAL")
    try:
        oi = api("/api/v5/public/open-interest", {"instType": "SWAP", "instId": inst_id}).get("data", [{}])[0]
        oi_val = float(oi.get("oi", 0)); module(stats, "open_interest", "PASS" if oi_val > 0 else "NEUTRAL")
    except Exception: module(stats, "open_interest", "NEUTRAL")

    groups = {
        "trend": .45 * d5 + .35 * d15 + .20 * d1h,
        "momentum": .40 * (1 if macd_line > 0 else -1) + .35 * rsi_sig + .25 * (1 if slope > 0 else -1),
        "price_action": .35 * (1 if body > 0 else -1) + .30 * (1 if close_pos > .5 else -1) + .35 * breakout,
        "volume": (1 if vol_ratio >= MIN_VOLUME_RATIO else 0) * (1 if body >= 0 else -1),
        "market_context": .50 * btc_dir + .30 * ob_signal + .20 * funding_signal,
    }
    weighted = .30 * groups["trend"] + .25 * groups["momentum"] + .20 * groups["price_action"] + .15 * groups["volume"] + .10 * groups["market_context"]
    side = "LONG" if weighted > 0 else "SHORT" if weighted < 0 else ""
    direction = 1 if side == "LONG" else -1
    confidence = min(1.0, abs(weighted))
    score = confidence * 100
    if not side or score < MIN_SCORE or confidence < CONFIDENCE_THRESHOLD: return None
    if d15 != direction or d1h != direction: return None
    if btc_dir and btc_dir != direction: return None
    if vol_ratio < MIN_VOLUME_RATIO: return None
    if atr_pct < .05 or atr_pct > 1.35: return None
    if ob_signal == -direction: return None
    if direction * groups["momentum"] < .15: return None
    if direction * groups["price_action"] < 0: return None
    if not finite(price) or price <= 0: return None
    return {"symbol": inst_id.replace("-USDT-SWAP", ""), "instId": inst_id, "side": side,
            "price": price, "score": score, "confidence": confidence, "volume_ratio": vol_ratio,
            "rsi": r, "atr_pct": atr_pct, "regime": "TREND", "groups": groups}


def equity(state: dict) -> float:
    return float(state.get("balance", 0)) + sum(float(p.get("margin", 0)) * (1 + float(p.get("pnl", 0)) / 100) for p in state.get("positions", []))


def close_position(state: dict, p: dict, reason: str) -> None:
    profit = float(p.get("margin", 0)) * float(p.get("pnl", 0)) / 100
    state["balance"] = max(0.0, float(state.get("balance", 0)) + float(p.get("margin", 0)) + profit)
    outcome = 1 if profit > 0 else 0
    state["wins" if outcome else "losses"] = int(state.get("wins" if outcome else "losses", 0)) + 1
    state.setdefault("closed_trades", []).append({"time": iso_now(), "symbol": p["symbol"], "side": p["side"],
        "profit": round(profit, 4), "confidence": p.get("confidence", 0), "outcome": outcome, "regime": p.get("regime", "TREND")})
    state["closed_trades"] = state["closed_trades"][-200:]
    log(state, "SELL" if profit >= 0 else "STOP", p["symbol"], reason, f"${profit:+.2f}")


def update_positions(state: dict, tickers: dict[str, float]) -> None:
    keep = []
    for p in state.get("positions", []):
        px = tickers.get(p.get("instId"))
        if not px or not finite(px): keep.append(p); continue
        entry = float(p.get("entry", px)); direction = -1 if p.get("side") == "SHORT" else 1
        gross = direction * (px / entry - 1) * LEVERAGE * 100
        cost = float(p.get("estimated_cost_pct", ESTIMATED_ROUND_TRIP_COST_NOTIONAL_PCT * LEVERAGE))
        pnl = gross - cost
        p["curr"] = px; p["pnl"] = pnl; p["gross_pnl"] = gross
        if pnl >= LOCK_TRIGGER: p["locked"] = True
        close_reason = None
        if pnl <= STOP_LOSS: close_reason = "STOP LOSS"
        elif pnl >= TAKE_PROFIT: close_reason = "TAKE PROFIT"
        elif p.get("locked") and pnl <= LOCK_EXIT: close_reason = "KÂR KORUMA"
        if close_reason: close_position(state, p, close_reason)
        else: keep.append(p)
    state["positions"] = keep


def open_position(state: dict, signal: dict) -> None:
    if any(p.get("symbol") == signal["symbol"] for p in state.get("positions", [])): return
    if len(state.get("positions", [])) >= MAX_POSITIONS: return
    margin = min(MARGIN_PER_TRADE, float(state.get("balance", 0)))
    if margin < 5: return
    state["balance"] = float(state["balance"]) - margin
    state.setdefault("positions", []).append({
        "symbol": signal["symbol"], "instId": signal["instId"], "side": signal["side"],
        "entry": signal["price"], "curr": signal["price"], "margin": margin, "pnl": 0.0,
        "confidence": signal["confidence"], "score": signal["score"], "regime": signal["regime"],
        "estimated_cost_pct": ESTIMATED_ROUND_TRIP_COST_NOTIONAL_PCT * LEVERAGE,
        "opened_at": iso_now(), "locked": False,
    })
    log(state, "BUY", signal["symbol"], f"{signal['side']} | skor {signal['score']:.1f} | PAPER")


def main() -> None:
    state = load_state()
    log(state, "INFO", "ENGINE", "OKX paper engine baslatildi; gercek emir kapali")
    try:
        instruments = api("/api/v5/public/instruments", {"instType": "SWAP"}).get("data", [])
        tick_rows = api("/api/v5/market/tickers", {"instType": "SWAP"}).get("data", [])
        tickers = {}
        eligible = set()
        for row in instruments:
            inst = row.get("instId", "")
            if inst.endswith("-USDT-SWAP") and row.get("state") == "live": eligible.add(inst)
        ranked = []
        for t in tick_rows:
            inst = t.get("instId", "")
            if inst not in eligible: continue
            try:
                last = float(t["last"]); vol = float(t.get("volCcy24h", 0))
                if last > 0: tickers[inst] = last; ranked.append((vol, inst))
            except (ValueError, KeyError, TypeError): continue
        ranked.sort(reverse=True)
        selected = [inst for _, inst in ranked[:MAX_SCAN]]
        btc_rows = candles("BTC-USDT-SWAP", "15m", 80)
        btc_dir = direction_from_closes(btc_rows)
        stats = make_module_stats()
        state["candles"] = {}
        candidates = []
        for inst in selected:
            try:
                c5 = candles(inst, "5m", 100); c15 = candles(inst, "15m", 80); c1h = candles(inst, "1H", 80)
                if c5: state["candles"][inst.replace("-USDT-SWAP", "")] = c5[-80:]
                sig = score_signal(inst, c5, c15, c1h, btc_dir, {}, stats)
                if sig: candidates.append(sig)
            except Exception as exc:
                log(state, "WARN", inst, f"Piyasa analiz hatasi: {str(exc)[:130]}")
        candidates.sort(key=lambda x: x["score"], reverse=True)
        update_positions(state, tickers)

        today = utc_now().date().isoformat()
        if state.get("risk_day") != today:
            state["risk_day"] = today; state["daily_start_equity"] = equity(state); state["daily_halted"] = False
        current_equity = equity(state)
        start_eq = float(state.get("daily_start_equity") or current_equity)
        daily_change = ((current_equity / start_eq) - 1) * 100 if start_eq else 0
        if daily_change <= -DAILY_LOSS_LIMIT: state["daily_halted"] = True
        peak = max(float(state.get("peak_equity", START_BALANCE)), current_equity)
        state["peak_equity"] = peak
        drawdown = ((peak - current_equity) / peak * 100) if peak else 0
        if drawdown >= MAX_DRAWDOWN_LIMIT: state["kill_switch"] = True
        if not state.get("daily_halted") and not state.get("kill_switch"):
            for sig in candidates:
                if len(state["positions"]) >= MAX_POSITIONS: break
                open_position(state, sig)

        # Mark-to-market after entries, and update dashboard module statuses.
        update_positions(state, tickers)
        state["module_status"] = list(stats.values())
        state["last_update"] = iso_now()
        state["history"] = (state.get("history", []) + [round(equity(state), 2)])[-300:]
        trades = state.get("closed_trades", [])
        n = len(trades)
        state["self_review"] = {"trades": n,
            "brier_score": round(sum((float(t.get("confidence", 0)) - int(t.get("outcome", 0))) ** 2 for t in trades) / n, 4) if n else None,
            "win_rate": round(sum(int(t.get("outcome", 0)) for t in trades) / n, 4) if n else 0.0,
            "updated_at": state["last_update"]}
        state["engine"] = {"exchange": "OKX", "mode": "PAPER", "status": "RUNNING",
            "markets_scanned": len(selected), "signals_found": len(candidates), "leverage": LEVERAGE,
            "analysis_modules": len(MODULES), "modules_evaluated": sum(1 for v in stats.values() if v["evaluated"]),
            "daily_halted": bool(state.get("daily_halted")), "kill_switch": bool(state.get("kill_switch")),
            "drawdown_pct": round(drawdown, 2), "btc_direction": "LONG" if btc_dir == 1 else "SHORT" if btc_dir == -1 else "NEUTRAL"}
        log(state, "SCAN", "OKX", f"{len(selected)} piyasa | {len(candidates)} sinyal | BTC {state['engine']['btc_direction']} | PAPER")
        print(f"OKX PAPER ENGINE: {len(selected)} market scanned, {len(candidates)} candidates, {len(state['positions'])} open positions")
    except Exception as exc:
        state.setdefault("engine", {})["status"] = "ERROR"
        log(state, "ERR", "ENGINE", f"{type(exc).__name__}: {str(exc)[:200]}")
        state["last_update"] = iso_now()
        save_state(state)
        raise
    save_state(state)


if __name__ == "__main__":
    main()
