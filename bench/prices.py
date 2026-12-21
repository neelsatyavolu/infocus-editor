"""API-equivalent dollars for a run's Codex usage: a comparable number, since the editor runs on a plan.

Prices are OpenAI's standard API rates for gpt-6.2-sol, checked 2026-11-17 by the November bench, in USD per 1M
tokens: input, cached input, cache write, output. A request over 272K input tokens is billed at the long rate whole.
"""
from __future__ import annotations

import json
from pathlib import Path

SOL = {"short": (2.00, 0.10, 2.50, 10.00), "long": (4.00, 0.20, 5.00, 15.00)}
LONG_INPUT = 272_000


def _n(d: dict, key: str) -> int:
    v = d.get(key)
    return v if isinstance(v, int) and v > 0 else 0


def request_cost(usage: dict) -> float:
    inp, cached, write = _n(usage, "input_tokens"), _n(usage, "cached_input_tokens"), _n(usage, "cache_write_input_tokens")
    p_in, p_cached, p_write, p_out = SOL["long" if inp > LONG_INPUT else "short"]
    fresh = max(inp - cached - write, 0)
    return (fresh * p_in + cached * p_cached + write * p_write + _n(usage, "output_tokens") * p_out) / 1e6


def codex_sessions_cost(codex_home: Path) -> tuple[float, int]:
    """Per-request usage from Codex's session files (local bench runs): (dollars, requests)."""
    cost, seen = 0.0, set()
    for path in sorted((codex_home / "sessions").rglob("*.jsonl")):
        for i, line in enumerate(path.read_text().splitlines()):
            try:
                e = json.loads(line)
            except json.JSONDecodeError:
                continue
            p = e.get("payload") if isinstance(e, dict) else None
            if e.get("type") != "token_usage_record" or not isinstance(p, dict) or not isinstance(p.get("usage"), dict):
                continue
            key = p.get("response_id") or f"{path}:{i}"
            if key not in seen:
                seen.add(key)
                cost += request_cost(p["usage"])
    return cost, len(seen)


def turn_totals_cost(usage: dict) -> float:
    """From a run's summed turn usage (debug bundles keep no per-request split): short-rate estimate."""
    inp, cached = _n(usage, "input_tokens"), _n(usage, "cached_input_tokens")
    p_in, p_cached, _, p_out = SOL["short"]
    return (max(inp - cached, 0) * p_in + cached * p_cached + _n(usage, "output_tokens") * p_out) / 1e6
