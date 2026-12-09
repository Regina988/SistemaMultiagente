from pathlib import Path
import csv
import hashlib
import json

import cv2
import numpy as np
import pytest

from benchmark import benchmark as bench


def test_model_directory_requires_xml_and_matching_bin(tmp_path: Path):
    model_dir = tmp_path / "model"
    model_dir.mkdir()
    assert bench.find_model_files(model_dir)[1].startswith("No OpenVINO .xml")

    xml = model_dir / "model.xml"
    xml.write_text("<net />", encoding="utf-8")
    assert "weights file is missing" in bench.find_model_files(model_dir)[1]

    (model_dir / "model.bin").write_bytes(b"weights")
    assert bench.find_model_files(model_dir) == (xml, None)


def test_model_directory_rejects_ambiguous_xml(tmp_path: Path):
    model_dir = tmp_path / "model"
    model_dir.mkdir()
    for stem in ("one", "two"):
        (model_dir / f"{stem}.xml").write_text("<net />", encoding="utf-8")
        (model_dir / f"{stem}.bin").write_bytes(b"weights")
    assert "Ambiguous" in bench.find_model_files(model_dir)[1]


def test_storage_precision_uses_constant_storage_types():
    assert bench.infer_storage_precision({"f32": 100, "i64": 4}) == "FP32"
    assert bench.infer_storage_precision({"f16": 100, "i64": 4}) == "FP16"
    assert bench.infer_storage_precision({"i8": 100, "f32": 5}) == "INT8"
    assert bench.infer_storage_precision({}) == "unknown"


def test_detection_metrics_counts_tp_fp_fn_and_map():
    truth = [[{"class_id": 0, "box": [0, 0, 100, 100]}]]
    predictions = [[
        {"class_id": 0, "confidence": 0.9, "box": [0, 0, 100, 100]},
        {"class_id": 0, "confidence": 0.8, "box": [200, 200, 250, 250]},
    ]]
    result = bench.detection_metrics(predictions, truth)
    assert result["available"] is True
    assert result["precision"] == pytest.approx(0.5)
    assert result["recall"] == pytest.approx(1.0)
    assert result["false_positives"] == 1
    assert result["false_negatives"] == 0
    assert result["map50"] > 0.0

    high_threshold = bench.detection_metrics(predictions, truth, confidence_threshold=0.95)
    assert high_threshold["precision"] == 0.0
    assert high_threshold["recall"] == 0.0
    assert high_threshold["false_negatives"] == 1


def test_accuracy_is_unavailable_without_person_ground_truth():
    result = bench.detection_metrics([[]], [[]])
    assert result["available"] is False
    assert "no person ground-truth" in result["reason"]


def test_prediction_agreement_is_not_labeled_accuracy():
    reference = [{"class_id": 0, "confidence": 0.9, "box": [0, 0, 10, 10]}]
    candidate = [{"class_id": 0, "confidence": 0.8, "box": [0, 0, 10, 10]}]
    result = bench.compare_predictions(reference, candidate, 0.5)
    assert result["prediction_agreement"] == 1.0
    assert "not ground truth" in result["reference_model"]
    assert result["mean_absolute_confidence_difference"] == pytest.approx(0.1)


def test_comparability_requires_all_models_and_source_id():
    source_sha = "a" * 64
    rows = [
        {
            "name": name,
            "status": "ok",
            "architecture": "YOLO11n",
            "class_names": {0: "person"},
            "input_dimensions": [1, 3, 640, 640],
            "source_model_id": source_sha,
            **({"weights_sha256": source_sha} if name == "BASE" else {}),
        }
        for name in bench.MODEL_ORDER
    ]
    result = bench.model_compatibility(rows, None)
    assert result["comparable"] is True
    assert result["base_sha256"] == source_sha

    without_base = bench.model_compatibility(rows[1:], source_sha)
    assert without_base["comparable"] is False
    assert "BASE" in without_base["reason"]

    unverified = [dict(row) for row in rows]
    unverified[-1]["source_model_id"] = None
    result = bench.model_compatibility(unverified, source_sha)
    assert result["comparable"] is False
    assert "metadata" in result["reason"]

    no_dimensions = [dict(row) for row in rows]
    no_dimensions[1]["input_dimensions"] = None
    result = bench.model_compatibility(no_dimensions, source_sha)
    assert result["comparable"] is False
    assert "dimensions" in result["reason"]

    no_classes = [dict(row) for row in rows]
    no_classes[1]["class_names"] = {}
    result = bench.model_compatibility(no_classes, source_sha)
    assert result["comparable"] is False
    assert "Class" in result["reason"]


