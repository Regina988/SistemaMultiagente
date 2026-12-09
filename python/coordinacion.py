"""AgentPy + visión existente + WebSockets de Unity. Ver docs/COORDINACION.md."""

import argparse
import asyncio
import csv
import json
import math
from pathlib import Path
import sys
import time

import agentpy as ap
import numpy as np
from obstacle_navigation import ObstacleMap, ObstacleMapError
from port_utils import PortConflictError, check_port_available, serve_with_port_diagnostic

ROOT = Path(__file__).resolve().parents[1]
VISION = ROOT / "Intel-Drone-Vision"
SWARM_ROOT = ROOT / "swarm_agents"
BRIDGE_ROOT = ROOT / "agentpy"
sys.path[:0] = [str(BRIDGE_ROOT), str(SWARM_ROOT), str(VISION)]

from communication.unity_bridge import (  # noqa: E402
    VISIBILITY_MAGIC,
    decode_visibility_message,
)
from evaluation.coverage import (  # noqa: E402
    AREA_MAX_M,
    AREA_MIN_M,
    CoverageGrid,
    SAMPLE_COUNT,
    SAMPLE_SPACING_M,
    unpack_visibility_mask,
)
from evaluation.metrics import MetricsTracker  # noqa: E402

# Los pesos descargados son locales; .venv ya está excluida de Git.
LOCAL_MODEL = ROOT / ".venv/models/yolo11n_openvino_model"
REPO_MODEL = VISION / "models/yolo11n_openvino_model"
COLORS = {"naranja": "orange", "rojo": "red", "azul": "blue",
          "verde": "green", "amarillo": "yellow", "negro": "black", "blanco": "white"}
ALTITUD_PATRULLA_M = 30.0
ALTITUD_REVISION_M = 5.0
DISTANCIA_REVISION_M = 4.0
RADIOS_REVISION_M = (DISTANCIA_REVISION_M, 6.0, 8.0, 10.0, 12.0, 14.0, 16.0, 18.0)
ALPHA_SEGUIMIENTO = 0.5
MOVIMIENTO_REPLAN_M = 0.5


def move_towards(position, target, distance):
    delta = np.asarray(target, dtype=float) - position
    length = np.linalg.norm(delta)
    return position + delta * min(1.0, distance / length) if length else position.copy()


def closest_distance(a, b, next_a, next_b):
    """Distancia mínima durante el paso, no solo en sus extremos."""
    relative = a - b
    movement = (next_a - a) - (next_b - b)
    squared = float(movement @ movement)
    fraction = np.clip(-float(relative @ movement) / squared, 0, 1) if squared else 0
    return float(np.linalg.norm(relative + fraction * movement))


class Drone(ap.Agent):
    def setup(self):
        self.drone_id = 0
        self.position = np.zeros(3)
        self.state = "patrullando"
        self.candidate = None
        self.route = []
        self.waypoint = 0
        self.last_frame = -math.inf
        self.nav_path = None
        self.nav_path_index = 0
        self.nav_goal = None
        self.nav_altitude = None
        self.nav_requested_altitude = None
        self.nav_retry_at = 0.0
        self.navigation_status = "listo"
        self.cruise_altitude = ALTITUD_PATRULLA_M
        self.observation_point = None
        self.observation_anchor = None
        self.observation_retry_at = 0.0
        self.descenso_en_curso = False


