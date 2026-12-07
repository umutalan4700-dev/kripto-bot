#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""GROK QUANT DESK V6 — OKX USDT-SWAP PAPER ONLY. Never sends live orders."""
import json, math, os, time, urllib.parse, urllib.request
from datetime import datetime, timezone
from pathlib import Path

BASE_URL=os.getenv("OKX_BASE_URL","https://www.okx.com").rstrip("/")
STATE_FILE=Path(os.getenv("STATE_FILE","state_v6.json"))
START_BALANCE=10000.0
LEVERAGE=2.0
MARGIN_PER_TRADE=50.0
MAX_POSITIONS=3
MAX_SCAN=30
FEE_RATE=0.0005
SLIPPAGE_RATE=0.0003
STOP_LOSS_PCT=0.018
TAKE_PROFIT_PCT=0.032
DAILY_LOSS_LIMIT_PCT=0.02
MAX_DRAWDOWN_LIMIT_PCT=0.12
MIN_DAILY_QUOTE_VOLUME=5_000_000
MIN_VOLUME_RATIO=1.15
MAX_SPREAD_PCT=0.15
HTTP_TIMEOUT=15
REQUEST_PAUSE=0.12
CANDLE_LIMIT=100

def now():
    return datetime.now(timezone.utc)

def log(s):
    print(f"[{now().isoformat(timespec='seconds')}] {s}",flush=True)

def f(x,d=0.0):
    try:
        v=float(x)
        return v if math.isfinite(v) else d
    except (TypeError,ValueError):
        return d

def api_get(path,params=None):
    q=urllib.parse.urlencode(params or {})
    url=BASE_URL+path+("?"+q if q else "")
    req=urllib.request.Request(url,headers={"User-Agent":"GrokQuantDeskV6-Paper/1.0"})
    try:
        with urllib.request.urlopen(req,timeout=HTTP_TIMEOUT) as r:
            payload=json.loads(r.read().decode())
    except Exception as e:
        raise RuntimeError(f"GET {path}: {e}") from e
    time.sleep(REQUEST_PAUSE)
    if str(payload.get("code"))!="0":
        raise RuntimeError(f"OKX {payload.get('code')}: {payload.get('msg')}")
    return payload.get("data",[])

def ema(a,n):
    if len(a)<n:return None
    v=sum(a[:n])/n
    alpha=2/(n+1)
    for x in a[n:]:v=alpha*x+(1-alpha)*v
    return v

def rsi(a,n=14):
    if len(a)<n+1:return None
    dif=[a[i]-a[i-1] for i in range(len(a)-n,len(a))]
    up=sum(max(x,0) for x in dif)/n
    dn=sum(max(-x,0) for x in dif)/n
    if dn==0:return 100.0 if up>0 else 50.0
    return 100-100/(1+up/dn)

def candles(inst,bar):
    rows=api_get("/api/v5/market/candles",{"instId":inst,"bar":bar,"limit":str(CANDLE_LIMIT)})
    out=[]
    for x in reversed(rows):
        if len(x)>=9 and str(x[8])=="1":
            out.append({"o":f(x[1]),"h":f(x[2]),"l":f(x[3]),"c":f(x[4]),
                        "v":f(x[7],f(x[6],f(x[5])))})
    return out

def universe():
    ins=api_get("/api/v5/public/instruments",{"instType":"SWAP"})
    ticks=api_get("/api/v5/market/tickers",{"instType":"SWAP"})
    tm={x.get("instId"):x for x in ticks}
    arr=[]
    for x in ins:
        iid=x.get("instId","")
        if x.get("state")!="live" or not iid.endswith("-USDT-SWAP") or x.get("settleCcy")!="USDT":continue
        t=tm.get(iid)
        if not t:continue
        px=f(t.get("last")); vol=f(t.get("volCcy24h"))
        if vol<=0:vol=f(t.get("vol24h"))*px
        if px>0 and vol>=MIN_DAILY_QUOTE_VOLUME:arr.append((iid,vol))
    arr.sort(key=lambda z:z[1],reverse=True)
    return arr[:MAX_SCAN],tm

def spread_pct(iid):
    d=api_get("/api/v5/market/books",{"instId":iid,"sz":"5"})
    if not d or not d[0].get("bids") or not d[0].get("asks"):return None
    bid=f(d[0]["bids"][0][0]); ask=f(d[0]["asks"][0][0])
    mid=(bid+ask)/2 if bid>0 and ask>0 else 0
    return (ask-bid)/mid*100 if mid else None

def signal(iid):
    a=candles(iid,"5m"); b=candles(iid,"15m")
    if len(a)<35 or len(b)<35:return None,"candles"
    x=[z["c"] for z in a]; y=[z["c"] for z in b]
    e5a,e5b=ema(x,9),ema(x,21); e15a,e15b=ema(y,9),ema(y,21); rv=rsi(x)
    if None in (e5a,e5b,e15a,e15b,rv):return None,"indicators"
    vols=[z["v"] for z in a[-21:-1]]
    avg=sum(vols)/len(vols) if vols else 0
    vr=a[-1]["v"]/avg if avg>0 else 0
    if vr<MIN_VOLUME_RATIO:return None,"volume"
    c=a[-1]; span=c["h"]-c["l"]
    if span<=0:return None,"candle"
    cp=(c["c"]-c["l"])/span
    if e5a>e5b and e15a>e15b and 52<=rv<=72 and cp>=.60:
        return {"side":"LONG","price":c["c"],"rsi":rv,"vr":vr},"signal"
    if e5a<e5b and e15a<e15b and 28<=rv<=48 and cp<=.40:
        return {"side":"SHORT","price":c["c"],"rsi":rv,"vr":vr},"signal"
    return None,"alignment"

