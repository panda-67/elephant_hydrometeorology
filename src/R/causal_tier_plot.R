# ============================================================
# Causal tier distribution and cost multipliers
# Output: panel (a) cells per tier, panel (b) cost multiplier
# ============================================================

# install.packages(c("ggplot2", "patchwork", "terra"))  # sekali saja
library(ggplot2)
library(patchwork)
library(terra)

r <- rast(
  "data/output_rasters/forensic/p4_spatial_causal_matrix_20260908_220928.tif"
)

tier <- r[[7]]

f <- freq(tier)

f <- f[f$value %in% 0:4, ]

cells <- f$count[match(0:4, f$value)]

multiplier <- c(1.00, 1.10, 1.20, 1.40, 1.60) # harus sama dengan Table 2

df <- data.frame(
  tier       = factor(0:4),
  cells_m    = cells / 1e6,
  pct        = 100 * cells / sum(cells),
  multiplier = multiplier
)

# ------------------------------------------------------------
# 2. WARNA DAN TEMA
# ------------------------------------------------------------
tier_cols <- c(
  "0" = "#9ECAE1", "1" = "#6BAED6", "2" = "#FDAE6B",
  "3" = "#E6550D", "4" = "#A63603"
)

theme_pub <- theme_classic(base_size = 11, base_family = "serif") +
  theme(
    legend.position = "none",
    axis.text       = element_text(colour = "black"),
    axis.title      = element_text(colour = "black"),
    axis.line       = element_line(colour = "black", linewidth = 0.4),
    axis.ticks      = element_line(colour = "black", linewidth = 0.4)
  )

# ------------------------------------------------------------
# 3. PANEL (a): jumlah sel per tier
# ------------------------------------------------------------
p_a <- ggplot(df, aes(x = tier, y = cells_m, fill = tier)) +
  geom_col(width = 0.82, colour = "black", linewidth = 0.3) +
  geom_text(aes(label = sprintf("%.1f%%", pct)),
    vjust = -0.4, size = 3, family = "serif"
  ) +
  scale_fill_manual(values = tier_cols) +
  scale_y_continuous(
    limits = c(0, 6.2), breaks = seq(0, 6, 2),
    expand = c(0, 0)
  ) +
  labs(x = "Causal tier", y = "Cells (millions)") +
  theme_pub

# ------------------------------------------------------------
# 4. PANEL (b): pengali biaya per tier
# ------------------------------------------------------------
p_b <- ggplot(df, aes(x = tier, y = multiplier, fill = tier)) +
  geom_col(width = 0.82, colour = "black", linewidth = 0.3) +
  geom_text(aes(label = sprintf("%.2f", multiplier)),
    vjust = -0.4, size = 3, family = "serif"
  ) +
  scale_fill_manual(values = tier_cols) +
  scale_y_continuous(
    limits = c(0, 1.85), breaks = seq(0, 1.5, 0.5),
    expand = c(0, 0)
  ) +
  labs(x = "Causal tier", y = "Cost multiplier") +
  theme_pub

# ------------------------------------------------------------
# 5. GABUNG DAN SIMPAN
# ------------------------------------------------------------
fig <- (p_a | p_b) +
  plot_annotation(
    tag_levels = "a",
    tag_prefix = "(", tag_suffix = ")"
  ) &
  theme(
    plot.tag = element_text(family = "serif", size = 11),
    plot.tag.position = c(-0.004, 1)
  )

print(fig)

ggsave("results/figures/causal_tier_summary.png", fig, width = 8, height = 3.3, dpi = 600)
ggsave("results/figures/causal_tier_summary.pdf", fig,
  width = 8, height = 3.3,
  device = cairo_pdf
)