class Coordination(ap.Model):
    """Consenso espacial y temporal; la navegación es un barrido sencillo."""

    def setup(self):
        count = self.p.get("drones", 3)
        if not 3 <= count <= 12:
            raise ValueError("Usa entre 3 y 12 drones.")
        self.clock = time.monotonic
        self.started = self.clock()
        self.dt = 0.1
        self.speed = 4.0
        self.separation = 6.0
        self.radius = 4.0
        self.vote_ttl = 3.0
        self.timeout = 30.0
        self.candidates = {}
        self.rejected_targets = []
        self.next_candidate = 1
        self.first_found = None
        self.obstacle_map = None
        self.require_obstacle_map = False
        self.drones = ap.AgentList(self, count, Drone)
        self.by_id = {}
        width = 180 / count
        for index, drone in enumerate(self.drones):
            drone.drone_id = index + 1
            left = -90 + width * index + 3
            right = -90 + width * (index + 1) - 3
            # Cada dron recorre su franja; las rutas no se cruzan entre franjas.
            for row, z in enumerate(range(-90, 91, 20)):
                xs = (left, right) if row % 2 == 0 else (right, left)
                drone.route.extend(np.array([x, ALTITUD_PATRULLA_M, z]) for x in xs)
            drone.position = drone.route[0].copy()
            drone.waypoint = 1
            self.by_id[drone.drone_id] = drone

    def assign(self, drone, candidate_id):
        drone.candidate = candidate_id
        drone.state = "duda"
        self._reset_navigation(drone)

    @staticmethod
    def _reset_navigation(drone):
        drone.nav_path = None
        drone.nav_path_index = 0
        drone.nav_goal = None
        drone.nav_altitude = None
        drone.nav_requested_altitude = None
        drone.nav_retry_at = 0.0
        drone.navigation_status = "listo"
        drone.observation_point = None
        drone.observation_anchor = None
        drone.observation_retry_at = 0.0
        drone.descenso_en_curso = False

    def observe(self, drone_id, observations, captured):
        """Sigue personas visibles y reserva el consenso para la revisión cercana.

        captured es el reloj monotónico del servidor al recibir la pose del frame.
        Un frame repetido, viejo o sin persona proyectable nunca aporta un voto.
        """
        now = self.clock()
        drone = self.by_id[drone_id]
        if captured <= drone.last_frame or not 0 <= now - captured <= self.vote_ttl:
            return
        drone.last_frame = captured
        self.expire(now)
        projected = [
            o for o in observations
            if all(math.isfinite(o[k]) for k in ("x", "z", "confidence", "color_score"))
            and abs(o["x"]) <= 100 and abs(o["z"]) <= 100
            and .35 <= o["confidence"] <= 1 and 0 <= o["color_score"] <= 1
        ]
        candidate_id = drone.candidate
        nearby = projected
        if candidate_id is not None:
            candidate = self.candidates[candidate_id]
            nearby = [
                o for o in projected
                if math.dist((o["x"], o["z"]), candidate["point"]) <= self.radius
            ]
        if not nearby:
            if candidate_id is not None:
                candidate = self.candidates[candidate_id]
                candidate["votes"].pop(drone_id, None)
                candidate.setdefault("rejections", {}).pop(drone_id, None)
            return

        # Un candidato empieza con cualquier persona suficientemente clara. La
        # coincidencia de color se comprueba desde el punto cercano, no mientras
        # el dron aún mira desde la altura de patrulla.
        observation = max(
            nearby,
            key=lambda o: (
                bool(o.get("match")) and o["color_score"] >= .10,
                o["confidence"],
                o["color_score"],
            ),
        )
        point = (observation["x"], observation["z"])
        if drone.candidate is None:
            rejected = min(
                self.rejected_targets,
                key=lambda item: math.dist(point, item["point"]),
                default=None,
            )
            if rejected is not None and math.dist(point, rejected["point"]) <= 8.0:
                if bool(observation.get("match")) and observation["color_score"] >= .10:
                    self.rejected_targets.remove(rejected)
                else:
                    rejected["seen"] = now
                    return
            matches = [(math.dist(point, c["point"]), key) for key, c in self.candidates.items()
                       if math.dist(point, c["point"]) <= self.radius]
            if matches:
                candidate_id = min(matches)[1]
                members = [d for d in self.drones if d.candidate == candidate_id]
                # A detection from a third drone must not enlarge the two-drone
                # investigation or change which pair is responsible for consensus.
                if len(members) >= 2:
                    return
            else:
                candidate_id = self.next_candidate
                self.next_candidate += 1
                self.candidates[candidate_id] = {
                    "point": point, "created": now, "seen": now,
                    "votes": {}, "rejections": {},
                    "confirmed": False, "leader": drone_id,
                }
            self.assign(drone, candidate_id)
        candidate_id = drone.candidate
        candidate = self.candidates[candidate_id]
        candidate["seen"] = now

        old_point = tuple(candidate["point"])
        tracked_point = tuple(
            old + ALPHA_SEGUIMIENTO * (new - old)
            for old, new in zip(old_point, point)
        )
        movimiento_objetivo = math.dist(old_point, tracked_point) >= MOVIMIENTO_REPLAN_M
        if movimiento_objetivo:
            candidate["votes"].clear()
        for member in self.drones:
            if member.candidate != candidate_id:
                continue
            # Compare with the position used for the last plan so slow movement accumulates.
            movimiento_desde_plan = (
                member.observation_anchor is not None
                and math.dist(member.observation_anchor, tracked_point) >= MOVIMIENTO_REPLAN_M
            )
            if (movimiento_objetivo or movimiento_desde_plan) and not member.descenso_en_curso:
                self._reset_navigation(member)
        candidate["point"] = tracked_point

        at_review_point = False
        if self.obstacle_map is not None:
            review_point = drone.observation_point
            at_review_point = (
                review_point is not None
                and abs(float(drone.position[1]) - ALTITUD_REVISION_M) <= .5
                and math.dist(
                    (float(drone.position[0]), float(drone.position[2])),
                    review_point,
                ) <= .5
            )
        elif not self.require_obstacle_map:
            # Mantener el modo unitario sin mapa para las pruebas abstractas.
            at_review_point = True

        is_target = bool(observation.get("match")) and observation["color_score"] >= .10
        if not is_target:
            candidate["votes"].pop(drone_id, None)
            clear_mismatch = (
                not observation.get("match")
                and observation["confidence"] >= .65
                and observation["color_score"] >= .20
            )
            if at_review_point and clear_mismatch:
                rejections = candidate.setdefault("rejections", {})
                previous = rejections.get(drone_id)
                streak = (
                    previous[1] + 1
                    if previous and captured - previous[0] <= self.vote_ttl
                    else 1
                )
                if streak >= 2:
                    self._reject_candidate(candidate_id, now)
                else:
                    rejections[drone_id] = (captured, streak)
            else:
                candidate.setdefault("rejections", {}).pop(drone_id, None)
        else:
            candidate.setdefault("rejections", {}).pop(drone_id, None)
            previous = candidate["votes"].get(drone_id)
            high = observation["confidence"] >= .65 and observation["color_score"] >= .20
            streak = previous[1] + 1 if previous and captured - previous[0] <= self.vote_ttl else 1
            if at_review_point and high:
                candidate["votes"][drone_id] = (captured, streak)
            else:
                # Detecciones durante la aproximación no sirven como confirmación.
                candidate["votes"].pop(drone_id, None)

        if candidate_id not in self.candidates:
            return
        candidate = self.candidates[candidate_id]
        voters = [key for key, (stamp, hits) in candidate["votes"].items()
                  if now - stamp <= self.vote_ttl and hits >= 2]
        if len(voters) >= 2:
            candidate["confirmed"] = True
            if self.first_found is None:
                self.first_found = round(now - self.started, 3)
        members = [d for d in self.drones if d.candidate == drone.candidate]
        if candidate["confirmed"]:
            for member in members:
                member.state = "confirmado"
        elif len(members) < 2:
            available = [d for d in self.drones if d.candidate is None]
            if available:
                helper = min(available, key=lambda d: math.dist(d.position[[0, 2]], point))
                self.assign(helper, drone.candidate)

    def _release_candidate(self, candidate_id):
        if candidate_id not in self.candidates:
            return
        del self.candidates[candidate_id]
        for member in self.drones:
            if member.candidate == candidate_id:
                member.candidate = None
                member.state = "patrullando"
                self._reset_navigation(member)

    def _reject_candidate(self, candidate_id, now):
        candidate = self.candidates.get(candidate_id)
        if candidate is None:
            return
        point = tuple(candidate["point"])
        rejected = next((item for item in self.rejected_targets
                         if math.dist(point, item["point"]) <= 8.0), None)
        if rejected is None:
            self.rejected_targets.append({"point": point, "seen": now})
        else:
            rejected.update(point=point, seen=now)
        self._release_candidate(candidate_id)

    def expire(self, now):
        self.rejected_targets = [
            item for item in self.rejected_targets if now - item["seen"] <= 8
        ]
        for key, candidate in list(self.candidates.items()):
            if candidate["confirmed"]:
                continue  # Hallazgo registrado; requiere reiniciar para otra misión.
            if now - candidate["seen"] > 8 or now - candidate["created"] > self.timeout:
                self._release_candidate(key)

    def _navigate(self, drone, goal_xz, altitude, now):
        """Follow an A* path, retaining the 3D command interface to Unity."""
        current = drone.position
        current_xz = (float(current[0]), float(current[2]))
        if abs(float(current[1]) - altitude) > .2:
            obstacle_map = self.obstacle_map
            if obstacle_map is not None and not obstacle_map.vertical_clear(
                current_xz[0], current_xz[1], float(current[1]), altitude
            ):
                drone.navigation_status = "esperando_ruta"
                return current.copy()
            drone.navigation_status = "listo"
            drone.nav_path = None
            drone.nav_goal = None
            drone.nav_requested_altitude = None
            return move_towards(current, np.array([current[0], altitude, current[2]]), self.speed * self.dt)

        if self.obstacle_map is None:
            drone.navigation_status = "listo"
            return move_towards(current, np.array([goal_xz[0], altitude, goal_xz[1]]), self.speed * self.dt)

        goal = (float(goal_xz[0]), float(goal_xz[1]))
        changed_goal = (
            drone.nav_goal is None
            or math.dist(drone.nav_goal, goal) > .5
            or drone.nav_requested_altitude != altitude
        )
        if changed_goal:
            drone.nav_goal = goal
            drone.nav_altitude = altitude
            drone.nav_requested_altitude = altitude
            drone.nav_path = None
            drone.nav_retry_at = 0.0

        navigation_altitude = float(drone.nav_altitude)

        if drone.nav_path is not None:
            while drone.nav_path_index < len(drone.nav_path) and math.dist(
                current_xz, drone.nav_path[drone.nav_path_index]
            ) < .3:
                drone.nav_path_index += 1
            if (
                drone.nav_path_index < len(drone.nav_path)
                and not self.obstacle_map.segment_clear(
                    current_xz,
                    drone.nav_path[drone.nav_path_index],
                    navigation_altitude - .6,
                    navigation_altitude + .6,
                )
            ):
                drone.nav_path = None
                drone.nav_retry_at = 0.0

        if drone.nav_path is None:
            if now < drone.nav_retry_at:
                drone.navigation_status = "esperando_ruta"
                return current.copy()
            path = self.obstacle_map.find_path(current_xz, goal, navigation_altitude)
            if path is None:
                for incremento in (2.0, 4.0, 6.0, 8.0, 10.0):
                    altitud_alternativa = altitude + incremento
                    if not self.obstacle_map.vertical_clear(
                        current_xz[0], current_xz[1], float(current[1]), altitud_alternativa
                    ):
                        continue
                    ruta_alternativa = self.obstacle_map.find_path(
                        current_xz, goal, altitud_alternativa
                    )
                    if ruta_alternativa is None:
                        continue

                    drone.cruise_altitude = max(drone.cruise_altitude, altitud_alternativa)
                    drone.nav_altitude = altitud_alternativa
                    drone.nav_path = ruta_alternativa
                    drone.nav_path_index = 1 if len(ruta_alternativa) > 1 else 0
                    drone.nav_retry_at = 0.0
                    drone.navigation_status = "subiendo para evitar obstáculos"
                    navigation_altitude = altitud_alternativa
                    break

                if drone.nav_path is None:
                    drone.navigation_status = "esperando_ruta"
                    drone.nav_retry_at = now + 1.0
                    return current.copy()
            else:
                drone.nav_path = path
                drone.nav_path_index = 1 if len(path) > 1 else 0

        if abs(float(current[1]) - navigation_altitude) > .3:
            if not self.obstacle_map.vertical_clear(
                current_xz[0], current_xz[1], float(current[1]), navigation_altitude
            ):
                drone.navigation_status = "esperando_ruta"
                drone.nav_retry_at = now + 1.0
                return current.copy()
            drone.navigation_status = (
                "subiendo para evitar obstáculos"
                if navigation_altitude > float(current[1])
                else "ajustando altitud"
            )
            return move_towards(
                current,
                np.array([current[0], navigation_altitude, current[2]]),
                self.speed * self.dt,
            )

        points = drone.nav_path
        while drone.nav_path_index < len(points) and math.dist(
            current_xz, points[drone.nav_path_index]
        ) < .3:
            drone.nav_path_index += 1
        if drone.nav_path_index >= len(points):
            drone.navigation_status = "listo"
            return current.copy()
        drone.navigation_status = "listo"
        target_x, target_z = points[drone.nav_path_index]
        return move_towards(
            current,
            np.array([target_x, navigation_altitude, target_z]),
            self.speed * self.dt,
        )

    def step(self):
        now = self.clock()
        self.expire(now)
        if self.require_obstacle_map and self.obstacle_map is None:
            for drone in self.drones:
                drone.navigation_status = "esperando_ruta"
            return

        if self.obstacle_map is not None:
            for candidate_id in self.candidates:
                members = sorted(
                    (drone for drone in self.drones if drone.candidate == candidate_id),
                    key=lambda drone: drone.drone_id,
                )
                reserved_points = []
                for member in members:
                    if (not member.descenso_en_curso and member.observation_point is not None and any(
                        math.dist(member.observation_point, point) < self.separation
                        for point in reserved_points
                    )):
                        member.observation_point = None
                        member.observation_anchor = None
                    if member.observation_point is None and now >= member.observation_retry_at:
                        candidate = self.candidates[candidate_id]
                        approach_altitude = max(
                            ALTITUD_PATRULLA_M,
                            member.cruise_altitude,
                            float(member.position[1]),
                        )
                        travel_altitude = (
                            ALTITUD_REVISION_M
                            if abs(float(member.position[1]) - ALTITUD_REVISION_M) <= .5
                            else approach_altitude
                        )
                        for radius in RADIOS_REVISION_M:
                            member.observation_point = self.obstacle_map.observation_point(
                                (float(candidate["point"][0]), float(candidate["point"][1])),
                                (float(member.position[0]), float(member.position[2])),
                                approach_altitude=approach_altitude,
                                observation_altitude=ALTITUD_REVISION_M,
                                radius=radius,
                                avoid_points=reserved_points,
                                min_point_separation=self.separation,
                                travel_altitude=travel_altitude,
                            )
                            if member.observation_point is not None:
                                member.observation_anchor = (
                                    float(candidate["point"][0]),
                                    float(candidate["point"][1]),
                                )
                                break
                        if member.observation_point is None:
                            member.observation_retry_at = now + 1.0
                    if member.observation_point is not None:
                        reserved_points.append(member.observation_point)

        current = [drone.position.copy() for drone in self.drones]
        proposed = []
        for drone in self.drones:
            if drone.state == "confirmado":
                proposed.append(drone.position.copy())
                continue
            if drone.candidate is None:
                target = drone.route[drone.waypoint]
                if np.linalg.norm(target - drone.position) < .5:
                    # Recorrer la ruta de vuelta evita un salto diagonal al inicio.
                    if drone.waypoint == len(drone.route) - 1:
                        drone.route.reverse()
                        drone.waypoint = 0
                    drone.waypoint += 1
                    target = drone.route[drone.waypoint]
                if self.obstacle_map is not None:
                    proposed.append(self._navigate(
                        drone, (target[0], target[2]), drone.cruise_altitude, now
                    ))
                    continue
            else:
                point = np.array(self.candidates[drone.candidate]["point"])
                if self.obstacle_map is not None:
                    if drone.observation_point is None:
                        drone.navigation_status = "esperando_ruta"
                        proposed.append(drone.position.copy())
                        continue
                    horizontal_distance = math.dist(
                        (float(drone.position[0]), float(drone.position[2])),
                        drone.observation_point,
                    )
                    if horizontal_distance > .5:
                        travel_altitude = (
                            ALTITUD_REVISION_M
                            if abs(float(drone.position[1]) - ALTITUD_REVISION_M) <= .5
                            else max(ALTITUD_PATRULLA_M, drone.cruise_altitude)
                        )
                        drone.descenso_en_curso = False
                        proposed.append(self._navigate(
                            drone, drone.observation_point, travel_altitude, now
                        ))
                        continue
                    if abs(float(drone.position[1]) - ALTITUD_REVISION_M) > .2:
                        if self.obstacle_map.vertical_clear(
                            drone.observation_point[0], drone.observation_point[1],
                            float(drone.position[1]), ALTITUD_REVISION_M,
                        ):
                            drone.descenso_en_curso = True
                            proposed.append(move_towards(
                                drone.position, np.array([drone.observation_point[0], ALTITUD_REVISION_M,
                                                          drone.observation_point[1]]),
                                self.speed * self.dt,
                            ))
                        else:
                            drone.descenso_en_curso = False
                            drone.navigation_status = "esperando_ruta"
                            proposed.append(drone.position.copy())
                        continue
                    drone.descenso_en_curso = False
                    proposed.append(drone.position.copy())
                    continue
                away = drone.position[[0, 2]] - point
                length = np.linalg.norm(away)
                # La cámara inclinada unos 50 grados encuadra a la persona desde
                # una órbita de 4 m cuando el dron está a 5 m del suelo.
                offset = away / length * min(DISTANCIA_REVISION_M, length) if length else np.zeros(2)
                x, z = np.clip(point + offset, -95, 95)
                target = np.array([x, ALTITUD_REVISION_M, z])
            proposed.append(move_towards(drone.position, target, self.speed * self.dt))
        # Detener movimientos conflictivos. Repetir porque una detención puede
        # afectar a otro dron que esperaba que su vecino avanzara.
        for _ in self.drones:
            changed = False
            for i in range(len(current)):
                for j in range(i):
                    if closest_distance(current[i], current[j], proposed[i], proposed[j]) < self.separation:
                        changed |= not np.array_equal(proposed[i], current[i]) or not np.array_equal(proposed[j], current[j])
                        proposed[i], proposed[j] = current[i].copy(), current[j].copy()
            if not changed:
                break
        for drone, position in zip(self.drones, proposed):
            drone.position = position

    def snapshot(self):
        links = []
        for key, candidate in self.candidates.items():
            links.extend({"origen": f"MAV_{candidate['leader']}", "destino": f"MAV_{d.drone_id}"}
                         for d in self.drones if d.candidate == key and d.drone_id != candidate["leader"])
        return {"drones": [{"id": f"MAV_{d.drone_id}", "x": float(d.position[0]),
                            "y": float(d.position[1]), "z": float(d.position[2]), "estado": d.state,
                            "estado_ruta": d.navigation_status,
                            "mirando_objetivo": d.candidate is not None,
                            "objetivo_x": (float(self.candidates[d.candidate]["point"][0])
                                           if d.candidate is not None else 0.0),
                            "objetivo_z": (float(self.candidates[d.candidate]["point"][1])
                                           if d.candidate is not None else 0.0)}
                           for d in self.drones], "enlaces": links,
                "tiempo_hasta_hallazgo_s": self.first_found}


