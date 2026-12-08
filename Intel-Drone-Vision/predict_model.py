import argparse
import json
from pathlib import Path

import cv2

from app.core.config import get_model_path
from app.vision.detector import PersonDetector


PROJECT_ROOT = Path(__file__).resolve().parent


def main(argv=None):
    parser = argparse.ArgumentParser(description="Run the configured detector on one image.")
    parser.add_argument("--image", type=Path, default=PROJECT_ROOT / "bus.jpg")
    args = parser.parse_args(argv)

    image_path = args.image if args.image.is_absolute() else PROJECT_ROOT / args.image
    frame = cv2.imread(str(image_path))
    if frame is None:
        raise SystemExit(f"Image not found or unreadable: {image_path}")

    detector = PersonDetector(str(get_model_path()))
    print(json.dumps(detector.detect(frame), indent=2))


if __name__ == "__main__":
    main()
