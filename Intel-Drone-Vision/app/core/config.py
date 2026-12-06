
from pathlib import Path
import os


PROJECT_ROOT = Path(__file__).resolve().parents[2]

configured_model_path = Path(
    os.getenv(
        "VISION_MODEL_PATH",
        str(PROJECT_ROOT / "models" / "yolo11n_openvino_model")
    )
)

MODEL_PATH = (
    configured_model_path
    if configured_model_path.is_absolute()
    else PROJECT_ROOT / configured_model_path
)

CONFIDENCE_THRESHOLD = 0.35

IMAGE_SIZE = 640

MAX_IMAGE_SIZE = 10 * 1024 * 1024
