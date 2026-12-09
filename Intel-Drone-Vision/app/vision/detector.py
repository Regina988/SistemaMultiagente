from pathlib import Path

import numpy as np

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
        if path.is_file() and path.suffix.lower() == ".pt":
            from ultralytics import YOLO

            self.backend = "pytorch"
            print(f"Loading YOLO model with PyTorch: {path}")
            self.model = YOLO(str(path), task="detect")
            self.person_class_ids = human_class_ids(self.model.names)
            if not self.person_class_ids:
                raise ValueError(
                    "The model has no supported human class. Expected one of: "
                    + ", ".join(sorted(PERSON_LABELS))
                )
            print("YOLO detector ready (PyTorch)!")
            return

        xml_files = sorted(path.glob("*.xml")) if path.is_dir() else []
        if not xml_files:
            raise FileNotFoundError(
                f"YOLO model not found: {path}."
            )
        if len(xml_files) != 1:
            raise ValueError(f"Expected exactly one OpenVINO XML model in {path}, found {len(xml_files)}")

        from benchmark import benchmark as benchmark_api

        self.backend = "openvino"
        self.benchmark_api = benchmark_api
        print(f"Loading OpenVINO model: {path}")
        self.model = benchmark_api.load_openvino_model("INT8", path, "CPU")
        self.infer_request = self.model.compiled.create_infer_request()
        self.person_class_ids = human_class_ids(self.model.class_names)
        if not self.person_class_ids:
            raise ValueError(
                "The model has no supported human class. Expected one of: "
                + ", ".join(sorted(PERSON_LABELS))
            )
        print("OpenVINO detector ready!")

    def detect(self, image: np.ndarray):
        if self.backend == "pytorch":
            results = self.model.predict(
                source=image,
                conf=CONFIDENCE_THRESHOLD,
                imgsz=IMAGE_SIZE,
                verbose=False,
            )
            detections = []
            for result in results:
                if result.boxes is None:
                    continue
                for box in result.boxes:
                    class_id = int(box.cls[0])
                    if class_id not in self.person_class_ids:
                        continue
                    x1, y1, x2, y2 = box.xyxy[0].tolist()
                    detections.append({
                        "class": "person",
                        "class_id": class_id,
                        "confidence": round(float(box.conf[0]), 4),
                        "bounding_box": {
                            "x1": round(x1, 2),
                            "y1": round(y1, 2),
                            "x2": round(x2, 2),
                            "y2": round(y2, 2),
                        },
                    })
            return detections

        _, predictions = self.benchmark_api.timed_inference(
            self.model,
            image,
            IMAGE_SIZE,
            CONFIDENCE_THRESHOLD,
            0.45,
            self.infer_request,
        )
        image_height, image_width = image.shape[:2]
        input_width, input_height = self.benchmark_api.model_input_resolution(
            self.model, IMAGE_SIZE
        )
        scale_x = image_width / input_width
        scale_y = image_height / input_height
        detections = []
        for prediction in predictions:
            class_id = int(prediction["class_id"])
            if class_id not in self.person_class_ids:
                continue
            x1, y1, x2, y2 = prediction["box"]
            detections.append({
                "class": "person",
                "class_id": class_id,
                "confidence": round(float(prediction["confidence"]), 4),
                "bounding_box": {
                    "x1": round(x1 * scale_x, 2),
                    "y1": round(y1 * scale_y, 2),
                    "x2": round(x2 * scale_x, 2),
                    "y2": round(y2 * scale_y, 2),
                },
            })
        return detections
