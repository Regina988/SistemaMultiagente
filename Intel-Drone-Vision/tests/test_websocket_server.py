import asyncio
import json

import cv2
import numpy as np
import websockets

from app.core.config import MAX_IMAGE_SIZE
from app.vision.unity_protocol import decode_unity_frame
from websocket_server import create_handler


class FakeDetector:
    def detect(self, frame):
        return [{
            "class": "person",
            "class_id": 1,
            "confidence": 0.91,
            "bounding_box": {"x1": 1.0, "y1": 2.0, "x2": 10.0, "y2": 20.0},
        }]


def encoded_frame(drone_id=7):
    ok, image = cv2.imencode(".jpg", np.zeros((24, 32, 3), dtype=np.uint8))
    assert ok
    return bytes([drone_id]) + image.tobytes()


def test_decode_unity_frame_rejects_invalid_and_oversized_payloads():
    for payload in (b"", b"\x01", b"\x01bad", bytes([1]) + bytes(MAX_IMAGE_SIZE + 1)):
        try:
            decode_unity_frame(payload)
        except ValueError:
            pass
        else:
            raise AssertionError("invalid frame was accepted")


def test_websocket_returns_compatible_summary_and_full_detections():
    async def scenario():
        server = await websockets.serve(create_handler(FakeDetector()), "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        try:
            async with websockets.connect(f"ws://127.0.0.1:{port}") as client:
                await client.send(encoded_frame(7))
                response = json.loads(await asyncio.wait_for(client.recv(), timeout=5))
                assert response["id_dron"] == 7
                assert response["detectado"] is True
                assert response["clase"] == "persona"
                assert response["confianza"] == 0.91
                assert response["latencia_ms"] >= 0
                assert response["detecciones"][0]["bounding_box"]["x2"] == 10.0

                await client.send("not binary")
                assert json.loads(await asyncio.wait_for(client.recv(), timeout=5)) == {
                    "error": "binary_image_required"
                }

                await client.send(b"\x02not-a-jpeg")
                assert json.loads(await asyncio.wait_for(client.recv(), timeout=5)) == {
                    "error": "invalid_image"
                }
        finally:
            server.close()
            await server.wait_closed()

    asyncio.run(scenario())


def test_websocket_handles_multiple_drone_connections():
    async def scenario():
        server = await websockets.serve(create_handler(FakeDetector()), "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        try:
            async def send_frame(drone_id):
                async with websockets.connect(f"ws://127.0.0.1:{port}") as client:
                    await client.send(encoded_frame(drone_id))
                    return json.loads(await asyncio.wait_for(client.recv(), timeout=5))

            responses = await asyncio.gather(send_frame(1), send_frame(2))
            assert {response["id_dron"] for response in responses} == {1, 2}
        finally:
            server.close()
            await server.wait_closed()

    asyncio.run(scenario())
