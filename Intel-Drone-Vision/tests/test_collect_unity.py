import asyncio
import json

import cv2
import numpy as np
import websockets

from collect_unity import create_handler, save_unity_frame


def test_save_unity_frame_writes_decoded_jpeg(tmp_path):
    frame = np.zeros((24, 32, 3), dtype=np.uint8)
    frame[:] = (20, 120, 230)
    success, encoded = cv2.imencode(".jpg", frame)
    assert success

    saved_path = save_unity_frame(bytes([7]) + encoded.tobytes(), tmp_path)

    assert saved_path is not None
    assert saved_path.parent == tmp_path
    assert saved_path.name.startswith("drone_7_")
    decoded = cv2.imread(str(saved_path))
    assert decoded is not None
    assert decoded.shape == frame.shape


def test_save_unity_frame_rejects_invalid_payload(tmp_path):
    assert save_unity_frame(b"", tmp_path) is None
    assert save_unity_frame(bytes([1, 2, 3]), tmp_path) is None
    assert list(tmp_path.iterdir()) == []


def test_collector_websocket_saves_frame_and_acknowledges(tmp_path):
    frame = np.full((24, 32, 3), (20, 120, 230), dtype=np.uint8)
    success, encoded = cv2.imencode(".jpg", frame)
    assert success

    async def scenario():
        server = await websockets.serve(create_handler(tmp_path), "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        try:
            async with websockets.connect(f"ws://127.0.0.1:{port}") as client:
                await client.send(bytes([9]) + encoded.tobytes())
                reply = await asyncio.wait_for(client.recv(), timeout=5)
                assert json.loads(reply) == {"saved": True}
        finally:
            server.close()
            await server.wait_closed()

    asyncio.run(scenario())
    saved_files = list(tmp_path.glob("drone_9_*.jpg"))
    assert len(saved_files) == 1
    assert cv2.imread(str(saved_files[0])).shape == frame.shape
