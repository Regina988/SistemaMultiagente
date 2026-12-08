import argparse
from pathlib import Path
import shutil
import tempfile

from ultralytics import YOLO


PROJECT_ROOT = Path(__file__).resolve().parent
DEFAULT_WEIGHTS = PROJECT_ROOT / "runs" / "detect" / "person_unity" / "weights" / "best.pt"
PRECISIONS = ("fp32", "fp16", "int8")


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Export trained YOLO weights to separate OpenVINO precision directories."
    )
    parser.add_argument(
        "--weights",
        type=Path,
        default=DEFAULT_WEIGHTS,
        help=f"PyTorch weights (default: {DEFAULT_WEIGHTS})",
    )
    parser.add_argument(
        "--precision",
        choices=(*PRECISIONS, "all"),
        default="all",
        help="Precision to export; INT8 calibration uses the dataset YAML.",
    )
    parser.add_argument("--data", type=Path, help="Dataset YAML, required for INT8 calibration.")
    parser.add_argument("--imgsz", type=int, default=640)
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Replace existing precision directories after all requested exports succeed.",
    )
    return parser.parse_args(argv)


def _remove_path(path: Path):
    if path.is_dir():
        shutil.rmtree(path)
    elif path.exists():
        path.unlink()


def _export_one(weights: Path, precision: str, data: Path | None, imgsz: int, work_dir: Path) -> Path:
    work_dir.mkdir(parents=True, exist_ok=True)
    isolated_weights = work_dir / "weights.pt"
    shutil.copy2(weights, isolated_weights)

    model = YOLO(str(isolated_weights))
    exported = model.export(
        format="openvino",
        imgsz=imgsz,
        half=precision == "fp16",
        int8=precision == "int8",
        data=str(data) if precision == "int8" else None,
    )
    exported_dir = Path(exported).resolve()
    if not exported_dir.is_dir() or not any(exported_dir.glob("*.xml")):
        raise RuntimeError(
            f"Ultralytics did not produce an OpenVINO .xml model for {precision}: {exported_dir}"
        )
    if not exported_dir.is_relative_to(work_dir.resolve()):
        raise RuntimeError(
            f"Export path escaped its staging directory for {precision}: {exported_dir}"
        )
    return exported_dir


def _publish_exports(
    staged: dict[str, Path],
    output_dir: Path,
    staging_root: Path,
    overwrite: bool,
) -> dict[str, Path]:
    targets = {precision: output_dir / f"person_{precision}" for precision in staged}
    existing = [target for target in targets.values() if target.exists()]
    if existing and not overwrite:
        names = ", ".join(str(path) for path in existing)
        raise FileExistsError(f"Export output already exists: {names}. Pass --overwrite to replace it.")

    backups: dict[Path, Path] = {}
    installed: list[Path] = []
    backup_dir = staging_root / "backups"
    backup_dir.mkdir()
    try:
        for target in existing:
            backup = backup_dir / target.name
            target.replace(backup)
            backups[target] = backup

        for precision, staged_dir in staged.items():
            target = targets[precision]
            staged_dir.replace(target)
            installed.append(target)
    except Exception:
        for target in reversed(installed):
            _remove_path(target)
        for target, backup in backups.items():
            if backup.exists():
                backup.replace(target)
        raise

    return targets


def export_model_variants(
    weights: Path,
    precisions: tuple[str, ...],
    data: Path | None,
    imgsz: int,
    output_dir: Path,
    overwrite: bool = False,
) -> dict[str, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    targets = [output_dir / f"person_{precision}" for precision in precisions]
    existing = [target for target in targets if target.exists()]
    if existing and not overwrite:
        names = ", ".join(str(path) for path in existing)
        raise FileExistsError(f"Export output already exists: {names}. Pass --overwrite to replace it.")

    with tempfile.TemporaryDirectory(prefix=".export-staging-", dir=output_dir) as temporary:
        staging_root = Path(temporary)
        staged: dict[str, Path] = {}
        for precision in precisions:
            print(f"Exporting {weights.name} as OpenVINO {precision.upper()}...")
            work_dir = staging_root / "work" / precision
            exported_dir = _export_one(weights, precision, data, imgsz, work_dir)
            ready_dir = staging_root / "ready" / f"person_{precision}"
            ready_dir.parent.mkdir(parents=True, exist_ok=True)
            exported_dir.replace(ready_dir)
            staged[precision] = ready_dir

        return _publish_exports(staged, output_dir, staging_root, overwrite)


def main(argv=None):
    args = parse_args(argv)
    weights = args.weights if args.weights.is_absolute() else PROJECT_ROOT / args.weights
    data = args.data if args.data is None or args.data.is_absolute() else PROJECT_ROOT / args.data

    if not weights.is_file():
        raise SystemExit(f"Weights file not found: {weights}")
    if args.imgsz < 1:
        raise SystemExit("imgsz must be a positive integer.")

    precisions = PRECISIONS if args.precision == "all" else (args.precision,)
    if "int8" in precisions and (data is None or not data.is_file()):
        raise SystemExit("INT8 export requires an existing --data dataset YAML for calibration.")

    try:
        outputs = export_model_variants(
            weights=weights,
            precisions=precisions,
            data=data,
            imgsz=args.imgsz,
            output_dir=PROJECT_ROOT / "models",
            overwrite=args.overwrite,
        )
    except FileExistsError as error:
        raise SystemExit(str(error)) from error

    for path in outputs.values():
        print(f"Exported model: {path}")


if __name__ == "__main__":
    main()
