"""MÃ©tricas acumuladas de una corrida de exploraciÃ³n."""

from __future__ import annotations

import math

import numpy as np


class MetricsTracker:
    def __init__(self, step_duration_s: float = 1.0) -> None:
        if not math.isfinite(step_duration_s) or step_duration_s <= 0:
            raise ValueError("step_duration_s must be a positive finite number")

        self.step_duration_s = float(step_duration_s)
        self._previous_positions: dict[int, np.ndarray] = {}
        self._distances_m: dict[int, float] = {}
        self._visible_area_m2: dict[int, float] = {}

    @property
    def distance_total_m(self) -> float:
        return float(sum(self._distances_m.values()))

    @property
    def distances_by_drone_m(self) -> dict[int, float]:
        return dict(self._distances_m)

    @property
    def visible_area_by_drone_m2(self) -> dict[int, float]:
        return dict(self._visible_area_m2)

    def observe_camera(
        self,
        drone_id: int,
        position: tuple[float, float, float],
        visible_area_m2: float,
    ) -> float:
        """Add a camera sample and return the distance since the previous sample."""
        drone_id = int(drone_id)
        current = np.asarray(position, dtype=np.float64)
        if current.shape != (3,) or not np.isfinite(current).all():
            raise ValueError("position must contain three finite coordinates")
        if not math.isfinite(visible_area_m2) or visible_area_m2 < 0:
            raise ValueError("visible_area_m2 must be a non-negative finite number")

        previous = self._previous_positions.get(drone_id)
        distance_delta_m = 0.0 if previous is None else float(np.linalg.norm(current - previous))
        self._previous_positions[drone_id] = current
        self._distances_m[drone_id] = self._distances_m.get(drone_id, 0.0) + distance_delta_m
        self._visible_area_m2[drone_id] = float(visible_area_m2)
        return distance_delta_m

    def elapsed_simulated_s(self, step: int) -> float:
        return int(step) * self.step_duration_s
