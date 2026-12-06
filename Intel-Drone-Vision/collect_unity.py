import argparse
import asyncio
from datetime import datetime, timezone
from pathlib import Path
import uuid

import cv2
import numpy as np
import websockets


PROJECT_ROOT = Path(__file__).resolve().parent
MAX_IMAGE_BYTES = 10 * 1024 * 1024


def save_unity_frame(message: bytes, output_dir: Path) -> Path | None:
    if len(message) < 2 or len(message) > MAX_IMAGE_BYTES + 1:
        return None

    drone_id = message[0]
    encoded_image = np.frombuffer(message[1:], dtype=np.uint8)
    frame = cv2.imdecode(encoded_image, cv2.IMREAD_COLOR)
    if frame is None:
        return None

    output_dir.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S_%fZ")
    image_path = output_dir / f"drone_{drone_id}_{timestamp}_{uuid.uuid4().hex[:8]}.jpg"
    if not cv2.imwrite(str(image_path), frame):
        raise OSError(f"Could not save captured image: {image_path}")
    return image_path


async def receive_unity_frames(websocket, output_dir: Path):
    async for message in websocket:
        if not isinstance(message, bytes):
            continue

        image_path = save_unity_frame(message, output_dir)
        if image_path is None:
            await websocket.send('{"saved":false,"reason":"invalid_image"}')
            continue

        print(f"Saved {image_path}")
        await websocket.send('{"saved":true}')


async def run_server(host: str, port: int, output_dir: Path):
    async def handler(websocket):
        await receive_unity_frames(websocket, output_dir)

    async with websockets.serve(
        handler,
        host,
        port,
        max_size=MAX_IMAGE_BYTES + 1,
    ):
        print(f"Unity image collector listening on ws://{host}:{port}")
        print(f"Images are saved to: {output_dir}")
        await asyncio.Future()


def main():
    parser = argparse.ArgumentParser(
        description="Save JPG frames sent by CamaraWebSocket.cs for later annotation."
    )
    parser.add_argument("--host", default="localhost")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument(
        "--output",
        type=Path,
        default=PROJECT_ROOT / "datasets" / "unlabeled",
    )
    args = parser.parse_args()
    output_dir = args.output if args.output.is_absolute() else PROJECT_ROOT / args.output
    asyncio.run(run_server(args.host, args.port, output_dir))


if __name__ == "__main__":
    main()