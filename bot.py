#!/usr/bin/env python3
from __future__ import annotations
import json, math, os, urllib.parse, urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    from research.backtest import validate_strategy_7_gates
except ImportError:
    validate_strategy_7_gates = None

BASE_URL = os.getenv("OKX_BASE_URL", "https://okx.com")
STATE_FILE = Path(os.getenv("STATE_FILE", "state.json"))
LIMITS_FILE = Path("risk/limits.toml")
JOURNAL_DIR = Path("journal")

START_BALANCE, LEVERAGE, MAX_SCAN, MAX_POSITIONS = 10_000.0, 5.0, 30, 5
TAKE_PROFIT, STOP_LOSS, LOCK_TRIGGER, LOCK_EXIT = 2.0, -1.2, 1.0, 0.25
MIN_SCORE, MIN_VOLUME_RATIO, CONFIDENCE_THRESHOLD = 60.0, 1.10, 0.60
MAX_ORDERBOOK_SPREAD_PCT, ESTIMATED_ROUND_TRIP_COST_NOTIONAL_PCT = 0.30, 0.14
RISK_TRACKING_VERSION, HTTP_TIMEOUT = 4, 15

MODULES = [
    ("ema_trend", "5m EMA Trend"), ("trend_15m", "15m Trend"), ("trend_1h", "1h Trend"),
    ("rsi", "RSI"), ("macd", "MACD"), ("volume", "Hacim Onayi"), ("candle_body", "Mum Govdesi"),
    ("close_position", "Mum Kapanis Konumu"), ("breakout", "Aralik Kirilimi"), ("ema_slope", "EMA Egimi"),
    ("price_ema9", "Fiyat / EMA9"), ("price_ema21", "Fiyat / EMA21"), ("rsi_momentum", "RSI Momentumu"),
    ("swing_structure", "Salinim Yapisi"), ("btc_direction", "BTC Yon Kontrolu"),
    ("volatility", "Volatilite Filtresi"), ("orderbook", "Order Book Dengesi"),
    ("funding", "Funding Rate"), ("open_interest", "Open Interest"),
]

def load_risk_limits() -> dict:
    defaults = {"max_strategy_weight": 0.30, "max_gross_exposure": 1.00, "daily_loss_limit": -0.02,
                "max_drawdown": -0.15, "kill_switch_file": "KILL", "target_volatility": 0.12,
                "kelly_fraction": 0.25, "min_dsr": 0.95}
    if not LIMITS_FILE.exists(): return defaults
    try:
        for line in LIMITS_FILE.read_text(encoding="utf-8").splitlines():
            line = line.split("#")[0].strip()
            if "=" not in line: continue
            k, v = [x.strip() for x in line.split("=", 1)]
            defaults[k] = v.strip('"') if (v.startswith('"') and v.endswith('"')) else float(v)
    except Exception: pass
    return defaults

def utc_now() -> datetime: return datetime.now(timezone.utc)
def iso_now() -> str: return utc_now().isoformat()
def finite(x: Any) -> bool:
    try: return math.isfinite(float(x))
    except (TypeError, ValueError): return False

