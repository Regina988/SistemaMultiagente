from pathlib import Path

import pytest

from app.core.config import PROJECT_ROOT, get_model_path, resolve_model_path


def test_model_path_is_required():
    with pytest.raises(RuntimeError, match="VISION_MODEL_PATH is required"):
        get_model_path({})


def test_relative_model_path_uses_service_root():
    assert resolve_model_path("models/person_fp32") == PROJECT_ROOT / "models" / "person_fp32"


def test_model_path_must_be_an_openvino_directory(tmp_path: Path):
    with pytest.raises(FileNotFoundError, match="OpenVINO model directory not found"):
        get_model_path({"VISION_MODEL_PATH": str(tmp_path / "missing")})

    model_dir = tmp_path / "model"
    model_dir.mkdir()
    (model_dir / "weights.xml").write_text("<model />", encoding="utf-8")
    assert get_model_path({"VISION_MODEL_PATH": str(model_dir)}) == model_dir
