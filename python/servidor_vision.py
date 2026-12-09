"""Vision receiver and AgentPy coverage monitor for Unity camera frames.

Run from ``python/`` with ``python servidor_vision.py``. Unity sends each RGB
frame in the existing format and follows it with a VIS1 ground-visibility packet.
"""

from __future__ import annotations



import asyncio
import json
import sys
import time
from pathlib import Path

import cv2
import numpy as np
import websockets
from port_utils import PortConflictError, serve_with_port_diagnostic


PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))


from swarm_agents.evaluation.coverage import (  # noqa: E402
    AREA_MAX_M,
    AREA_MIN_M,
    CELLS_PER_AXIS,
    SAMPLE_COUNT,
)
from swarm_agents.communication.unity_bridge import (  # noqa: E402
    VISIBILITY_MAGIC,
    decode_visibility_message,
)
from swarm_agents.model import DroneModel  # noqa: E402


PUERTO = 8766
NUM_DRONES = 3
PASO_SIMULACION_S = 0.25
MAPA_PIXELES = 600
COLORES_DRONES = ((255, 255, 255), (0, 255, 255), (255, 80, 255))
COLOR_FONDO_MAPA = (45, 72, 48)
PUERTO_ENJAMBRE = 8767
INTERVALO_PUBLICACION_S = 0.1
ultimos_frames: dict[int, np.ndarray] = {}
posiciones_drones: dict[int, tuple[float, float, float]] = {}
encuadres_camaras: dict[
    int, tuple[tuple[float, float], tuple[float, float], tuple[float, float]]
] = {}
origenes_camaras_xz: dict[int, tuple[float, float]] = {}
evaluador: DroneModel | None = None
primera_mascara_recibida: asyncio.Event | None = None
inicio_metricas = time.perf_counter()
frames_recibidos = 0
mascaras_recibidas = 0
latencia_total_ms = 0.0


async def recibir_imagenes(websocket):
    global frames_recibidos, mascaras_recibidas, latencia_total_ms
    print("Cámara de Unity conectada al nodo de visión.")
    try:
        async for mensaje in websocket:
            if not isinstance(mensaje, bytes):
                continue

            if mensaje.startswith(VISIBILITY_MAGIC):
                try:
                    observation = decode_visibility_message(mensaje)
                    if evaluador is None:
                        continue
                    if not evaluador._live_started:
                        evaluador.start_live()
                    evaluador.queue_camera_observation(
                        observation.camera_id,
                        observation.position,
                        observation.packed_mask,
                    )
                    mascaras_recibidas += 1
                    if primera_mascara_recibida is not None:
                        primera_mascara_recibida.set()
                    posiciones_drones[observation.camera_id] = observation.position
                    origenes_camaras_xz[observation.camera_id] = (
                        observation.camera_position_xz
                        if observation.camera_position_xz is not None
                        else (observation.position[0], observation.position[2])
                    )
                    if observation.view_footprint_xz is None:
                        encuadres_camaras.pop(observation.camera_id, None)
                    else:
                        encuadres_camaras[observation.camera_id] = observation.view_footprint_xz
                except (ValueError, IndexError) as error:
                    print(f"Máscara de visibilidad inválida: {error}")
                continue

            if len(mensaje) < 2:
                continue

            t_inicio = time.perf_counter()
            camera_id = mensaje[0]
            frame = cv2.imdecode(
                np.frombuffer(mensaje[1:], dtype=np.uint8), cv2.IMREAD_COLOR
            )
            if frame is None:
                continue

            latencia_ms = (time.perf_counter() - t_inicio) * 1000
            frames_recibidos += 1
            latencia_total_ms += latencia_ms
            alto, ancho = frame.shape[:2]
            ultimos_frames[camera_id] = frame

            respuesta = {
                "id_dron": camera_id,
                "detectado": False,
                "clase": "ninguna",
                "confianza": 0.0,
                "latencia_ms": round(latencia_ms, 2),
            }
            await websocket.send(json.dumps(respuesta))
    except websockets.exceptions.ConnectionClosed:
        print("Cámara de Unity desconectada.")

def coordenada_a_mapa(x: float, z: float) -> tuple[int, int] | None:
    if not (AREA_MIN_M <= x <= AREA_MAX_M and AREA_MIN_M <= z <= AREA_MAX_M):
        return None

    return coordenada_a_mapa_sin_limites(x, z)


def coordenada_a_mapa_sin_limites(x: float, z: float) -> tuple[int, int]:
    pixeles_por_metro = (MAPA_PIXELES - 1) / (AREA_MAX_M - AREA_MIN_M)
    px = round((x - AREA_MIN_M) * pixeles_por_metro)
    py = round((AREA_MAX_M - z) * pixeles_por_metro)
    return int(px), int(py)


