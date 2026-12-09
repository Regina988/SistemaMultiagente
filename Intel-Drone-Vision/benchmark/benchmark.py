from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import platform
import re
import statistics
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import openvino as ov
import psutil

try:
    import yaml
except ImportError:
    yaml = None

try:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
except ImportError:
    plt = None


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_RESULTS = Path(__file__).resolve().parent / "results"
MODEL_PATHS = {
    "BASE": PROJECT_ROOT / "Model" / "best.pt",
    "FP32": PROJECT_ROOT / "models" / "person_fp32",
    "FP16": PROJECT_ROOT / "models" / "person_fp16",
    "INT8": PROJECT_ROOT / "models" / "person_int8",
}
MODEL_ORDER = ("BASE", "FP32", "FP16", "INT8")
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp"}
HUMAN_NAMES = {"person", "pedestrian", "people"}


@dataclass(frozen=True)
class ImageSample:
    name: str
    path: Path | None
    frame: np.ndarray
    source_type: str


@dataclass
class LoadedModel:
    name: str
    model_dir: Path
    xml_path: Path
    core: ov.Core
    model: ov.Model
    compiled: ov.CompiledModel
    input_port: Any
    input_shape: tuple[int | None, ...]
    input_layout: str
    input_type: str
    output_info: list[dict[str, Any]]
    metadata: dict[str, Any]
    storage_precision: str
    storage_type_counts: dict[str, int]
    execution_devices: list[str]
    execution_device_names: list[str]
    architecture: str
    class_names: dict[int, str]
    load_ms: float
    compile_ms: float
    model_size_mb: float
    weight_file_sha256: str | None
    provenance_id: str | None


@dataclass
class LoadedBaseModel:
    name: str
    model_path: Path
    model: Any
    input_shape: tuple[int | None, ...]
    input_layout: str
    architecture: str
    class_names: dict[int, str]
    metadata: dict[str, Any]
    device: str
    load_ms: float
    model_size_mb: float
    weight_file_sha256: str
    provenance_id: str


