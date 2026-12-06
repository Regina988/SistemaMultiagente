import cv2
import numpy as np

from collect_unity import save_unity_frame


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