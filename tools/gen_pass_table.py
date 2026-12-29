#!/usr/bin/env python3
"""gen_pass_table.py - Doppler curve of a LEO pass for proc_satellite_tx.

A satellite on a straight line past the observer at constant speed gives

    f_d(t) = -f_max * u / sqrt(u^2 + tau^2),   u = t - t_c

with t_c the closest point, the middle of the pass. tau sets how sharp the
turn is; here it is chosen so the curve reaches 95 % of f_max at both ends
of the pass (u = +-1 in units of half the pass): tau^2 = 1 / 0.95^2 - 1.

The curve is odd, so only u = 0..1 is stored, 33 points, 1.0 = 32767. The
baseband interpolates between them; the largest error of the straight
segments is 0.1 % of f_max, near the middle where the curve bends most.

Usage: python3 tools/gen_pass_table.py [--check]
"""
from __future__ import annotations

import math
import sys

from proc_tables import update

SEGMENTS = 32  # per half pass, pass_segments in the baseband
SCALE = 32767
END = 0.95
TAU2 = 1 / END**2 - 1


def curve(u: float) -> float:
    """Normalised offset at u (-1 = start, 0 = middle, 1 = end); +END at the start."""
    return -u / math.sqrt(u * u + TAU2)


def table() -> list[int]:
    return [round(-SCALE * curve(j / SEGMENTS)) for j in range(SEGMENTS + 1)]


def main() -> int:
    t = table()
    rows = [", ".join(str(v) for v in t[k:k + 11]) for k in range(0, len(t), 11)]
    return update({"pass_curve": (f"constexpr int16_t pass_curve[{SEGMENTS + 1}]", ",\n".join(rows))},
                  {"pass_segments": SEGMENTS})


if __name__ == "__main__":
    sys.exit(main())
