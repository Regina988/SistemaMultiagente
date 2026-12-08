from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

import app.vision.detector as detector_module
from app.vision.detector import PersonDetector, human_class_ids


class FakeBox:
    def __init__(self, class_id, confidence):
        self.cls = np.array([class_id])
        self.conf = np.array([confidence])
        self.xyxy = np.array([[1.2, 2.3, 10.4, 20.5]])


class FakeModel:
    names = {0: "pedestrian", 1: "people", 2: "car", 3: "person"}

    def predict(self, **kwargs):
        return [SimpleNamespace(boxes=[FakeBox(0, 0.91), FakeBox(1, 0.82), FakeBox(2, 0.99)])]


def test_human_class_ids_cover_coco_visdrone_and_single_class_models():
    assert human_class_ids({0: "pedestrian", 1: "people", 2: "car", 3: "person"}) == {0, 1, 3}
    assert human_class_ids(["person", "car"]) == {0}


def test_detector_keeps_human_classes_and_discards_other_objects(monkeypatch, tmp_path: Path):
    model_dir = tmp_path / "openvino"
    model_dir.mkdir()
    (model_dir / "weights.xml").write_text("<model />", encoding="utf-8")
    fake_model = FakeModel()
    monkeypatch.setattr(detector_module, "YOLO", lambda *args, **kwargs: fake_model)

    detector = PersonDetector(str(model_dir))
    detections = detector.detect(np.zeros((24, 32, 3), dtype=np.uint8))

    assert [item["class_id"] for item in detections] == [0, 1]
    assert all(item["class"] == "person" for item in detections)
    assert detections[0]["bounding_box"] == {"x1": 1.2, "y1": 2.3, "x2": 10.4, "y2": 20.5}


def test_detector_rejects_models_without_a_supported_person_class(monkeypatch, tmp_path: Path):
    model_dir = tmp_path / "openvino"
    model_dir.mkdir()
    (model_dir / "weights.xml").write_text("<model />", encoding="utf-8")
    monkeypatch.setattr(detector_module, "YOLO", lambda *args, **kwargs: SimpleNamespace(names={0: "car"}))

    with pytest.raises(ValueError, match="no supported human class"):
        PersonDetector(str(model_dir))
