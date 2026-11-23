from src.corridor.spatial_disturbance_synthesis import SpatialDisturbanceSynthesis


def main() -> None:
    analysis = SpatialDisturbanceSynthesis(
        corridor_raster=(
            "data/output_rasters/corridor/connectivity/synthesis/spatial/corridor_spatial_synthesis.tif"
        ),
        bottleneck_raster=(
            "data/output_rasters/corridor/connectivity/synthesis/spatial/bottleneck_synthesis.tif"
        ),
        causal_raster=(
            "data/output_rasters/forensic/p4_spatial_causal_matrix_20260908_220928.tif"
        ),
        loss_raster=(
            "data/output_rasters/corridor/connectivity/flood/flood_induced_connectivity_loss.tif"
        ),
        output_dir=("data/output_rasters/corridor/connectivity/synthesis"),
        causal_band=7,
    )

    analysis.run()


if __name__ == "__main__":
    main()
