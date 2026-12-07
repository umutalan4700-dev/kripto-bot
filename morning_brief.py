#!/usr/bin/env python3
import json
from datetime import datetime, timezone
from pathlib import Path

def generate_brief() -> None:
    state_path = Path("state.json")
    if not state_path.exists():
        return
    state = json.loads(state_path.read_text(encoding="utf-8"))
    positions = state.get("positions", [])
    
    brief = {
        "date": datetime.now(timezone.utc).date().isoformat(),
        "ideas_tested_total": state.get("n_trials_to_date", 0),
        "live_paper_strategies": len(positions),
        "balance_usd": round(float(state.get("balance", 0)), 2),
        "wins": state.get("wins", 0),
        "losses": state.get("losses", 0),
        "drawdown_pct": state.get("engine", {}).get("drawdown_pct", 0.0),
        "kill_switch_active": bool(state.get("kill_switch", False)),
        "daily_halted": bool(state.get("daily_halted", False)),
    }
    Path("morning_brief.json").write_text(json.dumps(brief, indent=2), encoding="utf-8")
    print("Morning brief guncellendi:", json.dumps(brief))

if __name__ == "__main__":
    generate_brief()
