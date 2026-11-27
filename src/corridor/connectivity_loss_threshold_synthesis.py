from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import rasterio
from pyproj import Geod
from rasterio.enums import Resampling
from rasterio.warp import reproject


class ConnectivityLossThresholdSynthesis:
    """Analyze P65/P75/P90 loss thresholds against corridor and bottleneck masks."""

    PERCENTILES = (65, 75, 90)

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
        valid = np.isfinite(data)

        if nodata is not None:
            if np.issubdtype(data.dtype, np.floating):
                valid &= ~np.isclose(data, nodata)
            else:
                valid &= data != nodata

        return valid

    def _read_aligned_loss(
        self,
        reference_profile: dict,
    ) -> tuple[np.ndarray, np.ndarray]:
        """Align continuous loss bilinearly and its validity mask by nearest."""

        height = reference_profile["height"]
        width = reference_profile["width"]

        with rasterio.open(self.loss_path) as src:
            source = src.read(1).astype(np.float32)
            source_valid = self._valid_mask(source, src.nodata)

            loss = np.full((height, width), np.nan, dtype=np.float32)

            reproject(
                source=source,
                destination=loss,
                src_transform=src.transform,
                src_crs=src.crs,
                src_nodata=src.nodata,
                dst_transform=reference_profile["transform"],
                dst_crs=reference_profile["crs"],
                dst_nodata=np.nan,
                resampling=Resampling.bilinear,
            )

            aligned_mask = np.zeros((height, width), dtype=np.uint8)

            reproject(
                source=source_valid.astype(np.uint8),
                destination=aligned_mask,
                src_transform=src.transform,
                src_crs=src.crs,
                dst_transform=reference_profile["transform"],
                dst_crs=reference_profile["crs"],
                dst_nodata=0,
                resampling=Resampling.nearest,
            )

        valid = (aligned_mask == 1) & np.isfinite(loss)
        return loss, valid

    def _pixel_areas(
        self,
        shape: tuple[int, int],
        transform,
        crs,
    ) -> np.ndarray:
        """Calculate geodesic pixel area in hectares for a geographic grid."""

        if crs is None or not crs.is_geographic:
            raise ValueError(
                f"Geodesic area calculation requires a geographic CRS; got {crs}"
            )

        height, width = shape
        left = transform.c
        right = left + width * transform.a

        row_areas = np.empty(height, dtype=np.float64)

        for row in range(height):
            lat_top = transform.f + row * transform.e
            lat_bottom = lat_top + transform.e

            area_m2, _ = self.geod.polygon_area_perimeter(
                [left, right, right, left],
                [lat_top, lat_top, lat_bottom, lat_bottom],
            )

            row_areas[row] = abs(area_m2) / width / 10_000.0

        return np.broadcast_to(
            row_areas[:, None],
            (height, width),
        )

    @staticmethod
    def _save_class_raster(
        path: Path,
        classes: np.ndarray,
        valid: np.ndarray,
        profile: dict,
    ) -> None:
        output = np.full(classes.shape, 255, dtype=np.uint8)
        output[valid] = classes[valid].astype(np.uint8)

        output_profile = profile.copy()
        output_profile.update(
            count=1,
            dtype="uint8",
            nodata=255,
            compress="deflate",
            predictor=2,
        )

        with rasterio.open(path, "w", **output_profile) as dst:
            dst.write(output, 1)
            dst.set_band_description(
                1,
                "Loss percentile class: 0< P65, 1=P65-P75, 2=P75-P90, 3>=P90",
            )

    @staticmethod
    def _mask_stats(
        name: str,
        mask: np.ndarray,
        reference: np.ndarray,
        loss: np.ndarray,
        pixel_area_ha: np.ndarray,
        domain_pixels: int,
        domain_area_ha: float,
        domain_prevalence_pixels: float,
        domain_prevalence_area: float,
    ) -> dict:
        """Summarize threshold exceedance relative to the full feature."""

        # Complete feature denominator
        feature_mask = reference
        feature_pixels = int(feature_mask.sum())
        feature_area_ha = float(pixel_area_ha[feature_mask].sum())

        # Selected cells exceeding the current threshold
        selected = mask & feature_mask
        count = int(selected.sum())
        area_ha = float(pixel_area_ha[selected].sum())

        # All cells with positive connectivity loss
        positive_loss = feature_mask & (loss > 0)
        positive_pixels = int(positive_loss.sum())
        positive_area_ha = float(pixel_area_ha[positive_loss].sum())

        selected_loss = loss[selected]

        # Percentages relative to the complete feature
        pct_pixels = count / feature_pixels * 100 if feature_pixels else 0.0

        pct_area = area_ha / feature_area_ha * 100 if feature_area_ha else 0.0

        positive_pct_pixels = (
            positive_pixels / feature_pixels * 100 if feature_pixels else 0.0
        )

        positive_pct_area = (
            positive_area_ha / feature_area_ha * 100 if feature_area_ha else 0.0
        )

        # Prevalence within the complete analysis domain
        prevalence_pixels = count / domain_pixels * 100 if domain_pixels else 0.0

        prevalence_area = area_ha / domain_area_ha * 100 if domain_area_ha else 0.0

        return {
            "feature": name,
            # Complete feature denominator
            "feature_total_pixels": feature_pixels,
            "feature_total_area_ha": feature_area_ha,
            # Positive connectivity loss (> 0)
            "loss_positive_pixels": positive_pixels,
            "loss_positive_area_ha": positive_area_ha,
            "loss_positive_percent": positive_pct_pixels,
            "loss_positive_area_percent": positive_pct_area,
            # Current percentile exceedance
            "pixels": count,
            "area_ha": area_ha,
            "percent_of_feature_pixels": pct_pixels,
            "percent_of_feature_area": pct_area,
            # Analysis-domain prevalence
            "percent_of_analysis_domain_pixels": prevalence_pixels,
            "percent_of_analysis_domain_area": prevalence_area,
            "domain_prevalence_pixels_percent": domain_prevalence_pixels,
            "domain_prevalence_area_percent": domain_prevalence_area,
            "pixel_prevalence_ratio": (
                prevalence_pixels / domain_prevalence_pixels
                if domain_prevalence_pixels > 0
                else None
            ),
            "area_prevalence_ratio": (
                prevalence_area / domain_prevalence_area
                if domain_prevalence_area > 0
                else None
            ),
            "mean_loss": (float(np.mean(selected_loss)) if count else None),
            "median_loss": (float(np.median(selected_loss)) if count else None),
        }

    def run(self) -> dict:
        corridor, profile, transform, corridor_nodata, crs = self._read(
            self.corridor_path
        )
        bottleneck, _, _, bottleneck_nodata, bottleneck_crs = self._read(
            self.bottleneck_path
        )
        causal, _, _, causal_nodata, causal_crs = self._read(
            self.causal_path,
            band=self.causal_band,
        )

        loss, loss_valid = self._read_aligned_loss(profile)

        if corridor.shape != bottleneck.shape or corridor.shape != causal.shape:
            raise ValueError(
                "Corridor, bottleneck, and causal raster dimensions differ."
            )

        if str(crs) != str(bottleneck_crs) or str(crs) != str(causal_crs):
            raise ValueError("Categorical raster CRS mismatch.")

        if crs is None or not crs.is_geographic:
            raise ValueError(f"Expected geographic reference CRS; got {crs}")

        corridor_valid = self._valid_mask(corridor, corridor_nodata)
        bottleneck_valid = self._valid_mask(bottleneck, bottleneck_nodata)
        causal_valid = self._valid_mask(causal, causal_nodata)

        loss_valid &= np.isfinite(loss)

        # Use the full common valid analysis domain, not only synthesis candidates.
        analysis_domain = causal_valid & loss_valid

        if not np.any(analysis_domain):
            raise ValueError("No common valid pixels in the loss analysis domain.")

        pixel_area_ha = self._pixel_areas(
            corridor.shape,
            transform,
            crs,
        )

        domain_pixels = int(analysis_domain.sum())
        domain_area_ha = float(pixel_area_ha[analysis_domain].sum())

        domain_loss = loss[analysis_domain].astype(np.float64)

        # Compute thresholds ONCE on the shared analysis domain.
        quantiles = np.percentile(
            domain_loss,
            self.PERCENTILES,
            method="linear",
        )

        thresholds = {
            percentile: float(value)
            for percentile, value in zip(self.PERCENTILES, quantiles)
        }

        # The same thresholds are applied to every feature.
        exceedance_masks = {
            percentile: analysis_domain & (loss >= threshold)
            for percentile, threshold in thresholds.items()
        }

        domain_prevalence = {}
        for percentile, mask in exceedance_masks.items():
            domain_prevalence[percentile] = {
                "pixels_percent": float(mask.sum() / domain_pixels * 100),
                "area_percent": float(pixel_area_ha[mask].sum() / domain_area_ha * 100),
            }

        corridor_domain = corridor_valid & analysis_domain
        bottleneck_domain = bottleneck_valid & analysis_domain

        features = {
            "corridor_class_3": corridor_domain & (corridor == 3),
            "bottleneck_class_2_3": bottleneck_domain & np.isin(bottleneck, [2, 3]),
            "persistent_bottleneck_class_3": bottleneck_domain & (bottleneck == 3),
        }

        # Add high causal-evidence intersections.
        high_causal = causal >= 3
        features.update(
            {
                "corridor_class_3_tier_3_4": (
                    features["corridor_class_3"] & high_causal
                ),
                "bottleneck_class_2_3_tier_3_4": (
                    features["bottleneck_class_2_3"] & high_causal
                ),
                "persistent_bottleneck_class_3_tier_3_4": (
                    features["persistent_bottleneck_class_3"] & high_causal
                ),
            }
        )

        results = {
            "metadata": {
                "crs": str(crs),
                "causal_band": self.causal_band,
                "causal_definition": "Tier >= 3",
                "loss_raster": str(self.loss_path),
                "loss_alignment": "bilinear values; nearest-neighbor validity mask",
                "threshold_method": "numpy percentile, linear interpolation",
                "threshold_reference_domain": (
                    "all pixels valid in both causal raster and aligned loss raster"
                ),
                "thresholds_are_computed_once": True,
                "domain_pixels": domain_pixels,
                "domain_area_ha": domain_area_ha,
                "loss_min": float(np.min(domain_loss)),
                "loss_max": float(np.max(domain_loss)),
                "loss_mean": float(np.mean(domain_loss)),
                "loss_median": float(np.median(domain_loss)),
                "feature_statistics": {
                    "denominator": "all valid cells within each feature",
                    "positive_loss_definition": "loss > 0",
                    "percentile_exceedance_definition": "loss >= global percentile threshold",
                    "percentile_reference": "shared analysis domain",
                },
            },
            "thresholds": {},
            "features": {},
        }

        for percentile, threshold in thresholds.items():
            results["thresholds"][f"P{percentile}"] = {
                "loss_threshold": threshold,
                "domain_exceedance": domain_prevalence[percentile],
                "interpretation": (
                    f"Pixels with loss >= the {percentile}th percentile threshold"
                ),
            }

        # Count and area for each feature, by threshold.
        for feature_name, feature_mask in features.items():
            feature_results = {}

            for percentile in self.PERCENTILES:
                domain_prev = domain_prevalence[percentile]

                stats = self._mask_stats(
                    name=feature_name,
                    mask=feature_mask & exceedance_masks[percentile],
                    reference=feature_mask,
                    loss=loss,
                    pixel_area_ha=pixel_area_ha,
                    domain_pixels=domain_pixels,
                    domain_area_ha=domain_area_ha,
                    domain_prevalence_pixels=domain_prev["pixels_percent"],
                    domain_prevalence_area=domain_prev["area_percent"],
                )

                # Also describe the entire feature, independent of threshold.
                stats["threshold"] = f"P{percentile}"
                stats["loss_threshold"] = thresholds[percentile]
                feature_results[f"P{percentile}"] = stats

            results["features"][feature_name] = feature_results

        # Raster classes: 0 < P65; 1 = P65-P75; 2 = P75-P90; 3 >= P90.
        p65, p75, p90 = (thresholds[p] for p in self.PERCENTILES)
        loss_classes = np.zeros(loss.shape, dtype=np.uint8)
        loss_classes[analysis_domain & (loss >= p65)] = 1
        loss_classes[analysis_domain & (loss >= p75)] = 2
        loss_classes[analysis_domain & (loss >= p90)] = 3

        raster_path = self.output_dir / "connectivity_loss_percentile_classes.tif"
        self._save_class_raster(
            raster_path,
            loss_classes,
            analysis_domain,
            profile,
        )

        # Binary exceedance rasters retain the same shared thresholds.
        for percentile in self.PERCENTILES:
            binary = exceedance_masks[percentile].astype(np.uint8)
            binary_path = self.output_dir / (
                f"connectivity_loss_exceeds_p{percentile}.tif"
            )
            self._save_class_raster(
                binary_path,
                binary,
                analysis_domain,
                profile,
            )

        results["metadata"]["class_raster"] = str(raster_path)
        results["metadata"]["class_values"] = {
            "0": "Below P65",
            "1": "P65 to below P75",
            "2": "P75 to below P90",
            "3": "P90 or above",
            "255": "NoData",
        }

        json_path = self.output_dir / "connectivity_loss_threshold_synthesis.json"
        with json_path.open("w", encoding="utf-8") as file:
            json.dump(results, file, indent=2, ensure_ascii=False)

        self._print_summary(results)
        print(f"\nJSON saved: {json_path}")
        print(f"Class raster saved: {raster_path}")

        return results

    @staticmethod
    def _print_summary(results: dict) -> None:
        print("\n" + "=" * 88)
        print("CONNECTIVITY LOSS P65 / P75 / P90 SYNTHESIS")
        print("=" * 88)

        metadata = results["metadata"]
        print(f"CRS                 : {metadata['crs']}")
        print(f"Analysis domain     : {metadata['domain_pixels']:,} pixels")
        print(f"Analysis area       : {metadata['domain_area_ha']:,.2f} ha")
        print(f"Loss median         : {metadata['loss_median']:.8f}")
        print(f"Loss mean           : {metadata['loss_mean']:.8f}")

        print("\nTHRESHOLDS")
        for name, data in results["thresholds"].items():
            prev = data["domain_exceedance"]
            print(
                f"{name:<6} threshold={data['loss_threshold']:.8f} | "
                f"domain exceedance={prev['pixels_percent']:.3f}% pixels, "
                f"{prev['area_percent']:.3f}% area"
            )

        for feature_name, thresholds in results["features"].items():
            print("\n" + "-" * 88)
            print(feature_name)

            for percentile, stats in thresholds.items():
                print(
                    f"  {percentile}: {stats['pixels']:,} px | "
                    f"{stats['area_ha']:,.2f} ha | "
                    f"{stats['percent_of_feature_pixels']:.2f}% of feature | "
                    f"prevalence ratio={stats['pixel_prevalence_ratio']}"
                )
