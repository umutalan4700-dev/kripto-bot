#!/usr/bin/env python3
import math
from statistics import mean, stdev

def norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))

def norm_ppf(p: float) -> float:
    if p <= 0.0: return -10.0
    if p >= 1.0: return 10.0
    a = [-3.969683028665376e+01, 2.209460984245205e+02, -2.759285104469687e+02,
         1.383577518672690e+02, -3.066479806614716e+01, 2.506628277459239e+00]
    b = [-5.447609879822406e+01, 1.615858368580409e+02, -1.556989798598866e+02,
         6.680131188771972e+01, -1.328068155288572e+01]
    c = [-7.784894002430293e-03, -3.223964580411365e-01, -2.400758277161838e+00,
         -2.549732539343734e+00, 4.374664141464968e+00, 2.938163982698783e+00]
    d = [7.784695709041462e-03, 3.224671290700398e-01, 2.445134137142996e+00,
         3.754408661907416e+00]
    p_low, p_high = 0.02425, 1.0 - 0.02425
    if p < p_low:
        q = math.sqrt(-2.0 * math.log(p))
        return (((((c[0]*q+c[1])*q+c[2])*q+c[3])*q+c[4])*q+c[5]) / ((((d[0]*q+d[1])*q+d[2])*q+d[3])*q+1.0)
    elif p <= p_high:
        q = p - 0.5
        r = q * q
        return (((((a[0]*r+a[1])*r+a[2])*r+a[3])*r+a[4])*r+a[5])*q / (((((b[0]*r+b[1])*r+b[2])*r+b[3])*r+b[4])*r+1.0)
    else:
        q = math.sqrt(-2.0 * math.log(1.0 - p))
        return -(((((c[0]*q+c[1])*q+c[2])*q+c[3])*q+c[4])*q+c[5]) / ((((d[0]*q+d[1])*q+d[2])*q+d[3])*q+1.0)

def calculate_stats(returns: list[float], n_trials: int = 100) -> dict:
    n = len(returns)
    if n < 30:
        return {"sharpe": 0.0, "t_stat": 0.0, "dsr": 0.0, "passed": False, "reason": "Yetersiz veri"}
    mu = mean(returns)
    sd = stdev(returns)
    if sd == 0:
        return {"sharpe": 0.0, "t_stat": 0.0, "dsr": 0.0, "passed": False, "reason": "Sıfır varyans"}
    sr_bar = mu / sd
    sr_annual = sr_bar * math.sqrt(252 * 288)
    t_stat = sr_bar * math.sqrt(n)
    skew = sum(((r - mu) / sd) ** 3 for r in returns) / n
    kurt = sum(((r - mu) / sd) ** 4 for r in returns) / n
    euler_gamma = 0.5772156649
    sr_var = 1.0 / n
    sr0 = math.sqrt(sr_var) * ((1.0 - euler_gamma) * norm_ppf(1.0 - 1.0 / max(2, n_trials)) +
                               euler_gamma * norm_ppf(1.0 - 1.0 / (max(2, n_trials) * math.e)))
    denom_inner = 1.0 - skew * sr_bar + ((kurt - 1.0) / 4.0) * (sr_bar ** 2)
    if denom_inner <= 0:
        dsr = 0.0
    else:
        z = ((sr_bar - sr0) * math.sqrt(n - 1)) / math.sqrt(denom_inner)
        dsr = norm_cdf(z)
    return {"sharpe": round(sr_annual, 3), "t_stat": round(t_stat, 3), "dsr": round(dsr, 4)}

def validate_strategy_7_gates(closes: list[float], signals: list[int], n_trials: int = 100, cost_bps: float = 14.0) -> dict:
    if len(closes) != len(signals) or len(closes) < 100:
        return {"approved": False, "failed_gate": "sample_size", "details": "En az 100 bar gerekli"}
    shifted_signals = [0] + signals[:-1]
    net_returns = []
    trades = 0
    for i in range(1, len(closes)):
        ret = (closes[i] / closes[i-1]) - 1.0
        turnover = abs(shifted_signals[i] - shifted_signals[i-1])
        if turnover > 0:
            trades += 1
        cost = turnover * (cost_bps / 10000.0)
        net_returns.append(shifted_signals[i] * ret - cost)
    if trades < 10:
        return {"approved": False, "failed_gate": "sample_size", "details": f"Yetersiz işlem: {trades}"}
    split_idx = int(len(net_returns) * 0.70)
    if sum(net_returns[split_idx:]) <= 0:
        return {"approved": False, "failed_gate": "unseen_data", "details": "Son %30 kârsız"}
    win_size = len(net_returns) // 6
    profitable_windows = sum(1 for w in range(6) if sum(net_returns[w*win_size:(w+1)*win_size]) > 0)
    if profitable_windows < 5:
        return {"approved": False, "failed_gate": "walk_forward", "details": f"6 pencereden {profitable_windows} kârlı"}
    stats = calculate_stats(net_returns, n_trials=n_trials)
    if stats["sharpe"] < 0.5:
        return {"approved": False, "failed_gate": "sharpe_ratio", "details": f"Sharpe düşük: {stats['sharpe']}"}
    if stats["t_stat"] < 3.0:
        return {"approved": False, "failed_gate": "significance", "details": f"t-stat düşük: {stats['t_stat']}"}
    if stats["dsr"] < 0.95:
        return {"approved": False, "failed_gate": "selection_bias", "details": f"DSR düşük: {stats['dsr']}"}
    return {"approved": True, "failed_gate": None, "stats": stats, "trades": trades}
