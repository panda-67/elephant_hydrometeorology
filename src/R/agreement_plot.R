# ============================================================
# Connectivity loss by feature and percentile threshold
# ============================================================

library(jsonlite)
library(dplyr)
library(tidyr)
library(purrr)
library(tibble)
library(ggplot2)

# ------------------------------------------------------------
# 1. Read JSON
# ------------------------------------------------------------

json_file <- file.path(
  "data/output_rasters/corridor/connectivity/synthesis",
  "loss_thresholds/connectivity_loss_threshold_synthesis.json"
)

result <- fromJSON(
  json_file,
  simplifyVector = FALSE
)

# ------------------------------------------------------------
# 2. Select features
# ------------------------------------------------------------

selected_features <- c(
  "corridor_class_3",
  "bottleneck_class_2_3",
  "persistent_bottleneck_class_3"
)

thresholds <- c("P65", "P75", "P90")

# ------------------------------------------------------------
# 3. Extract statistics directly from JSON
# ------------------------------------------------------------

feature_results <- map_dfr(selected_features, function(feature_name) {
  feature_data <- result$features[[feature_name]]

  map_dfr(thresholds, function(threshold_name) {
    x <- feature_data[[threshold_name]]

    tibble(
      feature = feature_name,
      threshold = threshold_name,
      feature_total_pixels = x$feature_total_pixels,
      loss_positive_percent = x$loss_positive_percent,
      threshold_percent = x$percent_of_feature_pixels
    )
  })
})

# ------------------------------------------------------------
# 4. Prepare plotting data
# ------------------------------------------------------------

plot_data <- feature_results %>%
  group_by(feature) %>%
  summarise(
    `Loss > 0` = first(loss_positive_percent),
    `>= P65` = first(threshold_percent[threshold == "P65"]),
    `>= P75` = first(threshold_percent[threshold == "P75"]),
    `>= P90` = first(threshold_percent[threshold == "P90"]),
    .groups = "drop"
  ) %>%
  pivot_longer(
    cols = -feature,
    names_to = "metric",
    values_to = "percentage"
  ) %>%
  mutate(
    feature = factor(
      feature,
      levels = selected_features,
      labels = c(
        "Corridor core",
        "Bottleneck classes 2–3",
        "Persistent bottleneck"
      )
    ),
    metric = factor(
      metric,
      levels = c(
        "Loss > 0",
        ">= P65",
        ">= P75",
        ">= P90"
      )
    )
  )

# ------------------------------------------------------------
# 5. Plot
# ------------------------------------------------------------

p <- ggplot(
  plot_data,
  aes(
    x = feature,
    y = percentage,
    fill = metric
  )
) +
  geom_col(
    position = position_dodge(width = 0.85),
    width = 0.75
  ) +
  geom_text(
    aes(label = sprintf("%.1f", percentage)),
    position = position_dodge(width = 0.85),
    vjust = -0.35,
    size = 3
  ) +
  scale_fill_manual(
    values = c(
      "Loss > 0" = "#4D4D4D",
      ">= P65" = "#1F78B4",
      ">= P75" = "#FF7F0E",
      ">= P90" = "#E31A1C"
    )
  ) +
  scale_y_continuous(
    limits = c(0, 112),
    breaks = seq(0, 100, 20),
    expand = expansion(mult = c(0, 0.02))
  ) +
  labs(
    x = NULL,
    y = "Feature cells (%)",
    fill = NULL
  ) +
  theme_classic(base_family = "serif") +
  theme(
    legend.position = "top",
    axis.text.x = element_text(
      size = 10,
      color = "black"
    ),
    axis.text.y = element_text(
      size = 9,
      color = "black"
    ),
    axis.title.y = element_text(size = 10),
    legend.text = element_text(size = 9)
  )

# ------------------------------------------------------------
# 6. Export
# ------------------------------------------------------------

ggsave(
  "results/figures/connectivity_loss_by_feature.png",
  plot = p,
  width = 8,
  height = 3.6,
  dpi = 600
)

ggsave(
  "results/figures/connectivity_loss_by_feature.pdf",
  plot = p,
  width = 8,
  height = 3.6,
  device = cairo_pdf
)

# ------------------------------------------------------------
# 7. Inspect extracted values
# ------------------------------------------------------------

print(plot_data)
