from __future__ import annotations

import json
import logging
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import ee
from shapely.geometry import shape
from shapely.validation import explain_validity

from src.core.engine import GEEEngine
from src.services.export_service import ExportAssetsService

LOGGER = logging.getLogger(__name__)

SENTINEL2_COLLECTION = "COPERNICUS/S2_SR_HARMONIZED"
SENTINEL1_COLLECTION = "COPERNICUS/S1_GRD"

S2_REFLECTANCE_BANDS = ["B2", "B3", "B4", "B8", "B11", "B12"]

# Hanya kelas SCL berikut yang dianggap sebagai observasi bebas awan.
S2_CLEAR_SCL_CLASSES = [4, 5, 6, 7]

SEARCH_WINDOW_DAYS = 120


class SentinelIngestionService:
    """
    Acquire and export the best individual Sentinel-1/2 scenes
    within a configurable temporal window for a local ROI.

    Sentinel-2 ranking:
        1. Clear area inside ROI (km2)
        2. Geometric footprint coverage (%)
        3. Acquisition time (newest)

    Sentinel-1 ranking:
        1. Valid VV/VH observation area inside ROI (km2)
        2. Geometric footprint coverage (%)
        3. Acquisition time (newest)
    """

    def __init__(
        self,
        roi_path: str | Path,
        output_root: str | Path = "data/satellite_monitoring",
        export_crs: str = "EPSG:32647",
        scale: int = 10,
    ) -> None:
        self.roi_path = Path(roi_path)
        self.output_root = Path(output_root)
        self.export_crs = export_crs
        self.scale = scale

        if not self.roi_path.exists():
            raise FileNotFoundError(f"ROI GeoJSON tidak ditemukan: {self.roi_path}")

        with self.roi_path.open("r", encoding="utf-8") as stream:
            geojson = json.load(stream)

        feature = self._first_feature(geojson)
        geometry = feature.get("geometry")

        if not geometry:
            raise ValueError("GeoJSON tidak memiliki geometry.")

        shapely_geometry = shape(geometry)

        if shapely_geometry.is_empty or not shapely_geometry.is_valid:
            raise ValueError(
                f"Geometri ROI tidak valid: {explain_validity(shapely_geometry)}"
            )

        if shapely_geometry.geom_type not in {
            "Polygon",
            "MultiPolygon",
        }:
            raise ValueError("ROI harus berupa Polygon atau MultiPolygon.")

        # Initialize Earth Engine before creating ee objects.
        self.engine = GEEEngine()

        # GeoJSON coordinates are longitude, latitude (WGS84).
        self.roi_geojson = geometry
        self.roi = ee.Geometry(geometry)

        self.roi_name = feature.get("properties", {}).get("name", self.roi_path.stem)

        # Reuse the existing export infrastructure.
        self.export_service = ExportAssetsService(self.roi)

        self.output_root.mkdir(
            parents=True,
            exist_ok=True,
        )

    # ---------------------------------------------------------
    # GEOJSON AND DATE UTILITIES
    # ---------------------------------------------------------

    @staticmethod
    def _first_feature(
        data: dict[str, Any],
    ) -> dict[str, Any]:
        if data.get("type") == "Feature":
            return data

        if data.get("type") == "FeatureCollection":
            features = data.get("features", [])

            if not features:
                raise ValueError("FeatureCollection ROI kosong.")

            return features[0]

        if data.get("type") in {"Polygon", "MultiPolygon"}:
            return {
                "type": "Feature",
                "geometry": data,
                "properties": {},
            }

        raise ValueError("Format GeoJSON tidak didukung.")

    @staticmethod
    def _utc_datetime(
        milliseconds: int,
    ) -> datetime:
        return datetime.fromtimestamp(
            milliseconds / 1000,
            tz=timezone.utc,
        )

    @staticmethod
    def get_search_dates() -> tuple[str, str]:
        """
        Return a 60-day acquisition window.

        Earth Engine filterDate() uses an exclusive end date.
        Therefore, tomorrow is used as the end boundary
        to include acquisitions from today.
        """
        end_date = date.today() + timedelta(days=1)

        start_date = end_date - timedelta(days=SEARCH_WINDOW_DAYS)

        return (
            start_date.isoformat(),
            end_date.isoformat(),
        )

    # ---------------------------------------------------------
    # SPATIAL COVERAGE
    # ---------------------------------------------------------

    def _footprint_coverage(
        self,
        image: ee.Image,
    ) -> ee.Number:
        """
        Calculate scene footprint intersection with ROI (%).

        This is geometric coverage, not cloud-free coverage.
        """
        intersection = image.geometry().intersection(
            self.roi,
            ee.ErrorMargin(1),
        )

        intersection_area = intersection.area(1)
        roi_area = self.roi.area(1)

        return intersection_area.divide(roi_area).multiply(100)

    def _coverage_fraction(
        self,
        image: ee.Image,
    ) -> float:
        """
        Return geometric footprint overlap as a fraction (0-1).
        """
        value = self._footprint_coverage(image).divide(100).getInfo()

        return float(value)

    def _valid_area_km2(
        self,
        image: ee.Image,
        bands: str | list[str],
    ) -> ee.Number:
        """
        Calculate valid observation area inside ROI.

        For a list of bands, a pixel is valid only when
        all selected bands have valid masks.
        """
        selected = image.select(bands)

        valid_mask = selected.mask().reduce(ee.Reducer.min())

        area_image = ee.Image.pixelArea().updateMask(valid_mask).rename("valid_area")

        result = area_image.reduceRegion(
            reducer=ee.Reducer.sum(),
            geometry=self.roi,
            scale=self.scale,
            crs=self.export_crs,
            maxPixels=1e10,
            tileScale=4,
        )

        return ee.Number(result.get("valid_area", 0)).divide(1_000_000)

    # ---------------------------------------------------------
    # SENTINEL-2 QUALITY RANKING
    # ---------------------------------------------------------

    def _best_sentinel2(
        self,
    ) -> tuple[ee.Image, dict[str, Any]]:
        """
        Select the Sentinel-2 scene with the largest
        cloud-free observation area within the ROI.
        """
        start_date, end_date = self.get_search_dates()

        collection = (
            ee.ImageCollection(SENTINEL2_COLLECTION)
            .filterBounds(self.roi)
            .filterDate(start_date, end_date)
        )

        def add_quality_metrics(
            image: ee.Image,
        ) -> ee.Image:
            scl = image.select("SCL")

            # Exactly the same clear classes used during export.
            clear_mask = (
                scl.eq(S2_CLEAR_SCL_CLASSES[0])
                .Or(scl.eq(S2_CLEAR_SCL_CLASSES[1]))
                .Or(scl.eq(S2_CLEAR_SCL_CLASSES[2]))
                .Or(scl.eq(S2_CLEAR_SCL_CLASSES[3]))
            )

            clear_area = (
                ee.Image.pixelArea().updateMask(clear_mask).rename("clear_area")
            )

            area_result = clear_area.reduceRegion(
                reducer=ee.Reducer.sum(),
                geometry=self.roi,
                scale=20,
                crs=self.export_crs,
                maxPixels=1e10,
                tileScale=4,
            )

            clear_area_km2 = ee.Number(area_result.get("clear_area", 0)).divide(
                1_000_000
            )

            footprint_pct = self._footprint_coverage(image)

            return image.set(
                {
                    "clear_area_km2": clear_area_km2,
                    "footprint_coverage_pct": footprint_pct,
                }
            )

        ranked = collection.map(add_quality_metrics)

        metrics = (
            ranked.reduceColumns(
                reducer=ee.Reducer.toList(4),
                selectors=[
                    "system:index",
                    "clear_area_km2",
                    "footprint_coverage_pct",
                    "system:time_start",
                ],
            )
            .get("list")
            .getInfo()
        )

        if not metrics:
            raise RuntimeError(
                "Tidak ditemukan kandidat Sentinel-2 "
                f"pada {start_date} sampai {end_date}."
            )

        metrics.sort(
            key=lambda item: (
                float(item[1] or 0),
                float(item[2] or 0),
                int(item[3] or 0),
            ),
            reverse=True,
        )

        best = metrics[0]

        clear_area_km2 = float(best[1] or 0)
        footprint_pct = float(best[2] or 0)

        if clear_area_km2 <= 0:
            raise RuntimeError(
                "Tidak ditemukan scene Sentinel-2 dengan "
                "piksel bebas awan yang valid pada ROI."
            )

        selected_id = best[0]

        # Select from ranked collection so that quality
        # properties remain attached to the selected image.
        selected = ee.Image(
            ranked.filter(
                ee.Filter.eq(
                    "system:index",
                    selected_id,
                )
            ).first()
        )

        quality_metrics = {
            "clear_area_km2": clear_area_km2,
            "footprint_coverage_pct": footprint_pct,
            "selection_metric": "clear_area_km2",
            "selection_rank": 1,
            "candidate_count": len(metrics),
        }

        LOGGER.info(
            "Sentinel-2 selected: %s | "
            "clear area: %.2f km2 | footprint: %.2f%% | "
            "candidates: %d",
            selected_id,
            clear_area_km2,
            footprint_pct,
            len(metrics),
        )

        return selected, quality_metrics

    # ---------------------------------------------------------
    # SENTINEL-1 QUALITY RANKING
    # ---------------------------------------------------------

    def _best_sentinel1(
        self,
    ) -> tuple[ee.Image, dict[str, Any]]:
        """
        Select the Sentinel-1 scene with the largest
        valid dual-polarization observation area.
        """
        start_date, end_date = self.get_search_dates()

        collection = (
            ee.ImageCollection(SENTINEL1_COLLECTION)
            .filterBounds(self.roi)
            .filterDate(start_date, end_date)
            .filter(ee.Filter.eq("instrumentMode", "IW"))
            .filter(
                ee.Filter.listContains(
                    "transmitterReceiverPolarisation",
                    "VV",
                )
            )
            .filter(
                ee.Filter.listContains(
                    "transmitterReceiverPolarisation",
                    "VH",
                )
            )
        )

        def add_quality_metrics(
            image: ee.Image,
        ) -> ee.Image:
            # Require valid data in both VV and VH.
            valid_area = self._valid_area_km2(
                image,
                ["VV", "VH"],
            )

            footprint_pct = self._footprint_coverage(image)

            return image.set(
                {
                    "valid_area_km2": valid_area,
                    "footprint_coverage_pct": footprint_pct,
                }
            )

        ranked = collection.map(add_quality_metrics)

        metrics = (
            ranked.reduceColumns(
                reducer=ee.Reducer.toList(4),
                selectors=[
                    "system:index",
                    "valid_area_km2",
                    "footprint_coverage_pct",
                    "system:time_start",
                ],
            )
            .get("list")
            .getInfo()
        )

        if not metrics:
            raise RuntimeError(
                "Tidak ditemukan kandidat Sentinel-1 IW "
                f"dual-pol pada {start_date} sampai {end_date}."
            )

        metrics.sort(
            key=lambda item: (
                float(item[1] or 0),
                float(item[2] or 0),
                int(item[3] or 0),
            ),
            reverse=True,
        )

        best = metrics[0]

        valid_area_km2 = float(best[1] or 0)
        footprint_pct = float(best[2] or 0)

        if valid_area_km2 <= 0:
            raise RuntimeError(
                "Tidak ditemukan scene Sentinel-1 dengan piksel VV/VH valid pada ROI."
            )

        selected_id = best[0]

        selected = ee.Image(
            ranked.filter(
                ee.Filter.eq(
                    "system:index",
                    selected_id,
                )
            ).first()
        )

        quality_metrics = {
            "valid_area_km2": valid_area_km2,
            "footprint_coverage_pct": footprint_pct,
            "selection_metric": "valid_area_km2",
            "selection_rank": 1,
            "candidate_count": len(metrics),
        }

        LOGGER.info(
            "Sentinel-1 selected: %s | "
            "valid area: %.2f km2 | footprint: %.2f%% | "
            "candidates: %d",
            selected_id,
            valid_area_km2,
            footprint_pct,
            len(metrics),
        )

        return selected, quality_metrics

    # ---------------------------------------------------------
    # SENTINEL-2 PREPROCESSING
    # ---------------------------------------------------------

    @staticmethod
    def _prepare_sentinel2(
        image: ee.Image,
    ) -> ee.Image:
        """
        Prepare Sentinel-2 reflectance and spectral indices.

        SCL classes 4, 5, 6 and 7 are retained.
        This must remain consistent with the ranking mask.
        """
        scl = image.select("SCL")

        clear_mask = (
            scl.eq(S2_CLEAR_SCL_CLASSES[0])
            .Or(scl.eq(S2_CLEAR_SCL_CLASSES[1]))
            .Or(scl.eq(S2_CLEAR_SCL_CLASSES[2]))
            .Or(scl.eq(S2_CLEAR_SCL_CLASSES[3]))
        )

        reflectance = (
            image.select(S2_REFLECTANCE_BANDS).multiply(0.0001).updateMask(clear_mask)
        )

        ndvi = reflectance.normalizedDifference(["B8", "B4"]).rename("NDVI")

        ndmi = reflectance.normalizedDifference(["B8", "B11"]).rename("NDMI")

        mndwi = reflectance.normalizedDifference(["B3", "B11"]).rename("MNDWI")

        return reflectance.addBands([ndvi, ndmi, mndwi]).toFloat()

    # ---------------------------------------------------------
    # SENTINEL-1 PREPROCESSING
    # ---------------------------------------------------------

    @staticmethod
    def _prepare_sentinel1(
        image: ee.Image,
    ) -> ee.Image:
        """
        Keep Sentinel-1 IW dual-polarization VV/VH in dB.

        COPERNICUS/S1_GRD is calibrated sigma-nought
        backscatter expressed in decibels.
        """
        return image.select(["VV", "VH"]).toFloat()

    # ---------------------------------------------------------
    # EXPORT
    # ---------------------------------------------------------

    def _export(
        self,
        image: ee.Image,
        output_path: Path,
        description: str,
    ) -> str:
        output_path.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        filename_prefix = output_path.stem

        LOGGER.info(
            "Exporting %s -> %s",
            description,
            output_path,
        )

        result = self.export_service._smart_export_image(
            image=image,
            description=description,
            filename_prefix=filename_prefix,
            scale=self.scale,
            folder_dest="Sentinel_Monitoring",
            output_path=output_path,
            crs=self.export_crs,
        )

        return result

    # ---------------------------------------------------------
    # SCENE METADATA
    # ---------------------------------------------------------

    def _scene_metadata(
        self,
        image: ee.Image,
        sensor: str,
        coverage: float,
        quality_metrics: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """
        Build reproducible scene metadata including
        temporal selection and observation quality.
        """
        info = image.toDictionary().getInfo() or {}

        # Earth Engine toDictionary() normally returns a
        # flat dictionary. Retain compatibility with nested data.
        properties = info.get("properties", info)

        timestamp = properties.get("system:time_start")

        if timestamp is None:
            timestamp = image.get("system:time_start").getInfo()

        if timestamp is None:
            raise RuntimeError(
                "Metadata system:time_start tidak ditemukan pada scene Sentinel."
            )

        timestamp = int(timestamp)
        acquired = self._utc_datetime(timestamp)

        start_date, end_date = self.get_search_dates()

        quality_metrics = quality_metrics or {}

        scene_id = properties.get("system:index")

        if scene_id is None:
            scene_id = image.get("system:index").getInfo()

        metadata: dict[str, Any] = {
            "sensor": sensor,
            "collection": (
                SENTINEL2_COLLECTION if sensor == "S2" else SENTINEL1_COLLECTION
            ),
            "scene_id": scene_id,
            "image_id": image.id().getInfo(),
            "acquisition_datetime_utc": acquired.isoformat(),
            "acquisition_date_utc": acquired.strftime("%Y-%m-%d"),
            "roi_name": self.roi_name,
            "roi_file": str(self.roi_path),
            # Temporal selection
            "selection_method": "best_observation",
            "search_window_days": SEARCH_WINDOW_DAYS,
            "search_start_date": start_date,
            "search_end_date_exclusive": end_date,
            # Geometric coverage
            "geometric_roi_coverage_fraction": coverage,
            "geometric_roi_coverage_percent": round(
                coverage * 100,
                4,
            ),
            "coverage_definition": (
                "Intersection of scene footprint and ROI area; "
                "not cloud-free or valid-pixel coverage."
            ),
            # Ranking
            "selection_metric": quality_metrics.get("selection_metric"),
            "selection_rank": quality_metrics.get("selection_rank"),
            "candidate_count": quality_metrics.get("candidate_count"),
            "footprint_coverage_percent": round(
                float(
                    quality_metrics.get(
                        "footprint_coverage_pct",
                        coverage * 100,
                    )
                ),
                4,
            ),
            # Export configuration
            "export_crs": self.export_crs,
            "export_scale_m": self.scale,
            "processed_at_utc": datetime.now(timezone.utc).isoformat(),
        }

        if sensor == "S2":
            metadata.update(
                {
                    "platform": properties.get("SPACECRAFT_NAME"),
                    "cloudy_pixel_percentage": properties.get(
                        "CLOUDY_PIXEL_PERCENTAGE"
                    ),
                    "processing_baseline": properties.get("PROCESSING_BASELINE"),
                    "clear_area_km2": quality_metrics.get("clear_area_km2"),
                    "clear_area_definition": (
                        "Area of ROI pixels classified as clear "
                        "using Sentinel-2 SCL classes 4, 5, 6 and 7."
                    ),
                    "export_bands": (S2_REFLECTANCE_BANDS + ["NDVI", "NDMI", "MNDWI"]),
                    "preprocessing": (
                        "SCL classes 4, 5, 6 and 7 retained; "
                        "surface reflectance scaled by 0.0001; "
                        "NDVI, NDMI and MNDWI calculated."
                    ),
                }
            )

        else:
            metadata.update(
                {
                    "platform": properties.get("platform_number"),
                    "instrument_mode": properties.get("instrumentMode"),
                    "orbit_pass": properties.get("orbitProperties_pass"),
                    "relative_orbit_number": properties.get(
                        "relativeOrbitNumber_start"
                    ),
                    "polarizations": properties.get("transmitterReceiverPolarisation"),
                    "product_type": properties.get("productType"),
                    "valid_area_km2": quality_metrics.get("valid_area_km2"),
                    "valid_area_definition": (
                        "Area of ROI pixels with valid VV and VH observations."
                    ),
                    "export_bands": ["VV", "VH"],
                    "preprocessing": (
                        "IW dual-polarization scene; VV and VH retained in dB."
                    ),
                }
            )

        return metadata

    # ---------------------------------------------------------
    # MAIN ACQUISITION
    # ---------------------------------------------------------

    def acquire_sensor(
        self,
        sensor: str,
    ) -> dict[str, Any]:
        sensor = sensor.upper()

        if sensor == "S2":
            image, quality_metrics = self._best_sentinel2()

            prepared = self._prepare_sentinel2(image)

        elif sensor == "S1":
            image, quality_metrics = self._best_sentinel1()

            prepared = self._prepare_sentinel1(image)

        else:
            raise ValueError(f"Sensor tidak dikenal: {sensor}")

        coverage = self._coverage_fraction(image)

        metadata = self._scene_metadata(
            image=image,
            sensor=sensor,
            coverage=coverage,
            quality_metrics=quality_metrics,
        )

        date_token = metadata["acquisition_date_utc"].replace("-", "")

        sensor_dir = self.output_root / f"sentinel{sensor[-1]}" / date_token

        raster_path = sensor_dir / f"sentinel{sensor}_latest_{date_token}.tif"

        metadata_path = (
            self.output_root / "metadata" / f"sentinel{sensor}_latest_{date_token}.json"
        )

        export_result = self._export(
            prepared,
            raster_path,
            f"Sentinel-{sensor[-1]} best observation",
        )

        if export_result == "LOCAL_SUCCESS":
            metadata["export_status"] = "LOCAL_SUCCESS"
            metadata["raster_path"] = str(raster_path)
            metadata["export_task_id"] = None

        else:
            metadata["export_status"] = "DRIVE_TASK_SUBMITTED"
            metadata["raster_path"] = None
            metadata["expected_drive_file"] = raster_path.name
            metadata["drive_folder"] = "Sentinel_Monitoring"
            metadata["export_task_id"] = export_result

        metadata_path.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        metadata_path.write_text(
            json.dumps(
                metadata,
                indent=2,
                ensure_ascii=False,
            )
            + "\n",
            encoding="utf-8",
        )

        LOGGER.info(
            "Sentinel-%s selected: %s | ROI footprint: %.2f%% | export: %s",
            sensor[-1],
            metadata["acquisition_datetime_utc"],
            coverage * 100,
            metadata["export_status"],
        )

        return metadata

    # ---------------------------------------------------------
    # BATCH RUNNER
    # ---------------------------------------------------------

    def run(
        self,
        sensors: list[str],
    ) -> list[dict[str, Any]]:
        results = []

        for sensor in sensors:
            results.append(self.acquire_sensor(sensor))

        return results