def project_detection(box, pose, shape):
    """Proyección aproximada del pie del bbox al plano de suelo local de Unity."""
    height, width = shape[:2]
    x1, y1, x2, y2 = (float(box[k]) for k in ("x1", "y1", "x2", "y2"))
    if not all(math.isfinite(v) for v in (x1, y1, x2, y2)):
        return None
    # Un bbox cortado por el borde inferior no permite localizar los pies.
    if not (0 <= x1 < x2 <= width and 0 <= y1 < y2 < height - 2):
        return None
    vector = lambda name: np.array([pose[name][axis] for axis in ("x", "y", "z")], dtype=float)
    position = vector("posicion")
    scale = math.tan(math.radians(float(pose["fov"])) / 2)
    u = ((x1 + x2) / width - 1) * float(pose["aspecto"]) * scale
    v = (1 - 2 * y2 / height) * scale
    ray = vector("frente") + u * vector("derecha") + v * vector("arriba")
    if not np.all(np.isfinite(ray)) or not np.all(np.isfinite(position)) or ray[1] >= -.05:
        return None
    distance = (float(pose["suelo"]) - position[1]) / ray[1]
    point = position + ray * distance
    if not 0 < distance < 250 or not np.all(np.isfinite(point)):
        return None
    return float(point[0]), float(point[2])


