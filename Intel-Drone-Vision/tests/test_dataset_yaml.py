from pathlib import Path
import shutil

import cv2
import numpy as np
import yaml
from ultralytics.data.utils import check_det_dataset


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DATASET_YAML = PROJECT_ROOT / "datasets" / "yolo_dataset" / "dataset.yaml"


def test_dataset_yaml_resolves_splits_from_dataset_directory(tmp_path: Path):
    dataset_root = tmp_path / "yolo_dataset"
    dataset_root.mkdir()
    dataset_yaml = dataset_root / "dataset.yaml"
    shutil.copy2(DATASET_YAML, dataset_yaml)

    for split in ("train", "val", "test"):
        images = dataset_root / "images" / split
        labels = dataset_root / "labels" / split
        images.mkdir(parents=True)
        labels.mkdir(parents=True)
        image = np.zeros((16, 16, 3), dtype=np.uint8)
        success, encoded = cv2.imencode(".jpg", image)
        assert success
        (images / "frame.jpg").write_bytes(encoded.tobytes())
        (labels / "frame.txt").write_text("", encoding="utf-8")

    data = yaml.safe_load(dataset_yaml.read_text(encoding="utf-8"))
    assert "path" not in data
    checked = check_det_dataset(str(dataset_yaml), autodownload=False)
    assert Path(checked["path"]).resolve() == dataset_root.resolve()
    assert checked["names"] == {0: "person"}
