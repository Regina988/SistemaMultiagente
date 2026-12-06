
import argparse
from pathlib import Path

from ultralytics import YOLO


PROJECT_ROOT = Path(__file__).resolve().parent
DEFAULT_WEIGHTS = PROJECT_ROOT / "runs" / "detect" / "person_unity" / "weights" / "best.pt"


def parse_args():
    parser = argparse.ArgumentParser(
        description="Export trained YOLO weights to OpenVINO precisions."
    )
    parser.add_argument(
        "--weights",
        type=Path,
        default=DEFAULT_WEIGHTS,
        help=f"PyTorch weights (default: {DEFAULT_WEIGHTS})",
    )
    parser.add_argument(
        "--precision",
        choices=("fp32", "fp16", "int8", "all"),
        default="all",
        help="Precision to export; INT8 calibration uses the dataset YAML.",
    )
    parser.add_argument("--data", type=Path, help="Dataset YAML, required for INT8 calibration.")
    parser.add_argument("--imgsz", type=int, default=640)
    return parser.parse_args()


def main():
    args = parse_args()
    weights = args.weights if args.weights.is_absolute() else PROJECT_ROOT / args.weights
    data = args.data if args.data is None or args.data.is_absolute() else PROJECT_ROOT / args.data

    if not weights.is_file():
        raise SystemExit(f"Weights file not found: {weights}")

    precisions = ("fp32", "fp16", "int8") if args.precision == "all" else (args.precision,)
    if "int8" in precisions and (data is None or not data.is_file()):
        raise SystemExit("INT8 export requires an existing --data dataset YAML for calibration.")

    model = YOLO(str(weights))
    for precision in precisions:
        print(f"Exporting {weights.name} as OpenVINO {precision.upper()}...")
        model.export(
            format="openvino",
            imgsz=args.imgsz,
            half=precision == "fp16",
            int8=precision == "int8",
            data=str(data) if precision == "int8" else None,
            project=str(PROJECT_ROOT / "models"),
            name=f"person_{precision}",
        )

    print("Export completed!")


if __name__ == "__main__":
    main()