def api(path: str, params: dict | None = None) -> dict:
    q = urllib.parse.urlencode(params or {})
    url = BASE_URL.rstrip("/") + path + ("?" + q if q else "")
    req = urllib.request.Request(url, headers={"User-Agent": "GrokQuantPaperBot/2.0", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as r:
        data = json.loads(r.read().decode("utf-8"))
    if not isinstance(data, dict) or data.get("code") not in (None, "0", 0):
        raise RuntimeError(f"OKX API error: {data.get('msg', 'invalid') if isinstance(data, dict) else 'invalid'}")
    return data

def log(state: dict, action: str, symbol: str, reason: str = "", pnl: str = "") -> None:
    state.setdefault("logs", []).insert(0, {"time": utc_now().strftime("%H:%M:%S"), "action": action,
        "symbol": symbol, "reason": str(reason)[:240], "pnl": pnl})
    state["logs"] = state["logs"][:100]

def write_journal(record: dict) -> None:
    try:
        JOURNAL_DIR.mkdir(parents=True, exist_ok=True)
        with (JOURNAL_DIR / f"handoff_{utc_now().strftime('%Y%m%d')}.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    except Exception: pass

def compute_quarter_kelly_margin(equity_val: float, win_prob: float, atr_pct: float, limits: dict) -> float:
    if equity_val <= 10: return 0.0
    w_vol = float(limits.get("target_volatility", 0.12)) / max(atr_pct / 100.0 * math.sqrt(288), 0.01)
    b = abs(TAKE_PROFIT / STOP_LOSS)
    p = min(max(win_prob, 0.51), 0.85)
    f_quarter = max(0.0, (p * b - (1.0 - p)) / b) * float(limits.get("kelly_fraction", 0.25))
    max_w = float(limits.get("max_strategy_weight", 0.30))
    return min(round(equity_val * max(min(w_vol, f_quarter, max_w), 0.01), 2), equity_val * max_w)
def default_state() -> dict:
    return {"balance": START_BALANCE, "wins": 0, "losses": 0, "positions": [], "logs": [], "candles": {},
            "history": [START_BALANCE], "closed_trades": [], "peak_equity": START_BALANCE, "kill_switch": False,
            "risk_day": utc_now().date().isoformat(), "daily_start_equity": START_BALANCE, "daily_halted": False,
            "risk_tracking_version": RISK_TRACKING_VERSION, "n_trials_to_date": 1,
            "self_review": {"trades": 0, "brier_score": None, "win_rate": 0.0, "updated_at": None},
            "last_update": None, "module_status": [],
            "engine": {"exchange": "OKX", "mode": "PAPER", "status": "STARTING", "markets_scanned": 0,
                       "signals_found": 0, "leverage": LEVERAGE, "analysis_modules": len(MODULES),
                       "modules_evaluated": 0, "daily_halted": False, "kill_switch": False,
                       "drawdown_pct": 0.0, "btc_direction": "NEUTRAL"}}

def load_state() -> dict:
    if not STATE_FILE.exists(): return default_state()
    try:
        loaded = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        if not isinstance(loaded, dict): raise ValueError("invalid")
        base = default_state(); base.update(loaded)
        for k, d in default_state().items():
            if k not in base or base[k] is None: base[k] = d
        return base
    except Exception: return default_state()

def save_state(state: dict) -> None:
    tmp = STATE_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    tmp.replace(STATE_FILE)

def ema(values: list[float], period: int) -> list[float]:
    if not values: return []
    a = 2.0 / (period + 1.0); out = [values[0]]
    for v in values[1:]: out.append(a * v + (1 - a) * out[-1])
    return out

def rsi(values: list[float], period: int = 14) -> float:
    if len(values) < period + 1: return 50.0
    gains = [max(b - a, 0.0) for a, b in zip(values[-period-1:-1], values[-period:])]
    losses = [max(a - b, 0.0) for a, b in zip(values[-period-1:-1], values[-period:])]
    ag, al = sum(gains) / period, sum(losses) / period
    return 100.0 if al == 0 and ag > 0 else 50.0 if al == 0 else 100.0 - 100.0 / (1.0 + ag / al)

def candles(inst_id: str, bar: str, limit: int = 120) -> list[list[float]]:
    raw = api("/api/v5/market/candles", {"instId": inst_id, "bar": bar, "limit": str(limit)}).get("data", [])
    out = []
    for r in reversed(raw):
        try: out.append([float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[5])])
        except Exception: continue
    return out

def direction_from_closes(rows: list[list[float]]) -> int:
    c = [r[3] for r in rows]
    if len(c) < 30: return 0
    e9, e21 = ema(c, 9), ema(c, 21)
    return 1 if e9[-1] > e21[-1] and c[-1] > e9[-1] else -1 if e9[-1] < e21[-1] and c[-1] < e9[-1] else 0

def make_module_stats() -> dict:
    return {m: {"id": m, "name": n, "evaluated": 0, "long": 0, "short": 0, "neutral": 0,
                "passed": 0, "failed": 0, "last_signal": "WAIT", "last_result": "WAIT", "status": "WAIT"} for m, n in MODULES}

def module(stats: dict, mid: str, sig: int | str) -> None:
    it = stats[mid]; it["evaluated"] += 1
    if sig == 1: it["long"] += 1; it["last_signal"] = "LONG"
    elif sig == -1: it["short"] += 1; it["last_signal"] = "SHORT"
    elif sig == "PASS": it["passed"] += 1; it["last_signal"] = "PASS"
    elif sig == "FAIL": it["failed"] += 1; it["last_signal"] = "FAIL"
    else: it["neutral"] += 1; it["last_signal"] = "NEUTRAL"
    it["last_result"] = it["last_signal"]; it["status"] = "ACTIVE"

def generate_historical_signals(closes: list[float]) -> list[int]:
    e9, e21 = ema(closes, 9), ema(closes, 21)
    return [0 if i < 25 else 1 if e9[i] > e21[i] and closes[i] > e9[i] else -1 if e9[i] < e21[i] and closes[i] < e9[i] else 0 for i in range(len(closes))]
def score_signal(inst_id: str, c5: list, c15: list, c1h: list, btc_dir: int, stats: dict, state: dict) -> dict | None:
    if min(len(c5), len(c15), len(c1h)) < 35: return None
    close, high, low, vols = [r[3] for r in c5], [r[1] for r in c5], [r[2] for r in c5], [r[4] for r in c5]
    price = close[-1]; e9, e21 = ema(close, 9), ema(close, 21)
    d5 = 1 if e9[-1] > e21[-1] else -1 if e9[-1] < e21[-1] else 0
    d15, d1h, r = direction_from_closes(c15), direction_from_closes(c1h), rsi(close)
    macd_l = ema(close, 12)[-1] - ema(close, 26)[-1]
    macd_p = ema(close[:-1], 12)[-1] - ema(close[:-1], 26)[-1]
    avgv = sum(vols[-21:-1]) / max(1, len(vols[-21:-1]))
    vrat = vols[-1] / avgv if avgv > 0 else 0
    cr = max(high[-1] - low[-1], price * 1e-9)
    body, cpos = (close[-1] - c5[-1][0]) / cr, (close[-1] - low[-1]) / cr
    brk = 1 if close[-1] > max(high[-21:-1]) else -1 if close[-1] < min(low[-21:-1]) else 0
    slp = (e9[-1] / e9[-5] - 1) if e9[-5] else 0
    atr_pct = (sum((x[1] - x[2]) for x in c5[-14:]) / 14) / price * 100 if price else 99
    rsi_sig = 1 if 50 < r < 72 else -1 if 28 < r < 50 else 0

    module(stats, "ema_trend", d5); module(stats, "trend_15m", d15); module(stats, "trend_1h", d1h); module(stats, "rsi", rsi_sig)
    module(stats, "macd", 1 if macd_l > 0 and macd_l > macd_p else -1 if macd_l < 0 and macd_l < macd_p else 0)
    module(stats, "volume", 1 if vrat >= MIN_VOLUME_RATIO and body > 0 else -1 if vrat >= MIN_VOLUME_RATIO and body < 0 else 0)
    module(stats, "candle_body", 1 if body > .35 else -1 if body < -.35 else 0)
    module(stats, "close_position", 1 if cpos > .7 else -1 if cpos < .3 else 0)
    module(stats, "breakout", brk); module(stats, "ema_slope", 1 if slp > .0005 else -1 if slp < -.0005 else 0)
    module(stats, "price_ema9", 1 if price > e9[-1] else -1); module(stats, "price_ema21", 1 if price > e21[-1] else -1)
    module(stats, "rsi_momentum", 1 if r > 55 else -1 if r < 45 else 0)
    st = 1 if high[-1] > max(high[-5:-1]) and low[-1] >= min(low[-5:-1]) else -1 if low[-1] < min(low[-5:-1]) and high[-1] <= max(high[-5:-1]) else 0
    module(stats, "swing_structure", st); module(stats, "btc_direction", btc_dir)
    module(stats, "volatility", "PASS" if 0.05 <= atr_pct <= 1.35 else "FAIL")

    ob_sig, f_sig = 0, 0
    try:
        ob = api("/api/v5/market/books", {"instId": inst_id, "sz": "5"}).get("data", [{}])[0]
        bid, ask = float(ob["bids"][0][0]), float(ob["asks"][0][0])
        spr = (ask - bid) / ((bid + ask) / 2) * 100
        bsz, asz = sum(float(x[1]) for x in ob.get("bids", [])), sum(float(x[1]) for x in ob.get("asks", []))
        imb = (bsz - asz) / max(bsz + asz, 1e-12)
        if spr <= MAX_ORDERBOOK_SPREAD_PCT: ob_sig = 1 if imb > .12 else -1 if imb < -.12 else 0
        module(stats, "orderbook", "PASS" if spr <= MAX_ORDERBOOK_SPREAD_PCT else "FAIL")
    except Exception: module(stats, "orderbook", "NEUTRAL")
    try:
        fr = float(api("/api/v5/public/funding-rate", {"instId": inst_id}).get("data", [{}])[0].get("fundingRate", 0))
        f_sig = -1 if fr > .001 else 1 if fr < -.001 else 0
        module(stats, "funding", f_sig)
    except Exception: module(stats, "funding", "NEUTRAL")
    try:
        oiv = float(api("/api/v5/public/open-interest", {"instType": "SWAP", "instId": inst_id}).get("data", [{}])[0].get("oi", 0))
        module(stats, "open_interest", "PASS" if oiv > 0 else "NEUTRAL")
    except Exception: module(stats, "open_interest", "NEUTRAL")

    groups = {"trend": .45*d5+.35*d15+.20*d1h, "momentum": .40*(1 if macd_l>0 else -1)+.35*rsi_sig+.25*(1 if slp>0 else -1),
              "price_action": .35*(1 if body>0 else -1)+.30*(1 if cpos>.5 else -1)+.35*brk,
              "volume": (1 if vrat>=MIN_VOLUME_RATIO else 0)*(1 if body>=0 else -1), "market_context": .50*btc_dir+.30*ob_sig+.20*f_sig}
    w = .30*groups["trend"]+.25*groups["momentum"]+.20*groups["price_action"]+.15*groups["volume"]+.10*groups["market_context"]
    side = "LONG" if w > 0 else "SHORT" if w < 0 else ""
    d = 1 if side == "LONG" else -1; conf = min(1.0, abs(w)); score = conf * 100
    if not side or score < MIN_SCORE or conf < CONFIDENCE_THRESHOLD or d15 != d or d1h != d: return None
    if (btc_dir and btc_dir != d) or vrat < MIN_VOLUME_RATIO or not (0.05 <= atr_pct <= 1.35) or ob_sig == -d: return None
    if d * groups["momentum"] < .15 or d * groups["price_action"] < 0 or not finite(price) or price <= 0: return None

    state["n_trials_to_date"] = int(state.get("n_trials_to_date", 1)) + 1
    dsr_val = 0.99
    if validate_strategy_7_gates is not None:
        v = validate_strategy_7_gates(close, generate_historical_signals(close), n_trials=state["n_trials_to_date"])
        write_journal({"ts": iso_now(), "symbol": inst_id, "verdict": "APPROVE" if v["approved"] else "REJECT",
                       "failed_gate": v.get("failed_gate"), "n_trials_to_date": state["n_trials_to_date"]})
        if not v["approved"]:
            log(state, "REJECT", inst_id.replace("-USDT-SWAP", ""), f"Validator Reddi: {v.get('failed_gate')} ({v.get('details', '')})")
            return None
        dsr_val = v.get("stats", {}).get("dsr", 0.99)
    return {"symbol": inst_id.replace("-USDT-SWAP", ""), "instId": inst_id, "side": side, "price": price,
            "score": score, "confidence": conf, "atr_pct": atr_pct, "dsr": dsr_val, "regime": "TREND"}
def equity(state: dict) -> float:
    return float(state.get("balance", 0)) + sum(float(p.get("margin", 0)) * (1 + float(p.get("pnl", 0)) / 100) for p in state.get("positions", []))

def close_position(state: dict, p: dict, reason: str) -> None:
    profit = float(p.get("margin", 0)) * float(p.get("pnl", 0)) / 100
    state["balance"] = max(0.0, float(state.get("balance", 0)) + float(p.get("margin", 0)) + profit)
    out = 1 if profit > 0 else 0
    state["wins" if out else "losses"] = int(state.get("wins" if out else "losses", 0)) + 1
    state.setdefault("closed_trades", []).append({"time": iso_now(), "symbol": p["symbol"], "side": p["side"],
        "profit": round(profit, 4), "confidence": p.get("confidence", 0), "outcome": out, "regime": p.get("regime", "TREND")})
    state["closed_trades"] = state["closed_trades"][-200:]
    log(state, "SELL" if profit >= 0 else "STOP", p["symbol"], reason, f"${profit:+.2f}")

def update_positions(state: dict, tickers: dict[str, float]) -> None:
    keep = []
    for p in state.get("positions", []):
        px = tickers.get(p.get("instId"))
        if not px or not finite(px): keep.append(p); continue
        entry = float(p.get("entry", px)); d = -1 if p.get("side") == "SHORT" else 1
        gross = d * (px / entry - 1) * LEVERAGE * 100
        pnl = gross - float(p.get("estimated_cost_pct", ESTIMATED_ROUND_TRIP_COST_NOTIONAL_PCT * LEVERAGE))
        p["curr"], p["pnl"], p["gross_pnl"] = px, pnl, gross
        if pnl >= LOCK_TRIGGER: p["locked"] = True
        cr = "STOP LOSS" if pnl <= STOP_LOSS else "TAKE PROFIT" if pnl >= TAKE_PROFIT else "KÂR KORUMA" if (p.get("locked") and pnl <= LOCK_EXIT) else None
        if cr: close_position(state, p, cr)
        else: keep.append(p)
    state["positions"] = keep

def open_position(state: dict, sig: dict, limits: dict) -> None:
    if any(p.get("symbol") == sig["symbol"] for p in state.get("positions", [])) or len(state.get("positions", [])) >= MAX_POSITIONS: return
    margin = min(compute_quarter_kelly_margin(equity(state), sig["confidence"], sig["atr_pct"], limits), float(state.get("balance", 0)))
    if margin < 5: return
    state["balance"] = float(state["balance"]) - margin
    state.setdefault("positions", []).append({"symbol": sig["symbol"], "instId": sig["instId"], "side": sig["side"],
        "entry": sig["price"], "curr": sig["price"], "margin": margin, "pnl": 0.0, "confidence": sig["confidence"],
        "score": sig["score"], "regime": sig["regime"], "estimated_cost_pct": ESTIMATED_ROUND_TRIP_COST_NOTIONAL_PCT * LEVERAGE,
        "opened_at": iso_now(), "locked": False})
    log(state, "BUY", sig["symbol"], f"{sig['side']} | DSR:{sig.get('dsr',0):.2f} | Marjin:${margin:.1f} | PAPER")

def main() -> None:
    limits, state = load_risk_limits(), load_state()
    if Path(str(limits.get("kill_switch_file", "KILL"))).exists():
        state["kill_switch"] = state["engine"]["kill_switch"] = True; state["engine"]["status"] = "KILLED"
        log(state, "KILL", "ENGINE", "KILL dosyasi tespit edildi!"); save_state(state); return
    log(state, "INFO", "ENGINE", "OKX Hedge-Fund Paper Engine baslatildi")
    try:
        insts = api("/api/v5/public/instruments", {"instType": "SWAP"}).get("data", [])
        ticks = api("/api/v5/market/tickers", {"instType": "SWAP"}).get("data", [])
        elig = {r["instId"] for r in insts if r.get("instId", "").endswith("-USDT-SWAP") and r.get("state") == "live"}
        tickers, ranked = {}, []
        for t in ticks:
            if t.get("instId") in elig and float(t.get("last", 0)) > 0:
                tickers[t["instId"]] = float(t["last"]); ranked.append((float(t.get("volCcy24h", 0)), t["instId"]))
        ranked.sort(reverse=True); selected = [i for _, i in ranked[:MAX_SCAN]]
        btc_dir = direction_from_closes(candles("BTC-USDT-SWAP", "15m", 120))
        stats, state["candles"], cands = make_module_stats(), {}, []
        for inst in selected:
            try:
                c5, c15, c1h = candles(inst, "5m", 120), candles(inst, "15m", 80), candles(inst, "1H", 80)
                if c5: state["candles"][inst.replace("-USDT-SWAP", "")] = c5[-80:]
                s = score_signal(inst, c5, c15, c1h, btc_dir, stats, state)
                if s: cands.append(s)
            except Exception as e: log(state, "WARN", inst, f"Analiz hatasi: {str(e)[:120]}")
        cands.sort(key=lambda x: x["score"], reverse=True); update_positions(state, tickers)
        today = utc_now().date().isoformat()
        if state.get("risk_day") != today: state["risk_day"], state["daily_start_equity"], state["daily_halted"] = today, equity(state), False
        ceq = equity(state); seq = float(state.get("daily_start_equity") or ceq)
        if seq and ((ceq / seq) - 1) <= float(limits.get("daily_loss_limit", -0.02)): state["daily_halted"] = True
        peak = max(float(state.get("peak_equity", START_BALANCE)), ceq); state["peak_equity"] = peak
        dd = ((ceq - peak) / peak) if peak else 0
        if dd <= float(limits.get("max_drawdown", -0.15)): state["kill_switch"] = True
        if not state.get("daily_halted") and not state.get("kill_switch"):
            for s in cands:
                if len(state["positions"]) >= MAX_POSITIONS: break
                open_position(state, s, limits)
        update_positions(state, tickers); state["module_status"] = list(stats.values()); state["last_update"] = iso_now()
        state["history"] = (state.get("history", []) + [round(equity(state), 2)])[-300:]
        tr = state.get("closed_trades", []); n = len(tr)
        state["self_review"] = {"trades": n, "brier_score": round(sum((float(t.get("confidence",0))-int(t.get("outcome",0)))**2 for t in tr)/n, 4) if n else None,
                                "win_rate": round(sum(int(t.get("outcome",0)) for t in tr)/n, 4) if n else 0.0, "updated_at": state["last_update"]}
        state["engine"] = {"exchange": "OKX", "mode": "PAPER", "status": "RUNNING", "markets_scanned": len(selected),
                           "signals_found": len(cands), "leverage": LEVERAGE, "analysis_modules": len(MODULES),
                           "modules_evaluated": sum(1 for v in stats.values() if v["evaluated"]), "daily_halted": bool(state.get("daily_halted")),
                           "kill_switch": bool(state.get("kill_switch")), "drawdown_pct": round(abs(dd)*100, 2),
                           "btc_direction": "LONG" if btc_dir==1 else "SHORT" if btc_dir==-1 else "NEUTRAL"}
        log(state, "SCAN", "OKX", f"{len(selected)} piyasa | {len(cands)} DSR onayli | Deneme:{state['n_trials_to_date']}")
        print(f"OKX HEDGE ENGINE: {len(selected)} scanned, {len(cands)} approved, {len(state['positions'])} open")
    except Exception as exc:
        state.setdefault("engine", {})["status"] = "ERROR"; log(state, "ERR", "ENGINE", f"{type(exc).__name__}: {str(exc)[:200]}")
        state["last_update"] = iso_now(); save_state(state); raise
    save_state(state)

if __name__ == "__main__":
    main()
