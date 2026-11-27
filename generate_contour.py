import json
from datetime import datetime
from pathlib import Path

import ee

from src.core.engine import GEEEngine
from src.services.topography_service import TopographyService


def load_satellite_roi():
    roi_path = Path(
        "data/satellite_monitoring/config/roi/sentinel_monitoring_roi.geojson"
    )

    if not roi_path.exists():
        raise FileNotFoundError(f"ROI not found: {roi_path}")

    with roi_path.open("r", encoding="utf-8") as file:
        geojson = json.load(file)

    feature = geojson["features"][0]
    return ee.Geometry(feature["geometry"])


def main():

    print("[STAGE 0] Initializing Google Earth Engine...")
    GEEEngine()

    print("[STAGE 1] Loading ROI...")
    # roi = load_satellite_roi()

    roi = GEEEngine().get_hydro_roi()

    # roi = ee.Geometry.Rectangle(
    #     [
    #         95.9309441,  # xmin
    #         5.1627393,  # ymin
    #         96.0238261,  # xmax
    #         5.2452833,  # ymax
    #     ]
    # )

    contour_interval = 25

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")

    output_dir = f"data/output_topography/contour_{contour_interval}m_{timestamp}"

    topo = TopographyService(
        roi=roi,
        output_dir=output_dir,
        dem_dataset="USGS/SRTMGL1_003",
        export_crs="EPSG:32647",
        scale=30,
    )

    print("[STAGE 2] Generating topographic products...")

    outputs = topo.run(contour_interval=contour_interval)

    print("\nGenerated Files:")

    for key, value in outputs.items():
        print(f"{key}: {value}")


if __name__ == "__main__":
    main()
