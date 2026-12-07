from pathlib import Path
import re
import shutil
from datetime import datetime

p = Path("bot.py")
if not p.exists():
    raise SystemExit("bot.py bulunamadi; patch_bot.py dosyasini bot.py ile ayni klasorde calistir.")

s = p.read_text(encoding="utf-8")
original = s

def exact(old, new, label):
    global s
    n = s.count(old)
    if n != 1:
        raise SystemExit(f"{label}: tek eslesme bekleniyordu, {n} bulundu. Dosya degistirilmedi.")
    s = s.replace(old, new, 1)

exact("MIN_SCORE = 70.0\nMIN_VOLUME_RATIO = 1.10\nMIN_VOTES = 3",
      "MIN_SCORE = 60.0\nMIN_VOLUME_RATIO = 1.10\nMIN_VOTES = 3", "MIN_SCORE")
exact("CONFIDENCE_THRESHOLD = 0.68", "CONFIDENCE_THRESHOLD = 0.60", "CONFIDENCE_THRESHOLD")

helper_old = '''def get_module_status(stats):
    return [dict(stats[m["id"]]) for m in ANALYSIS_MODULES]
'''
helper_new = '''def get_module_status(stats):
    return [dict(stats[m["id"]]) for m in ANALYSIS_MODULES]


def record_rejection(diagnostics, reason, symbol):
    if diagnostics is None:
        return
    counts = diagnostics.setdefault("rejections", {})
    counts[reason] = counts.get(reason, 0) + 1
    samples = diagnostics.setdefault("samples", {})
    examples = samples.setdefault(reason, [])
    if symbol not in examples and len(examples) < 3:
        examples.append(symbol)


def reject_market(diagnostics, reason, symbol):
    record_rejection(diagnostics, reason, symbol)
    return None
'''
exact(helper_old, helper_new, "diagnostic helpers")

exact("def analyze_market(market, state, btc_direction, module_stats):\n    inst_id = market[\"instId\"]",
      "def analyze_market(market, state, btc_direction, module_stats, diagnostics=None):\n    inst_id = market[\"instId\"]",
      "analyze_market signature")

a = s.index("def analyze_market(")
b = s.index("\ndef calculate_equity(", a)
part = s[a:b]

repls = [
("if len(c5) < 40 or len(c15) < 30 or len(c1h) < 30:\n        return None",
 "if len(c5) < 40 or len(c15) < 30 or len(c1h) < 30:\n        return reject_market(diagnostics, \"candles_insufficient\", inst_id)"),
("if not fast or not slow or price <= 0:\n        return None",
 "if not fast or not slow or price <= 0:\n        return reject_market(diagnostics, \"invalid_indicators\", inst_id)"),
("if not all(is_finite(x) for x in (\n        rsi, macd, macd_signal, volume_ratio, atr_pct\n    )):\n        return None",
 "if not all(is_finite(x) for x in (\n        rsi, macd, macd_signal, volume_ratio, atr_pct\n    )):\n        return reject_market(diagnostics, \"invalid_indicators\", inst_id)"),
("if not volatility_ok:\n        return None",
 "if not volatility_ok:\n        return reject_market(diagnostics, \"volatility\", inst_id)"),
("if not side:\n        return None",
 "if not side:\n        return reject_market(diagnostics, \"group_consensus\", inst_id)"),
("if (\n        confidence < CONFIDENCE_THRESHOLD\n        or score < MIN_SCORE\n    ):\n        return None",
 "if (\n        confidence < CONFIDENCE_THRESHOLD\n        or score < MIN_SCORE\n    ):\n        return reject_market(diagnostics, \"confidence_score\", inst_id)"),
("if side == \"LONG\" and (\n        d15 != 1 or d1h != 1 or btc_direction == -1\n    ):\n        return None",
 "if side == \"LONG\" and (\n        d15 != 1 or d1h != 1 or btc_direction == -1\n    ):\n        return reject_market(diagnostics, \"timeframe_or_btc\", inst_id)"),
("if side == \"SHORT\" and (\n        d15 != -1 or d1h != -1 or btc_direction == 1\n    ):\n        return None",
 "if side == \"SHORT\" and (\n        d15 != -1 or d1h != -1 or btc_direction == 1\n    ):\n        return reject_market(diagnostics, \"timeframe_or_btc\", inst_id)"),
("if volume_ratio < MIN_VOLUME_RATIO:\n        return None",
 "if volume_ratio < MIN_VOLUME_RATIO:\n        return reject_market(diagnostics, \"volume_confirmation\", inst_id)"),
("if not orderbook_ok or not is_finite(ob):\n        return None",
 "if not orderbook_ok or not is_finite(ob):\n        return reject_market(diagnostics, \"orderbook_data\", inst_id)"),
("if side == \"LONG\" and ob < -0.20:\n        return None",
 "if side == \"LONG\" and ob < -0.20:\n        return reject_market(diagnostics, \"orderbook_opposition\", inst_id)"),
("if side == \"SHORT\" and ob > 0.20:\n        return None",
 "if side == \"SHORT\" and ob > 0.20:\n        return reject_market(diagnostics, \"orderbook_opposition\", inst_id)"),
("if regime != \"TREND\":\n        return None",
 "if regime != \"TREND\":\n        return reject_market(diagnostics, \"market_regime\", inst_id)"),
("abs(group_scores[\"momentum\"]) >= 0.50",
 "direction * group_scores[\"momentum\"] >= 0.50"),
("if setup_quality < 4 or regime == \"HIGH_VOLATILITY\":\n        return None",
 "if setup_quality < 4 or regime == \"HIGH_VOLATILITY\":\n        return reject_market(diagnostics, \"setup_quality\", inst_id)")
]

