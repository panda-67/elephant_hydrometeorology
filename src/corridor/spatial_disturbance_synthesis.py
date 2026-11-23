from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import rasterio
from pyproj import Geod
from rasterio.warp import Resampling, reproject


class SpatialDisturbanceSynthesis:
    """Synthesize persistent corridor/bottleneck evidence with disturbance evidence."""

    def __init__(
        self,
        corridor_raster: str | Path,
        bottleneck_raster: str | Path,
        causal_raster: str | Path,
        loss_raster: str | Path,
        output_dir: str | Path,
        causal_band: int = 7,
    ) -> None:
        self.corridor_path = Path(corridor_raster)
        self.bottleneck_path = Path(bottleneck_raster)
        self.causal_path = Path(causal_raster)
        self.loss_path = Path(loss_raster)
        self.output_dir = Path(output_dir)
        self.causal_band = causal_band

        self.output_dir.mkdir(parents=True, exist_ok=True)

        self.geod = Geod(ellps="WGS84")

    @staticmethod
    def _read(path: Path, band: int = 1):
        with rasterio.open(path) as src:
            data = src.read(band)
            profile = src.profile.copy()
            transform = src.transform
            nodata = src.nodata
            crs = src.crs

        return data, profile, transform, nodata, crs

    @staticmethod
    def _valid_mask(data: np.ndarray, nodata) -> np.ndarray:
        if nodata is None:
            return np.isfinite(data)

        if np.issubdtype(data.dtype, np.floating):
            return np.isfinite(data) & ~np.isclose(data, nodata)

        return data != nodata

    def _read_aligned(
        self,
        path: Path,
        reference_profile: dict,
        band: int = 1,
        resampling: Resampling = Resampling.nearest,
    ):
        """Read a raster and align it to the reference grid."""

        with rasterio.open(path) as src:
            destination = np.full(
                (
                    reference_profile["height"],
                    reference_profile["width"],
                ),
                np.nan,
                dtype=np.float32,
            )

            source = src.read(band).astype(np.float32)

            reproject(
                source=source,
                destination=destination,
                src_transform=src.transform,
                src_crs=src.crs,
                src_nodata=src.nodata,
                dst_transform=reference_profile["transform"],
                dst_crs=reference_profile["crs"],
                dst_nodata=np.nan,
                resampling=resampling,
            )

        return destination

    def _read_aligned_with_mask(
        self,
        path: Path,
        reference_profile: dict,
        band: int = 1,
        resampling: Resampling = Resampling.bilinear,
    ) -> tuple[np.ndarray, np.ndarray]:
        """Align continuous raster and its validity mask to a reference grid."""

        height = reference_profile["height"]
        width = reference_profile["width"]

        with rasterio.open(path) as src:
            source = src.read(band).astype(np.float32)
            source_valid = self._valid_mask(source, src.nodata)

            # Also exclude non-finite source values.
            source_valid &= np.isfinite(source)

            destination = np.full(
                (height, width),
                np.nan,
                dtype=np.float32,
            )

            # Align continuous values.
            reproject(
                source=source,
                destination=destination,
                src_transform=src.transform,
                src_crs=src.crs,
                src_nodata=src.nodata,
                dst_transform=reference_profile["transform"],
                dst_crs=reference_profile["crs"],
                dst_nodata=np.nan,
                resampling=resampling,
            )

            # Independently align source validity as a categorical mask.
            aligned_mask = np.zeros(
                (height, width),
                dtype=np.uint8,
            )

            reproject(
                source=source_valid.astype(np.uint8),
                destination=aligned_mask,
                src_transform=src.transform,
                src_crs=src.crs,
                dst_transform=reference_profile["transform"],
                dst_crs=reference_profile["crs"],
                src_nodata=None,
                dst_nodata=0,
                resampling=Resampling.nearest,
            )

        loss_valid = (aligned_mask == 1) & np.isfinite(destination)

        return destination, loss_valid

    def _pixel_areas(self, shape, transform, crs) -> np.ndarray:
        """Return geodesic pixel area in hectares for EPSG:4326 rasters."""

        height, width = shape

        if crs is None or not crs.is_geographic:
            raise ValueError(
                "This synthesis currently expects geographic CRS "
                "(e.g. EPSG:4326) for geodesic area calculation."
            )

        rows = np.arange(height)

        # Pixel bounds.
        left = transform.c
        right = left + width * transform.a

        # Latitude boundaries for each row.
        lat_top = transform.f + rows * transform.e
        lat_bottom = lat_top + transform.e

        # Geodesic area of each row's pixel.
        row_areas = np.empty(height, dtype=np.float64)

        for i, (lat1, lat2) in enumerate(zip(lat_top, lat_bottom)):
            polygon_lons = [left, right, right, left]
            polygon_lats = [lat1, lat1, lat2, lat2]

            area_m2, _ = self.geod.polygon_area_perimeter(
                polygon_lons,
                polygon_lats,
            )

            row_areas[i] = abs(area_m2) / width / 10_000.0

        return np.repeat(row_areas[:, None], width, axis=1)

    @staticmethod
    def _intersection_stats(
        name: str,
        mask: np.ndarray,
        pixel_area_ha: np.ndarray,
        domain_mask: np.ndarray,
    ) -> dict:
        mask = mask & domain_mask

        pixels = int(mask.sum())
        area_ha = float(pixel_area_ha[mask].sum())

        domain_pixels = int(domain_mask.sum())
        domain_area_ha = float(pixel_area_ha[domain_mask].sum())

        return {
            "feature": name,
            "pixels": pixels,
            "area_ha": area_ha,
            "percent_of_domain": (
                pixels / domain_pixels * 100 if domain_pixels else 0.0
            ),
            "percent_of_domain_area": (
                area_ha / domain_area_ha * 100 if domain_area_ha else 0.0
            ),
        }

    @staticmethod
    def _relative_stats(
        name: str,
        mask: np.ndarray,
        reference_mask: np.ndarray,
        pixel_area_ha: np.ndarray,
    ) -> dict:
        mask = mask & reference_mask

        pixels = int(mask.sum())
        reference_pixels = int(reference_mask.sum())

        area_ha = float(pixel_area_ha[mask].sum())
        reference_area_ha = float(pixel_area_ha[reference_mask].sum())

        return {
            "feature": name,
            "pixels": pixels,
            "area_ha": area_ha,
            "percent_of_reference": (
                pixels / reference_pixels * 100 if reference_pixels else 0.0
            ),
            "percent_of_reference_area": (
                area_ha / reference_area_ha * 100 if reference_area_ha else 0.0
            ),
        }

    def run(self) -> dict:
        # ================================================================
        # 1. READ RASTERS
        # ================================================================

        (
            corridor,
            corridor_profile,
            transform,
            corridor_nodata,
            corridor_crs,
        ) = self._read(self.corridor_path)

        (
            bottleneck,
            _,
            _,
            bottleneck_nodata,
            bottleneck_crs,
        ) = self._read(self.bottleneck_path)

        (
            causal,
            _,
            _,
            causal_nodata,
            causal_crs,
        ) = self._read(
            self.causal_path,
            band=self.causal_band,
        )

        loss, loss_valid = self._read_aligned_with_mask(
            self.loss_path,
            reference_profile=corridor_profile,
            resampling=Resampling.bilinear,
        )

        # ================================================================
        # 2. GRID VALIDATION
        # ================================================================

        arrays = {
            "corridor": corridor,
            "bottleneck": bottleneck,
            "causal": causal,
            "loss": loss,
        }

        shapes = {name: arr.shape for name, arr in arrays.items()}

        if len(set(shapes.values())) != 1:
            raise ValueError(
                f"Raster dimensions do not match after alignment: {shapes}"
            )

        crs_values = {
            "corridor": corridor_crs,
            "bottleneck": bottleneck_crs,
            "causal": causal_crs,
        }

        if len({str(crs) for crs in crs_values.values()}) != 1:
            raise ValueError(f"CRS mismatch among categorical rasters: {crs_values}")

        if corridor_crs is None or not corridor_crs.is_geographic:
            raise ValueError(
                "Expected a geographic CRS for geodesic area calculation; "
                f"received {corridor_crs}"
            )

        if str(corridor_crs) != str(bottleneck_crs):
            raise ValueError("Corridor and bottleneck CRS differ.")

        if str(corridor_crs) != str(causal_crs):
            raise ValueError("Corridor and causal CRS differ.")

        # ================================================================
        # 3. VALIDITY MASKS
        # ================================================================

        corridor_valid = self._valid_mask(
            corridor,
            corridor_nodata,
        )

        bottleneck_valid = self._valid_mask(
            bottleneck,
            bottleneck_nodata,
        )

        causal_valid = self._valid_mask(
            causal,
            causal_nodata,
        )

        loss_valid = loss_valid & np.isfinite(loss)

        # Independent domains: do not let bottleneck NoData remove corridor.
        corridor_domain = corridor_valid & causal_valid & loss_valid

        bottleneck_domain = bottleneck_valid & causal_valid & loss_valid

        # ================================================================
        # 4. GEODESIC PIXEL AREA
        # ================================================================

        pixel_area_ha = self._pixel_areas(
            corridor.shape,
            transform,
            corridor_crs,
        )

        corridor_domain_pixels = int(corridor_domain.sum())
        bottleneck_domain_pixels = int(bottleneck_domain.sum())

        corridor_domain_area_ha = float(pixel_area_ha[corridor_domain].sum())

        bottleneck_domain_area_ha = float(pixel_area_ha[bottleneck_domain].sum())

        # ================================================================
        # 5. CORRIDOR CLASSES AND INTERSECTIONS
        # ================================================================

        corridor_class3 = corridor_domain & (corridor == 3)

        corridor_high_causal = corridor_domain & (causal >= 3)

        corridor_positive_loss = corridor_domain & (loss > 0)

        corridor_causal = corridor_class3 & corridor_high_causal

        corridor_loss = corridor_class3 & corridor_positive_loss

        corridor_both = corridor_class3 & corridor_high_causal & corridor_positive_loss

        # ================================================================
        # 6. BOTTLENECK CLASSES AND INTERSECTIONS
        # ================================================================

        bottleneck_class2_3 = bottleneck_domain & np.isin(bottleneck, [2, 3])

        bottleneck_class3 = bottleneck_domain & (bottleneck == 3)

        bottleneck_high_causal = bottleneck_domain & (causal >= 3)

        bottleneck_positive_loss = bottleneck_domain & (loss > 0)

        bottleneck_causal = bottleneck_class2_3 & bottleneck_high_causal

        bottleneck_loss = bottleneck_class2_3 & bottleneck_positive_loss

        bottleneck_both = (
            bottleneck_class2_3 & bottleneck_high_causal & bottleneck_positive_loss
        )

        # Persistent bottleneck: Class 3.
        bottleneck3_causal = bottleneck_class3 & bottleneck_high_causal

        bottleneck3_loss = bottleneck_class3 & bottleneck_positive_loss

        bottleneck3_both = (
            bottleneck_class3 & bottleneck_high_causal & bottleneck_positive_loss
        )

        # ================================================================
        # 7. RESULT METADATA
        # ================================================================

        results = {
            "metadata": {
                "crs": str(corridor_crs),
                "causal_raster": str(self.causal_path),
                "causal_band": self.causal_band,
                "causal_definition": "Tier >= 3",
                "connectivity_loss_definition": "loss > 0",
                "loss_resampling": "bilinear",
                "area_method": "WGS84 geodesic pixel area",
                "corridor_domain": {
                    "pixels": corridor_domain_pixels,
                    "area_ha": corridor_domain_area_ha,
                },
                "bottleneck_domain": {
                    "pixels": bottleneck_domain_pixels,
                    "area_ha": bottleneck_domain_area_ha,
                },
            },
            "corridor": [],
            "bottleneck": [],
            "persistent_bottleneck": [],
        }

        # ================================================================
        # 8. CORRIDOR STATISTICS
        # ================================================================

        results["corridor"].append(
            self._intersection_stats(
                "corridor_class_3",
                corridor_class3,
                pixel_area_ha,
                corridor_domain,
            )
        )

        results["corridor"].append(
            self._relative_stats(
                "corridor_class_3_and_tier_3_4",
                corridor_causal,
                corridor_class3,
                pixel_area_ha,
            )
        )

        results["corridor"].append(
            self._relative_stats(
                "corridor_class_3_and_positive_loss",
                corridor_loss,
                corridor_class3,
                pixel_area_ha,
            )
        )

        results["corridor"].append(
            self._relative_stats(
                "corridor_class_3_and_tier_3_4_and_positive_loss",
                corridor_both,
                corridor_class3,
                pixel_area_ha,
            )
        )

        # ================================================================
        # 9. BOTTLENECK STATISTICS
        # ================================================================

        results["bottleneck"].append(
            self._intersection_stats(
                "bottleneck_class_2_3",
                bottleneck_class2_3,
                pixel_area_ha,
                bottleneck_domain,
            )
        )

        results["bottleneck"].append(
            self._relative_stats(
                "bottleneck_class_2_3_and_tier_3_4",
                bottleneck_causal,
                bottleneck_class2_3,
                pixel_area_ha,
            )
        )

        results["bottleneck"].append(
            self._relative_stats(
                "bottleneck_class_2_3_and_positive_loss",
                bottleneck_loss,
                bottleneck_class2_3,
                pixel_area_ha,
            )
        )

        results["bottleneck"].append(
            self._relative_stats(
                "bottleneck_class_2_3_and_tier_3_4_and_positive_loss",
                bottleneck_both,
                bottleneck_class2_3,
                pixel_area_ha,
            )
        )

        # ================================================================
        # 10. PERSISTENT BOTTLENECK STATISTICS
        # ================================================================

        results["persistent_bottleneck"].append(
            self._intersection_stats(
                "bottleneck_class_3",
                bottleneck_class3,
                pixel_area_ha,
                bottleneck_domain,
            )
        )

        results["persistent_bottleneck"].append(
            self._relative_stats(
                "bottleneck_class_3_and_tier_3_4",
                bottleneck3_causal,
                bottleneck_class3,
                pixel_area_ha,
            )
        )

        results["persistent_bottleneck"].append(
            self._relative_stats(
                "bottleneck_class_3_and_positive_loss",
                bottleneck3_loss,
                bottleneck_class3,
                pixel_area_ha,
            )
        )

        results["persistent_bottleneck"].append(
            self._relative_stats(
                "bottleneck_class_3_and_tier_3_4_and_positive_loss",
                bottleneck3_both,
                bottleneck_class3,
                pixel_area_ha,
            )
        )

        # ================================================================
        # 11. SAVE JSON
        # ================================================================

        self.output_dir.mkdir(
            parents=True,
            exist_ok=True,
        )

        json_path = self.output_dir / "spatial_disturbance_synthesis.json"

        with json_path.open("w", encoding="utf-8") as file:
            json.dump(
                results,
                file,
                indent=2,
                ensure_ascii=False,
            )

        # ================================================================
        # 12. PRINT SUMMARY
        # ================================================================

        print("\n" + "=" * 80)
        print("SPATIAL DISTURBANCE SYNTHESIS")
        print("=" * 80)

        print(
            f"Corridor domain : {corridor_domain_pixels:,} pixels | "
            f"{corridor_domain_area_ha:,.2f} ha"
        )

        print(
            f"Bottleneck domain: {bottleneck_domain_pixels:,} pixels | "
            f"{bottleneck_domain_area_ha:,.2f} ha"
        )

        print(f"CRS              : {corridor_crs}")
        print(f"Causal evidence  : Tier >= 3 (Band {self.causal_band})")
        print("Loss criterion   : loss > 0")
        print("Area calculation : WGS84 geodesic")

        for section in (
            "corridor",
            "bottleneck",
            "persistent_bottleneck",
        ):
            print("\n" + "-" * 80)
            print(section.upper())

            for row in results[section]:
                print(
                    f"{row['feature']:<60} "
                    f"{row['pixels']:>10,} px  "
                    f"{row['area_ha']:>12,.2f} ha"
                )

                if "percent_of_reference" in row:
                    print(f"{'':<60}{row['percent_of_reference']:>9.3f}% of reference")
                else:
                    print(f"{'':<60}{row['percent_of_domain']:>9.3f}% of domain")

        print(f"\nJSON saved: {json_path}")

        return results

    @staticmethod
    def _print_results(results: dict) -> None:
        print("\n" + "=" * 80)
        print("SPATIAL DISTURBANCE SYNTHESIS")
        print("=" * 80)

        metadata = results["metadata"]

        print(f"Analysis domain : {metadata['analysis_domain_pixels']:,} pixels")
        print(f"Analysis area   : {metadata['analysis_domain_area_ha']:,.2f} ha")
        print(f"CRS             : {metadata['crs']}")
        print(f"Causal evidence: {metadata['causal_definition']}")
        print(f"Loss criterion  : {metadata['connectivity_loss_definition']}")

        for section in [
            "corridor",
            "bottleneck",
            "persistent_bottleneck",
        ]:
            print("\n" + "-" * 80)
            print(section.upper())

            for row in results[section]:
                print(
                    f"{row['feature']:<60} "
                    f"{row['pixels']:>10,} px  "
                    f"{row['area_ha']:>12,.2f} ha"
                )

                if "percent_of_reference" in row:
                    print(f"{'':<60} {row['percent_of_reference']:>9.3f}% of reference")
                else:
                    print(f"{'':<60} {row['percent_of_domain']:>9.3f}% of domain")
