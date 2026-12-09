"""Validated static-obstacle map and grid path planning for Unity drones."""

from __future__ import annotations

from dataclasses import dataclass
import heapq
import math
from typing import Any


class ObstacleMapError(ValueError):
    """The Unity obstacle-map message is malformed or unsafe to use."""


@dataclass(frozen=True)
class Obstacle:
    x: float
    z: float
    radius: float
    min_y: float
    max_y: float


class ObstacleMap:
    """Circular conservative bounds on a regular X/Z grid.

    Vertical coordinates are relative to the local ground, matching the drone
    altitude sent in the existing swarm protocol.
    """

    def __init__(
        self,
        origin_x: float,
        origin_z: float,
        width_m: float,
        height_m: float,
        cell_size_m: float,
        obstacles: list[Obstacle],
    ) -> None:
        self.origin_x = origin_x
        self.origin_z = origin_z
        self.width_m = width_m
        self.height_m = height_m
        self.cell_size_m = cell_size_m
        self.columns = round(width_m / cell_size_m)
        self.rows = round(height_m / cell_size_m)
        self.obstacles = obstacles
        self._blocked_cache: dict[tuple[float, float, float, float], set[tuple[int, int]]] = {}

    @classmethod
    def from_payload(cls, payload: Any) -> "ObstacleMap":
        if not isinstance(payload, dict) or payload.get("tipo") != "mapa_obstaculos":
            raise ObstacleMapError("tipo de mensaje de mapa inválido")
        version = payload.get("version")
        if isinstance(version, bool) or not isinstance(version, int) or version != 1:
            raise ObstacleMapError("versión de mapa no compatible")

        def number(name: str, minimum: float | None = None) -> float:
            value = payload.get(name)
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ObstacleMapError(f"{name} debe ser numérico")
            value = float(value)
            if not math.isfinite(value) or (minimum is not None and value <= minimum):
                raise ObstacleMapError(f"{name} está fuera de rango")
            return value

        origin_x = number("origin_x")
        origin_z = number("origin_z")
        width_m = number("width_m", 0)
        height_m = number("height_m", 0)
        cell_size_m = number("cell_size_m", 0)
        if not math.isclose(cell_size_m, 1.0, rel_tol=0.0, abs_tol=1e-6):
            raise ObstacleMapError("la resolución del mapa debe ser de 1 m")
        if width_m > 1000 or height_m > 1000 or cell_size_m > 10:
            raise ObstacleMapError("dimensiones del mapa demasiado grandes")
        cols, rows = width_m / cell_size_m, height_m / cell_size_m
        if abs(cols - round(cols)) > 1e-6 or abs(rows - round(rows)) > 1e-6:
            raise ObstacleMapError("la cuadrícula no divide el área en celdas enteras")
        if round(cols) * round(rows) > 1_000_000:
            raise ObstacleMapError("la cuadrícula excede el límite de celdas")

        raw_obstacles = payload.get("obstaculos")
        if not isinstance(raw_obstacles, list) or len(raw_obstacles) > 100_000:
            raise ObstacleMapError("lista de obstáculos inválida o demasiado grande")
        obstacles: list[Obstacle] = []
        for index, item in enumerate(raw_obstacles):
            if not isinstance(item, dict):
                raise ObstacleMapError(f"obstáculo {index} inválido")
            values = []
            for key in ("x", "z", "radio", "y_min", "y_max"):
                value = item.get(key)
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    raise ObstacleMapError(f"obstáculo {index}: {key} debe ser numérico")
                value = float(value)
                if not math.isfinite(value):
                    raise ObstacleMapError(f"obstáculo {index}: {key} no es finito")
                values.append(value)
            x, z, radius, min_y, max_y = values
            if radius < 0 or radius > 100 or min_y > max_y:
                raise ObstacleMapError(f"obstáculo {index}: límites inválidos")
            if not (origin_x - 100 <= x <= origin_x + width_m + 100 and
                    origin_z - 100 <= z <= origin_z + height_m + 100):
                raise ObstacleMapError(f"obstáculo {index}: posición fuera del área")
            obstacles.append(Obstacle(x, z, radius, min_y, max_y))

        return cls(origin_x, origin_z, width_m, height_m, cell_size_m, obstacles)

    def _cell(self, x: float, z: float) -> tuple[int, int] | None:
        col = math.floor((x - self.origin_x) / self.cell_size_m)
        row = math.floor((z - self.origin_z) / self.cell_size_m)
        if not (0 <= col < self.columns and 0 <= row < self.rows):
            return None
        return col, row

    def _center(self, cell: tuple[int, int]) -> tuple[float, float]:
        col, row = cell
        half = self.cell_size_m / 2
        return self.origin_x + (col + 0.5) * self.cell_size_m, self.origin_z + (row + 0.5) * self.cell_size_m

    def _blocked_cells(
        self, min_y: float, max_y: float, vehicle_radius: float, clearance: float
    ) -> set[tuple[int, int]]:
        key = (round(min_y, 2), round(max_y, 2), round(vehicle_radius, 2), round(clearance, 2))
        cached = self._blocked_cache.get(key)
        if cached is not None:
            return cached

        blocked: set[tuple[int, int]] = set()
        cell_padding = self.cell_size_m * math.sqrt(2) / 2
        for obstacle in self.obstacles:
            if obstacle.min_y > max_y + clearance or obstacle.max_y < min_y - clearance:
                continue
            radius = obstacle.radius + vehicle_radius + clearance + cell_padding
            min_col = max(0, math.floor((obstacle.x - radius - self.origin_x) / self.cell_size_m))
            max_col = min(self.columns - 1, math.floor((obstacle.x + radius - self.origin_x) / self.cell_size_m))
            min_row = max(0, math.floor((obstacle.z - radius - self.origin_z) / self.cell_size_m))
            max_row = min(self.rows - 1, math.floor((obstacle.z + radius - self.origin_z) / self.cell_size_m))
            radius_squared = radius * radius
            for row in range(min_row, max_row + 1):
                for col in range(min_col, max_col + 1):
                    center_x, center_z = self._center((col, row))
                    if (center_x - obstacle.x) ** 2 + (center_z - obstacle.z) ** 2 <= radius_squared:
                        blocked.add((col, row))
        self._blocked_cache[key] = blocked
        return blocked

    def point_blocked(
        self,
        x: float,
        z: float,
        min_y: float,
        max_y: float,
        vehicle_radius: float = 0.6,
        clearance: float = 1.0,
    ) -> bool:
        cell = self._cell(x, z)
        if cell is None:
            return True
        # Occupied cells include a half-cell diagonal pad, so testing the cell
        # safely covers every point inside it without scanning every obstacle.
        return cell in self._blocked_cells(min_y, max_y, vehicle_radius, clearance)

    def segment_clear(
        self,
        start: tuple[float, float],
        end: tuple[float, float],
        min_y: float,
        max_y: float,
        vehicle_radius: float = 0.6,
        clearance: float = 1.0,
    ) -> bool:
        distance = math.dist(start, end)
        steps = max(1, math.ceil(distance / max(0.1, self.cell_size_m * 0.4)))
        blocked = self._blocked_cells(min_y, max_y, vehicle_radius, clearance)
        for step in range(steps + 1):
            x = start[0] + (end[0] - start[0]) * step / steps
            z = start[1] + (end[1] - start[1]) * step / steps
            cell = self._cell(x, z)
            if cell is None or cell in blocked:
                return False
        return True

    def vertical_clear(
        self,
        x: float,
        z: float,
        start_y: float,
        end_y: float,
        vehicle_radius: float = 0.6,
        clearance: float = 1.0,
    ) -> bool:
        return not self.point_blocked(
            x, z, min(start_y, end_y), max(start_y, end_y), vehicle_radius, clearance
        )

    def find_path(
        self,
        start: tuple[float, float],
        goal: tuple[float, float],
        altitude: float,
        vehicle_radius: float = 0.6,
        clearance: float = 1.0,
    ) -> list[tuple[float, float]] | None:
        start_cell, goal_cell = self._cell(*start), self._cell(*goal)
        if start_cell is None or goal_cell is None:
            return None
        if not self.segment_clear(start, start, altitude - vehicle_radius,
                                  altitude + vehicle_radius, vehicle_radius, clearance):
            return None
        if not self.segment_clear(goal, goal, altitude - vehicle_radius,
                                  altitude + vehicle_radius, vehicle_radius, clearance):
            return None
        blocked = self._blocked_cells(
            altitude - vehicle_radius, altitude + vehicle_radius, vehicle_radius, clearance
        )
        if start_cell in blocked or goal_cell in blocked:
            return None
        if start_cell == goal_cell:
            return [start, goal] if self.segment_clear(
                start, goal, altitude - vehicle_radius, altitude + vehicle_radius,
                vehicle_radius, clearance
            ) else None

        def heuristic(cell: tuple[int, int]) -> float:
            dx, dz = abs(cell[0] - goal_cell[0]), abs(cell[1] - goal_cell[1])
            diagonal = min(dx, dz)
            return (dx + dz) + (math.sqrt(2) - 2) * diagonal

        frontier: list[tuple[float, float, tuple[int, int]]] = [(heuristic(start_cell), 0.0, start_cell)]
        came_from: dict[tuple[int, int], tuple[int, int] | None] = {start_cell: None}
        cost_so_far = {start_cell: 0.0}
        found = False
        while frontier:
            _, current_cost, current = heapq.heappop(frontier)
            if current == goal_cell:
                found = True
                break
            if current_cost > cost_so_far.get(current, math.inf):
                continue
            for dx, dz in ((1, 0), (-1, 0), (0, 1), (0, -1),
                           (1, 1), (1, -1), (-1, 1), (-1, -1)):
                neighbor = (current[0] + dx, current[1] + dz)
                if not (0 <= neighbor[0] < self.columns and 0 <= neighbor[1] < self.rows):
                    continue
                if neighbor in blocked:
                    continue
                if dx and dz and ((current[0] + dx, current[1]) in blocked or
                                  (current[0], current[1] + dz) in blocked):
                    continue
                step_cost = math.sqrt(2) if dx and dz else 1.0
                next_cost = current_cost + step_cost
                if next_cost >= cost_so_far.get(neighbor, math.inf):
                    continue
                cost_so_far[neighbor] = next_cost
                came_from[neighbor] = current
                heapq.heappush(frontier, (next_cost + heuristic(neighbor), next_cost, neighbor))

        if not found:
            return None
        cells = []
        current = goal_cell
        while current is not None:
            cells.append(current)
            current = came_from[current]
        cells.reverse()
        points = [start]
        start_center = self._center(cells[0])
        if math.dist(points[-1], start_center) > 1e-6:
            points.append(start_center)
        points.extend(self._center(cell) for cell in cells[1:])
        if math.dist(points[-1], goal) > 1e-6:
            points.append(goal)
        # String-pull the grid route so Unity receives smooth safe segments rather
        # than every cell center; the final segment is checked at sub-cell steps.
        smoothed = [points[0]]
        current_index = 0
        while current_index < len(points) - 1:
            next_index = len(points) - 1
            while next_index > current_index + 1 and not self.segment_clear(
                points[current_index], points[next_index],
                altitude - vehicle_radius, altitude + vehicle_radius,
                vehicle_radius, clearance,
            ):
                next_index -= 1
            if not self.segment_clear(
                points[current_index], points[next_index],
                altitude - vehicle_radius, altitude + vehicle_radius,
                vehicle_radius, clearance,
            ):
                return None
            smoothed.append(points[next_index])
            current_index = next_index
        return smoothed

    def observation_point(
        self,
        candidate: tuple[float, float],
        current: tuple[float, float],
        approach_altitude: float = 30.0,
        observation_altitude: float = 5.0,
        radius: float = 4.0,
        vehicle_radius: float = 0.6,
        clearance: float = 1.0,
        avoid_points: list[tuple[float, float]] | None = None,
        min_point_separation: float = 6.0,
        travel_altitude: float | None = None,
    ) -> tuple[float, float] | None:
        if travel_altitude is None:
            travel_altitude = approach_altitude
        choices = []
        for index in range(32):
            angle = 2 * math.pi * index / 32
            point = (candidate[0] + math.cos(angle) * radius,
                     candidate[1] + math.sin(angle) * radius)
            choices.append((math.dist(point, current), point))
        for _, point in sorted(choices):
            if avoid_points and any(
                math.dist(point, other) < min_point_separation for other in avoid_points
            ):
                continue
            if not self.vertical_clear(
                point[0], point[1], observation_altitude, approach_altitude,
                vehicle_radius, clearance
            ):
                continue
            if self.find_path(current, point, travel_altitude,
                              vehicle_radius, clearance) is not None:
                return point
        return None
