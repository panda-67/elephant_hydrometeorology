from pathlib import Path

import numpy as np
import rasterio

RASTERS = [
    Path(
        "data/output_rasters/corridor/connectivity/synthesis/spatial/corridor_spatial_synthesis.tif"
    ),
    Path(
        "data/output_rasters/corridor/connectivity/synthesis/spatial/bottleneck_synthesis.tif"
    ),
]


for raster_path in RASTERS:
    print("\n" + "=" * 80)
    print(raster_path.name)
    print("=" * 80)

    with rasterio.open(raster_path) as src:
        data = src.read(1)

        nodata = src.nodata
        transform = src.transform

        # Valid cells
        if nodata is not None:
            valid = data != nodata
        else:
            valid = np.isfinite(data)

        values = data[valid]

        # Luas satu pixel dalam satuan CRS
        pixel_width = abs(transform.a)
        pixel_height = abs(transform.e)
        pixel_area = pixel_width * pixel_height

        # Jika projected CRS, langsung m²
        # Jika geographic CRS, perlu geodesic area.
        if src.crs and src.crs.is_projected:
            pixel_area_ha = pixel_area / 10_000
        else:
            pixel_area_ha = None

        total_valid = values.size

        print(f"CRS             : {src.crs}")
        print(f"Raster size     : {src.width} x {src.height}")
        print(f"NoData          : {nodata}")
        print(f"Valid pixels    : {total_valid:,}")

        print("\nClass statistics:")

        for cls in sorted(np.unique(values)):
            count = np.count_nonzero(values == cls)
            percentage = count / total_valid * 100

            if pixel_area_ha is not None:
                area_ha = count * pixel_area_ha
                print(
                    f"  Class {int(cls)} : "
                    f"{count:>12,} pixels | "
                    f"{area_ha:>12,.2f} ha | "
                    f"{percentage:>8.3f}%"
                )
            else:
                print(f"  Class {int(cls)} : {count:>12,} pixels | {percentage:>8.3f}%")
