"""Acumulador de terreno visible desde las cÃ¡maras de Unity."""

from __future__ import annotations

import math
from collections.abc import Mapping

import numpy as np


AREA_MIN_M = -100.0
AREA_MAX_M = 100.0
SAMPLE_SPACING_M = 1.0
CELL_SIZE_M = 5.0
SAMPLES_PER_AXIS = int((AREA_MAX_M - AREA_MIN_M) / SAMPLE_SPACING_M)
CELLS_PER_AXIS = int((AREA_MAX_M - AREA_MIN_M) / CELL_SIZE_M)
SAMPLES_PER_CELL_AXIS = int(CELL_SIZE_M / SAMPLE_SPACING_M)
SAMPLE_COUNT = SAMPLES_PER_AXIS * SAMPLES_PER_AXIS
MASK_BYTES = math.ceil(SAMPLE_COUNT / 8)


def unpack_visibility_mask(payload: bytes) -> np.ndarray:
    """Decode the little-bit-first, 200 x 200 Unity visibility mask."""
    if len(payload) != MASK_BYTES:
        raise ValueError(
            f"Visibility mask must be {MASK_BYTES} bytes; received {len(payload)}"
        )
    bits = np.unpackbits(np.frombuffer(payload, dtype=np.uint8), bitorder="little")
    return bits[:SAMPLE_COUNT].reshape((SAMPLES_PER_AXIS, SAMPLES_PER_AXIS)).astype(bool)


def pack_visibility_mask(mask: np.ndarray) -> bytes:
    """Encode a visibility mask with the wire format used by CamaraWebSocket."""
    array = np.asarray(mask, dtype=bool)
    expected_shape = (SAMPLES_PER_AXIS, SAMPLES_PER_AXIS)
    if array.shape != expected_shape:
        raise ValueError(f"Visibility mask must have shape {expected_shape}; got {array.shape}")
    return np.packbits(array.reshape(-1), bitorder="little").tobytes()


class CoverageGrid:
    """Cumulative 1 m samples, aggregated into 5 m cells for reporting."""

    def __init__(self) -> None:
        self._observed = np.zeros(
            (SAMPLES_PER_AXIS, SAMPLES_PER_AXIS), dtype=bool
        )
        self._observed_by_drone: dict[int, np.ndarray] = {}
        self._last_visible_area_m2: dict[int, float] = {}

    @property
    def total_area_m2(self) -> float:
        return float(SAMPLE_COUNT * SAMPLE_SPACING_M**2)

    @property
    def observed_samples(self) -> int:
        return int(np.count_nonzero(self._observed))

    @property
    def coverage_pct(self) -> float:
        return self.observed_samples / SAMPLE_COUNT * 100.0

    @property
    def last_visible_area_m2(self) -> Mapping[int, float]:
        return dict(self._last_visible_area_m2)

    @property
    def cell_fractions(self) -> np.ndarray:
        """Return a z-by-x 40 x 40 grid with each cell's observed fraction."""
        samples = self._observed.reshape(
            CELLS_PER_AXIS,
            SAMPLES_PER_CELL_AXIS,
            CELLS_PER_AXIS,
            SAMPLES_PER_CELL_AXIS,
        )
        return samples.mean(axis=(1, 3), dtype=np.float32)

    def update_visibility(self, drone_id: int, mask: np.ndarray) -> float:
        """Union one camera observation and return its visible ground area in mÂ²."""
        array = np.asarray(mask, dtype=bool)
        expected_shape = (SAMPLES_PER_AXIS, SAMPLES_PER_AXIS)
        if array.shape != expected_shape:
            raise ValueError(
                f"Visibility mask must have shape {expected_shape}; got {array.shape}"
            )

        drone_id = int(drone_id)
        per_drone = self._observed_by_drone.setdefault(
            drone_id, np.zeros(expected_shape, dtype=bool)
        )
        per_drone |= array
        self._observed |= array

        visible_area_m2 = float(np.count_nonzero(array) * SAMPLE_SPACING_M**2)
        self._last_visible_area_m2[drone_id] = visible_area_m2
        return visible_area_m2

    def visible_area_for_drone_m2(self, drone_id: int) -> float:
        mask = self._observed_by_drone.get(int(drone_id))
        if mask is None:
            return 0.0
        return float(np.count_nonzero(mask) * SAMPLE_SPACING_M**2)
