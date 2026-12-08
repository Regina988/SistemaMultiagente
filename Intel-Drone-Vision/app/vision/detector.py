
from pathlib import Path

import numpy as np
from ultralytics import YOLO

from app.core.config import CONFIDENCE_THRESHOLD, IMAGE_SIZE


PERSON_LABELS = frozenset({"person", "pedestrian", "people"})


def human_class_ids(names) -> set[int]:
    """Map supported human class labels to their model class IDs."""
    items = names.items() if isinstance(names, dict) else enumerate(names or [])
    return {
        int(class_id)
        for class_id, name in items
        if str(name).strip().casefold() in PERSON_LABELS
    }


class PersonDetector:

    def __init__(self, model_path: str):

        path = Path(model_path)

        if not path.is_dir() or not any(path.glob("*.xml")):
            raise FileNotFoundError(
                f"OpenVINO model directory not found or missing .xml file: {path}. "
                "Export a model and set VISION_MODEL_PATH."
            )

        print(f"Loading OpenVINO model: {path}")

        self.model = YOLO(str(path), task="detect")
        self.person_class_ids = human_class_ids(self.model.names)
        if not self.person_class_ids:
            raise ValueError(
                "The model has no supported human class. Expected one of: "
                + ", ".join(sorted(PERSON_LABELS))
            )

        print("OpenVINO detector ready!")

    def detect(self, image: np.ndarray):

        results = self.model.predict(
            source=image,
            conf=CONFIDENCE_THRESHOLD,
            imgsz=IMAGE_SIZE,
            verbose=False
        )

        detections = []

        for result in results:

            if result.boxes is None:
                continue

            for box in result.boxes:

                class_id = int(box.cls[0])

                if class_id not in self.person_class_ids:
                    continue

                confidence = float(box.conf[0])

                x1, y1, x2, y2 = (
                    box.xyxy[0].tolist()
                )

                detections.append({
                    "class": "person",
                    "class_id": class_id,
                    "confidence": round(confidence, 4),
                    "bounding_box": {
                        "x1": round(x1, 2),
                        "y1": round(y1, 2),
                        "x2": round(x2, 2),
                        "y2": round(y2, 2)
                    }
                })

        return detections
