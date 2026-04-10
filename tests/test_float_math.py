from __future__ import annotations

import pytest

from cs_tradeup.tradeups.float_math import output_float_from_inputs, wear_from_float


def test_output_float_uses_normalized_average(sample_skins):
    inputs = [
        (sample_skins[0], 0.35),
        (sample_skins[1], 0.425),
    ] * 5
    output = output_float_from_inputs(inputs, sample_skins[4])
    assert round(output, 4) == 0.25


def test_wear_bucket_mapping():
    assert wear_from_float(0.069) == wear_from_float(0.07)
    assert wear_from_float(0.08).value == "Minimal Wear"


def test_output_float_is_clamped_to_output_skin_range(sample_skins):
    inputs = [(sample_skins[0], 1.0)] * 10
    output = output_float_from_inputs(inputs, sample_skins[4])
    assert output == pytest.approx(sample_skins[4].float_max)
