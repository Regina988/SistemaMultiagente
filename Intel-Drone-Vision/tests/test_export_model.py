from pathlib import Path

import pytest

import export_model


class FakeYOLO:
    fail_on_precision = None
    calls = []

    def __init__(self, weights):
        self.weights = Path(weights)

    def export(self, **kwargs):
        precision = "int8" if kwargs["int8"] else "fp16" if kwargs["half"] else "fp32"
        type(self).calls.append(precision)
        if precision == type(self).fail_on_precision:
            raise RuntimeError("fake export failure")
        suffix = "_int8_openvino_model" if precision == "int8" else "_openvino_model"
        output = self.weights.with_name(f"{self.weights.stem}{suffix}")
        output.mkdir()
        (output / "weights.xml").write_text(precision, encoding="utf-8")
        return str(output)


@pytest.fixture(autouse=True)
def reset_fake_yolo(monkeypatch):
    FakeYOLO.calls = []
    FakeYOLO.fail_on_precision = None
    monkeypatch.setattr(export_model, "YOLO", FakeYOLO)


def test_all_precisions_publish_to_distinct_directories(tmp_path: Path):
    weights = tmp_path / "best.pt"
    weights.write_bytes(b"weights")
    output = tmp_path / "models"

    result = export_model.export_model_variants(
        weights, ("fp32", "fp16", "int8"), None, 640, output
    )

    assert set(result) == {"fp32", "fp16", "int8"}
    assert {path.name for path in result.values()} == {
        "person_fp32", "person_fp16", "person_int8"
    }
    assert [(path / "weights.xml").read_text(encoding="utf-8") for path in result.values()] == [
        "fp32", "fp16", "int8"
    ]


def test_existing_exports_require_explicit_overwrite(tmp_path: Path):
    weights = tmp_path / "best.pt"
    weights.write_bytes(b"weights")
    output = tmp_path / "models"
    old = output / "person_fp32"
    old.mkdir(parents=True)
    (old / "weights.xml").write_text("old", encoding="utf-8")

    with pytest.raises(FileExistsError, match="Pass --overwrite"):
        export_model.export_model_variants(weights, ("fp32",), None, 640, output)
    assert FakeYOLO.calls == []

    export_model.export_model_variants(weights, ("fp32",), None, 640, output, overwrite=True)
    assert (old / "weights.xml").read_text(encoding="utf-8") == "fp32"


def test_failed_export_preserves_existing_outputs(tmp_path: Path):
    weights = tmp_path / "best.pt"
    weights.write_bytes(b"weights")
    output = tmp_path / "models"
    old = output / "person_fp32"
    old.mkdir(parents=True)
    (old / "weights.xml").write_text("old", encoding="utf-8")
    FakeYOLO.fail_on_precision = "fp16"

    with pytest.raises(RuntimeError, match="fake export failure"):
        export_model.export_model_variants(
            weights, ("fp32", "fp16"), None, 640, output, overwrite=True
        )

    assert (old / "weights.xml").read_text(encoding="utf-8") == "old"
    assert not (output / "person_fp16").exists()
