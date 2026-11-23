from __future__ import annotations

import argparse
import logging
from pathlib import Path

from src.satellite.sentinel_ingestion_service import SentinelIngestionService

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_ROI = (
    PROJECT_ROOT
    / "data"
    / "satellite_monitoring"
    / "config"
    / "roi"
    / "sentinel_monitoring_roi.geojson"
)
DEFAULT_OUTPUT = PROJECT_ROOT / "data" / "satellite_monitoring"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Acquire the latest individual Sentinel-1 and/or Sentinel-2 scene "
            "intersecting the configured monitoring ROI."
        )
    )
    parser.add_argument(
        "--sensors",
        nargs="+",
        choices=["S1", "S2"],
        default=["S1", "S2"],
        help="Sensors to acquire (default: S1 S2).",
    )
    parser.add_argument(
        "--roi",
        type=Path,
        default=DEFAULT_ROI,
        help="ROI GeoJSON. Defaults to the repository monitoring ROI.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help="Output root directory.",
    )
    parser.add_argument(
        "--crs",
        default="EPSG:32647",
        help="Export CRS (default: EPSG:32647, UTM zone 47N).",
    )
    parser.add_argument(
        "--scale",
        type=int,
        default=10,
        help="Export pixel size in metres (default: 10).",
    )
    parser.add_argument(
        "--log-level",
        default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    logging.basicConfig(
        level=getattr(logging, args.log_level),
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )

    if not args.roi.is_absolute():
        args.roi = PROJECT_ROOT / args.roi
    if not args.output.is_absolute():
        args.output = PROJECT_ROOT / args.output

    service = SentinelIngestionService(
        roi_path=args.roi,
        output_root=args.output,
        export_crs=args.crs,
        scale=args.scale,
    )
    results = service.run(args.sensors)

    print("\n" + "=" * 72)
    print("SENTINEL LATEST-SCENE ACQUISITION")
    print("=" * 72)
    for result in results:
        print(
            f"{result['sensor']}: {result['acquisition_datetime_utc']} | "
            f"ROI footprint: {result['geometric_roi_coverage_percent']:.2f}%"
        )
        print(f"  Raster: {result['raster_path']}")
    print("=" * 72)


if __name__ == "__main__":
    main()
