"""Confidence intervals, Markdown tables and the chart style shared by the scorer and the audit."""

from __future__ import annotations

import math
from typing import Any

import pandas as pd

SERIES = "#257de0"  # one series per chart, so one hue
INK, INK_2, GRID = "#191919", "#666666", "#e6e6e6"


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """Wilson score interval for k successes out of n."""
    if n == 0:
        return float("nan"), float("nan")
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return max(0.0, centre - half), min(1.0, centre + half)


def pct_ci(k: int, n: int) -> str:
    lo, hi = wilson(k, n)
    return f"{100 * k / n:.0f}% ({100 * lo:.0f} to {100 * hi:.0f})" if n else "n/a"


def md_table(table: pd.DataFrame) -> str:
    if table.empty:
        return "_No data._"
    cols = list(table.columns)
    lines = ["| " + " | ".join(cols) + " |", "| " + " | ".join("---" for _ in cols) + " |"]
    lines += ["| " + " | ".join(str(v) for v in row) + " |" for row in table.itertuples(index=False)]
    return "\n".join(lines)


def style_axes(ax: Any, ylabel: str, title: str) -> None:
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(GRID)
    ax.tick_params(colors=INK_2, labelsize=9, length=0)
    ax.yaxis.grid(True, color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    ax.set_ylabel(ylabel, color=INK_2, fontsize=9)
    ax.set_title(title, color=INK, fontsize=11, loc="left", pad=12)


# --- statistics for the held-out test set -----------------------------------------------------------------------
# Cases written for the same trial share its criteria, so they are not independent. Intervals therefore resample
# whole trials (a cluster bootstrap), and paired comparisons resample the same trials for both systems.

def _cluster_sums(clusters: list[str], *columns: list[float]):
    import numpy as np

    names = sorted(set(clusters))
    index = {name: n for n, name in enumerate(names)}
    size = np.zeros(len(names))
    sums = [np.zeros(len(names)) for _ in columns]
    for row, cluster in enumerate(clusters):
        size[index[cluster]] += 1
        for total, column in zip(sums, columns):
            total[index[cluster]] += column[row]
    return size, sums


def cluster_bootstrap_rate(values: list[float], clusters: list[str], draws: int = 2000, seed: int = 2027
                           ) -> tuple[float, float, float]:
    """A rate with a 95% percentile interval from resampling clusters. Returns (rate, low, high) as fractions."""
    import numpy as np

    if not values:
        return float("nan"), float("nan"), float("nan")
    size, (total,) = _cluster_sums(clusters, values)
    rng = np.random.default_rng(seed)
    picks = rng.integers(0, len(size), size=(draws, len(size)))
    rates = total[picks].sum(axis=1) / size[picks].sum(axis=1)
    low, high = np.percentile(rates, [2.5, 97.5])
    return float(total.sum() / size.sum()), float(low), float(high)


def cluster_bootstrap_difference(a: list[float], b: list[float], clusters: list[str], draws: int = 2000,
                                 seed: int = 2027) -> tuple[float, float, float]:
    """The difference in rates (a minus b) on the same cases, with a 95% interval from resampling clusters."""
    import numpy as np

    if not a:
        return float("nan"), float("nan"), float("nan")
    size, (sum_a, sum_b) = _cluster_sums(clusters, a, b)
    rng = np.random.default_rng(seed)
    picks = rng.integers(0, len(size), size=(draws, len(size)))
    diffs = (sum_a[picks].sum(axis=1) - sum_b[picks].sum(axis=1)) / size[picks].sum(axis=1)
    low, high = np.percentile(diffs, [2.5, 97.5])
    return float((sum_a.sum() - sum_b.sum()) / size.sum()), float(low), float(high)


def mcnemar_exact(only_a: int, only_b: int) -> float:
    from scipy.stats import binomtest

    return float(binomtest(min(only_a, only_b), only_a + only_b, 0.5).pvalue) if only_a + only_b else 1.0


def holm(p_values: list[float]) -> list[float]:
    """Holm's step-down adjustment for a family of tests; returns adjusted p-values in the original order."""
    order = sorted(range(len(p_values)), key=lambda i: p_values[i])
    adjusted = [0.0] * len(p_values)
    running = 0.0
    for rank, i in enumerate(order):
        running = max(running, min(1.0, (len(p_values) - rank) * p_values[i]))
        adjusted[i] = running
    return adjusted