def test_no_overall_winner_without_accuracy_or_complete_variants():
    rows = [{"name": "FP32", "status": "ok"}]
    result = bench.choose_winner(rows, {"comparable": False, "reason": "missing variants"}, False)
    assert result["winner"] is None
    assert result["reason"] == "missing variants"

    compatibility = {"comparable": True}
    result = bench.choose_winner(rows, compatibility, True)
    assert result["winner"] is None
    assert "four models" in result["reason"]


def test_choose_winner_scores_all_four_valid_results():
    rows = [
        {
            "name": name,
            "status": "ok",
            "accuracy": {"available": True, "map50_95": 0.6},
            "pipeline_latency_mean_ms": index + 1.0,
            "resources": {"process_ram_avg_mb": 100.0 + index},
        }
        for index, name in enumerate(bench.MODEL_ORDER)
    ]
    result = bench.choose_winner(rows, {"comparable": True}, True)
    assert result["winner"] == "BASE"


def test_yolo_postprocess_rejects_non_finite_output():
    model = type("Model", (), {"class_names": {0: "person"}})()
    with pytest.raises(ValueError, match="NaN or infinite"):
        bench.postprocess([np.array([[np.nan, 0, 1, 1, 0.9]])], model, 0.35, 0.45, 640, 640)


def test_accuracy_labels_scale_to_model_input_dimensions(tmp_path: Path):
    dataset = tmp_path / "dataset"
    image_dir = dataset / "images" / "test"
    label_dir = dataset / "labels" / "test"
    image_dir.mkdir(parents=True)
    label_dir.mkdir(parents=True)
    image = np.zeros((100, 200, 3), dtype=np.uint8)
    assert cv2.imwrite(str(image_dir / "frame.jpg"), image)
    (label_dir / "frame.txt").write_text("0 0.5 0.5 0.5 0.4\n", encoding="utf-8")
    data_yaml = dataset / "dataset.yaml"
    data_yaml.write_text(
        "path: .\ntrain: images/train\nval: images/val\ntest: images/test\nnames:\n  0: person\n",
        encoding="utf-8",
    )

    samples, ground_truths, error = bench.load_accuracy_samples(data_yaml, "test", 640, 640)

    assert error is None
    assert len(samples) == 1
    assert ground_truths[0][0]["box"] == [160.0, 192.0, 480.0, 448.0]


def test_accuracy_resolves_adjacent_yolo_labels(tmp_path: Path):
    image = tmp_path / "frame.jpg"
    image.write_bytes(b"image placeholder")
    label = tmp_path / "frame.txt"
    label.write_text("0 0.5 0.5 0.5 0.4\n", encoding="utf-8")
    data_yaml = tmp_path / "dataset.yaml"
    data_yaml.write_text("path: .\nval: .\nnames:\n  0: person\n", encoding="utf-8")

    pairs, error = bench.split_to_images(data_yaml, "val")

    assert error is None
    assert pairs == [(image, label)]


def test_deterministic_synthetic_image_is_repeatable():
    first = bench.deterministic_synthetic_sample(64)
    second = bench.deterministic_synthetic_sample(64)
    assert first.source_type == "SYNTHETIC"
    assert np.array_equal(first.frame, second.frame)


def test_percentiles_are_defined_for_small_samples():
    assert bench.percentile([1.0, 3.0], 50) == pytest.approx(2.0)
    assert bench.percentile([], 95) is None


