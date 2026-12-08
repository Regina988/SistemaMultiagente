
import numpy as np
import cv2
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.routes import router
from app.vision.target_matcher import TargetMatcher


def test_empty_crop():

    matcher = TargetMatcher()

    empty_image = np.zeros(
        (0, 0, 3),
        dtype=np.uint8
    )

    color, score = matcher.detect_color(
        empty_image
    )

    assert color == "unknown"
    assert score == 0.0


def test_color_detection():

    matcher = TargetMatcher()

    # Create an artificial orange image.
    image = np.zeros(
        (100, 100, 3),
        dtype=np.uint8
    )

    image[:] = (0, 140, 255)

    color, score = matcher.detect_color(
        image
    )

    assert color == "orange"
    assert score > 0


def test_target_matching():

    matcher = TargetMatcher()

    image = np.zeros(
        (200, 200, 3),
        dtype=np.uint8
    )

    image[:] = (0, 140, 255)

    detections = [
        {
            "class": "person",
            "class_id": 0,
            "confidence": 0.95,
            "bounding_box": {
                "x1": 0,
                "y1": 0,
                "x2": 200,
                "y2": 200
            }
        }
    ]

    results = matcher.match(
        image,
        detections,
        "Person wearing an orange jacket"
    )

    assert len(results) == 1
    assert results[0]["target_match"]["color_match"]


def test_detection_endpoint_keeps_its_response_shape():
    class FakeDetector:
        def detect(self, frame):
            return [{
                "class": "person",
                "class_id": 0,
                "confidence": 0.95,
                "bounding_box": {"x1": 1, "y1": 2, "x2": 30, "y2": 40},
            }]

    app = FastAPI()
    app.state.detector = FakeDetector()
    app.include_router(router)
    image = np.zeros((24, 32, 3), dtype=np.uint8)
    success, encoded = cv2.imencode(".jpg", image)
    assert success

    response = TestClient(app).post(
        "/v1/detections",
        data={
            "drone_id": "MAV_1",
            "drone_x": "1",
            "drone_y": "2",
            "drone_z": "3",
        },
        files={"image": ("frame.jpg", encoded.tobytes(), "image/jpeg")},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["drone_id"] == "MAV_1"
    assert body["image_dimensions"] == {"width": 32, "height": 24}
    assert body["detection_count"] == 1
    assert body["detections"][0]["class"] == "person"
    assert "class_name" not in body["detections"][0]
    assert "attributes" not in body["detections"][0]
