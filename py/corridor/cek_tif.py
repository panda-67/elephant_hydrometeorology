import numpy as np
import rasterio
from rasterio.warp import Resampling, reproject

corridor_path = "data/output_rasters/corridor/connectivity/synthesis/spatial/corridor_spatial_synthesis.tif"
bottleneck_path = "data/output_rasters/corridor/connectivity/synthesis/spatial/bottleneck_synthesis.tif"
loss_path = "data/output_rasters/corridor/connectivity/flood/flood_induced_connectivity_loss.tif"

with rasterio.open(corridor_path) as src:
    corridor = src.read(1)
    ref_profile = src.profile.copy()
    ref_transform = src.transform
    ref_crs = src.crs
    corridor_nodata = src.nodata

with rasterio.open(bottleneck_path) as src:
    bottleneck = src.read(1)
    print(
        "Bottleneck grid sama:",
        src.shape == corridor.shape
        and src.transform == ref_transform
        and src.crs == ref_crs,
    )

with rasterio.open(loss_path) as src:
    source_loss = src.read(1).astype(np.float32)
    loss = np.full(corridor.shape, np.nan, dtype=np.float32)

    reproject(
        source=source_loss,
        destination=loss,
        src_transform=src.transform,
        src_crs=src.crs,
        src_nodata=src.nodata,
        dst_transform=ref_transform,
        dst_crs=ref_crs,
        dst_nodata=np.nan,
        resampling=Resampling.bilinear,
    )

print("Corridor grid:", corridor.shape, ref_crs, ref_transform)
print("Loss valid:", np.isfinite(loss).sum())

masks = {
    "corridor_class_3": corridor == 3,
    "bottleneck_class_2_3": np.isin(bottleneck, [2, 3]),
    "persistent_bottleneck_class_3": bottleneck == 3,
}

thresholds = {
    "P65": 0.02934240,
    "P75": 0.04163861,
    "P90": 0.06661580,
}

for name, feature in masks.items():
    valid = feature & np.isfinite(loss)
    values = loss[valid]

    print(f"\n{name}")
    print("Candidate pixels:", int(valid.sum()))

    if values.size == 0:
        print("Tidak ada piksel valid.")
        continue

    print(
        "min / median / mean / max:",
        float(values.min()),
        float(np.median(values)),
        float(values.mean()),
        float(values.max()),
    )

    for threshold_name, threshold in thresholds.items():
        print(
            threshold_name,
            int((values >= threshold).sum()),
            "pixels above threshold",
        )
