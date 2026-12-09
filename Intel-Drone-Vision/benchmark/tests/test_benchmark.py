from pathlib import Path
import csv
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
    rows = [
        {"name": name, "status": "ok", "architecture": "YOLO11n", "class_names": {0: "person"}}
        for name in ("FP32", "FP16", "INT8")
    ]
    result = bench.model_compatibility(rows, None)
    assert result["comparable"] is False
    assert "provenance" in result["reason"]

    result = bench.model_compatibility(rows, "verified-model-sha")
    assert result["comparable"] is True
    assert result["source_model_id"] == "verified-model-sha"


def test_no_overall_winner_without_accuracy_or_complete_variants():
    rows = [{"name": "FP32", "status": "ok"}]
    result = bench.choose_winner(rows, {"comparable": False, "reason": "missing variants"}, False)
    assert result["winner"] is None
    assert result["reason"] == "missing variants"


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
        {name: tmp_path / "models" / f"person_{name.lower()}" for name in ("FP32", "FP16", "INT8")},
    )
    output_dir = tmp_path / "benchmark" / "results"
    args = bench.parse_args(["--output-dir", str(output_dir), "--max-images", "0"])

    report = bench.run_benchmark(args)

    assert report["data"]["type"] == "NONE"
    assert report["data"]["image_count"] == 0
    assert report["selection"]["winner"] is None
    assert [result["status"] for result in report["results"]] == ["missing", "missing", "missing"]
    assert (output_dir / "benchmark_results.csv").is_file()
    assert (output_dir / "benchmark_summary.json").is_file()
    assert (output_dir / "benchmark_report.txt").is_file()
    saved = json.loads((output_dir / "benchmark_summary.json").read_text(encoding="utf-8"))
    assert saved["data"]["type"] == "NONE"
    csv_rows = list(csv.DictReader((output_dir / "benchmark_results.csv").open(encoding="utf-8")))
    assert len(csv_rows) == 3
    assert all(row["status"] == "missing" for row in csv_rows)
    assert not list(output_dir.glob("*.png"))