def dibujar_linea_recortada(
    mapa: np.ndarray,
    inicio: tuple[int, int],
    fin: tuple[int, int],
    color: tuple[int, int, int],
) -> None:
    visible, punto_inicial, punto_final = cv2.clipLine(
        (0, 0, MAPA_PIXELES, MAPA_PIXELES), inicio, fin
    )
    if visible:
        cv2.line(mapa, punto_inicial, punto_final, (12, 18, 14), 4, cv2.LINE_AA)
        cv2.line(mapa, punto_inicial, punto_final, color, 1, cv2.LINE_AA)


def dibujar_drones(mapa: np.ndarray) -> None:
    for camera_id, posicion in sorted(posiciones_drones.items()):
        punto = coordenada_a_mapa(posicion[0], posicion[2])
        if punto is None:
            continue

        px, py = punto
        color = COLORES_DRONES[(camera_id - 1) % len(COLORES_DRONES)]
        origen_xz = origenes_camaras_xz.get(
            camera_id, (posicion[0], posicion[2])
        )
        origen = coordenada_a_mapa_sin_limites(*origen_xz)
        encuadre = encuadres_camaras.get(camera_id)
        if encuadre is not None:
            borde_izquierdo, _, borde_derecho = encuadre
            punto_izquierdo = coordenada_a_mapa_sin_limites(*borde_izquierdo)
            punto_derecho = coordenada_a_mapa_sin_limites(*borde_derecho)
            for destino in (punto_izquierdo, punto_derecho):
                dibujar_linea_recortada(mapa, origen, destino, color)

        cv2.circle(mapa, (px, py), 10, (12, 18, 14), -1, cv2.LINE_AA)
        cv2.circle(mapa, (px, py), 8, (245, 248, 242), 1, cv2.LINE_AA)
        cv2.circle(mapa, (px, py), 5, color, -1, cv2.LINE_AA)
        etiqueta = f"D{camera_id}"
        cv2.putText(mapa, etiqueta, (px + 9, py - 8), cv2.FONT_HERSHEY_SIMPLEX,
                    0.42, (8, 12, 10), 3, cv2.LINE_AA)
        cv2.putText(mapa, etiqueta, (px + 9, py - 8), cv2.FONT_HERSHEY_SIMPLEX,
                    0.42, color, 1, cv2.LINE_AA)