def test_run_without_models_or_images_writes_missing_report_without_synthetic_data(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(bench, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(
        bench,
        "MODEL_PATHS",
        {
            "BASE": tmp_path / "Model" / "best.pt",
            "FP32": tmp_path / "models" / "person_fp32",
            "FP16": tmp_path / "models" / "person_fp16",
            "INT8": tmp_path / "models" / "person_int8",
        },
    )
    output_dir = tmp_path / "benchmark" / "results"
    args = bench.parse_args(["--output-dir", str(output_dir), "--max-images", "0"])

    report = bench.run_benchmark(args)

    assert report["data"]["type"] == "NONE"
    assert report["data"]["image_count"] == 0
    assert report["selection"]["winner"] is None
    assert [result["name"] for result in report["results"]] == list(bench.MODEL_ORDER)
    assert [result["status"] for result in report["results"]] == ["missing"] * 4
    assert (output_dir / "benchmark_results.csv").is_file()
    assert (output_dir / "benchmark_summary.json").is_file()
    assert (output_dir / "benchmark_report.txt").is_file()
    saved = json.loads((output_dir / "benchmark_summary.json").read_text(encoding="utf-8"))
    assert saved["data"]["type"] == "NONE"
    csv_rows = list(csv.DictReader((output_dir / "benchmark_results.csv").open(encoding="utf-8")))
    assert len(csv_rows) == 4
    assert all(row["status"] == "missing" for row in csv_rows)
    assert not list(output_dir.glob("*.png"))


def test_load_base_model_uses_ultralytics_and_records_real_sha256(monkeypatch, tmp_path: Path):
    weights = tmp_path / "best.pt"
    checkpoint = b"x" * (1024 * 1024)
    weights.write_bytes(checkpoint)

    class FakeInnerModel:
        yaml = {"yaml_file": "yolo11.yaml", "scale": "n"}
        stride = np.array([8, 16, 32])

    class FakeYOLO:
        names = {0: "person"}
        task = "detect"
        model = FakeInnerModel()

        def to(self, device):
            self.device = device
            return self

    monkeypatch.setattr(bench, "create_ultralytics_model", lambda path: FakeYOLO())
    monkeypatch.setattr(bench, "torch_device_for_benchmark", lambda device: "cpu")

    loaded = bench.load_base_model(weights, "CPU", 640)

    assert loaded.model_path == weights
    assert loaded.device == "cpu"
    assert loaded.architecture == "YOLO11n"
    assert loaded.class_names == {0: "person"}
    assert loaded.input_shape == (1, 3, 640, 640)
    assert loaded.weight_file_sha256 == hashlib.sha256(checkpoint).hexdigest()
    assert loaded.model_size_mb == 1.0


def test_ultralytics_detections_convert_to_common_xyxy_format():
    boxes = type("Boxes", (), {
        "xyxy": np.array([[1.0, 2.0, 11.0, 12.0]]),
        "conf": np.array([0.85]),
        "cls": np.array([0.0]),
    })()
    results = [type("Result", (), {"boxes": boxes})()]

    assert bench.ultralytics_detections(results) == [
        {"class_id": 0, "confidence": 0.85, "box": [1.0, 2.0, 11.0, 12.0]}
    ]


def test_base_accuracy_uses_shared_detection_metrics(monkeypatch, tmp_path: Path):
    weights = tmp_path / "best.pt"
    weights.write_bytes(b"weights")
    loaded = bench.LoadedBaseModel(
        name="BASE", model_path=weights, model=object(), input_shape=(1, 3, 640, 640),
        input_layout="NCHW", architecture="YOLO11n", class_names={0: "person"}, metadata={}, device="cpu",
        load_ms=1.0, model_size_mb=0.1, weight_file_sha256="a" * 64,
        provenance_id="a" * 64,
    )
    prediction = [{"class_id": 0, "confidence": 0.9, "box": [0, 0, 100, 100]}]
    monkeypatch.setattr(
        bench, "timed_base_prediction", lambda *args: ({"pipeline_ms": 1.0}, prediction)
    )
    sample = bench.ImageSample("image.jpg", None, np.zeros((10, 10, 3), dtype=np.uint8), "REAL")

    result = bench.evaluate_model_accuracy(
        loaded, [sample], [ [{"class_id": 0, "box": [0, 0, 100, 100]}] ], 640, 0.35, 0.45
    )

    assert result["available"] is True
    assert result["precision"] == 1.0
    assert result["recall"] == 1.0
    assert result["map50_95"] == 1.0
