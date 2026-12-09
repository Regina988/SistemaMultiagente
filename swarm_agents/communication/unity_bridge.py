
import struct
from dataclasses import dataclass

VISIBILITY_MAGIC = b"VIS1"
HEADER_SIZE = 57
MASK_SIZE = 5000
MESSAGE_SIZE = HEADER_SIZE + MASK_SIZE

@dataclass
class VisibilityObservation:
    camera_id: int
    position: tuple
    heading_xz: tuple
    camera_position_xz: tuple
    view_footprint_xz: tuple
    packed_mask: bytes

def decode_visibility_message(message):
    if not isinstance(message, bytes):
        raise TypeError("Visibility message must be bytes")

    if len(message) != MESSAGE_SIZE:
        raise ValueError(f"Invalid VIS1 message size: {len(message)}")

    if message[:4] != VISIBILITY_MAGIC:
        raise ValueError("Invalid VIS1 message header")
    camera_id = message[4]
    values = struct.unpack_from("<13f", message, 5)
    position = values[0:3]
    heading_xz = values[3:5]
    camera_position_xz = values[5:7]
    left = values[7:9]
    center = values[9:11]
    right = values[11:13]
    view_footprint_xz = (left, center, right)
    packed_mask = message[HEADER_SIZE:]
    return VisibilityObservation(
        camera_id=camera_id,
        position=position,
        heading_xz=heading_xz,
        camera_position_xz=camera_position_xz,
        view_footprint_xz=view_footprint_xz,
        packed_mask=packed_mask,
    )