def as_json_value(value: Any) -> Any:
    if hasattr(value, "detach"):
        value = value.detach()
    if hasattr(value, "cpu") and hasattr(value, "tolist"):
        value = value.cpu().tolist()
    elif hasattr(value, "tolist") and not isinstance(value, (np.ndarray, np.generic)):
        try:
            value = value.tolist()
        except (AttributeError, TypeError):
            pass
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        value = float(value)
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        return {str(key): as_json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [as_json_value(item) for item in value]
    return value


def safe_mean(values: list[float]) -> float | None:
    return statistics.mean(values) if values else None


def safe_stdev(values: list[float]) -> float | None:
    return statistics.stdev(values) if len(values) > 1 else (0.0 if values else None)


def percentile(values: list[float], value: float) -> float | None:
    if not values:
        return None
    ordered = sorted(float(item) for item in values)
    if len(ordered) == 1:
        return ordered[0]
    position = (len(ordered) - 1) * value / 100.0
    low = math.floor(position)
    high = math.ceil(position)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def safe_shape(port: Any) -> list[int | None]:
    result = []
    for dimension in port.partial_shape:
        try:
            result.append(int(dimension.get_length()) if dimension.is_static else None)
        except AttributeError:
            result.append(int(dimension) if int(dimension) >= 0 else None)
    return result


def safe_layout(port: Any) -> str:
    try:
        layout = str(ov.get_layout(port))
        if layout and layout != "[ , , , ]":
            return layout
    except Exception:
        pass
    return "unknown"


def resolve_layout(shape: tuple[int | None, ...], declared_layout: str) -> str:
    if "NCHW" in declared_layout.upper():
        return "NCHW"
    if "NHWC" in declared_layout.upper():
        return "NHWC"
    if len(shape) == 4:
        if shape[1] == 3:
            return "NCHW"
        if shape[-1] == 3:
            return "NHWC"
    return "NCHW"


def find_model_files(model_dir: Path) -> tuple[Path | None, str | None]:
    if not model_dir.is_dir():
        return None, f"Model directory does not exist: {model_dir}"
    xml_files = sorted(model_dir.glob("*.xml"))
    if len(xml_files) != 1:
        if not xml_files:
            return None, f"No OpenVINO .xml model found in {model_dir}"
        return None, f"Ambiguous model directory; expected one .xml, found {len(xml_files)}"

    xml_path = xml_files[0]
    bin_path = xml_path.with_suffix(".bin")
    if not bin_path.is_file():
        return None, f"OpenVINO weights file is missing: {bin_path}"
    if bin_path.stat().st_size == 0:
        return None, f"OpenVINO weights file is empty: {bin_path}"
    if xml_path.stat().st_size == 0:
        return None, f"OpenVINO graph file is empty: {xml_path}"
    return xml_path, None


def read_metadata(model_dir: Path) -> dict[str, Any]:
    candidates = [model_dir / "metadata.yaml", model_dir / "metadata.yml", model_dir / "metadata.json"]
    for path in candidates:
        if not path.is_file():
            continue
        try:
            if path.suffix.lower() == ".json":
                loaded = json.loads(path.read_text(encoding="utf-8"))
            elif yaml is not None:
                loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
            else:
                return {"metadata_file": str(path), "metadata_status": "PyYAML missing; metadata not parsed"}
            if isinstance(loaded, dict):
                loaded["metadata_file"] = str(path)
                return loaded
        except Exception as exc:
            return {"metadata_file": str(path), "metadata_error": str(exc)}
    return {}


def class_names_from_metadata(metadata: dict[str, Any]) -> dict[int, str]:
    names = metadata.get("names")
    if isinstance(names, dict):
        result = {}
        for key, value in names.items():
            try:
                result[int(key)] = str(value)
            except (TypeError, ValueError):
                continue
        return result
    if isinstance(names, list):
        return {index: str(name) for index, name in enumerate(names)}
    return {}


def tensor_type_counts(model: ov.Model) -> dict[str, int]:
    counts: dict[str, int] = {}
    for operation in model.get_ops():
        if operation.get_type_name() != "Constant" or operation.get_output_size() == 0:
            continue
        output = operation.output(0)
        raw_type = str(output.get_element_type()).lower()
        type_match = re.search(r"'([^']+)'", raw_type)
        element_type = type_match.group(1) if type_match else raw_type
        try:
            element_count = int(np.prod([int(dimension) for dimension in output.get_shape()]))
        except Exception:
            element_count = 1
        counts[element_type] = counts.get(element_type, 0) + element_count
    return counts


def infer_storage_precision(counts: dict[str, int]) -> str:
    if not counts:
        return "unknown"
    total = sum(counts.values())
    integer_count = sum(count for kind, count in counts.items() if kind in {"i8", "u8"})
    f16_count = sum(count for kind, count in counts.items() if kind == "f16")
    f32_count = sum(count for kind, count in counts.items() if kind == "f32")
    if integer_count / total >= 0.5:
        return "INT8"
    float_total = f16_count + f32_count
    if float_total == 0:
        return "mixed/unknown"
    if f16_count / float_total >= 0.9:
        return "FP16"
    if f32_count / float_total >= 0.9:
        return "FP32"
    return "mixed"


def infer_architecture(model_dir: Path, metadata: dict[str, Any]) -> str:
    text = " ".join(str(metadata.get(key, "")) for key in ("description", "model", "architecture"))
    match = re.search(r"YOLO\s*11\s*([nslmx])", text, re.IGNORECASE)
    if match:
        return f"YOLO11{match.group(1).lower()}"
    match = re.search(r"YOLO\s*11\s*([nslmx])", model_dir.name, re.IGNORECASE)
    return f"YOLO11{match.group(1).lower()}" if match else "unknown"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def model_provenance(metadata: dict[str, Any]) -> str | None:
    for key in ("source_model_id", "weights_id", "source_sha256", "weights_sha256", "base_weights_hash"):
        value = metadata.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def model_size(model_dir: Path) -> float:
    return round(sum(path.stat().st_size for path in model_dir.rglob("*") if path.is_file()) / (1024 * 1024), 4)


def openvino_devices(core: ov.Core) -> list[dict[str, str]]:
    devices = []
    for device in core.available_devices:
        try:
            full_name = str(core.get_property(device, "FULL_DEVICE_NAME"))
        except Exception:
            full_name = "N/A"
        devices.append({"device": device, "name": full_name})
    return devices


def compile_model(core: ov.Core, model: ov.Model, device: str) -> ov.CompiledModel:
    return core.compile_model(model, device)


def load_openvino_model(name: str, model_dir: Path, device: str, source_id: str | None = None) -> LoadedModel:
    xml_path, error = find_model_files(model_dir)
    if error or xml_path is None:
        raise FileNotFoundError(error or f"Invalid model directory: {model_dir}")

    core = ov.Core()
    load_start = time.perf_counter()
    model = core.read_model(str(xml_path))
    load_ms = (time.perf_counter() - load_start) * 1000
    if len(model.inputs) != 1:
        raise ValueError(f"Expected a single image input, got {len(model.inputs)}")

    input_port = model.input(0)
    shape = tuple(safe_shape(input_port))
    if len(shape) != 4:
        raise ValueError(f"Expected rank-4 image input, got shape {shape}")
    declared_layout = safe_layout(input_port)
    layout = resolve_layout(shape, declared_layout)
    input_type = str(input_port.get_element_type()).lower()

    compile_start = time.perf_counter()
    compiled = compile_model(core, model, device)
    compile_ms = (time.perf_counter() - compile_start) * 1000

    try:
        execution_devices_value = compiled.get_property("EXECUTION_DEVICES")
        execution_devices = [str(item) for item in execution_devices_value]
    except Exception:
        execution_devices = [device]
    execution_device_names = []
    for execution_device in execution_devices:
        try:
            execution_device_names.append(str(core.get_property(execution_device, "FULL_DEVICE_NAME")))
        except Exception:
            execution_device_names.append(execution_device)

    metadata = read_metadata(model_dir)
    if source_id:
        metadata["provided_source_id"] = source_id
    constant_counts = tensor_type_counts(model)
    output_info = []
    for output in model.outputs:
        output_info.append({
            "shape": safe_shape(output),
            "element_type": str(output.get_element_type()),
        })

    weights_path = xml_path.with_suffix(".bin")
    return LoadedModel(
        name=name,
        model_dir=model_dir,
        xml_path=xml_path,
        core=core,
        model=model,
        compiled=compiled,
        input_port=input_port,
        input_shape=shape,
        input_layout=layout,
        input_type=input_type,
        output_info=output_info,
        metadata=metadata,
        storage_precision=infer_storage_precision(constant_counts),
        storage_type_counts=constant_counts,
        execution_devices=execution_devices,
        execution_device_names=execution_device_names,
        architecture=infer_architecture(model_dir, metadata),
        class_names=class_names_from_metadata(metadata),
        load_ms=load_ms,
        compile_ms=compile_ms,
        model_size_mb=model_size(model_dir),
        weight_file_sha256=sha256_file(weights_path),
        provenance_id=model_provenance(metadata),
    )


def create_ultralytics_model(model_path: Path) -> Any:
    from ultralytics import YOLO
    return YOLO(str(model_path))


def torch_device_for_benchmark(device: str) -> str:
    if device.upper() == "CPU":
        return "cpu"
    if device.upper().startswith("GPU"):
        import torch
        if torch.cuda.is_available():
            return "cuda"
        raise RuntimeError(f"PyTorch cannot honor device {device!r}: CUDA is unavailable")
    raise RuntimeError(f"PyTorch BASE supports CPU or CUDA, not benchmark device {device!r}")


def load_base_model(model_path: Path, device: str, image_size: int) -> LoadedBaseModel:
    if not model_path.is_file():
        raise FileNotFoundError(f"BASE PyTorch weights not found: {model_path}")
    torch_device = torch_device_for_benchmark(device)
    load_start = time.perf_counter()
    model = create_ultralytics_model(model_path)
    model.to(torch_device)
    load_ms = (time.perf_counter() - load_start) * 1000

    names_value = getattr(model, "names", {}) or {}
    if isinstance(names_value, list):
        class_names = {index: str(name) for index, name in enumerate(names_value)}
    elif isinstance(names_value, dict):
        class_names = {int(key): str(value) for key, value in names_value.items()}
    else:
        class_names = {}
    inner_model = getattr(model, "model", None)
    model_yaml = getattr(inner_model, "yaml", {}) or {}
    yaml_file = str(model_yaml.get("yaml_file", "")) if isinstance(model_yaml, dict) else ""
    scale = str(model_yaml.get("scale", "")) if isinstance(model_yaml, dict) else ""
    architecture_text = f"{yaml_file} {scale} {type(inner_model).__name__}"
    architecture_match = re.search(r"yolo\s*11\s*([nslmx])|yolo11([nslmx])", architecture_text, re.IGNORECASE)
    scale_match = re.search(r"yolo11(?:\.yaml)?\s+([nslmx])", architecture_text, re.IGNORECASE)
    architecture_scale = next((group for group in architecture_match.groups() if group), None) if architecture_match else None
    architecture_scale = architecture_scale or (scale_match.group(1) if scale_match else None)
    architecture = f"YOLO11{architecture_scale.lower()}" if architecture_scale else "unknown"
    metadata = {
        "task": getattr(model, "task", None),
        "stride": as_json_value(getattr(inner_model, "stride", None)),
        "model_yaml": yaml_file or None,
        "scale": scale or None,
    }
    digest = sha256_file(model_path)
    return LoadedBaseModel(
        name="BASE",
        model_path=model_path,
        model=model,
        input_shape=(1, 3, image_size, image_size),
        input_layout="NCHW",
        architecture=architecture,
        class_names=class_names,
        metadata=metadata,
        device=torch_device,
        load_ms=load_ms,
        model_size_mb=round(model_path.stat().st_size / (1024 * 1024), 4),
        weight_file_sha256=digest,
        provenance_id=digest,
    )


def choose_images(project_root: Path, images_dir: Path | None, max_images: int) -> list[ImageSample]:
    candidates: list[Path] = []
    if images_dir:
        root = images_dir if images_dir.is_absolute() else project_root / images_dir
        if root.is_file() and root.suffix.lower() in IMAGE_EXTENSIONS:
            candidates = [root]
        elif root.is_dir():
            candidates = sorted(
                (path for path in root.rglob("*") if path.is_file() and path.suffix.lower() in IMAGE_EXTENSIONS),
                key=str,
            )
    else:
        roots = [
            project_root / "datasets" / "yolo_dataset" / "images" / "test",
            project_root / "datasets" / "unlabeled",
            project_root / "datasets",
        ]
        for root in roots:
            if not root.is_dir():
                continue
            candidates = sorted(
                (path for path in root.rglob("*") if path.is_file() and path.suffix.lower() in IMAGE_EXTENSIONS),
                key=str,
            )
            candidates = [path for path in candidates if "benchmark" not in path.parts]
            if candidates:
                break

    if max_images > 0:
        candidates = candidates[:max_images]
    samples = []
    for path in candidates:
        frame = cv2.imread(str(path), cv2.IMREAD_COLOR)
        if frame is not None and frame.size:
            samples.append(ImageSample(path.name, path, frame, "REAL"))
    return samples


def deterministic_synthetic_sample(size: int, seed: int = 1701) -> ImageSample:
    rng = np.random.default_rng(seed)
    frame = rng.integers(0, 256, size=(size, size, 3), dtype=np.uint8)
    cv2.rectangle(frame, (size // 4, size // 5), (size // 2, size * 4 // 5), (30, 180, 230), -1)
    cv2.circle(frame, (size * 3 // 4, size // 2), max(1, size // 10), (200, 80, 40), -1)
    return ImageSample("synthetic_seed_1701", None, frame, "SYNTHETIC")


def preprocess(frame: np.ndarray, model: LoadedModel, requested_size: int) -> np.ndarray:
    shape = list(model.input_shape)
    layout = model.input_layout
    if layout == "NCHW":
        height = shape[2] or requested_size
        width = shape[3] or requested_size
    else:
        height = shape[1] or requested_size
        width = shape[2] or requested_size

    rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
    resized = cv2.resize(rgb, (width, height), interpolation=cv2.INTER_LINEAR)
    if model.input_type in {"<type: 'u8'>", "<type: 'i8'>", "u8", "i8"}:
        tensor = resized.astype(np.uint8)
    else:
        tensor = resized.astype(np.float32) / 255.0
    if layout == "NCHW":
        tensor = np.transpose(tensor, (2, 0, 1))[None, ...]
    else:
        tensor = tensor[None, ...]
    return np.ascontiguousarray(tensor)


def human_class_ids(names: dict[int, str]) -> set[int]:
    found = {index for index, name in names.items() if name.strip().casefold() in HUMAN_NAMES}
    return found or {0}


def iou_xyxy(first: list[float], second: list[float]) -> float:
    left = max(first[0], second[0])
    top = max(first[1], second[1])
    right = min(first[2], second[2])
    bottom = min(first[3], second[3])
    intersection = max(0.0, right - left) * max(0.0, bottom - top)
    area_first = max(0.0, first[2] - first[0]) * max(0.0, first[3] - first[1])
    area_second = max(0.0, second[2] - second[0]) * max(0.0, second[3] - second[1])
    union = area_first + area_second - intersection
    return intersection / union if union > 0 else 0.0


def nms(detections: list[dict[str, Any]], threshold: float) -> list[dict[str, Any]]:
    kept = []
    for class_id in sorted({item["class_id"] for item in detections}):
        class_boxes = sorted(
            (item for item in detections if item["class_id"] == class_id),
            key=lambda item: item["confidence"],
            reverse=True,
        )
        selected = []
        while class_boxes:
            current = class_boxes.pop(0)
            selected.append(current)
            class_boxes = [
                candidate for candidate in class_boxes
                if iou_xyxy(current["box"], candidate["box"]) <= threshold
            ]
        kept.extend(selected)
    return sorted(kept, key=lambda item: item["confidence"], reverse=True)


def postprocess(outputs: list[np.ndarray], model: LoadedModel, conf_threshold: float, iou_threshold: float,
                input_width: int, input_height: int) -> list[dict[str, Any]]:
    if not outputs:
        raise ValueError("OpenVINO returned no outputs")
    raw = np.asarray(outputs[0])
    if not np.isfinite(raw).all():
        raise ValueError("Model output contains NaN or infinite values")
    raw = np.squeeze(raw)
    if raw.ndim != 2 or not raw.size:
        raise ValueError(f"Invalid detection output shape: {raw.shape}")

    human_ids = human_class_ids(model.class_names)
    detections = []

    # YOLO end-to-end NMS exports commonly return [detections, 6]: xyxy, score, class.
    if raw.shape[-1] == 6 and raw.shape[0] <= 1000:
        for row in raw:
            x1, y1, x2, y2, confidence, class_id = map(float, row)
            class_id = int(class_id)
            if confidence < conf_threshold or class_id not in human_ids:
                continue
            detections.append({"box": [x1, y1, x2, y2], "confidence": confidence, "class_id": class_id})
        return nms(detections, iou_threshold)

    # YOLO11 raw export: [4 + classes, anchors] or [anchors, 4 + classes].
    if raw.shape[0] < raw.shape[1] and 5 <= raw.shape[0] <= 512:
        raw = raw.T
    if raw.shape[1] < 5:
        raise ValueError(f"Unsupported YOLO output shape: {raw.shape}")

    for row in raw:
        class_scores = row[4:]
        if not len(class_scores):
            continue
        class_id = int(np.argmax(class_scores))
        confidence = float(class_scores[class_id])
        if confidence < conf_threshold or class_id not in human_ids:
            continue
        center_x, center_y, width, height = map(float, row[:4])
        if max(abs(center_x), abs(center_y), abs(width), abs(height)) <= 2.0:
            center_x *= input_width
            center_y *= input_height
            width *= input_width
            height *= input_height
        box = [center_x - width / 2, center_y - height / 2, center_x + width / 2, center_y + height / 2]
        detections.append({"box": box, "confidence": confidence, "class_id": class_id})
    return nms(detections, iou_threshold)


class ResourceSampler:
    def __init__(self, device: str, nvidia_gpu: bool = False, interval_seconds: float = 0.2):
        self.process = psutil.Process(os.getpid())
        self.device = device
        self.nvidia_gpu = nvidia_gpu
        self.interval_seconds = interval_seconds
        self.stop_event = threading.Event()
        self.thread: threading.Thread | None = None
        self.system_cpu: list[float] = []
        self.process_cpu: list[float] = []
        self.process_ram: list[float] = []
        self.system_ram: list[float] = []
        self.gpu_utilization: list[float] = []
        self.gpu_memory: list[float] = []
        self.gpu_reason = "GPU metrics not applicable to selected device"

    def _sample_nvidia(self) -> None:
        if not self.nvidia_gpu:
            return
        self.gpu_reason = "nvidia-smi telemetry is unavailable"
        try:
            result = subprocess.run(
                ["nvidia-smi", "--query-gpu=utilization.gpu,memory.used", "--format=csv,noheader,nounits"],
                capture_output=True,
                text=True,
                timeout=1.5,
                check=False,
            )
            if result.returncode != 0:
                return
            rows = []
            for line in result.stdout.splitlines():
                fields = [field.strip() for field in line.split(",")]
                if len(fields) == 2:
                    rows.append((float(fields[0]), float(fields[1])))
            if rows:
                self.gpu_utilization.append(max(row[0] for row in rows))
                self.gpu_memory.append(max(row[1] for row in rows))
                self.gpu_reason = "NVIDIA system-level telemetry; may include other processes"
        except (OSError, ValueError, subprocess.TimeoutExpired):
            return

    def _run(self) -> None:
        self.process.cpu_percent(interval=None)
        psutil.cpu_percent(interval=None)
        next_gpu = time.monotonic()
        while not self.stop_event.is_set():
            try:
                process_cpu = self.process.cpu_percent(interval=None) / max(1, psutil.cpu_count(logical=True))
                process_ram = self.process.memory_info().rss / (1024 * 1024)
                self.process_cpu.append(process_cpu)
                self.process_ram.append(process_ram)
                self.system_cpu.append(psutil.cpu_percent(interval=None))
                self.system_ram.append(psutil.virtual_memory().used / (1024 * 1024))
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
            if time.monotonic() >= next_gpu:
                self._sample_nvidia()
                next_gpu = time.monotonic() + 1.0
            self.stop_event.wait(self.interval_seconds)

    def start(self) -> None:
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def stop(self) -> dict[str, Any]:
        self.stop_event.set()
        if self.thread:
            self.thread.join(timeout=3)
        return {
            "process_cpu_avg_percent": safe_mean(self.process_cpu),
            "process_cpu_max_percent": max(self.process_cpu) if self.process_cpu else None,
            "system_cpu_avg_percent": safe_mean(self.system_cpu),
            "process_ram_avg_mb": safe_mean(self.process_ram),
            "process_ram_max_mb": max(self.process_ram) if self.process_ram else None,
            "system_ram_avg_mb": safe_mean(self.system_ram),
            "gpu_utilization_avg_percent": safe_mean(self.gpu_utilization),
            "gpu_utilization_max_percent": max(self.gpu_utilization) if self.gpu_utilization else None,
            "gpu_memory_avg_mb": safe_mean(self.gpu_memory),
            "gpu_memory_max_mb": max(self.gpu_memory) if self.gpu_memory else None,
            "gpu_metric_note": self.gpu_reason,
        }


def timed_inference(model: LoadedModel, frame: np.ndarray, image_size: int,
                    confidence: float, iou: float, infer_request: Any | None = None
                    ) -> tuple[dict[str, float], list[dict[str, Any]]]:
    preprocess_start = time.perf_counter()
    tensor = preprocess(frame, model, image_size)
    preprocess_ms = (time.perf_counter() - preprocess_start) * 1000

    infer_start = time.perf_counter()
    if infer_request is None:
        infer_request = model.compiled.create_infer_request()
    infer_request.infer({model.compiled.input(0): tensor})
    inference_ms = (time.perf_counter() - infer_start) * 1000

    post_start = time.perf_counter()
    output_arrays = [infer_request.get_output_tensor(index).data.copy() for index in range(len(model.model.outputs))]
    input_width = tensor.shape[3] if model.input_layout == "NCHW" else tensor.shape[2]
    input_height = tensor.shape[2] if model.input_layout == "NCHW" else tensor.shape[1]
    detections = postprocess(output_arrays, model, confidence, iou, input_width, input_height)
    post_ms = (time.perf_counter() - post_start) * 1000
    total_ms = preprocess_ms + inference_ms + post_ms
    return {
        "preprocessing_ms": preprocess_ms,
        "inference_ms": inference_ms,
        "postprocessing_ms": post_ms,
        "pipeline_ms": total_ms,
    }, detections


def ultralytics_detections(results: Any) -> list[dict[str, Any]]:
    if not results:
        return []
    boxes = getattr(results[0], "boxes", None)
    if boxes is None:
        return []

    def array(value: Any) -> np.ndarray:
        if hasattr(value, "detach"):
            value = value.detach()
        if hasattr(value, "cpu"):
            value = value.cpu()
        if hasattr(value, "numpy"):
            value = value.numpy()
        return np.asarray(value)

    xyxy = array(boxes.xyxy).reshape(-1, 4)
    confidences = array(boxes.conf).reshape(-1)
    classes = array(boxes.cls).reshape(-1)
    detections = []
    for box, confidence, class_id in zip(xyxy, confidences, classes):
        detections.append({
            "class_id": int(class_id),
            "confidence": float(confidence),
            "box": [float(value) for value in box],
        })
    return detections


def timed_base_prediction(model: LoadedBaseModel, frame: np.ndarray, image_size: int,
                          confidence: float, iou: float) -> tuple[dict[str, float], list[dict[str, Any]]]:
    start = time.perf_counter()
    results = model.model.predict(
        source=frame,
        imgsz=image_size,
        conf=confidence,
        iou=iou,
        device=model.device,
        verbose=False,
        save=False,
    )
    detections = ultralytics_detections(results)
    total_ms = (time.perf_counter() - start) * 1000
    return {"pipeline_ms": total_ms, "predict_call_ms": total_ms}, detections


def summarize(values: list[float]) -> dict[str, float | None]:
    return {
        "mean_ms": safe_mean(values),
        "stdev_ms": safe_stdev(values),
        "min_ms": min(values) if values else None,
        "max_ms": max(values) if values else None,
        "p50_ms": percentile(values, 50),
        "p90_ms": percentile(values, 90),
        "p95_ms": percentile(values, 95),
        "p99_ms": percentile(values, 99),
    }


def benchmark_loaded_model(model: LoadedModel, samples: list[ImageSample], warmup: int, iterations: int,
                           repetitions: int, image_size: int, confidence: float, iou: float) -> dict[str, Any]:
    if not samples:
        raise ValueError("No real or synthetic images available")

    print(f"[{model.name}] warmup={warmup}, iterations={iterations}, repetitions={repetitions}")
    infer_request = model.compiled.create_infer_request()
    for index in range(warmup):
        timed_inference(
            model, samples[index % len(samples)].frame, image_size, confidence, iou, infer_request
        )

    repetition_results = []
    final_predictions: dict[str, list[dict[str, Any]]] = {}
    nvidia_selected = any("nvidia" in name.casefold() for name in model.execution_device_names)
    sampler = ResourceSampler(
        model.execution_devices[0] if model.execution_devices else "unknown",
        nvidia_gpu=nvidia_selected,
    )
    sampler.start()
    try:
        for repetition in range(repetitions):
            phases = {"preprocessing_ms": [], "inference_ms": [], "postprocessing_ms": [], "pipeline_ms": []}
            repeat_predictions = {}
            for index in range(iterations):
                sample = samples[index % len(samples)]
                timing, detections = timed_inference(
                    model, sample.frame, image_size, confidence, iou, infer_request
                )
                for key, value in timing.items():
                    phases[key].append(value)
                repeat_predictions[sample.name] = detections
            repetition_results.append({
                "repetition": repetition + 1,
                "timings": {phase: summarize(values) for phase, values in phases.items()},
                "samples_measured": iterations,
            })
            final_predictions = repeat_predictions
    finally:
        resources = sampler.stop()

    pipeline_by_repeat = [rep["timings"]["pipeline_ms"]["mean_ms"] for rep in repetition_results]
    inference_by_repeat = [rep["timings"]["inference_ms"]["mean_ms"] for rep in repetition_results]
    pipeline_mean = safe_mean([value for value in pipeline_by_repeat if value is not None])
    inference_mean = safe_mean([value for value in inference_by_repeat if value is not None])
    return {
        "name": model.name,
        "status": "ok",
        "model_dir": str(model.model_dir),
        "xml_path": str(model.xml_path),
        "model_size_mb": model.model_size_mb,
        "architecture": model.architecture,
        "class_count": len(model.class_names) if model.class_names else None,
        "class_names": model.class_names,
        "metadata": model.metadata,
        "weight_storage_precision": model.storage_precision,
        "constant_element_counts": model.storage_type_counts,
        "input_dimensions": list(model.input_shape),
        "input_layout": model.input_layout,
        "input_element_type": model.input_type,
        "output_dimensions": model.output_info,
        "execution_devices": model.execution_devices,
        "execution_device_names": model.execution_device_names,
        "runtime_execution_precision": "N/A — OpenVINO does not expose a reliable per-inference kernel precision for this benchmark; device/runtime may use mixed precision",
        "model_loading_ms": model.load_ms,
        "model_compilation_ms": model.compile_ms,
        "parameter_count": model.metadata.get("parameters"),
        "source_model_id": model.provenance_id,
        "weights_bin_sha256": model.weight_file_sha256,
        "repetitions": repetition_results,
        "inference_latency_mean_ms": inference_mean,
        "inference_latency_stdev_across_repetitions_ms": safe_stdev([value for value in inference_by_repeat if value is not None]),
        "pipeline_latency_mean_ms": pipeline_mean,
        "pipeline_latency_stdev_across_repetitions_ms": safe_stdev([value for value in pipeline_by_repeat if value is not None]),
        "inference_fps": 1000.0 / inference_mean if inference_mean else None,
        "pipeline_throughput_images_per_second": 1000.0 / pipeline_mean if pipeline_mean else None,
        "resources": resources,
        "predictions": final_predictions,
        "accuracy": None,
    }


def benchmark_loaded_base(model: LoadedBaseModel, samples: list[ImageSample], warmup: int, iterations: int,
                          repetitions: int, image_size: int, confidence: float, iou: float) -> dict[str, Any]:
    if not samples:
        raise ValueError("No real or synthetic images available")
    print(f"[BASE] warmup={warmup}, iterations={iterations}, repetitions={repetitions}")
    for index in range(warmup):
        timed_base_prediction(model, samples[index % len(samples)].frame, image_size, confidence, iou)

    repetition_results = []
    final_predictions: dict[str, list[dict[str, Any]]] = {}
    sampler = ResourceSampler(model.device)
    sampler.start()
    try:
        for repetition in range(repetitions):
            pipeline_values = []
            repeat_predictions = {}
            for index in range(iterations):
                sample = samples[index % len(samples)]
                timing, detections = timed_base_prediction(
                    model, sample.frame, image_size, confidence, iou
                )
                pipeline_values.append(timing["pipeline_ms"])
                repeat_predictions[sample.name] = detections
            summarized = summarize(pipeline_values)
            repetition_results.append({
                "repetition": repetition + 1,
                "timings": {
                    "pipeline_ms": summarized,
                    "predict_call_ms": summarized,
                },
                "samples_measured": iterations,
            })
            final_predictions = repeat_predictions
    finally:
        resources = sampler.stop()

    pipeline_by_repeat = [rep["timings"]["pipeline_ms"]["mean_ms"] for rep in repetition_results]
    pipeline_mean = safe_mean([value for value in pipeline_by_repeat if value is not None])
    return {
        "name": "BASE",
        "status": "ok",
        "model_path": str(model.model_path),
        "model_dir": str(model.model_path.parent),
        "model_size_mb": model.model_size_mb,
        "architecture": model.architecture,
        "class_count": len(model.class_names) if model.class_names else None,
        "class_names": model.class_names,
        "metadata": model.metadata,
        "weight_storage_precision": "PyTorch checkpoint",
        "runtime_execution_precision": "PyTorch selected device; precision not inferred",
        "input_dimensions": list(model.input_shape),
        "input_layout": "NCHW",
        "output_dimensions": None,
        "execution_devices": [model.device],
        "execution_device_names": [model.device],
        "model_loading_ms": model.load_ms,
        "model_compilation_ms": 0.0,
        "parameter_count": None,
        "source_model_id": model.provenance_id,
        "weights_sha256": model.weight_file_sha256,
        "repetitions": repetition_results,
        "inference_latency_mean_ms": None,
        "inference_latency_stdev_across_repetitions_ms": None,
        "pipeline_latency_mean_ms": pipeline_mean,
        "predict_call_latency_mean_ms": pipeline_mean,
        "pipeline_latency_stdev_across_repetitions_ms": safe_stdev(
            [value for value in pipeline_by_repeat if value is not None]
        ),
        "inference_fps": None,
        "pipeline_throughput_images_per_second": 1000.0 / pipeline_mean if pipeline_mean else None,
        "resources": resources,
        "predictions": final_predictions,
        "accuracy": None,
    }


def split_to_images(data_yaml: Path, split: str) -> tuple[list[tuple[Path, Path]], str | None]:
    if yaml is None:
        return [], "PyYAML is not installed"
    try:
        config = yaml.safe_load(data_yaml.read_text(encoding="utf-8")) or {}
    except Exception as exc:
        return [], f"Unable to parse dataset YAML: {exc}"
    dataset_root = Path(config.get("path", data_yaml.parent))
    if not dataset_root.is_absolute():
        dataset_root = (data_yaml.parent / dataset_root).resolve()
    split_value = config.get(split)
    if not split_value:
        return [], f"Split '{split}' is not declared in the dataset YAML"
    if isinstance(split_value, str):
        split_path = Path(split_value)
        if not split_path.is_absolute():
            split_path = dataset_root / split_path
        if split_path.is_dir():
            image_paths = sorted(
                (path for path in split_path.rglob("*") if path.is_file() and path.suffix.lower() in IMAGE_EXTENSIONS),
                key=str,
            )
        elif split_path.is_file() and split_path.suffix.lower() == ".txt":
            image_paths = []
            for entry in split_path.read_text(encoding="utf-8").splitlines():
                if not entry.strip():
                    continue
                image_path = Path(entry.strip())
                image_paths.append(image_path if image_path.is_absolute() else (dataset_root / image_path).resolve())
        else:
            image_paths = [split_path] if split_path.is_file() and split_path.suffix.lower() in IMAGE_EXTENSIONS else []
    elif isinstance(split_value, list):
        image_paths = []
        for item in split_value:
            item_path = Path(item)
            if not item_path.is_absolute():
                item_path = dataset_root / item_path
            if item_path.is_file():
                image_paths.append(item_path)
    else:
        return [], f"Unsupported split declaration type: {type(split_value).__name__}"

    pairs = []
    for image_path in image_paths:
        parts = list(image_path.parts)
        try:
            image_index = parts.index("images")
            parts[image_index] = "labels"
            label_path = Path(*parts).with_suffix(".txt")
        except ValueError:
            conventional_label = image_path.parent.parent / "labels" / image_path.parent.name / f"{image_path.stem}.txt"
            adjacent_label = image_path.with_suffix(".txt")
            label_path = adjacent_label if adjacent_label.is_file() else conventional_label
        pairs.append((image_path, label_path))
    return pairs, None


def read_yolo_labels(label_path: Path, image_width: int, image_height: int) -> list[dict[str, Any]]:
    if not label_path.is_file():
        raise FileNotFoundError(f"Missing label file: {label_path}")
    ground_truth = []
    text = label_path.read_text(encoding="utf-8").strip()
    if not text:
        return ground_truth
    for line_number, line in enumerate(text.splitlines(), start=1):
        fields = line.split()
        if len(fields) != 5:
            raise ValueError(f"Expected 5 YOLO label fields in {label_path}:{line_number}")
        class_id, center_x, center_y, width, height = map(float, fields)
        if not all(math.isfinite(value) for value in (class_id, center_x, center_y, width, height)):
            raise ValueError(f"Non-finite label value in {label_path}:{line_number}")
        if not class_id.is_integer() or not all(0.0 <= value <= 1.0 for value in (center_x, center_y, width, height)):
            raise ValueError(f"Invalid normalized YOLO label in {label_path}:{line_number}")
        if width <= 0.0 or height <= 0.0:
            raise ValueError(f"YOLO box width and height must be positive in {label_path}:{line_number}")
        class_id = int(class_id)
        if class_id not in {0}:
            continue
        ground_truth.append({
            "class_id": class_id,
            "box": [
                (center_x - width / 2) * image_width,
                (center_y - height / 2) * image_height,
                (center_x + width / 2) * image_width,
                (center_y + height / 2) * image_height,
            ],
        })
    return ground_truth


def average_precision(recall: list[float], precision: list[float]) -> float:
    if not recall:
        return 0.0
    recall_points = [0.0] + recall + [1.0]
    precision_points = [0.0] + precision + [0.0]
    for index in range(len(precision_points) - 2, -1, -1):
        precision_points[index] = max(precision_points[index], precision_points[index + 1])
    area = 0.0
    for index in range(len(recall_points) - 1):
        if recall_points[index + 1] != recall_points[index]:
            area += (recall_points[index + 1] - recall_points[index]) * precision_points[index + 1]
    return area


def detection_metrics(
    predictions: list[list[dict[str, Any]]],
    ground_truths: list[list[dict[str, Any]]],
    confidence_threshold: float = 0.35,
) -> dict[str, Any]:
    if len(predictions) != len(ground_truths):
        raise ValueError("Prediction and ground-truth image counts differ")
    total_gt = sum(len(items) for items in ground_truths)
    if total_gt == 0:
        return {"available": False, "reason": "Test split contains no person ground-truth boxes"}

    ap_by_iou = []
    primary_tp = primary_fp = primary_fn = 0
    for threshold_index in range(10):
        threshold = 0.5 + threshold_index * 0.05
        ordered = []
        for image_index, image_predictions in enumerate(predictions):
            for prediction in image_predictions:
                ordered.append((prediction["confidence"], image_index, prediction))
        ordered.sort(key=lambda item: item[0], reverse=True)
        matched = [set() for _ in ground_truths]
        true_positive = []
        false_positive = []
        for _, image_index, prediction in ordered:
            possible = [
                (index, iou_xyxy(prediction["box"], ground_truth["box"]))
                for index, ground_truth in enumerate(ground_truths[image_index])
                if ground_truth["class_id"] == prediction["class_id"] and index not in matched[image_index]
            ]
            best_index, best_iou = max(possible, key=lambda item: item[1], default=(-1, 0.0))
            if best_iou >= threshold:
                matched[image_index].add(best_index)
                true_positive.append(1)
                false_positive.append(0)
            else:
                true_positive.append(0)
                false_positive.append(1)

        cumulative_tp = np.cumsum(true_positive)
        cumulative_fp = np.cumsum(false_positive)
        recalls = (cumulative_tp / total_gt).tolist()
        precisions = (cumulative_tp / np.maximum(cumulative_tp + cumulative_fp, 1)).tolist()
        ap_by_iou.append(average_precision(recalls, precisions))
        if threshold_index == 0:
            measured = [
                (image_index, item)
                for image_index, image_predictions in enumerate(predictions)
                for item in image_predictions
                if item["confidence"] >= confidence_threshold
            ]
            primary_tp = 0
            primary_fp = 0
            primary_matched = [set() for _ in ground_truths]
            for image_index, prediction in sorted(measured, key=lambda item: item[1]["confidence"], reverse=True):
                possible = [
                    (gt_index, iou_xyxy(prediction["box"], ground_truth["box"]))
                    for gt_index, ground_truth in enumerate(ground_truths[image_index])
                    if ground_truth["class_id"] == prediction["class_id"]
                    and gt_index not in primary_matched[image_index]
                ]
                best_gt, best_overlap = max(possible, key=lambda item: item[1], default=(-1, 0.0))
                if best_overlap >= 0.5:
                    primary_matched[image_index].add(best_gt)
                    primary_tp += 1
                else:
                    primary_fp += 1
            primary_fn = total_gt - primary_tp

    precision_value = primary_tp / max(1, primary_tp + primary_fp)
    recall_value = primary_tp / max(1, primary_tp + primary_fn)
    f1 = 2 * precision_value * recall_value / max(1e-12, precision_value + recall_value)
    return {
        "available": True,
        "precision": precision_value,
        "recall": recall_value,
        "f1": f1,
        "map50": ap_by_iou[0],
        "map50_95": statistics.mean(ap_by_iou),
        "false_positives": primary_fp,
        "false_negatives": primary_fn,
        "ground_truth_person_boxes": total_gt,
    }


def load_accuracy_samples(
    data_yaml: Path | None,
    split: str,
    image_width: int,
    image_height: int,
) -> tuple[list[ImageSample], list[list[dict[str, Any]]], str | None]:
    if data_yaml is None:
        return [], [], "No --data-yaml was provided"
    pairs, error = split_to_images(data_yaml, split)
    if error:
        return [], [], error
    if not pairs:
        return [], [], f"No images found in '{split}' split"

    samples = []
    labels = []
    for image_path, label_path in pairs:
        frame = cv2.imread(str(image_path), cv2.IMREAD_COLOR)
        if frame is None:
            return [], [], f"Unable to decode image: {image_path}"
        try:
            ground_truth = read_yolo_labels(label_path, image_width, image_height)
        except (OSError, ValueError) as exc:
            return [], [], str(exc)
        samples.append(ImageSample(image_path.name, image_path, frame, "REAL"))
        labels.append(ground_truth)
    if not any(labels):
        return samples, labels, "No person labels found in the selected split"
    return samples, labels, None


def evaluate_model_accuracy(model: LoadedModel | LoadedBaseModel, samples: list[ImageSample], ground_truths: list[list[dict[str, Any]]],
                            image_size: int, confidence: float, iou: float) -> dict[str, Any]:
    predictions = []
    if isinstance(model, LoadedBaseModel):
        for sample in samples:
            _, detections = timed_base_prediction(model, sample.frame, image_size, 0.001, iou)
            predictions.append(detections)
    else:
        infer_request = model.compiled.create_infer_request()
        for sample in samples:
            _, detections = timed_inference(model, sample.frame, image_size, 0.001, iou, infer_request)
            predictions.append(detections)
    return detection_metrics(predictions, ground_truths, confidence)


def model_input_resolution(model: LoadedModel, fallback: int) -> tuple[int, int]:
    if model.input_layout == "NCHW":
        height = model.input_shape[2] or fallback
        width = model.input_shape[3] or fallback
    else:
        height = model.input_shape[1] or fallback
        width = model.input_shape[2] or fallback
    return int(width), int(height)


def compare_predictions(reference: list[dict[str, Any]], candidate: list[dict[str, Any]], iou_threshold: float) -> dict[str, Any]:
    matches = []
    used_reference: set[int] = set()
    used_candidate: set[int] = set()
    for candidate_index, candidate_item in enumerate(candidate):
        best = (-1, 0.0)
        for reference_index, reference_item in enumerate(reference):
            if reference_index in used_reference or reference_item["class_id"] != candidate_item["class_id"]:
                continue
            score = iou_xyxy(reference_item["box"], candidate_item["box"])
            if score > best[1]:
                best = (reference_index, score)
        if best[0] >= 0 and best[1] >= iou_threshold:
            used_reference.add(best[0])
            used_candidate.add(candidate_index)
            matches.append({
                "box_iou": best[1],
                "absolute_confidence_difference": abs(reference[best[0]]["confidence"] - candidate_item["confidence"]),
            })
    agreement = len(matches) / max(1, len(reference), len(candidate))
    return {
        "reference_model": "FP32 (agreement baseline only; not ground truth)",
        "prediction_agreement": agreement,
        "average_box_iou": safe_mean([item["box_iou"] for item in matches]),
        "mean_absolute_confidence_difference": safe_mean([item["absolute_confidence_difference"] for item in matches]),
        "additional_detections": len(candidate) - len(used_candidate),
        "missing_detections": len(reference) - len(used_reference),
        "matched_detections": len(matches),
    }


def model_compatibility(results: list[dict[str, Any]], cli_source_id: str | None) -> dict[str, Any]:
    available = [item for item in results if item.get("status") == "ok"]
    missing = [name for name in MODEL_PATHS if not any(item["name"] == name for item in available)]
    if missing:
        return {"comparable": False, "reason": f"Missing or unusable model(s): {', '.join(missing)}", "missing_models": missing}
    architectures = {item.get("architecture") for item in available}
    class_sets = {json.dumps(item.get("class_names", {}), sort_keys=True) for item in available}
    input_shapes = {json.dumps(item.get("input_dimensions"), sort_keys=True) for item in available}
    if len(architectures) != 1 or "unknown" in architectures:
        return {"comparable": False, "reason": "Model architectures are not verified as equal", "missing_models": []}
    if len(class_sets) != 1 or any(not item.get("class_names") for item in available):
        return {"comparable": False, "reason": "Class metadata differs between model variants", "missing_models": []}
    if len(input_shapes) != 1 or any(not item.get("input_dimensions") or any(dimension is None for dimension in item["input_dimensions"]) for item in available):
        return {"comparable": False, "reason": "Input tensor dimensions differ between model variants", "missing_models": []}
    base = next(item for item in available if item["name"] == "BASE")
    base_sha = base.get("weights_sha256") or base.get("source_model_id")
    if not isinstance(base_sha, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", base_sha):
        return {"comparable": False, "reason": "BASE SHA256 is unavailable; common weight provenance cannot be verified", "missing_models": []}

    def matches_base_sha(value: Any) -> bool:
        if not isinstance(value, str):
            return False
        hashes = re.findall(r"[0-9a-fA-F]{64}", value)
        return bool(hashes) and hashes[-1].casefold() == base_sha.casefold()

    if cli_source_id and not matches_base_sha(cli_source_id):
        return {"comparable": False, "reason": "--source-id does not match the SHA256 of Model/best.pt", "missing_models": []}
    unverified = [item["name"] for item in available if not matches_base_sha(item.get("source_model_id"))]
    if unverified:
        return {
            "comparable": False,
            "reason": f"Source provenance is not verified against BASE SHA256 for: {', '.join(unverified)}; OpenVINO metadata must record the source hash",
            "missing_models": [],
            "base_sha256": base_sha,
        }
    return {
        "comparable": True,
        "reason": None,
        "missing_models": [],
        "source_model_id": base_sha,
        "base_sha256": base_sha,
    }


def choose_winner(results: list[dict[str, Any]], compatibility: dict[str, Any], accuracy_available: bool) -> dict[str, Any]:
    if not compatibility.get("comparable"):
        return {"winner": None, "reason": compatibility.get("reason")}
    if not accuracy_available:
        return {"winner": None, "reason": "Ground-truth accuracy is unavailable; performance-only results cannot determine the overall winner"}

    candidates = [
        item for item in results
        if item.get("status") == "ok" and (item.get("accuracy") or {}).get("available")
    ]
    if {item.get("name") for item in candidates} != set(MODEL_PATHS):
        return {"winner": None, "reason": "All four models need valid accuracy and performance results"}
    if any(not isinstance(item.get("accuracy", {}).get("map50_95"), (int, float)) for item in candidates):
        return {"winner": None, "reason": "All four models need valid mAP50-95 values"}
    if any(not isinstance(item.get("pipeline_latency_mean_ms"), (int, float)) or item["pipeline_latency_mean_ms"] <= 0 for item in candidates):
        return {"winner": None, "reason": "All four models need valid pipeline latency"}
    if any(not isinstance(item.get("resources", {}).get("process_ram_avg_mb"), (int, float)) or item["resources"]["process_ram_avg_mb"] <= 0 for item in candidates):
        return {"winner": None, "reason": "All four models need valid process RAM measurements"}

    fastest = min(item["pipeline_latency_mean_ms"] for item in candidates)
    min_ram = min(item["resources"]["process_ram_avg_mb"] for item in candidates)
    def score(item):
        accuracy = item["accuracy"]["map50_95"]
        speed = fastest / item["pipeline_latency_mean_ms"] if item["pipeline_latency_mean_ms"] else 0.0
        memory = min_ram / item["resources"]["process_ram_avg_mb"] if item["resources"]["process_ram_avg_mb"] else 0.0
        return 0.60 * accuracy + 0.25 * speed + 0.15 * memory
    selected = max(candidates, key=score)
    return {
        "winner": selected["name"],
        "reason": "Balanced score: 60% mAP50-95, 25% relative pipeline speed, 15% relative process RAM",
        "score": score(selected),
    }


def performance_leaders(results: list[dict[str, Any]]) -> dict[str, Any]:
    available = [item for item in results if item.get("status") == "ok"]
    metrics = {
        "fastest_inference": ("inference_latency_mean_ms", min),
        "lowest_pipeline_p95": ("pipeline_p95_ms", min),
        "highest_pipeline_throughput": ("pipeline_throughput_images_per_second", max),
        "lowest_process_ram": ("process_ram_avg_mb", min),
        "lowest_process_cpu": ("process_cpu_avg_percent", min),
        "smallest_model": ("model_size_mb", min),
    }
    leaders = {}
    for label, (field, reducer) in metrics.items():
        candidates = []
        for item in available:
            value = item.get("resources", {}).get(field) if field.startswith("process_") else item.get(field)
            if field == "pipeline_p95_ms":
                values = [
                    repetition["timings"]["pipeline_ms"].get("p95_ms")
                    for repetition in item.get("repetitions", [])
                ]
                values = [value for value in values if value is not None]
                value = safe_mean(values)
            if isinstance(value, (int, float)) and math.isfinite(value):
                candidates.append((item["name"], float(value)))
        leaders[label] = (
            {"model": reducer(candidates, key=lambda pair: pair[1])[0],
             "value": reducer(candidates, key=lambda pair: pair[1])[1],
             "scope": "available models only; not a global recommendation"}
            if candidates else None
        )

    agreement_candidates = [
        (item["name"], item.get("prediction_agreement_vs_fp32", {}).get("mean_agreement"))
        for item in available
        if item["name"] != "FP32"
    ]
    agreement_candidates = [item for item in agreement_candidates if isinstance(item[1], (int, float))]
    leaders["highest_prediction_agreement_vs_fp32"] = (
        {"model": max(agreement_candidates, key=lambda pair: pair[1])[0],
         "value": max(agreement_candidates, key=lambda pair: pair[1])[1],
         "scope": "agreement only; FP32 is not ground truth"}
        if agreement_candidates else None
    )
    return leaders


def benchmark_entry(model_name: str, model_dir: Path, samples: list[ImageSample], device: str,
                    warmup: int, iterations: int, repetitions: int, image_size: int,
                    confidence: float, iou: float, source_id: str | None
                    ) -> tuple[dict[str, Any], LoadedModel | LoadedBaseModel | None]:
    if model_name == "BASE":
        try:
            loaded_base = load_base_model(model_dir, device, image_size)
            result = benchmark_loaded_base(
                loaded_base, samples, warmup, iterations, repetitions, image_size, confidence, iou
            )
            return result, loaded_base
        except Exception as exc:
            return {
                "name": model_name,
                "status": "load_or_inference_error",
                "model_dir": str(model_dir),
                "error": f"{type(exc).__name__}: {exc}",
            }, None
    xml_path, file_error = find_model_files(model_dir)
    if file_error:
        return {"name": model_name, "status": "missing", "model_dir": str(model_dir), "error": file_error}, None
    try:
        loaded = load_openvino_model(model_name, model_dir, device, source_id)
    except Exception as exc:
        return {"name": model_name, "status": "load_or_compile_error", "model_dir": str(model_dir), "xml_path": str(xml_path), "error": f"{type(exc).__name__}: {exc}"}, None

    try:
        result = benchmark_loaded_model(loaded, samples, warmup, iterations, repetitions, image_size, confidence, iou)
        result["accuracy"] = None
        return result, loaded
    except Exception as exc:
        return {
            "name": model_name,
            "status": "inference_error",
            "model_dir": str(model_dir),
            "xml_path": str(xml_path),
            "architecture": loaded.architecture,
            "weight_storage_precision": loaded.storage_precision,
            "error": f"{type(exc).__name__}: {exc}",
        }, loaded


def bar_chart(results: list[dict[str, Any]], field: str, title: str, ylabel: str, output: Path) -> bool:
    if plt is None:
        return False
    rows = [item for item in results if item.get("status") == "ok" and isinstance(item.get(field), (int, float)) and math.isfinite(item[field])]
    if not rows:
        return False
    fig, axis = plt.subplots(figsize=(8, 4.5))
    axis.bar([item["name"] for item in rows], [item[field] for item in rows], color="#2D7D78")
    axis.set_title(title)
    axis.set_ylabel(ylabel)
    axis.grid(axis="y", alpha=0.25)
    fig.tight_layout()
    fig.savefig(output, dpi=150)
    plt.close(fig)
    return True


def generate_plots(results: list[dict[str, Any]], output_dir: Path) -> dict[str, str]:
    plots = {
        "latency_comparison.png": ("pipeline_latency_mean_ms", "Mean pipeline latency", "ms"),
        "fps_comparison.png": ("pipeline_throughput_images_per_second", "Pipeline throughput", "images/second"),
        "ram_comparison.png": ("resources.process_ram_avg_mb", "Mean process RAM", "MB"),
        "cpu_comparison.png": ("resources.process_cpu_avg_percent", "Mean Python process CPU", "% of total machine capacity"),
        "model_size_comparison.png": ("model_size_mb", "Model size", "MB"),
    }
    generated = {}
    for filename, (field, title, ylabel) in plots.items():
        if field.startswith("resources."):
            resource_key = field.split(".", 1)[1]
            shallow_results = [dict(item, _plot_value=item.get("resources", {}).get(resource_key)) for item in results]
            plotted = bar_chart(shallow_results, "_plot_value", title, ylabel, output_dir / filename)
        else:
            plotted = bar_chart(results, field, title, ylabel, output_dir / filename)
        if plotted:
            generated[filename] = "generated from measured data"

    accuracy_rows = [
        item for item in results
        if item.get("status") == "ok" and (item.get("accuracy") or {}).get("available")
    ]
    if accuracy_rows and plt is not None:
        accuracy_metrics = ("precision", "recall", "f1", "map50", "map50_95")
        x = np.arange(len(accuracy_rows))
        width = 0.15
        fig, axis = plt.subplots(figsize=(9, 5))
        for index, metric in enumerate(accuracy_metrics):
            axis.bar(
                x + (index - 2) * width,
                [item["accuracy"].get(metric, 0.0) for item in accuracy_rows],
                width,
                label=metric,
            )
        axis.set_xticks(x, [item["name"] for item in accuracy_rows])
        axis.set_ylim(0, 1)
        axis.set_ylabel("Score")
        axis.set_title("Detection metrics on labeled ground truth")
        axis.legend()
        axis.grid(axis="y", alpha=0.25)
        fig.tight_layout()
        fig.savefig(output_dir / "accuracy_comparison.png", dpi=150)
        plt.close(fig)
        generated["accuracy_comparison.png"] = "generated from labeled ground truth"

        fig, axis = plt.subplots(figsize=(7, 5))
        axis.scatter(
            [item["pipeline_throughput_images_per_second"] for item in accuracy_rows],
            [item["accuracy"]["map50_95"] for item in accuracy_rows],
        )
        for item in accuracy_rows:
            axis.annotate(item["name"], (item["pipeline_throughput_images_per_second"], item["accuracy"]["map50_95"]))
        axis.set_xlabel("Pipeline throughput (images/second)")
        axis.set_ylabel("mAP50-95")
        axis.set_title("Accuracy vs throughput")
        axis.grid(alpha=0.25)
        fig.tight_layout()
        fig.savefig(output_dir / "accuracy_vs_fps.png", dpi=150)
        plt.close(fig)
        generated["accuracy_vs_fps.png"] = "generated from labeled ground truth"
    return generated


def environment_report(core: ov.Core, device: str) -> dict[str, Any]:
    try:
        import openvino
        openvino_version = openvino.__version__
    except Exception:
        openvino_version = "unknown"
    try:
        import cv2 as cv
        opencv_version = cv.__version__
    except Exception:
        opencv_version = "unknown"
    try:
        import numpy
        numpy_version = numpy.__version__
    except Exception:
        numpy_version = "unknown"
    try:
        import psutil as ps
        psutil_version = ps.__version__
    except Exception:
        psutil_version = "unknown"
    try:
        import ultralytics
        ultralytics_version = ultralytics.__version__
    except Exception:
        ultralytics_version = "not installed"
    return {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "processor": platform.processor() or "N/A",
        "logical_cpu_count": psutil.cpu_count(logical=True),
        "physical_cpu_count": psutil.cpu_count(logical=False),
        "ram_total_mb": round(psutil.virtual_memory().total / (1024 * 1024), 2),
        "openvino": openvino_version,
        "ultralytics": ultralytics_version,
        "numpy": numpy_version,
        "opencv": opencv_version,
        "psutil": psutil_version,
        "requested_device": device,
        "available_openvino_devices": openvino_devices(core),
    }


def metric_table(results: list[dict[str, Any]]) -> str:
    columns = ["Metric", "BASE", "FP32", "FP16", "INT8"]
    fields = [
        ("Model status", "status"),
        ("Weight storage precision", "weight_storage_precision"),
        ("Runtime execution precision", "runtime_execution_precision"),
        ("Execution device", "execution_devices"),
        ("Input dimensions", "input_dimensions"),
        ("Class count", "class_count"),
        ("Model size (MB)", "model_size_mb"),
        ("Model load (ms)", "model_loading_ms"),
        ("Compile (ms)", "model_compilation_ms"),
        ("OpenVINO inference-only avg (ms)", "inference_latency_mean_ms"),
        ("BASE YOLO.predict() total avg (ms)", "predict_call_latency_mean_ms"),
        ("Inference P50 (ms)", "inference_p50_ms"),
        ("Inference P90 (ms)", "inference_p90_ms"),
        ("Inference P95 (ms)", "inference_p95_ms"),
        ("Inference P99 (ms)", "inference_p99_ms"),
        ("Pipeline avg (ms)", "pipeline_latency_mean_ms"),
        ("Pipeline P50 (ms)", "pipeline_p50_ms"),
        ("Pipeline P90 (ms)", "pipeline_p90_ms"),
        ("Pipeline P95 (ms)", "pipeline_p95_ms"),
        ("Pipeline P99 (ms)", "pipeline_p99_ms"),
        ("Pipeline FPS", "pipeline_throughput_images_per_second"),
        ("Process CPU avg (%)", "process_cpu_avg_percent"),
        ("Process CPU max (%)", "process_cpu_max_percent"),
        ("Process RAM avg (MB)", "process_ram_avg_mb"),
        ("Process RAM max (MB)", "process_ram_max_mb"),
        ("Precision (real GT)", "precision"),
        ("Recall (real GT)", "recall"),
        ("F1 (real GT)", "f1"),
        ("mAP50 (real GT)", "map50"),
        ("mAP50-95 (real GT)", "map50_95"),
        ("Prediction agreement vs FP32", "prediction_agreement"),
    ]
    by_name = {item["name"]: item for item in results}
    table_rows = []
    for label, key in fields:
        cells = [label]
        for name in MODEL_ORDER:
            item = by_name.get(name, {})
            value = item.get(key)
            if key in {"precision", "recall", "f1", "map50", "map50_95"}:
                accuracy = item.get("accuracy") or {}
                value = accuracy.get(key) if accuracy.get("available") else None
            elif key == "prediction_agreement":
                value = item.get("prediction_agreement_vs_fp32", {}).get("mean_agreement")
            elif key == "predict_call_latency_mean_ms":
                value = item.get("pipeline_latency_mean_ms") if item.get("name") == "BASE" else None
            elif key in {"process_cpu_avg_percent", "process_cpu_max_percent", "process_ram_avg_mb", "process_ram_max_mb"}:
                value = item.get("resources", {}).get(key)
            elif key == "pipeline_p95_ms":
                repeat_values = [rep.get("timings", {}).get("pipeline_ms", {}).get("p95_ms") for rep in item.get("repetitions", [])]
                values = [value for value in repeat_values if value is not None]
                value = safe_mean(values)
            elif key.startswith(("inference_p", "pipeline_p")):
                timing_name, percentile_name = key.removesuffix("_ms").rsplit("_", 1)
                repeat_values = [
                    repetition.get("timings", {}).get(f"{timing_name}_ms", {}).get(f"{percentile_name}_ms")
                    for repetition in item.get("repetitions", [])
                ]
                values = [value for value in repeat_values if value is not None]
                value = safe_mean(values)
            cells.append("N/A" if value is None else str(round(value, 3) if isinstance(value, float) else value))
        table_rows.append(cells)
    widths = [max(len(str(row[index])) for row in [columns] + table_rows) for index in range(len(columns))]
    line = "+".join("-" * (width + 2) for width in widths)
    def render(row):
        return "|".join(f" {str(value):<{widths[index]}} " for index, value in enumerate(row))
    return "\n".join([line, render(columns), line] + [render(row) for row in table_rows] + [line])


def write_outputs(results: list[dict[str, Any]], report: dict[str, Any], output_dir: Path) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    csv_path = output_dir / "benchmark_results.csv"
    fieldnames = [
        "model", "status", "architecture", "class_count", "input_dimensions", "storage_precision",
        "execution_precision", "device", "repetition", "samples", "inference_mean_ms", "inference_stdev_ms",
        "inference_p50_ms", "inference_p90_ms", "inference_p95_ms", "inference_p99_ms",
        "pipeline_mean_ms", "pipeline_stdev_ms", "pipeline_p50_ms", "pipeline_p95_ms", "pipeline_p99_ms",
        "preprocessing_mean_ms", "postprocessing_mean_ms", "fps_inference", "throughput_pipeline_images_s",
        "model_size_mb", "model_load_ms", "model_compile_ms", "execution_device",
        "process_cpu_avg_percent", "process_cpu_max_percent", "process_ram_avg_mb", "process_ram_max_mb",
        "gpu_utilization_avg_percent", "gpu_memory_max_mb", "precision", "recall", "f1", "map50", "map50_95",
        "weights_sha256", "weights_bin_sha256", "source_model_id", "predict_call_mean_ms", "pipeline_definition", "error",
    ]
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for item in results:
            if item.get("status") != "ok":
                row = {field: "N/A" for field in fieldnames}
                row.update({"model": item.get("name"), "status": item.get("status"), "error": item.get("error")})
                writer.writerow(row)
                continue
            accuracy = item.get("accuracy") or {}
            resources = item.get("resources", {})
            for repetition in item.get("repetitions", []):
                timings = repetition["timings"]
                inference = timings.get("inference_ms", {})
                pipeline = timings["pipeline_ms"]
                row = {
                    "model": item["name"],
                    "status": item["status"],
                    "architecture": item.get("architecture"),
                    "class_count": item.get("class_count"),
                    "input_dimensions": json.dumps(item.get("input_dimensions")),
                    "storage_precision": item.get("weight_storage_precision"),
                    "execution_precision": item.get("runtime_execution_precision"),
                    "device": ",".join(item.get("execution_devices", [])),
                    "repetition": repetition["repetition"],
                    "samples": repetition["samples_measured"],
                    "inference_mean_ms": inference.get("mean_ms"),
                    "inference_stdev_ms": inference.get("stdev_ms"),
                    "inference_p50_ms": inference.get("p50_ms"),
                    "inference_p90_ms": inference.get("p90_ms"),
                    "inference_p95_ms": inference.get("p95_ms"),
                    "inference_p99_ms": inference.get("p99_ms"),
                    "pipeline_mean_ms": pipeline["mean_ms"],
                    "pipeline_stdev_ms": pipeline["stdev_ms"],
                    "pipeline_p50_ms": pipeline["p50_ms"],
                    "pipeline_p95_ms": pipeline["p95_ms"],
                    "pipeline_p99_ms": pipeline["p99_ms"],
                    "preprocessing_mean_ms": timings.get("preprocessing_ms", {}).get("mean_ms"),
                    "postprocessing_mean_ms": timings.get("postprocessing_ms", {}).get("mean_ms"),
                    "fps_inference": 1000 / inference["mean_ms"] if inference.get("mean_ms") else None,
                    "throughput_pipeline_images_s": 1000 / pipeline["mean_ms"] if pipeline["mean_ms"] else None,
                    "model_size_mb": item["model_size_mb"],
                    "model_load_ms": item["model_loading_ms"],
                    "model_compile_ms": item["model_compilation_ms"],
                    "execution_device": ",".join(item["execution_devices"]),
                    "process_cpu_avg_percent": resources.get("process_cpu_avg_percent"),
                    "process_cpu_max_percent": resources.get("process_cpu_max_percent"),
                    "process_ram_avg_mb": resources.get("process_ram_avg_mb"),
                    "process_ram_max_mb": resources.get("process_ram_max_mb"),
                    "gpu_utilization_avg_percent": resources.get("gpu_utilization_avg_percent"),
                    "gpu_memory_max_mb": resources.get("gpu_memory_max_mb"),
                    "precision": accuracy.get("precision"),
                    "recall": accuracy.get("recall"),
                    "f1": accuracy.get("f1"),
                    "map50": accuracy.get("map50"),
                    "map50_95": accuracy.get("map50_95"),
                    "weights_sha256": item.get("source_model_id"),
                    "weights_bin_sha256": item.get("weights_bin_sha256"),
                    "source_model_id": item.get("source_model_id"),
                    "predict_call_mean_ms": timings.get("predict_call_ms", {}).get("mean_ms"),
                    "pipeline_definition": (
                        "Ultralytics YOLO.predict wall time incl. internal preprocessing/inference/postprocessing"
                        if item["name"] == "BASE" else "OpenVINO preprocessing + infer + postprocessing"
                    ),
                }
                writer.writerow({key: "N/A" if value is None else value for key, value in row.items()})

    (output_dir / "benchmark_summary.json").write_text(
        json.dumps(as_json_value(report), indent=2, ensure_ascii=False, allow_nan=False),
        encoding="utf-8",
    )
    lines = [
        "Intel Drone Vision — YOLO11n PyTorch/OpenVINO benchmark",
        f"Timestamp UTC: {report['environment']['timestamp_utc']}",
        f"Requested device: {report['environment']['requested_device']}",
        f"Data type: {report['data']['type']}",
        f"Images: {report['data']['image_count']}",
        f"Accuracy evaluation: {report['accuracy']['status']} — {report['accuracy']['reason']}",
        "",
        metric_table(results),
        "",
        "Model availability:",
    ]
    for item in results:
        lines.append(f"- {item['name']}: {item['status']} — {item.get('error', 'loaded and benchmarked')}")
    lines.extend([
        "",
        f"Comparison valid: {report['comparability']['comparable']}",
        f"Comparability note: {report['comparability']['reason'] or 'Common source model verified'}",
        f"Overall winner: {report['selection']['winner'] or 'N/A'}",
        f"Selection note: {report['selection']['reason']}",
        "",
        "Performance leaders (available models only; not a global recommendation):",
    ])
    for metric, leader in report.get("performance_leaders", {}).items():
        if leader:
            lines.append(f"- {metric}: {leader['model']} ({leader['value']})")
        else:
            lines.append(f"- {metric}: N/A")
    lines.extend([
        "",
        "Metric definitions:",
        "- Inference latency measures OpenVINO infer_request.infer only; it excludes model load/compile and preprocessing/postprocessing.",
        "- Pipeline latency is preprocessing + inference + postprocessing for one sequential image.",
        "- BASE pipeline latency is wall time around Ultralytics YOLO.predict() and detection conversion; it includes Ultralytics preprocessing, PyTorch execution and postprocessing. BASE internal inference-only latency is N/A because its definition is not equivalent to OpenVINO infer_request.infer.",
        "- BASE model load includes constructing the Ultralytics YOLO object and moving it to the selected PyTorch device; OpenVINO load and compile are reported separately.",
        "- BASE provenance is its best.pt SHA256. OpenVINO provenance is verified only when each model metadata file records that exact source hash; --source-id cannot substitute for missing metadata.",
        "- FPS inference = 1000 / mean inference latency; pipeline throughput = 1000 / mean pipeline latency.",
        "- Process CPU is normalized to total logical-machine capacity. RAM is the Python process RSS.",
        "- Process RSS is not model-exclusive: all successfully loaded variants remain resident during sequential measurements, so CPU/RAM values describe this shared benchmark process.",
        "- GPU metrics come from nvidia-smi system telemetry only when the compiled execution device is GPU; they may include other processes.",
        "- Synthetic data, when used, is performance-only and never supplies accuracy ground truth.",
    ])
    (output_dir / "benchmark_report.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="YOLO11n PyTorch BASE and OpenVINO FP32/FP16/INT8 benchmark")
    parser.add_argument("--device", default="CPU", help="OpenVINO device name, e.g. CPU, GPU.0, GPU.1 or NPU")
    parser.add_argument("--images-dir", type=Path, help="Use images from this file or directory")
    parser.add_argument("--data-yaml", type=Path, help="YOLO dataset YAML for labeled accuracy evaluation")
    parser.add_argument("--split", default="test", choices=("test", "val"), help="Labeled split used for accuracy")
    parser.add_argument("--warmup", type=int, default=20)
    parser.add_argument("--iterations", type=int, default=100)
    parser.add_argument("--repetitions", "--repeats", type=int, default=3)
    parser.add_argument("--imgsz", type=int, default=640)
    parser.add_argument("--max-images", type=int, default=32, help="Maximum common images; 0 means no limit")
    parser.add_argument("--conf", type=float, default=0.35)
    parser.add_argument("--iou", type=float, default=0.45)
    parser.add_argument("--source-id", help="Expected SHA256 identifier; does not replace OpenVINO metadata provenance")
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_RESULTS)
    return parser.parse_args(argv)


def run_benchmark(args: argparse.Namespace) -> dict[str, Any]:
    if args.warmup < 0 or args.iterations < 1 or args.repetitions < 1 or args.imgsz < 1:
        raise ValueError("warmup must be >= 0; iterations, repetitions and imgsz must be positive")
    core = ov.Core()
    environment = environment_report(core, args.device)
    samples = choose_images(PROJECT_ROOT, args.images_dir, args.max_images)

    results = []
    loaded_models: dict[str, LoadedModel | LoadedBaseModel] = {}
    available_device_names = {item["device"] for item in environment["available_openvino_devices"]}
    for name, model_dir in MODEL_PATHS.items():
        if name == "BASE":
            if not model_dir.is_file():
                results.append({"name": name, "status": "missing", "model_dir": str(model_dir), "error": f"BASE PyTorch weights not found: {model_dir}"})
                continue
            try:
                loaded_models[name] = load_base_model(model_dir, args.device, args.imgsz)
            except Exception as exc:
                results.append({"name": name, "status": "load_error", "model_dir": str(model_dir), "error": f"{type(exc).__name__}: {exc}"})
            continue
        _, model_error = find_model_files(model_dir)
        if model_error:
            results.append({"name": name, "status": "missing", "model_dir": str(model_dir), "error": model_error})
            continue
        if not any(device == args.device or device.startswith(args.device + ".") for device in available_device_names):
            results.append({"name": name, "status": "device_unavailable", "model_dir": str(model_dir), "error": f"OpenVINO device {args.device!r} is not available; detected {sorted(available_device_names)}"})
            continue
        try:
            loaded = load_openvino_model(name, model_dir, args.device, args.source_id)
        except Exception as exc:
            results.append({"name": name, "status": "load_or_compile_error", "model_dir": str(model_dir), "error": f"{type(exc).__name__}: {exc}"})
            continue
        loaded_models[name] = loaded

    dataset_yaml = args.data_yaml
    if dataset_yaml is None:
        default_yaml = PROJECT_ROOT / "datasets" / "yolo_dataset" / "dataset.yaml"
        dataset_yaml = default_yaml if default_yaml.is_file() else None
    if dataset_yaml is not None and not dataset_yaml.is_absolute():
        dataset_yaml = PROJECT_ROOT / dataset_yaml

    spatial_shapes = {model_input_resolution(model, args.imgsz) for model in loaded_models.values()}
    accuracy_samples: list[ImageSample] = []
    ground_truths: list[list[dict[str, Any]]] = []
    accuracy_error = "No dataset YAML or compilable models available"
    accuracy_width = accuracy_height = args.imgsz
    if len(spatial_shapes) == 1:
        accuracy_width, accuracy_height = next(iter(spatial_shapes))
        accuracy_samples, ground_truths, accuracy_error = load_accuracy_samples(
            dataset_yaml, args.split, accuracy_width, accuracy_height
        )
        if not args.images_dir and not accuracy_error:
            samples = accuracy_samples
    elif len(spatial_shapes) > 1:
        accuracy_error = "Model input dimensions differ; a single comparable ground-truth evaluation is invalid"

    data_type = "REAL"
    if not samples and loaded_models:
        samples = [deterministic_synthetic_sample(args.imgsz)]
        data_type = "SYNTHETIC — PERFORMANCE ONLY"
    elif samples:
        data_type = "REAL"
    else:
        data_type = "NONE"

    results_by_name = {item["name"]: item for item in results}
    for name, loaded in loaded_models.items():
        try:
            if isinstance(loaded, LoadedBaseModel):
                result = benchmark_loaded_base(
                    loaded, samples, args.warmup, args.iterations, args.repetitions,
                    args.imgsz, args.conf, args.iou,
                )
            else:
                result = benchmark_loaded_model(
                    loaded, samples, args.warmup, args.iterations, args.repetitions,
                    args.imgsz, args.conf, args.iou,
                )
        except Exception as exc:
            result = {
                "name": name,
                "status": "inference_error",
                "model_dir": str(loaded.model_dir),
                "model_path": str(loaded.model_path) if isinstance(loaded, LoadedBaseModel) else None,
                "xml_path": None if isinstance(loaded, LoadedBaseModel) else str(loaded.xml_path),
                "architecture": loaded.architecture,
                "weight_storage_precision": loaded.storage_precision,
                "error": f"{type(exc).__name__}: {exc}",
            }
        results_by_name[name] = result

    accuracy_status = {"status": "unavailable", "reason": accuracy_error}
    if dataset_yaml and not accuracy_error:
        successful_accuracy_models = 0
        accuracy_model_errors = {}
        for name, loaded in loaded_models.items():
            item = results_by_name.get(name)
            if item and item.get("status") == "ok":
                try:
                    item["accuracy"] = evaluate_model_accuracy(
                        loaded, accuracy_samples, ground_truths, args.imgsz, args.conf, args.iou
                    )
                    if item["accuracy"].get("available"):
                        successful_accuracy_models += 1
                    else:
                        accuracy_model_errors[name] = item["accuracy"].get("reason", "accuracy unavailable")
                except Exception as exc:
                    item["accuracy"] = {"available": False, "reason": f"{type(exc).__name__}: {exc}"}
                    accuracy_model_errors[name] = item["accuracy"]["reason"]
        accuracy_status = {
            "status": "available" if successful_accuracy_models == len(MODEL_ORDER) and len(loaded_models) == len(MODEL_ORDER) else "partial",
            "reason": None if successful_accuracy_models == len(MODEL_ORDER) else "Accuracy is not valid for all four models",
            "image_count": len(accuracy_samples),
            "ground_truth_person_boxes": sum(len(items) for items in ground_truths),
            "split": args.split,
            "model_errors": accuracy_model_errors,
        }

    results = [results_by_name.get(name, {"name": name, "status": "missing", "error": "No model result"}) for name in MODEL_PATHS]
    fp32 = results_by_name.get("FP32", {})
    reference_predictions = fp32.get("predictions", {}) if fp32.get("status") == "ok" else {}
    for result in results:
        if result.get("name") == "FP32" or result.get("status") != "ok":
            continue
        comparisons = []
        candidate_predictions = result.get("predictions", {})
        for sample_name in sorted(set(reference_predictions) & set(candidate_predictions)):
            comparisons.append(compare_predictions(reference_predictions[sample_name], candidate_predictions[sample_name], args.iou))
        result["prediction_agreement_vs_fp32"] = {
            "status": "agreement only; FP32 is not ground truth",
            "matched_images": len(comparisons),
            "mean_agreement": safe_mean([entry["prediction_agreement"] for entry in comparisons]),
            "mean_confidence_difference": safe_mean([entry["mean_absolute_confidence_difference"] for entry in comparisons if entry["mean_absolute_confidence_difference"] is not None]),
            "additional_detections": sum(entry["additional_detections"] for entry in comparisons),
            "missing_detections": sum(entry["missing_detections"] for entry in comparisons),
        }

    compatibility = model_compatibility(results, args.source_id)
    selection = choose_winner(results, compatibility, accuracy_status["status"] == "available")
    report = {
        "schema_version": 1,
        "environment": environment,
        "configuration": {
            "warmup": args.warmup,
            "iterations_per_repetition": args.iterations,
            "repetitions": args.repetitions,
            "image_size": args.imgsz,
            "confidence_threshold": args.conf,
            "iou_threshold": args.iou,
            "measurement_order": list(MODEL_PATHS),
            "timing_definition": {
                "BASE": "Wall time around Ultralytics YOLO.predict() and detection conversion; includes preprocessing, PyTorch execution, and postprocessing; load excluded",
                "OpenVINO": "Sequential preprocessing + infer_request.infer + output processing/NMS; load and compile excluded",
                "inference_latency_comparable": False,
            },
        },
        "data": {
            "type": data_type,
            "image_count": len(samples),
            "images": [sample.name for sample in samples],
            "synthetic_seed": 1701 if data_type.startswith("SYNTHETIC") else None,
            "accuracy_not_computed_on_synthetic": data_type.startswith("SYNTHETIC"),
        },
        "accuracy": accuracy_status,
        "comparability": compatibility,
        "selection": selection,
        "performance_leaders": performance_leaders(results),
        "results": results,
        "plots": {},
    }
    output_dir = args.output_dir if args.output_dir.is_absolute() else PROJECT_ROOT / args.output_dir
    output_dir.mkdir(parents=True, exist_ok=True)
    plots = generate_plots(results, output_dir)
    report["plots"] = plots
    write_outputs(results, report, output_dir)
    return report


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        report = run_benchmark(args)
    except Exception as exc:
        print(f"Benchmark could not start: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    print(metric_table(report["results"]))
    print(f"\nDATA TYPE: {report['data']['type']}")
    print(f"Accuracy: {report['accuracy']['status']} — {report['accuracy']['reason']}")
    for item in report["results"]:
        if item.get("status") != "ok":
            print(f"{item['name']}: {item.get('status')} — {item.get('error', 'N/A')}")
    print(f"Overall winner: {report['selection']['winner'] or 'N/A'} — {report['selection']['reason']}")
    output_dir = args.output_dir if args.output_dir.is_absolute() else PROJECT_ROOT / args.output_dir
    print(f"Results: {output_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
