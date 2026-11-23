import subprocess
import time
import zipfile
from pathlib import Path

import ee
import requests


class TopographyService:
    """
    Topographic analysis service.

    Features:
    - Download DEM from Google Earth Engine
    - Generate elevation contours
    - Generate slope
    - Generate hillshade
    """

    def __init__(
        self,
        roi: ee.Geometry,
        output_dir: str,
        dem_dataset: str = "USGS/SRTMGL1_003",
        export_crs: str = "EPSG:32647",
        scale: int = 30,
    ):
        self.roi = roi
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)

        self.dem_dataset = dem_dataset
        self.export_crs = export_crs
        self.scale = scale

        self.dem = ee.Image(dem_dataset).select("elevation").clip(roi)

    # --------------------------------------------------
    # DOWNLOAD DEM
    # --------------------------------------------------

    def download_dem(
        self,
        filename: str = "dem.tif",
        retries: int = 5,
    ) -> Path:

        output_file = self.output_dir / filename
        temp_file = output_file.with_suffix(".part")

        for attempt in range(1, retries + 1):
            try:
                print(f"\n[DEM] Download attempt {attempt}/{retries}")

                params = {
                    "region": self.roi,
                    "scale": self.scale,
                    "crs": self.export_crs,
                    "format": "GEO_TIFF",
                }

                url = self.dem.getDownloadURL(params)

                with requests.get(
                    url,
                    stream=True,
                    timeout=(30, 300),
                ) as response:
                    response.raise_for_status()

                    with open(temp_file, "wb") as file:
                        for chunk in response.iter_content(chunk_size=1024 * 1024):
                            if chunk:
                                file.write(chunk)

                if not temp_file.exists() or temp_file.stat().st_size == 0:
                    raise RuntimeError("Downloaded DEM is empty.")

                # Handle ZIP response if Earth Engine returns one.
                if zipfile.is_zipfile(temp_file):
                    with zipfile.ZipFile(temp_file) as archive:
                        tif_files = [
                            name
                            for name in archive.namelist()
                            if name.lower().endswith((".tif", ".tiff"))
                        ]

                        if not tif_files:
                            raise RuntimeError(
                                "No GeoTIFF found in downloaded archive."
                            )

                        with archive.open(tif_files[0]) as source:
                            with open(output_file, "wb") as destination:
                                while True:
                                    chunk = source.read(1024 * 1024)
                                    if not chunk:
                                        break
                                    destination.write(chunk)

                    temp_file.unlink()

                else:
                    # Validate TIFF signature.
                    with open(temp_file, "rb") as file:
                        signature = file.read(4)

                    valid_signatures = (
                        b"II*\x00",
                        b"MM\x00*",
                    )

                    if signature not in valid_signatures:
                        raise RuntimeError(
                            "Downloaded response is not a valid GeoTIFF."
                        )

                    temp_file.replace(output_file)

                if output_file.stat().st_size == 0:
                    raise RuntimeError("Output DEM is empty.")

                print(f"[✓] DEM saved: {output_file}")
                print(
                    f"[INFO] Size: {output_file.stat().st_size / (1024 * 1024):.2f} MB"
                )

                return output_file

            except requests.exceptions.HTTPError as error:
                status = error.response.status_code

                if status not in (429, 500, 502, 503, 504):
                    raise

                if attempt == retries:
                    raise

                wait = min(2**attempt, 60)

                print(f"[WARNING] HTTP {status}. Retrying in {wait} seconds...")

                time.sleep(wait)

            except (
                requests.exceptions.RequestException,
                RuntimeError,
            ) as error:
                if attempt == retries:
                    raise

                wait = min(2**attempt, 60)

                print(f"[WARNING] {error}")
                print(f"[INFO] Retrying in {wait} seconds...")

                time.sleep(wait)

            finally:
                if temp_file.exists():
                    temp_file.unlink()

        raise RuntimeError("DEM download failed.")

    # --------------------------------------------------
    # CONTOUR
    # --------------------------------------------------

    def generate_contours(
        self,
        dem_path: Path,
        interval_m: int = 25,
        output_name: str = "contours.geojson",
    ) -> Path:

        if interval_m <= 0:
            raise ValueError("Contour interval must be positive.")

        output_file = self.output_dir / output_name

        cmd = [
            "gdal_contour",
            "-f",
            "GeoJSON",
            "-a",
            "elevation",
            "-i",
            str(interval_m),
            str(dem_path),
            str(output_file),
        ]

        print("[CONTOUR]", " ".join(cmd))

        subprocess.run(cmd, check=True)

        print(f"[✓] Contours saved: {output_file}")

        return output_file

    # --------------------------------------------------
    # SLOPE
    # --------------------------------------------------

    def generate_slope(
        self,
        dem_path: Path,
        output_name: str = "slope.tif",
    ) -> Path:

        output_file = self.output_dir / output_name

        cmd = [
            "gdaldem",
            "slope",
            str(dem_path),
            str(output_file),
            "-compute_edges",
        ]

        print("[SLOPE]", " ".join(cmd))

        subprocess.run(cmd, check=True)

        print(f"[✓] Slope saved: {output_file}")

        return output_file

    # --------------------------------------------------
    # HILLSHADE
    # --------------------------------------------------

    def generate_hillshade(
        self,
        dem_path: Path,
        output_name: str = "hillshade.tif",
    ) -> Path:

        output_file = self.output_dir / output_name

        cmd = [
            "gdaldem",
            "hillshade",
            str(dem_path),
            str(output_file),
            "-compute_edges",
        ]

        print("[HILLSHADE]", " ".join(cmd))

        subprocess.run(cmd, check=True)

        print(f"[✓] Hillshade saved: {output_file}")

        return output_file

    # --------------------------------------------------
    # COMPLETE PIPELINE
    # --------------------------------------------------

    def run(
        self,
        contour_interval: int = 25,
    ):

        print("\n[STAGE 1] Downloading DEM...")
        dem_file = self.download_dem()

        print("\n[STAGE 2] Generating contours...")
        contour_file = self.generate_contours(
            dem_file,
            interval_m=contour_interval,
        )

        print("\n[STAGE 3] Generating slope...")
        slope_file = self.generate_slope(dem_file)

        print("\n[STAGE 4] Generating hillshade...")
        hillshade_file = self.generate_hillshade(dem_file)

        print("\n[✓] Topographic pipeline completed.")

        return {
            "dem": dem_file,
            "contours": contour_file,
            "slope": slope_file,
            "hillshade": hillshade_file,
        }
