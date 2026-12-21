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
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
HEADER = REPO / "firmware" / "baseband" / "satellite_tx_gauss.hpp"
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


def render() -> str:
    out = [
        "/*",
        " * Gaussian frequency pulse: one bit wide rectangle through a Gaussian filter,",
        " * 3 bit periods x 64 points, 1.0 = 16384.",
        " * Index j + 64 * k: k = 0 next bit, k = 1 current bit, k = 2 previous bit.",
        " * GPL-3.0-or-later.",
        " */",
        "",
        "#ifndef SATELLITE_TX_GAUSS_HPP",
        "#define SATELLITE_TX_GAUSS_HPP",
        "",
        "#include <cstdint>",
        "",
        "namespace satellite_tx {",
        "",
    ]
    for name, bt in BTS:
        t = pulse(bt)
        out.append(f"// BT = {bt}")
        out.append(f"constexpr int16_t gauss_{name}[{3 * POINTS}] = {{")
        rows = [", ".join(str(v) for v in t[k:k + 12]) for k in range(0, len(t), 12)]
        out.append("    " + ",\n    ".join(rows))
        out.append("};")
        out.append("")
    out += ["}  // namespace satellite_tx", "", "#endif  // SATELLITE_TX_GAUSS_HPP", ""]
    return "\n".join(out)


def clang_format(text: str) -> str:
    # Run the pinned clang-format so the header passes the upstream format check.
    cf = REPO / "tools" / "clang-format.sh"
    res = subprocess.run([str(cf), "--style=file", f"--assume-filename={HEADER}"],
                         input=text, capture_output=True, text=True, check=True, cwd=REPO)
    return res.stdout


def main() -> int:
    text = clang_format(render())
    if "--check" in sys.argv:
        if not HEADER.exists() or HEADER.read_text(encoding="utf-8") != text:
            print(f"STALE: {HEADER}", file=sys.stderr)
            return 1
        print("header is up to date")
        return 0
    HEADER.write_text(text, encoding="utf-8")
    print(f"wrote {HEADER}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
