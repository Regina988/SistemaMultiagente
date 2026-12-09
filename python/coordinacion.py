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

ROOT = Path(__file__).resolve().parents[1]
VISION = ROOT / "Intel-Drone-Vision"
SWARM_ROOT = ROOT / "swarm_agents"
BRIDGE_ROOT = ROOT / "agentpy"
sys.path.insert(0, str(BRIDGE_ROOT))
sys.path.insert(0, str(SWARM_ROOT))
sys.path.insert(0, str(VISION))

from communication.unity_bridge import (  # noqa: E402
    VISIBILITY_MAGIC,
    decode_visibility_message,
)
from evaluation.coverage import (  # noqa: E402
    CoverageGrid,
    SAMPLE_SPACING_M,
    unpack_visibility_mask,
)
from evaluation.metrics import MetricsTracker  # noqa: E402

# Los pesos descargados son locales; .venv ya está excluida de Git.
LOCAL_MODEL = ROOT / ".venv/models/yolo11n_openvino_model"
REPO_MODEL = VISION / "models/yolo11n_openvino_model"
COLORS = {"naranja": "orange", "rojo": "red", "azul": "blue",
          "verde": "green", "amarillo": "yellow", "negro": "black", "blanco": "white"}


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
        self.next_candidate = 1
        self.first_found = None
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
                drone.route.extend(np.array([x, 30., z]) for x in xs)
            drone.position = drone.route[0].copy()
            drone.waypoint = 1
            self.by_id[drone.drone_id] = drone

    def assign(self, drone, candidate_id):
        drone.candidate = candidate_id
        drone.state = "duda"

    def observe(self, drone_id, observations, captured):
        """Recibe candidatos con x/z, confianza y coincidencia de ropa.

        captured es el reloj monotónico del servidor al recibir la pose del frame.
        Un frame repetido, viejo o sin coincidencia nunca aporta un voto.
        """
        now = self.clock()
        drone = self.by_id[drone_id]
        if captured <= drone.last_frame or not 0 <= now - captured <= self.vote_ttl:
            return
        drone.last_frame = captured
        self.expire(now)
        valid = [o for o in observations if o.get("match") and
                 all(math.isfinite(o[k]) for k in ("x", "z", "confidence", "color_score")) and
                 abs(o["x"]) <= 100 and abs(o["z"]) <= 100 and
                 .35 <= o["confidence"] <= 1 and .10 <= o["color_score"] <= 1]
        if drone.candidate is not None:
            candidate = self.candidates[drone.candidate]
            valid = [o for o in valid if math.dist((o["x"], o["z"]), candidate["point"]) <= self.radius]
        if not valid:
            if drone.candidate is not None:
                self.candidates[drone.candidate]["votes"].pop(drone_id, None)
            return
        observation = max(valid, key=lambda o: o["confidence"] * o["color_score"])
        point = (observation["x"], observation["z"])
        if drone.candidate is None:
            matches = [(math.dist(point, c["point"]), key) for key, c in self.candidates.items()
                       if math.dist(point, c["point"]) <= self.radius]
            if matches:
                candidate_id = min(matches)[1]
            else:
                candidate_id = self.next_candidate
                self.next_candidate += 1
                self.candidates[candidate_id] = {
                    "point": point, "created": now, "seen": now,
                    "votes": {}, "confirmed": False, "leader": drone_id,
                }
            self.assign(drone, candidate_id)
        candidate = self.candidates[drone.candidate]
        candidate["seen"] = now
        previous = candidate["votes"].get(drone_id)
        high = observation["confidence"] >= .65 and observation["color_score"] >= .20
        streak = previous[1] + 1 if previous and captured - previous[0] <= self.vote_ttl else 1
        if high:
            candidate["votes"][drone_id] = (captured, streak)
        else:
            candidate["votes"].pop(drone_id, None)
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

    def expire(self, now):
        for key, candidate in list(self.candidates.items()):
            if candidate["confirmed"]:
                continue  # Hallazgo registrado; requiere reiniciar para otra misión.
            if now - candidate["seen"] > 8 or now - candidate["created"] > self.timeout:
                for drone in self.drones:
                    if drone.candidate == key:
                        drone.candidate = None
                        drone.state = "patrullando"
                del self.candidates[key]

    def step(self):
        self.expire(self.clock())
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
            else:
                point = np.array(self.candidates[drone.candidate]["point"])
                away = drone.position[[0, 2]] - point
                length = np.linalg.norm(away)
                # A 20 m de altura y unos 16 m de distancia, la cámara inclinada
                # 50 grados del prefab puede volver a observar a la persona.
                # Si ya está cerca, conservar X/Z evita alejarse y girar la cámara.
                offset = away / length * min(16, length) if length else np.zeros(2)
                x, z = np.clip(point + offset, -95, 95)
                target = np.array([x, 20., z])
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
                            "y": float(d.position[1]), "z": float(d.position[2]), "estado": d.state}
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
        # Reutilizar el modelo y el análisis de ropa del equipo sin modificarlos.
        from app.vision.detector import PersonDetector
        from app.vision.target_matcher import TargetMatcher
        self.detector = PersonDetector(str(model_path))
        self.matcher = TargetMatcher()
        self.color = color

    def detect(self, image):
        return self.matcher.match(image, self.detector.detect(image), self.color)


