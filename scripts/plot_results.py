#!/usr/bin/env python3
"""Report charts from the benchmark CSVs (needs matplotlib: `pip install matplotlib`).

    python3 scripts/plot_results.py        # docs/results/bench-*.csv -> docs/results/bench.svg

Three panels side by side rather than one chart with two y-axes: host CPU, images per
second each viewer receives, and p95 latency, against the number of cameras.
"""

import csv
from pathlib import Path

import matplotlib

matplotlib.use("svg")
import matplotlib.pyplot as plt  # noqa: E402 - after selecting the backend

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "docs" / "results"

# Categorical slots 1 and 2 of the reference palette, checked for colour-blind separation
# and contrast on the chart surface; chart ink from the same palette.
SERIES = {
    "main": ("1080p originals, 12–21 Mbit/s", "1080p", "#2a78d6"),
    "sub": ("640 × 360 sub-streams, 0.8 Mbit/s", "360p", "#eb6834"),
}
INK, INK_2, MUTED = "#0b0b0b", "#52514e", "#898781"
GRID, AXIS, SURFACE = "#e1e0d9", "#c3c2b7", "#fcfcfb"
PANELS = [
    ("host_cpu", "Host CPU, % of 8 threads", 105),
    ("delivered_fps_avg", "Images/s received per viewer", 11),
    ("latency_p95_ms", "Latency p95, ms", 130),
]


def load(profile: str) -> list[dict[str, float]]:
    with (RESULTS / f"bench-{profile}.csv").open() as file:
        return [{key: float(value) for key, value in row.items()} for row in csv.DictReader(file)]


def main() -> None:
    plt.rcParams.update({
        "font.family": "DejaVu Sans", "font.size": 7.5, "svg.fonttype": "none",
        "axes.edgecolor": AXIS, "axes.labelcolor": INK_2, "xtick.color": MUTED,
        "ytick.color": MUTED, "axes.facecolor": SURFACE, "figure.facecolor": SURFACE,
    })
    data = {profile: load(profile) for profile in SERIES}
    figure, axes = plt.subplots(1, 3, figsize=(7.2, 2.0))
    for axis, (key, title, top) in zip(axes, PANELS, strict=True):
        for profile, (label, short, color) in SERIES.items():
            rows = data[profile]
            x, y = [r["channels"] for r in rows], [r[key] for r in rows]
            axis.plot(x, y, color=color, linewidth=1.5, marker="o", markersize=4.5,
                      markeredgecolor=SURFACE, markeredgewidth=1.0, label=label, zorder=3)
            axis.annotate(short, (x[-1], y[-1]), xytext=(4, 0), textcoords="offset points",
                          va="center", color=INK_2, fontsize=7)  # direct label, in ink
        axis.set_title(title, loc="left", color=INK, fontsize=7.5, fontweight="bold")
        axis.set_xlim(0, 36)
        axis.set_ylim(0, top)
        axis.set_xticks([4, 8, 16, 24, 32])
        axis.set_xlabel("cameras, one viewer each at 10 fps")
        axis.grid(axis="y", color=GRID, linewidth=0.6)
        axis.set_axisbelow(True)
        axis.tick_params(length=0)
        for side in ("top", "right", "left"):
            axis.spines[side].set_visible(False)
    axes[0].annotate("CPU saturated\nat 16 × 1080p", (16, 100), xytext=(21, 62), color=INK,
                     fontsize=7, arrowprops={"arrowstyle": "-", "color": MUTED, "lw": 0.6})
    handles, labels = axes[0].get_legend_handles_labels()
    figure.legend(handles, labels, loc="upper center", ncol=2, frameon=False,
                  bbox_to_anchor=(0.5, 1.09), labelcolor=INK_2)
    figure.tight_layout(w_pad=1.5)
    figure.savefig(RESULTS / "bench.svg", bbox_inches="tight")
    print(f"wrote {RESULTS / 'bench.svg'}")


if __name__ == "__main__":
    main()
