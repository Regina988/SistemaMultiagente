import argparse
import asyncio
import json
import logging
import time

import websockets

from app.core.config import MAX_IMAGE_SIZE, get_model_path
from app.vision.detector import PersonDetector
from app.vision.unity_protocol import decode_unity_frame


LOGGER = logging.getLogger("intel_drone_vision.websocket")


class UnityVisionHandler:
    def __init__(self, detector):
        self.detector = detector
        self.inference_lock = asyncio.Lock()

    async def __call__(self, websocket):
        async for message in websocket:
            if not isinstance(message, bytes):
                await websocket.send(json.dumps({"error": "binary_image_required"}))
                continue

            started = time.perf_counter()
            try:
                drone_id, frame = decode_unity_frame(message)
            except ValueError:
                await websocket.send(json.dumps({"error": "invalid_image"}))
                continue

            try:
                async with self.inference_lock:
                    detections = await asyncio.to_thread(self.detector.detect, frame)
            except Exception:
                LOGGER.exception("OpenVINO inference failed for drone %s", drone_id)
                await websocket.send(
                    json.dumps({"id_dron": drone_id, "error": "inference_failed"})
                )
                continue

            best_detection = max(
                detections,
                key=lambda detection: detection["confidence"],
                default=None,
            )
            response = {
                "id_dron": drone_id,
                "detectado": bool(detections),
                "clase": "persona" if detections else "ninguna",
                "confianza": best_detection["confidence"] if best_detection else 0.0,
                "latencia_ms": round((time.perf_counter() - started) * 1000, 2),
                "detecciones": detections,
            }
            await websocket.send(json.dumps(response))


def create_handler(detector):
    return UnityVisionHandler(detector)


async def run_server(host: str, port: int):
    model_path = get_model_path()
    detector = PersonDetector(str(model_path))
    handler = create_handler(detector)

    async with websockets.serve(
        handler,
        host,
        port,
        max_size=MAX_IMAGE_SIZE + 1,
    ):
        print(f"OpenVINO vision WebSocket listening on ws://{host}:{port}")
        print(f"Model: {model_path}")
        await asyncio.Future()


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Serve OpenVINO detections to Unity over WebSocket.")
    parser.add_argument("--host", default="localhost")
    parser.add_argument("--port", type=int, default=8766)
    return parser.parse_args(argv)


def main(argv=None):
    logging.basicConfig(level=logging.INFO)
    args = parse_args(argv)
    asyncio.run(run_server(args.host, args.port))


if __name__ == "__main__":
    main()