for old, new in repls:
    n = part.count(old)
    if n != 1:
        raise SystemExit(f"analyze_market patch eslesmedi ({n}): {old[:55]}. Dosya degistirilmedi.")
    part = part.replace(old, new, 1)

if re.search(r"^\s+return None\s*$", part, re.M):
    raise SystemExit("analyze_market icinde tanimsiz return None kaldi. Dosya degistirilmedi.")
s = s[:a] + part + s[b:]

exact('''        candidates = []
        btc_direction = get_btc_direction()
        module_stats = create_module_stats()''',
'''        candidates = []
        btc_direction = get_btc_direction()
        module_stats = create_module_stats()
        diagnostics = {"rejections": {}, "samples": {}}''', "main diagnostics")

exact('''                    btc_direction,
                    module_stats
                )''',
'''                    btc_direction,
                    module_stats,
                    diagnostics
                )''', "analyze_market call")

exact('''            except Exception as error:
                add_log(
                    state,
                    "WARN",''',
'''            except Exception as error:
                record_rejection(diagnostics, "market_data_error", market.get("instId", "UNKNOWN"))
                add_log(
                    state,
                    "WARN",''', "exception diagnostics")

exact('''            "btc_direction": (
                "LONG" if btc_direction == 1
                else "SHORT" if btc_direction == -1
                else "NEUTRAL"
            )
        }''',
'''            "btc_direction": (
                "LONG" if btc_direction == 1
                else "SHORT" if btc_direction == -1
                else "NEUTRAL"
            ),
            "diagnostics": diagnostics
        }''', "engine diagnostics")

exact('''        add_log(
            state,
            "SCAN",
            "OKX",
            (
                f"{len(markets)} piyasa"
                f" | {len(candidates)} sinyal"
                f" | BTC {state['engine']['btc_direction']}"
            )
        )''',
'''        top_rejections = sorted(
            diagnostics["rejections"].items(),
            key=lambda item: item[1],
            reverse=True
        )[:3]
        rejection_text = ", ".join(
            f"{name}:{count}" for name, count in top_rejections
        ) or "elenme yok"

        add_log(
            state,
            "SCAN",
            "OKX",
            (
                f"{len(markets)} piyasa"
                f" | {len(candidates)} sinyal"
                f" | BTC {state['engine']['btc_direction']}"
                f" | Elenme: {rejection_text}"
            )
        )''', "scan log")

compile(s, str(p), "exec")
backup = p.with_name("bot.py." + datetime.now().strftime("%Y%m%d_%H%M%S") + ".backup")
shutil.copy2(p, backup)
p.write_text(s, encoding="utf-8")
print("GUNCELLENDI. Syntax kontrolu BASARILI. Yedek:", backup.name)
print("Esikler 60/0.60; momentum puani yonlu; sinyal elenme nedenleri state.json ve SCAN loguna eklenir.")
