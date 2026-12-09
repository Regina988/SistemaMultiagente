from unittest.mock import patch

from app.vision.detector import PersonDetector


def test_openvino_directory_is_passed_to_ultralytics(tmp_path):
    model_dir = tmp_path / "best_openvino_model"
    model_dir.mkdir()
    model_xml = model_dir / "best.xml"
    model_xml.write_text("<net />", encoding="utf-8")
    model_xml.with_suffix(".bin").write_bytes(b"weights")

    with patch("app.vision.detector.YOLO") as yolo:
        PersonDetector(str(model_dir))

    yolo.assert_called_once_with(str(model_dir), task="detect")