class Server:
    def __init__(self, model, vision):
        self.model = model
        self.vision = vision
        self.coverage = CoverageGrid()
        self.metrics = MetricsTracker(model.dt)
        self.inference_lock = asyncio.Lock()
        self.clients = 0
        self.frames = 0
        self.visibility_frames = 0
        self.simulation_steps = 0
        self.total_latency = 0.
        self.started = time.monotonic()

    def record_visibility(self, message):
        observation = decode_visibility_message(message)
        if observation.camera_id not in self.model.by_id:
            raise ValueError(f"ID de dron desconocido en VIS1: {observation.camera_id}")

        mask = unpack_visibility_mask(observation.packed_mask)
        visible_area_m2 = self.coverage.update_visibility(
            observation.camera_id, mask
        )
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

    async def swarm(self, websocket):
        from websockets.exceptions import ConnectionClosed
        self.clients += 1
        try:
            while True:
                state = self.model.snapshot()
                state["vision"] = {"frames": self.frames,
                                   "fps": round(self.frames / max(.001, time.monotonic() - self.started), 2),
                                   "latencia_media_ms": round(self.total_latency / max(1, self.frames), 2),
                                   **self.coverage_summary()}
                await websocket.send(json.dumps(state))
                await asyncio.sleep(self.model.dt)
        except ConnectionClosed:
            pass
        finally:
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
                await websocket.send(json.dumps({
                    "id_dron": drone_id, "detectado": bool(detections),
                    "clase": "persona" if detections else "ninguna",
                    "confianza": max((d["confidence"] for d in detections), default=0),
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
    import websockets
    model = Coordination({"drones": args.drones})
    model.sim_setup()
    server = Server(model, Vision(args.modelo, args.color))
    # Calentar OpenVINO antes de recibir imágenes de Unity.
    await asyncio.to_thread(server.vision.detect, np.zeros((640, 640, 3), np.uint8))
    async with websockets.serve(server.swarm, "localhost", 8767), websockets.serve(
        server.camera, "localhost", 8766, max_size=10 * 1024 * 1024, max_queue=2
    ):
        print(f"Coordinación :8767 | Visión :8766 | Ropa: {args.color}. Inicia Unity.")
        try:
            await server.tick()
        finally:
            server.save_metrics()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--drones", type=int, default=3)
    parser.add_argument("--color", choices=list(COLORS) + list(COLORS.values()), default="naranja")
    parser.add_argument("--modelo", type=Path, default=REPO_MODEL if REPO_MODEL.exists() else LOCAL_MODEL)
    parser.add_argument("--preparar-modelo", action="store_true", help="Descargar YOLO11n y exportar a OpenVINO")
    args = parser.parse_args()
    if args.preparar_modelo:
        prepare_model()
        return
    if not 3 <= args.drones <= 12:
        parser.error("--drones debe estar entre 3 y 12")
    if not args.modelo.is_dir() or not list(args.modelo.glob("*.xml")) or not list(args.modelo.glob("*.bin")):
        parser.error("No existe el modelo OpenVINO. Ejecuta primero con --preparar-modelo.")
    args.color = COLORS.get(args.color, args.color)
    try:
        asyncio.run(serve(args))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