def fresh_state():
    return {"version":6,"balance":START_BALANCE,"peak_equity":START_BALANCE,
            "daily_start_equity":START_BALANCE,"risk_day":now().date().isoformat(),
            "daily_halted":False,"kill_switch":False,"positions":{},
            "closed_trades":[],"scan_count":0,"last_scan":None,"filter_stats":{}}

def load_state():
    if not STATE_FILE.exists():return fresh_state()
    try:
        s=json.loads(STATE_FILE.read_text(encoding="utf-8"))
        return s if s.get("version")==6 else fresh_state()
    except Exception:
        return fresh_state()

def save_state(s):
    tmp=STATE_FILE.with_suffix(".tmp")
    with tmp.open("w",encoding="utf-8") as h:
        json.dump(s,h,indent=2);h.flush();os.fsync(h.fileno())
    tmp.replace(STATE_FILE)

def pnl(pos,exit_px):
    direction=1 if pos["side"]=="LONG" else -1
    n=pos["margin"]*LEVERAGE
    gross=direction*(exit_px-pos["entry"])/pos["entry"]*n
    return gross-n*(FEE_RATE+SLIPPAGE_RATE)*2

def run():
    s=load_state(); today=now().date().isoformat()
    if s.get("risk_day")!=today:
        s["risk_day"]=today;s["daily_start_equity"]=s["balance"];s["daily_halted"]=False
    s["scan_count"]=s.get("scan_count",0)+1;s["filter_stats"]={}
    if s.get("kill_switch"):
        log("KILL SWITCH active; no new entries.");return
    markets,tm=universe()
    # Close positions when fixed SL/TP is reached.
    for iid,pos in list(s["positions"].items()):
        px=f(tm.get(iid,{}).get("last"))
        if px<=0:continue
        move=(1 if pos["side"]=="LONG" else -1)*(px-pos["entry"])/pos["entry"]
        reason="STOP_LOSS" if move<=-STOP_LOSS_PCT else ("TAKE_PROFIT" if move>=TAKE_PROFIT_PCT else None)
        if reason:
            result=pnl(pos,px);s["balance"]+=result;del s["positions"][iid]
            s["closed_trades"].append({"symbol":iid,"side":pos["side"],"entry":pos["entry"],
                "exit":px,"pnl":round(result,4),"reason":reason,
                "opened_at":pos["opened_at"],"closed_at":now().isoformat()})
            log(f"CLOSE {iid} {reason} net={result:.2f} USDT")
    equity=s["balance"]
    for iid,pos in s["positions"].items():
        px=f(tm.get(iid,{}).get("last"),pos["entry"]);equity+=pnl(pos,px)
    s["peak_equity"]=max(f(s.get("peak_equity"),START_BALANCE),equity)
    dd=(s["peak_equity"]-equity)/s["peak_equity"] if s["peak_equity"] else 0
    dayloss=(s["daily_start_equity"]-equity)/s["daily_start_equity"] if s["daily_start_equity"] else 0
    if dd>=MAX_DRAWDOWN_LIMIT_PCT:s["kill_switch"]=True;log("Max drawdown reached; kill switch on.")
    if dayloss>=DAILY_LOSS_LIMIT_PCT:s["daily_halted"]=True;log("Daily loss limit; entries halted.")
    opened=0
    if not s["kill_switch"] and not s["daily_halted"]:
        for iid,_ in markets:
            if len(s["positions"])>=MAX_POSITIONS:break
            if iid in s["positions"]:continue
            try:
                sig,why=signal(iid)
                s["filter_stats"][why]=s["filter_stats"].get(why,0)+1
                if not sig:continue
                sp=spread_pct(iid)
                if sp is None or sp>MAX_SPREAD_PCT:
                    s["filter_stats"]["spread"]=s["filter_stats"].get("spread",0)+1;continue
                s["positions"][iid]={"side":sig["side"],"entry":sig["price"],
                    "margin":MARGIN_PER_TRADE,"opened_at":now().isoformat(),
                    "entry_rsi":round(sig["rsi"],2),"volume_ratio":round(sig["vr"],2)}
                opened+=1
                log(f"OPEN PAPER {iid} {sig['side']} @ {sig['price']:.8g} RSI={sig['rsi']:.1f} Vol={sig['vr']:.2f}")
            except Exception as e:
                s["filter_stats"]["api_error"]=s["filter_stats"].get("api_error",0)+1
                log(f"SCAN ERROR {iid}: {e}")
    s["last_scan"]=now().isoformat();save_state(s)
    trades=s["closed_trades"];wins=sum(t["pnl"]>0 for t in trades)
    total=sum(t["pnl"] for t in trades)
    log("GROK QUANT DESK V6 — PAPER MODE ONLY")
    log(f"Markets: {len(markets)} | New positions: {opened} | Open: {len(s['positions'])}/{MAX_POSITIONS}")
    log(f"Balance: ${s['balance']:.2f} | Closed trades: {len(trades)} | Win rate: {wins/len(trades)*100 if trades else 0:.1f}% | Net closed PnL: ${total:.2f}")
    log("Filters: "+json.dumps(s["filter_stats"],sort_keys=True))

if __name__=="__main__":
    try:run()
    except Exception as e:
        log(f"FATAL: {e}");raise
