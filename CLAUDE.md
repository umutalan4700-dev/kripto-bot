# GROK QUANT DESK — HEDGE FUND CONSTITUTION (PAPER MODE)

## Mission
Discover and execute strategies on OKX USDT-SWAP that pass all 7 validation gates (including DSR >= 0.95). Paper trade only.

## Hard Rules
- Never submit live exchange orders; stay strictly in PAPER mode.
- Never modify `risk/limits.toml` programmatically; operator-only file.
- Every strategy must pass `research/backtest.py` (no look-ahead, 2x costs, walk-forward, DSR >= 0.95).
- Position sizing must follow Quarter-Kelly & Volatility Targeting capped by `max_strategy_weight`.
- Halt immediately if `KILL` file exists in repository root.