class Vision:
    def __init__(self, model_path, color):
        # Reutilizar el detector y el análisis de ropa del equipo.
        from app.vision.detector import PersonDetector
        from app.vision.target_matcher import TargetMatcher
        self.detector = PersonDetector(str(model_path))
        self.matcher = TargetMatcher()
        self.color = color

    def detect(self, image):
        return self.matcher.match(image, self.detector.detect(image), self.color)


class VisionDesactivada:
    """Visión vacía para probar Unity y la navegación sin OpenVINO."""

    def detect(self, image):
        return []


class Server:
    def __init__(self, model, vision):
        self.model = model
        self.model.require_obstacle_map = True
        self.vision = vision
        self.coverage = CoverageGrid()
        self.metrics = MetricsTracker(model.dt)
        self.inference_lock = asyncio.Lock()
        self.clients = 0
        self.obstacle_map_error = None
        self.frames = 0
        self.visibility_frames = 0
        self.simulation_steps = 0
        self.total_latency = 0.
        self.started = time.monotonic()
        self.latest_detections = {}
        self.latest_frames = {}
        self.latest_positions = {}
        self.latest_camera_origins = {}
        self.latest_footprints = {}

    def record_visibility(self, message):
        observation = decode_visibility_message(message)
        if observation.camera_id not in self.model.by_id:
            raise ValueError(f"ID de dron desconocido en VIS1: {observation.camera_id}")

        mask = unpack_visibility_mask(observation.packed_mask)
        visible_area_m2 = self.coverage.update_visibility(
            observation.camera_id, mask
        )
        self.latest_positions[observation.camera_id] = observation.position
        self.latest_camera_origins[observation.camera_id] = (
            observation.camera_position_xz or
            (observation.position[0], observation.position[2])
        )
        if observation.view_footprint_xz is None:
            self.latest_footprints.pop(observation.camera_id, None)
        else:
            self.latest_footprints[observation.camera_id] = observation.view_footprint_xz
        distance_delta_m = self.metrics.observe_camera(
            observation.camera_id,
            observation.position,
            visible_area_m2,
        )
        self.visibility_frames += 1
        return {
            **self.coverage_summary(),
            "drone_id": observation.camera_id,
            "frame_visible_area_m2": visible_area_m2,
            "distance_delta_m": distance_delta_m,
        }

    def coverage_summary(self):
        return {
            "coverage_pct": round(self.coverage.coverage_pct, 4),
            "covered_samples": self.coverage.observed_samples,
            "covered_area_m2": (
                self.coverage.observed_samples * SAMPLE_SPACING_M**2
            ),
            "total_area_m2": self.coverage.total_area_m2,
            "distance_total_m": round(self.metrics.distance_total_m, 3),
            "elapsed_sim_s": round(self.simulation_steps * self.model.dt, 3),
            "visible_area_by_drone_m2": {
                drone_id: self.coverage.visible_area_for_drone_m2(drone_id)
                for drone_id in sorted(self.model.by_id)
            },
        }

    def save_metrics(self, results_dir=None):
        if results_dir is None:
            results_dir = ROOT / "agentpy" / "results"
        results_dir = Path(results_dir)
        results_dir.mkdir(parents=True, exist_ok=True)

        coverage_fields = (
            "coverage_pct",
            "covered_samples",
            "covered_area_m2",
            "total_area_m2",
            "distance_total_m",
            "elapsed_sim_s",
            "camera_frames",
            "visibility_frames",
        )
        with (results_dir / "coverage_metrics.csv").open(
            "w", newline="", encoding="utf-8"
        ) as output:
            writer = csv.DictWriter(output, fieldnames=coverage_fields)
            writer.writeheader()
            summary = self.coverage_summary()
            row = {key: summary[key] for key in coverage_fields if key in summary}
            row.update({
                "camera_frames": self.frames,
                "visibility_frames": self.visibility_frames,
            })
            writer.writerow(row)

        drone_fields = (
            "drone_id",
            "distance_traveled_m",
            "visible_area_m2",
            "visible_area_total_m2",
        )
        distances = self.metrics.distances_by_drone_m
        with (results_dir / "drone_metrics.csv").open(
            "w", newline="", encoding="utf-8"
        ) as output:
            writer = csv.DictWriter(output, fieldnames=drone_fields)
            writer.writeheader()
            for drone_id in sorted(self.model.by_id):
                writer.writerow({
                    "drone_id": f"MAV_{drone_id}",
                    "distance_traveled_m": round(distances.get(drone_id, 0.0), 3),
                    "visible_area_m2": self.metrics.visible_area_by_drone_m2.get(drone_id, 0.0),
                    "visible_area_total_m2": self.coverage.visible_area_for_drone_m2(drone_id),
                })
        print(f"Métricas de coordinación y cobertura guardadas en {results_dir}")

    def accept_obstacle_map(self, payload):
        obstacle_map = ObstacleMap.from_payload(payload)
        required_min, required_max = -92.0, 92.0
        if (
            obstacle_map.origin_x > required_min
            or obstacle_map.origin_z > required_min
            or obstacle_map.origin_x + obstacle_map.width_m < required_max
            or obstacle_map.origin_z + obstacle_map.height_m < required_max
        ):
            raise ObstacleMapError(
                "los límites del mapa no cubren el área de patrullaje con margen de seguridad"
            )
        self.model.obstacle_map = obstacle_map
        self.obstacle_map_error = None
        return obstacle_map

    async def mostrar_ventanas(self):
        import cv2

        while True:
            for drone_id, frame in self.latest_frames.items():
                vista = frame.copy()
                alto, ancho = vista.shape[:2]
                cv2.putText(
                    vista,
                    f"Dron {drone_id} | {ancho}x{alto}",
                    (15, 35),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.75,
                    (0, 255, 0),
                    2,
                    cv2.LINE_AA,
                )
                cv2.imshow(f"Dron {drone_id}", vista)

            cv2.imshow("Mapa de calor", self.imagen_cobertura(cv2))
            cv2.waitKey(1)
            await asyncio.sleep(0.03)

    def imagen_cobertura(self, cv2):
        mapa_pixeles = 600
        colores_drones = ((255, 255, 255), (0, 255, 255), (255, 80, 255))
        intensidad = cv2.resize(
            np.flipud(self.coverage.cell_fractions),
            (mapa_pixeles, mapa_pixeles),
            interpolation=cv2.INTER_NEAREST,
        )
        calor = cv2.applyColorMap(
            np.uint8(np.clip(intensidad * 255.0, 0, 255)), cv2.COLORMAP_TURBO
        )

        mapa = np.full(
            (mapa_pixeles, mapa_pixeles, 3), (45, 72, 48), dtype=np.uint8
        ).astype(np.float32)
        alpha = np.clip(0.08 + intensidad * 0.40, 0.0, 0.50)
        alpha[intensidad < 0.008] = 0.0
        mapa = mapa * (1.0 - alpha[:, :, None]) + calor.astype(np.float32) * alpha[:, :, None]
        mapa = np.uint8(np.clip(mapa, 0, 255))

        reticula = mapa.copy()
        for posicion in range(0, mapa_pixeles + 1, mapa_pixeles // 4):
            cv2.line(reticula, (posicion, 0), (posicion, mapa_pixeles - 1), (202, 214, 196), 1)
            cv2.line(reticula, (0, posicion), (mapa_pixeles - 1, posicion), (202, 214, 196), 1)
        mapa = cv2.addWeighted(mapa, 0.90, reticula, 0.10, 0)

        def coordenada_a_mapa(x, z):
            if not (AREA_MIN_M <= x <= AREA_MAX_M and AREA_MIN_M <= z <= AREA_MAX_M):
                return None
            return coordenada_a_mapa_sin_limites(x, z)

        def coordenada_a_mapa_sin_limites(x, z):
            escala = (mapa_pixeles - 1) / (AREA_MAX_M - AREA_MIN_M)
            return round((x - AREA_MIN_M) * escala), round((AREA_MAX_M - z) * escala)

        def dibujar_linea(inicio, fin, color):
            visible, punto_inicial, punto_final = cv2.clipLine(
                (0, 0, mapa_pixeles, mapa_pixeles), inicio, fin
            )
            if visible:
                cv2.line(mapa, punto_inicial, punto_final, (12, 18, 14), 4, cv2.LINE_AA)
                cv2.line(mapa, punto_inicial, punto_final, color, 1, cv2.LINE_AA)

        for camera_id, position in sorted(self.latest_positions.items()):
            punto = coordenada_a_mapa(position[0], position[2])
            if punto is None:
                continue
            color = colores_drones[(camera_id - 1) % len(colores_drones)]
            origen_xz = self.latest_camera_origins.get(
                camera_id, (position[0], position[2])
            )
            origen = coordenada_a_mapa_sin_limites(*origen_xz)
            footprint = self.latest_footprints.get(camera_id)
            if footprint is not None:
                for borde in (footprint[0], footprint[2]):
                    dibujar_linea(origen, coordenada_a_mapa_sin_limites(*borde), color)

            px, py = punto
            cv2.circle(mapa, (px, py), 10, (12, 18, 14), -1, cv2.LINE_AA)
            cv2.circle(mapa, (px, py), 8, (245, 248, 242), 1, cv2.LINE_AA)
            cv2.circle(mapa, (px, py), 5, color, -1, cv2.LINE_AA)
            etiqueta = f"D{camera_id}"
            cv2.putText(mapa, etiqueta, (px + 9, py - 8), cv2.FONT_HERSHEY_SIMPLEX,
                        0.42, (8, 12, 10), 3, cv2.LINE_AA)
            cv2.putText(mapa, etiqueta, (px + 9, py - 8), cv2.FONT_HERSHEY_SIMPLEX,
                        0.42, color, 1, cv2.LINE_AA)

        lienzo = np.full((690, 860, 3), (20, 29, 23), dtype=np.uint8)
        lienzo[42:642, 20:620] = mapa
        cv2.rectangle(lienzo, (19, 41), (620, 642), (188, 205, 186), 1)
        cv2.line(lienzo, (638, 48), (638, 642), (62, 78, 65), 1, cv2.LINE_AA)
        cv2.rectangle(lienzo, (648, 48), (847, 171), (29, 43, 34), -1)
        cv2.rectangle(lienzo, (648, 48), (847, 171), (61, 79, 64), 1)
        cv2.putText(lienzo, "COBERTURA TOTAL", (660, 70), cv2.FONT_HERSHEY_SIMPLEX,
                    0.40, (199, 216, 201), 1, cv2.LINE_AA)
        cv2.putText(lienzo, f"{self.coverage.coverage_pct:.1f}%", (658, 116),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.92, (241, 246, 236), 2, cv2.LINE_AA)
        cv2.putText(
            lienzo,
            f"{self.coverage.observed_samples:,} / {SAMPLE_COUNT:,} muestras".replace(",", " "),
            (660, 147),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.34,
            (190, 205, 190),
            1,
            cv2.LINE_AA,
        )
        cv2.line(lienzo, (648, 183), (847, 183), (61, 79, 64), 1, cv2.LINE_AA)
        cv2.putText(lienzo, "COBERTURA POR CELDA", (648, 205), cv2.FONT_HERSHEY_SIMPLEX,
                    0.37, (205, 218, 202), 1, cv2.LINE_AA)
        barra = np.linspace(255, 0, 185, dtype=np.uint8).reshape(185, 1)
        barra = cv2.applyColorMap(barra, cv2.COLORMAP_TURBO)
        barra = cv2.resize(barra, (18, 185), interpolation=cv2.INTER_NEAREST)
        lienzo[216:401, 658:676] = barra
        for etiqueta, y in (("100%", 228), ("50%", 306), ("0%", 400)):
            cv2.putText(lienzo, etiqueta, (684, y), cv2.FONT_HERSHEY_SIMPLEX,
                        0.36, (225, 235, 222), 1, cv2.LINE_AA)
        cv2.line(lienzo, (648, 418), (847, 418), (61, 79, 64), 1, cv2.LINE_AA)
        cv2.putText(lienzo, "DRONES", (648, 440), cv2.FONT_HERSHEY_SIMPLEX,
                    0.38, (205, 218, 202), 1, cv2.LINE_AA)
        for index, drone_id in enumerate(sorted(self.model.by_id)):
            y = 466 + index * 23
            color = colores_drones[(drone_id - 1) % len(colores_drones)]
            cv2.circle(lienzo, (657, y - 4), 5, (12, 18, 14), -1, cv2.LINE_AA)
            cv2.circle(lienzo, (657, y - 4), 3, color, -1, cv2.LINE_AA)
            cv2.putText(lienzo, f"D{drone_id}", (670, y), cv2.FONT_HERSHEY_SIMPLEX,
                        0.36, color, 1, cv2.LINE_AA)

        cv2.line(lienzo, (648, 535), (847, 535), (61, 79, 64), 1, cv2.LINE_AA)
        cv2.line(lienzo, (650, 562), (669, 562), (12, 18, 14), 4, cv2.LINE_AA)
        cv2.line(lienzo, (650, 562), (669, 562), (238, 245, 236), 1, cv2.LINE_AA)
        cv2.putText(lienzo, "Límites laterales", (679, 567), cv2.FONT_HERSHEY_SIMPLEX,
                    0.32, (218, 230, 216), 1, cv2.LINE_AA)
        cv2.putText(
            lienzo,
            "X: -100 a +100 m    |    Z: +100 arriba    |    Cada celda: 5 x 5 m",
            (20, 672),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.43,
            (198, 212, 196),
            1,
            cv2.LINE_AA,
        )
        return lienzo
    def build_swarm_state(self):
        ready = self.model.obstacle_map is not None
        state = self.model.snapshot()
        if not ready:
            # Do not instantiate or move drones until Unity's map is validated.
            state["drones"] = []
            state["enlaces"] = []
        state["navegacion"] = {
            "mapa_listo": ready,
            "error": self.obstacle_map_error or "",
            "mensaje": "" if ready else "Esperando un mapa de obstáculos válido de Unity.",
        }
        state["vision"] = {
            "frames": self.frames,
            "fps": round(self.frames / max(.001, time.monotonic() - self.started), 2),
            "latencia_media_ms": round(self.total_latency / max(1, self.frames), 2),
            "por_dron": [
                {
                    "id": f"MAV_{drone_id}",
                    "dato_disponible": drone_id in self.latest_detections,
                    "detectado": self.latest_detections.get(drone_id, {}).get("detectado", False),
                    "confianza": self.latest_detections.get(drone_id, {}).get("confianza", 0.0),
                }
                for drone_id in sorted(self.model.by_id)
            ],
            "datos_disponibles": self.frames > 0 or self.visibility_frames > 0,
            "visibility_frames": self.visibility_frames,
            **self.coverage_summary(),
        }
        return state

    async def publish_swarm(self, websocket):
        from websockets.exceptions import ConnectionClosed
        try:
            while True:
                await websocket.send(json.dumps(self.build_swarm_state()))
                await asyncio.sleep(self.model.dt)
        except ConnectionClosed:
            pass

    async def swarm(self, websocket):
        from websockets.exceptions import ConnectionClosed
        self.clients += 1
        publisher = asyncio.create_task(self.publish_swarm(websocket))
        try:
            async for message in websocket:
                if not isinstance(message, str):
                    continue
                try:
                    payload = json.loads(message)
                    if isinstance(payload, dict) and payload.get("tipo") == "mapa_obstaculos":
                        self.accept_obstacle_map(payload)
                except (ValueError, TypeError, KeyError, ObstacleMapError) as error:
                    self.model.obstacle_map = None
                    self.obstacle_map_error = f"Mapa rechazado: {error}"
                    print(self.obstacle_map_error)
        except ConnectionClosed:
            pass
        finally:
            publisher.cancel()
            await asyncio.gather(publisher, return_exceptions=True)
            self.clients -= 1

    async def tick(self):
        while True:
            if self.clients:
                self.model.sim_step()
                self.simulation_steps += 1
            await asyncio.sleep(self.model.dt)

    async def camera(self, websocket):
        import cv2
        from websockets.exceptions import ConnectionClosed
        pose = None
        captured = 0.
        try:
            async for message in websocket:
                if isinstance(message, str):
                    pose = None
                    try:
                        data = json.loads(message)
                        if data.get("tipo") == "camara":
                            pose, captured = data, time.monotonic()
                    except (ValueError, AttributeError):
                        pass
                    continue
                if message.startswith(VISIBILITY_MAGIC):
                    try:
                        coverage = self.record_visibility(message)
                    except (ValueError, IndexError) as error:
                        await websocket.send(json.dumps({
                            "tipo": "cobertura",
                            "error": str(error),
                        }))
                        continue
                    await websocket.send(json.dumps({
                        "tipo": "cobertura",
                        **coverage,
                    }))
                    continue
                if len(message) < 2 or message[0] not in self.model.by_id:
                    await websocket.send(json.dumps({"error": "Paquete o id_dron inválido"}))
                    continue
                drone_id, frame_pose = message[0], pose
                pose = None  # La pose solo sirve para el JPG inmediatamente siguiente.
                if frame_pose and frame_pose.get("id_dron") != drone_id:
                    frame_pose = None
                started = time.monotonic()
                image = cv2.imdecode(np.frombuffer(message[1:], np.uint8), cv2.IMREAD_COLOR)
                if image is None:
                    await websocket.send(json.dumps({"id_dron": drone_id, "error": "JPG inválido"}))
                    continue
                self.latest_frames[drone_id] = image
                async with self.inference_lock:
                    # Evitar votos atrasados cuando la inferencia no alcanza los FPS de Unity.
                    if frame_pose and time.monotonic() - captured > self.model.vote_ttl:
                        await websocket.send(json.dumps({"id_dron": drone_id, "error": "Frame vencido"}))
                        continue
                    detections = await asyncio.to_thread(self.vision.detect, image)
                observations = []
                if frame_pose and frame_pose.get("id_dron") == drone_id:
                    try:
                        for detection in detections:
                            point = project_detection(detection["bounding_box"], frame_pose, image.shape)
                            if point:
                                observations.append({"x": point[0], "z": point[1],
                                                     "confidence": detection["confidence"],
                                                     "match": detection["target_match"]["color_match"],
                                                     "color_score": detection["attributes"]["color_score"]})
                        self.model.observe(drone_id, observations, captured)
                    except (KeyError, TypeError, ValueError, OverflowError):
                        frame_pose = None
                latency = (time.monotonic() - started) * 1000
                self.frames += 1
                self.total_latency += latency
                confidence = max((d["confidence"] for d in detections), default=0)
                self.latest_detections[drone_id] = {
                    "detectado": bool(detections),
                    "confianza": round(float(confidence), 4),
                }
                await websocket.send(json.dumps({
                    "id_dron": drone_id, "detectado": bool(detections),
                    "clase": "persona" if detections else "ninguna",
                    "confianza": confidence,
                    "latencia_ms": round(latency, 2), "detecciones": detections,
                    "estado": self.model.by_id[drone_id].state,
                    "localizacion_disponible": bool(frame_pose),
                }))
        except ConnectionClosed:
            pass


def prepare_model():
    from ultralytics import YOLO
    LOCAL_MODEL.parent.mkdir(parents=True, exist_ok=True)
    weights = LOCAL_MODEL.parent / "yolo11n.pt"
    exported = YOLO(str(weights)).export(format="openvino", imgsz=640, half=False)
    print(f"Modelo disponible: {exported}")


async def serve(args):
    check_port_available("localhost", 8767, "coordinacion.py")
    check_port_available("localhost", 8766, "coordinacion.py")
    model = Coordination({"drones": args.drones})
    model.sim_setup()
    vision = VisionDesactivada() if args.sin_vision else Vision(args.modelo, args.color)
    server = Server(model, vision)
    if not args.sin_vision:
        # Calentar el backend seleccionado antes de recibir imágenes de Unity.
        await asyncio.to_thread(server.vision.detect, np.zeros((640, 640, 3), np.uint8))
    async with serve_with_port_diagnostic(
        server.swarm, "localhost", 8767, "coordinacion.py",
        max_size=10 * 1024 * 1024, max_queue=2,
    ):
        async with serve_with_port_diagnostic(
            server.camera, "localhost", 8766, "coordinacion.py",
            max_size=10 * 1024 * 1024, max_queue=2,
        ):
            modo_vision = "desactivada (sin OpenVINO)" if args.sin_vision else f"activa | Ropa: {args.color}"
            modo_ventanas = " | ventanas activas" if args.mostrar_ventanas else ""
            print(f"Coordinación :8767 | Visión :8766 | {modo_vision}{modo_ventanas}. Inicia Unity.")
            ventanas = (
                asyncio.create_task(server.mostrar_ventanas())
                if args.mostrar_ventanas else None
            )
            try:
                await server.tick()
            finally:
                if ventanas is not None:
                    ventanas.cancel()
                    await asyncio.gather(ventanas, return_exceptions=True)
                    import cv2
                    cv2.destroyAllWindows()
                server.save_metrics()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--drones", type=int, default=3)
    parser.add_argument("--color", choices=list(COLORS) + list(COLORS.values()), default="naranja")
    parser.add_argument(
        "--modelo",
        type=Path,
        default=REPO_MODEL if REPO_MODEL.exists() else LOCAL_MODEL,
        help="Archivo .pt de PyTorch o directorio con modelo OpenVINO IR",
    )
    parser.add_argument("--preparar-modelo", action="store_true", help="Descargar YOLO11n y exportar a OpenVINO")
    parser.add_argument("--sin-vision", action="store_true", help="Iniciar sin YOLO/OpenVINO para probar navegación y obstáculos")
    parser.add_argument("--mostrar-ventanas", action="store_true", help="Mostrar las cámaras recibidas y el mapa de cobertura")
    args = parser.parse_args()
    if args.preparar_modelo:
        prepare_model()
        return
    if not 3 <= args.drones <= 12:
        parser.error("--drones debe estar entre 3 y 12")
    try:
        check_port_available("localhost", 8767, "coordinacion.py")
        check_port_available("localhost", 8766, "coordinacion.py")
    except PortConflictError as error:
        parser.error(str(error))
    pytorch_weights = args.modelo.is_file() and args.modelo.suffix.lower() == ".pt"
    openvino_ir = (
        args.modelo.is_dir()
        and list(args.modelo.glob("*.xml"))
        and list(args.modelo.glob("*.bin"))
    )
    if not args.sin_vision and not pytorch_weights and not openvino_ir:
        parser.error(
            "El modelo debe ser un archivo .pt o un directorio OpenVINO con .xml y .bin."
        )
    args.color = COLORS.get(args.color, args.color)
    try:
        asyncio.run(serve(args))
    except KeyboardInterrupt:
        pass
    except PortConflictError as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
