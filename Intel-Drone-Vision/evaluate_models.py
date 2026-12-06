import argparse
import csv
from pathlib import Path

from ultralytics import YOLO


PROJECT_ROOT = Path(__file__).resolve().parent


def parse_args():
    parser = argparse.ArgumentParser(
        description="Evaluate exported model variants on one fixed dataset split."
    )
    parser.add_argument("--data", type=Path, required=True, help="Dataset YAML file.")
    parser.add_argument(
        "--models",
        nargs="+",
        type=Path,
        required=True,
        help="OpenVINO model directories to compare.",
    )
    parser.add_argument("--split", choices=("val", "test"), default="test")
    parser.add_argument("--imgsz", type=int, default=640)
    parser.add_argument("--output", type=Path, default=PROJECT_ROOT / "model_comparison.csv")
    return parser.parse_args()


def main():
    args = parse_args()
    data = args.data if args.data.is_absolute() else PROJECT_ROOT / args.data
    if not data.is_file():
        raise SystemExit(f"Dataset YAML not found: {data}")

    rows = []
    for model_path in args.models:
        model_path = model_path if model_path.is_absolute() else PROJECT_ROOT / model_path
        if not model_path.exists():
            raise SystemExit(f"Model not found: {model_path}")
        metrics = YOLO(str(model_path), task="detect").val(
            data=str(data),
            split=args.split,
            imgsz=args.imgsz,
            plots=False,
        )
        rows.append({
            "model": model_path.name,
            "precision": float(metrics.box.mp),
            "recall": float(metrics.box.mr),
            "map50": float(metrics.box.map50),
            "map50_95": float(metrics.box.map),
            "inference_ms": float(metrics.speed.get("inference", 0.0)),
        })

    output = args.output if args.output.is_absolute() else PROJECT_ROOT / args.output
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", newline="", encoding="utf-8") as csv_file:
        writer = csv.DictWriter(csv_file, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)

    print(f"Comparison written to {output}")
    for row in rows:
        print(
            f"{row['model']}: P={row['precision']:.4f}, R={row['recall']:.4f}, "
            f"mAP50={row['map50']:.4f}, mAP50-95={row['map50_95']:.4f}, "
            f"inference={row['inference_ms']:.2f} ms"
        )


if __name__ == "__main__":
    main()