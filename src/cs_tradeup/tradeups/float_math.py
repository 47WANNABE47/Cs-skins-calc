"""Float calculation helpers."""

from __future__ import annotations

from cs_tradeup.models.catalog import Skin
from cs_tradeup.models.enums import Wear

FLOAT_EPSILON = 1e-9

_WEAR_THRESHOLDS: tuple[tuple[float, Wear], ...] = (
    (0.07, Wear.FACTORY_NEW),
    (0.15, Wear.MINIMAL_WEAR),
    (0.38, Wear.FIELD_TESTED),
    (0.45, Wear.WELL_WORN),
    (1.0, Wear.BATTLE_SCARRED),
)


def wear_from_float(float_value: float) -> Wear:
    bounded = max(0.0, min(1.0, float_value))
    for threshold, wear in _WEAR_THRESHOLDS:
        if bounded <= threshold + FLOAT_EPSILON:
            return wear
    return Wear.BATTLE_SCARRED


def normalized_float(float_value: float, skin: Skin) -> float:
    span = skin.float_max - skin.float_min
    if span <= 0:
        return 0.0
    bounded = max(skin.float_min, min(skin.float_max, float_value))
    return (bounded - skin.float_min) / span


def output_float_from_inputs(input_pairs: list[tuple[Skin, float]], output_skin: Skin) -> float:
    if not input_pairs:
        raise ValueError("At least one input item is required.")
    average_normalized = sum(normalized_float(float_value, skin) for skin, float_value in input_pairs) / len(input_pairs)
    output_span = output_skin.float_max - output_skin.float_min
    output_float = output_skin.float_min + average_normalized * output_span
    return max(output_skin.float_min, min(output_skin.float_max, output_float))
