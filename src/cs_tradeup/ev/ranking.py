"""Ranking helpers for trade-up results."""

from __future__ import annotations

from cs_tradeup.models.tradeup import TradeUpResult


def rank_tradeups(results: list[TradeUpResult], metric: str) -> list[TradeUpResult]:
    key_map = {
        "ev": lambda result: result.expected_value,
        "roi": lambda result: result.roi_percent,
        "profit_chance": lambda result: result.chance_to_profit,
        "downside": lambda result: -(result.worst_case_loss or float("inf")),
    }
    if metric not in key_map:
        raise ValueError(f"Unsupported ranking metric: {metric}")
    return sorted(results, key=key_map[metric], reverse=True)
