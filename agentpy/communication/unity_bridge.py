"""Decoder for the typed visibility messages sent by Unity cameras."""

from __future__ import annotations

import struct
from dataclasses import dataclass

from evaluation.coverage import MASK_BYTES


VISIBILITY_MAGIC = b"VIS1"
LEGACY_VISIBILITY_HEADER_BYTES = 17
DIRECTION_VISIBILITY_HEADER_BYTES = 25
VISIBILITY_HEADER_BYTES = 49
CAMERA_ORIGIN_VISIBILITY_HEADER_BYTES = 57


@dataclass(frozen=True)
class CameraObservation:
    camera_id: int
    position: tuple[float, float, float]
    packed_mask: bytes
    camera_forward_xz: tuple[float, float] | None = None
    view_footprint_xz: tuple[tuple[float, float], tuple[float, float], tuple[float, float]] | None = None
    camera_position_xz: tuple[float, float] | None = None


def decode_visibility_message(message: bytes) -> CameraObservation:
    if message.startswith(VISIBILITY_MAGIC):
        camera_position_xz = None
        if len(message) == CAMERA_ORIGIN_VISIBILITY_HEADER_BYTES + MASK_BYTES:
            header_bytes = CAMERA_ORIGIN_VISIBILITY_HEADER_BYTES
            camera_forward_xz = struct.unpack_from("<ff", message, 17)
            camera_position_xz = struct.unpack_from("<ff", message, 25)
            footprint_values = struct.unpack_from("<ffffff", message, 33)
            view_footprint_xz = (
                (float(footprint_values[0]), float(footprint_values[1])),
                (float(footprint_values[2]), float(footprint_values[3])),
                (float(footprint_values[4]), float(footprint_values[5])),
            )
        elif len(message) == VISIBILITY_HEADER_BYTES + MASK_BYTES:
            header_bytes = VISIBILITY_HEADER_BYTES
            camera_forward_xz = struct.unpack_from("<ff", message, 17)
            footprint_values = struct.unpack_from("<ffffff", message, 25)
            view_footprint_xz = (
                (float(footprint_values[0]), float(footprint_values[1])),
                (float(footprint_values[2]), float(footprint_values[3])),
                (float(footprint_values[4]), float(footprint_values[5])),
            )
        elif len(message) == DIRECTION_VISIBILITY_HEADER_BYTES + MASK_BYTES:
            header_bytes = DIRECTION_VISIBILITY_HEADER_BYTES
            camera_forward_xz = struct.unpack_from("<ff", message, 17)
            view_footprint_xz = None
        elif len(message) == LEGACY_VISIBILITY_HEADER_BYTES + MASK_BYTES:
            header_bytes = LEGACY_VISIBILITY_HEADER_BYTES
            camera_forward_xz = None
            view_footprint_xz = None
        else:
            raise ValueError(
                "VIS1 message must contain a 17-byte legacy header, a 25-byte "
                "direction header, a 49-byte camera-view header, or a 57-byte "
                f"camera-origin header; received {len(message)} bytes"
            )
        packed_mask = message[header_bytes:]
    else:
        raise ValueError("Visibility message must start with VIS1")

    camera_id = message[4]
    position = struct.unpack_from("<fff", message, 5)
    if camera_id == 0:
        raise ValueError("Camera id 0 is reserved")
    return CameraObservation(
        camera_id=camera_id,
        position=(float(position[0]), float(position[1]), float(position[2])),
        packed_mask=packed_mask,
        camera_forward_xz=(
            (float(camera_forward_xz[0]), float(camera_forward_xz[1]))
            if camera_forward_xz is not None
            else None
        ),
        view_footprint_xz=view_footprint_xz,
        camera_position_xz=(
            (float(camera_position_xz[0]), float(camera_position_xz[1]))
            if camera_position_xz is not None
            else None
        ),
    )
