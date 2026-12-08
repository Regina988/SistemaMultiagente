import cv2
import numpy as np

from app.core.config import MAX_IMAGE_SIZE


def decode_unity_frame(message: bytes) -> tuple[int, np.ndarray]:
    """Decode Unity's binary frame: one drone ID byte followed by JPG bytes."""
    if not isinstance(message, bytes):
        raise ValueError("Unity frame must be a binary WebSocket message.")
    if len(message) < 2:
        raise ValueError("Unity frame is missing its drone ID or image bytes.")
    if len(message) > MAX_IMAGE_SIZE + 1:
        raise ValueError("Unity image exceeds the 10 MB limit.")

    frame = cv2.imdecode(
        np.frombuffer(message[1:], dtype=np.uint8),
        cv2.IMREAD_COLOR,
    )
    if frame is None:
        raise ValueError("Unity frame does not contain a valid image.")
    return message[0], frame
