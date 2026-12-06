import argparse
from pathlib import Path

from ultralytics import YOLO


PROJECT_ROOT = Path(__file__).resolve().parent


def parse_args():
    parser = argparse.ArgumentParser(
        description="Fine-tune a YOLO detector using Unity screenshots in YOLO format."
    )
    parser.add_argument("--data", type=Path, required=True, help="Dataset YAML file.")
    parser.add_argument("--model", default="yolo11n.pt", help="Initial weights or model name.")
    parser.add_argument("--epochs", type=int, default=100)
    parser.add_argument("--imgsz", type=int, default=640)
    parser.add_argument("--batch", type=int, default=8)
    parser.add_argument("--device", help="Ultralytics device, e.g. 0 or cpu.")
    parser.add_argument("--name", default="person_unity")
    return parser.parse_args()


def main():
    args = parse_args()
    data = args.data if args.data.is_absolute() else PROJECT_ROOT / args.data
    if not data.is_file():
        raise SystemExit(f"Dataset YAML not found: {data}")
    if args.epochs < 1 or args.imgsz < 1 or args.batch < 1:
        raise SystemExit("epochs, imgsz and batch must be positive integers.")

    model_path = Path(args.model)
    if not model_path.is_absolute() and (PROJECT_ROOT / model_path).is_file():
        model_path = PROJECT_ROOT / model_path
    model = YOLO(str(model_path))
    model.train(
        data=str(data),
        epochs=args.epochs,
        imgsz=args.imgsz,
        batch=args.batch,
        device=args.device,
        project=str(PROJECT_ROOT / "runs" / "detect"),
        name=args.name,
    )


if __name__ == "__main__":
    main()