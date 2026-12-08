
from pathlib import Path
import os


PROJECT_ROOT = Path(__file__).resolve().parents[2]
MODEL_PATH_ENV = "VISION_MODEL_PATH"


def resolve_model_path(value: str | Path) -> Path:
    """Resolve relative model paths from the vision service directory."""
    path = Path(value).expanduser()
    return path if path.is_absolute() else PROJECT_ROOT / path


def get_model_path(environ=None) -> Path:
    """Return the configured OpenVINO directory or fail with setup guidance."""
    environment = os.environ if environ is None else environ
    configured_path = environment.get(MODEL_PATH_ENV, "").strip()
    if not configured_path:
        raise RuntimeError(
            f"{MODEL_PATH_ENV} is required. Set it to an exported OpenVINO model directory."
        )

    model_path = resolve_model_path(configured_path)
    if not model_path.is_dir():
        raise FileNotFoundError(
            f"OpenVINO model directory not found: {model_path}. "
            f"Check {MODEL_PATH_ENV}."
        )
    if not any(model_path.glob("*.xml")):
        raise FileNotFoundError(
            f"No OpenVINO .xml model was found in {model_path}. "
            f"Check {MODEL_PATH_ENV}."
        )
    return model_path

CONFIDENCE_THRESHOLD = 0.35

IMAGE_SIZE = 640

MAX_IMAGE_SIZE = 10 * 1024 * 1024
