#!/usr/bin/env python3
"""gen_gauss_table.py - Gaussian frequency pulse tables for proc_satellite_tx (GFSK / GMSK).

The frequency pulse of one bit is a rectangle of width T filtered by a
Gaussian filter with bandwidth-time product BT. The table covers 3 bit
periods (bit before, bit, bit after) with 64 points per bit. Each group of 3
values that the modulator adds together (one per neighbour bit) is
normalised to 1.0 = 16384, so a long run of equal bits gives exactly the
nominal deviation.

Usage: python3 tools/gen_gauss_table.py [--check]
"""
from __future__ import annotations

import math
import sys

from proc_tables import update

POINTS = 64
SCALE = 16384
BTS = (("bt05", 0.5),)  # BT 0.3 was removed for space


def pulse(bt: float) -> list[int]:
    sigma = math.sqrt(math.log(2)) / (2 * math.pi * bt)  # in bit periods
    raw = []
    for i in range(3 * POINTS):
        t = (i + 0.5) / POINTS - 1.5  # bit centre at t = 0
        raw.append(0.5 * (math.erf((t + 0.5) / (math.sqrt(2) * sigma))
                          - math.erf((t - 0.5) / (math.sqrt(2) * sigma))))
    table = [0] * (3 * POINTS)
    for j in range(POINTS):
        group = [raw[j], raw[j + POINTS], raw[j + 2 * POINTS]]
        total = sum(group)
        vals = [round(SCALE * g / total) for g in group]
        vals[1] += SCALE - sum(vals)  # exact sum
        table[j], table[j + POINTS], table[j + 2 * POINTS] = vals
    return table


def main() -> int:
    tables = {}
    for name, bt in BTS:
        t = pulse(bt)
        rows = [", ".join(str(v) for v in t[k:k + 12]) for k in range(0, len(t), 12)]
        tables[f"gauss_{name}"] = (f"constexpr int16_t gauss_{name}[{3 * POINTS}]", ",\n".join(rows))
    return update(tables)


if __name__ == "__main__":
    sys.exit(main())
