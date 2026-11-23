from __future__ import annotations

import argparse
from pathlib import Path

from src.corridor.connectivity_loss_threshold_synthesis import (
    ConnectivityLossThresholdSynthesis,
)


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Analyze P65/P75/P90 flood-adjusted connectivity loss "
            "against corridor and bottleneck synthesis."
        )
    )

    parser.add_argument(
        "--corridor",
        type=Path,
        default=Path(
            "data/output_rasters/corridor/connectivity/synthesis/spatial/corridor_spatial_synthesis.tif"
        ),
    )
    parser.add_argument(
        "--bottleneck",
        type=Path,
        default=Path(
            "data/output_rasters/corridor/connectivity/synthesis/spatial/bottleneck_synthesis.tif"
        ),
    )
    parser.add_argument(
        "--causal",
        type=Path,
        default=Path(
            "data/output_rasters/forensic/p4_spatial_causal_matrix_20260908_220928.tif"
        ),
    )
    parser.add_argument(
        "--loss",
        type=Path,
        default=Path(
            "data/output_rasters/corridor/connectivity/flood/flood_induced_connectivity_loss.tif"
        ),
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path(
            "data/output_rasters/corridor/connectivity/synthesis/loss_thresholds"
        ),
    )
    parser.add_argument(
        "--causal-band",
        type=int,
        default=7,
    )

    args = parser.parse_args()

    analysis = ConnectivityLossThresholdSynthesis(
        corridor_raster=args.corridor,
        bottleneck_raster=args.bottleneck,
        causal_raster=args.causal,
        loss_raster=args.loss,
        output_dir=args.output,
        causal_band=args.causal_band,
    )

    analysis.run()


if __name__ == "__main__":
    main()