def imagen_cobertura():
    if evaluador is None or not hasattr(evaluador, "coverage"):
        fracciones = np.zeros((CELLS_PER_AXIS, CELLS_PER_AXIS), dtype=np.float32)
        porcentaje = 0.0
        muestras_cubiertas = 0
    else:
        fracciones = evaluador.coverage.cell_fractions
        porcentaje = evaluador.coverage_pct
        muestras_cubiertas = evaluador.coverage.observed_samples

    # +Z queda arriba. Cada celda conserva sus límites y su fracción medida.
    intensidad = cv2.resize(
        np.flipud(fracciones),
        (MAPA_PIXELES, MAPA_PIXELES),
        interpolation=cv2.INTER_NEAREST,
    )
    calor = cv2.applyColorMap(
        np.uint8(np.clip(intensidad * 255.0, 0, 255)), cv2.COLORMAP_TURBO
    )

    mapa = np.full(
        (MAPA_PIXELES, MAPA_PIXELES, 3), COLOR_FONDO_MAPA, dtype=np.uint8
    ).astype(np.float32)
    alpha = np.clip(0.08 + intensidad * 0.40, 0.0, 0.50)
    alpha[intensidad < 0.008] = 0.0
    mapa = mapa * (1.0 - alpha[:, :, None]) + calor.astype(np.float32) * alpha[:, :, None]
    mapa = np.uint8(np.clip(mapa, 0, 255))

    # Retícula tenue cada 50 m para orientar la lectura sin tapar el terreno.
    reticula = mapa.copy()
    for posicion in range(0, MAPA_PIXELES + 1, MAPA_PIXELES // 4):
        cv2.line(reticula, (posicion, 0), (posicion, MAPA_PIXELES - 1), (202, 214, 196), 1)
        cv2.line(reticula, (0, posicion), (MAPA_PIXELES - 1, posicion), (202, 214, 196), 1)
    mapa = cv2.addWeighted(mapa, 0.90, reticula, 0.10, 0)
    dibujar_drones(mapa)

    lienzo = np.full((690, 860, 3), (20, 29, 23), dtype=np.uint8)
    lienzo[42 : 42 + MAPA_PIXELES, 20 : 20 + MAPA_PIXELES] = mapa
    cv2.rectangle(
        lienzo,
        (19, 41),
        (20 + MAPA_PIXELES, 42 + MAPA_PIXELES),
        (188, 205, 186),
        1,
    )
    cv2.line(lienzo, (638, 48), (638, 642), (62, 78, 65), 1, cv2.LINE_AA)

    # Panel lateral: cobertura total, escala por celda e identificadores de drones.
    cv2.rectangle(lienzo, (648, 48), (847, 171), (29, 43, 34), -1)
    cv2.rectangle(lienzo, (648, 48), (847, 171), (61, 79, 64), 1)
    cv2.putText(
        lienzo,
        "COBERTURA TOTAL",
        (660, 70),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.40,
        (199, 216, 201),
        1,
        cv2.LINE_AA,
    )
    cv2.putText(
        lienzo,
        f"{porcentaje:.1f}%",
        (658, 116),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.92,
        (241, 246, 236),
        2,
        cv2.LINE_AA,
    )
    cv2.putText(
        lienzo,
        f"{muestras_cubiertas:,} / {SAMPLE_COUNT:,} muestras".replace(",", " "),
        (660, 147),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.34,
        (190, 205, 190),
        1,
        cv2.LINE_AA,
    )
    cv2.line(lienzo, (648, 183), (847, 183), (61, 79, 64), 1, cv2.LINE_AA)
    cv2.putText(
        lienzo,
        "COBERTURA POR CELDA",
        (648, 205),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.37,
        (205, 218, 202),
        1,
        cv2.LINE_AA,
    )
    barra = np.linspace(255, 0, 185, dtype=np.uint8).reshape(185, 1)
    barra = cv2.applyColorMap(barra, cv2.COLORMAP_TURBO)
    barra = cv2.resize(barra, (18, 185), interpolation=cv2.INTER_NEAREST)
    lienzo[216:401, 658:676] = barra
    cv2.putText(lienzo, "100%", (684, 228), cv2.FONT_HERSHEY_SIMPLEX, 0.36,
                (225, 235, 222), 1, cv2.LINE_AA)
    cv2.putText(lienzo, "50%", (684, 306), cv2.FONT_HERSHEY_SIMPLEX, 0.36,
                (225, 235, 222), 1, cv2.LINE_AA)
    cv2.putText(lienzo, "0%", (684, 400), cv2.FONT_HERSHEY_SIMPLEX, 0.36,
                (225, 235, 222), 1, cv2.LINE_AA)
    cv2.line(lienzo, (648, 418), (847, 418), (61, 79, 64), 1, cv2.LINE_AA)
    cv2.putText(lienzo, "DRONES", (648, 440), cv2.FONT_HERSHEY_SIMPLEX, 0.38,
                (205, 218, 202), 1, cv2.LINE_AA)
    for indice, camera_id in enumerate(range(1, NUM_DRONES + 1)):
        y = 466 + indice * 23
        color = COLORES_DRONES[(camera_id - 1) % len(COLORES_DRONES)]
        cv2.circle(lienzo, (657, y - 4), 5, (12, 18, 14), -1, cv2.LINE_AA)
        cv2.circle(lienzo, (657, y - 4), 3, color, -1, cv2.LINE_AA)
        cv2.putText(lienzo, f"D{camera_id}", (670, y), cv2.FONT_HERSHEY_SIMPLEX, 0.36,
                    color, 1, cv2.LINE_AA)

    cv2.line(lienzo, (648, 535), (847, 535), (61, 79, 64), 1, cv2.LINE_AA)
    cv2.line(lienzo, (650, 562), (669, 562), (12, 18, 14), 4, cv2.LINE_AA)
    cv2.line(lienzo, (650, 562), (669, 562), (238, 245, 236), 1, cv2.LINE_AA)
    cv2.putText(lienzo, "Límites laterales", (679, 567), cv2.FONT_HERSHEY_SIMPLEX, 0.32,
                (218, 230, 216), 1, cv2.LINE_AA)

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


async def mostrar_ventanas():
    while True:
        for camera_id, frame in list(ultimos_frames.items()):
            vista = frame.copy()
            alto, ancho = vista.shape[:2]
            cv2.putText(
                vista,
                f"Dron {camera_id} | {ancho}x{alto}",
                (15, 35),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.75,
                (0, 255, 0),
                2,
                cv2.LINE_AA,
            )
            cv2.imshow(f"Dron {camera_id}", vista)

        cv2.imshow("Mapa de calor", imagen_cobertura())
        cv2.waitKey(1)
        await asyncio.sleep(0.03)


async def registrar_pasos():
    if primera_mascara_recibida is None:
        return
    await primera_mascara_recibida.wait()
    while True:
        await asyncio.sleep(PASO_SIMULACION_S)
        if evaluador is None or not evaluador._live_started or not evaluador.running:
            continue

        evaluador.sim_step()
        print(
            f"[AgentPy t={evaluador.t}] cobertura={evaluador.coverage_pct:.2f}% "
            f"distancia={evaluador.distance_total_m:.2f} m "
            f"tiempo={evaluador.elapsed_sim_s:.1f} s"
        )

async def publicar_estado_enjambre(websocket):
    print("Unity conectado al enjambre.")
    loop = asyncio.get_running_loop()
    siguiente_publicacion = loop.time()
    primer_estado = True
    mapa_obstaculos_reportado = False
    try:
        while True:
            ahora = loop.time()
            if ahora >= siguiente_publicacion:
                if evaluador is not None:
                    estado = evaluador.get_swarm_state()
                    elapsed_s = max(time.perf_counter() - inicio_metricas, 0.001)
                    estado["vision"] = {
                        "frames": frames_recibidos,
                        "visibility_frames": mascaras_recibidas,
                        "datos_disponibles": frames_recibidos > 0 or mascaras_recibidas > 0,
                        "fps": round(frames_recibidos / elapsed_s, 2),
                        "latencia_media_ms": round(
                            latencia_total_ms / max(frames_recibidos, 1), 2
                        ),
                        "coverage_pct": float(evaluador.coverage_pct),
                        "covered_samples": evaluador.coverage.observed_samples,
                        "por_dron": [
                            {
                                "id": f"MAV_{camera_id}",
                                "dato_disponible": False,
                                "detectado": False,
                                "confianza": 0.0,
                            }
                            for camera_id in range(1, NUM_DRONES + 1)
                        ],
                    }
                    await websocket.send(json.dumps(estado))
                    if primer_estado:
                        print(
                            "Estado inicial enviado a Unity: "
                            f"{len(estado['drones'])} drones."
                        )
                        primer_estado = False
                siguiente_publicacion = loop.time() + INTERVALO_PUBLICACION_S

            espera = max(siguiente_publicacion - loop.time(), 0.0)
            try:
                mensaje = await asyncio.wait_for(websocket.recv(), timeout=espera)
                if isinstance(mensaje, str):
                    try:
                        payload = json.loads(mensaje)
                    except json.JSONDecodeError:
                        continue
                    if (
                        not mapa_obstaculos_reportado
                        and isinstance(payload, dict)
                        and payload.get("tipo") == "mapa_obstaculos"
                    ):
                        obstaculos = payload.get("obstaculos")
                        cantidad = len(obstaculos) if isinstance(obstaculos, list) else 0
                        print(
                            "Mapa de obstáculos recibido en el canal de enjambre "
                            f"({cantidad} elementos)."
                        )
                        mapa_obstaculos_reportado = True
            except asyncio.TimeoutError:
                pass
    except websockets.exceptions.ConnectionClosed:
        print("Unity desconectado del enjambre.")

def guardar_resultados():
    if evaluador is None or not evaluador._live_started:
        return

    output = evaluador.finish_live()
    if output is None or "variables" not in output:
        return

    results_dir = PROJECT_ROOT / "agentpy" / "results"
    results_dir.mkdir(parents=True, exist_ok=True)
    model_df = output["variables"].get(evaluador.type)
    if model_df is not None:
        model_df.to_csv(results_dir / "coverage_metrics.csv")
    drone_df = output["variables"].get("DroneAgent")
    if drone_df is not None:
        drone_df.to_csv(results_dir / "drone_metrics.csv")
    print(f"Resultados AgentPy guardados en {results_dir}")



async def main():
    global evaluador, primera_mascara_recibida
    global inicio_metricas, frames_recibidos, mascaras_recibidas
    global latencia_total_ms
    inicio_metricas = time.perf_counter()
    frames_recibidos = 0
    mascaras_recibidas = 0
    latencia_total_ms = 0.0
    evaluador = DroneModel(
        {
            "initial_positions": [
                (0.0, 30.0, 0.0),
                (-25.0, 30.0, 0.0),
                (25.0, 30.0, 0.0),
            ],
            "step_duration_s": PASO_SIMULACION_S,
        }
    )
    primera_mascara_recibida = asyncio.Event()
    evaluador.start_live()
    async with (
        serve_with_port_diagnostic(
            recibir_imagenes,
            "localhost",
            PUERTO,
            "servidor_vision.py",
            max_size=None,
        ),
        serve_with_port_diagnostic(
            publicar_estado_enjambre,
            "localhost",
            PUERTO_ENJAMBRE,
            "servidor_vision.py",
            max_size=None,
        ),
    ):
        print(f"Servidor de visión activo en ws://localhost:{PUERTO}")
        print(f"Servidor de enjambre activo en ws://localhost:{PUERTO_ENJAMBRE}")
        print("Se abrirán las vistas de cámara y el mapa de cobertura acumulada.")
        tasks = [
            asyncio.create_task(mostrar_ventanas()),
            asyncio.create_task(registrar_pasos()),
        ]
        try:
            await asyncio.gather(*tasks)
        finally:
            for task in tasks:
                task.cancel()
            guardar_resultados()
            cv2.destroyAllWindows()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except PortConflictError as error:
        print(error)
