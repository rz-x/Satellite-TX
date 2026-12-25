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
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
HEADER = REPO / "firmware" / "baseband" / "satellite_tx_pass.hpp"
SEGMENTS = 32  # per half pass
SCALE = 32767
END = 0.95
TAU2 = 1 / END**2 - 1


def curve(u: float) -> float:
    """Normalised offset at u (-1 = start, 0 = middle, 1 = end); +END at the start."""
    return -u / math.sqrt(u * u + TAU2)


def table() -> list[int]:
    return [round(-SCALE * curve(j / SEGMENTS)) for j in range(SEGMENTS + 1)]


def render() -> str:
    t = table()
    rows = [", ".join(str(v) for v in t[k:k + 11]) for k in range(0, len(t), 11)]
    out = [
        "/*",
        " * Doppler over a LEO pass: u / sqrt(u^2 + tau^2) for u = 0..1 in 32 steps,",
        " * 1.0 = 32767, 95 % at the end. Made by tools/gen_pass_table.py.",
        " * GPL-3.0-or-later.",
        " */",
        "",
        "#ifndef SATELLITE_TX_PASS_HPP",
        "#define SATELLITE_TX_PASS_HPP",
        "",
        "#include <cstdint>",
        "",
        "namespace satellite_tx {",
        "",
        f"constexpr uint32_t pass_segments = {SEGMENTS};",
        f"constexpr int16_t pass_curve[{SEGMENTS + 1}] = {{",
        "    " + ",\n    ".join(rows),
        "};",
        "",
        "}  // namespace satellite_tx",
        "",
        "#endif  // SATELLITE_TX_PASS_HPP",
        "",
    ]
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
