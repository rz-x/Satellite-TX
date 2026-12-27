#!/usr/bin/env python3
"""gen_rrc_table.py - pulse and constellation tables for proc_satellite_tx.

satellite_tx_rrc.hpp: root raised cosine taps for alpha 0.35,
span 6 symbols, 64 phases per symbol. Row p holds the 6 taps for a sample
p/64 of a symbol after the newest symbol came in; tap k weighs the symbol k
places back, so the pulse peak of a symbol shows up 3 symbols after it
entered. The pulse is symmetric, so row 64 - p is row p backwards and only
rows 0..32 are stored. 32 phases left timing spurs near -38 dBc. Each table is scaled so the worst row has sum(|tap|) <= 16384:
symbols of at most 120 per axis can then never drive the output past 120.

satellite_tx_points.hpp: constellation points, int8 I/Q, outer ring 120.

Usage: python3 tools/gen_rrc_table.py [--check]
"""
from __future__ import annotations

import math
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
BASEBAND = REPO / "firmware" / "baseband"
RRC_HEADER = BASEBAND / "satellite_tx_rrc.hpp"
POINTS_HEADER = BASEBAND / "satellite_tx_points.hpp"

PHASES = 64
ROWS = PHASES // 2 + 1
SPAN = 6
LIMIT = 16384
ALPHAS = (("rrc035", 0.35),)  # 0.2 and 0.5 were removed for space
RADIUS = 120


def rrc(t: float, a: float) -> float:
    if abs(t) < 1e-9:
        return 1 - a + 4 * a / math.pi
    if abs(abs(t) - 1 / (4 * a)) < 1e-9:
        return a / math.sqrt(2) * ((1 + 2 / math.pi) * math.sin(math.pi / (4 * a))
                                   + (1 - 2 / math.pi) * math.cos(math.pi / (4 * a)))
    return ((math.sin(math.pi * t * (1 - a)) + 4 * a * t * math.cos(math.pi * t * (1 + a)))
            / (math.pi * t * (1 - (4 * a * t) ** 2)))


def rrc_table(a: float) -> list[int]:
    full = [[rrc(p / PHASES + k - SPAN // 2, a) for k in range(SPAN)] for p in range(PHASES)]
    for p in range(1, PHASES):
        assert all(abs(full[p][k] - full[PHASES - p][SPAN - 1 - k]) < 1e-12 for k in range(SPAN))
    raw = full[:ROWS]
    scale = LIMIT / max(sum(abs(v) for v in row) for row in raw)
    while True:
        table = [round(v * scale) for row in raw for v in row]
        worst = max(sum(abs(v) for v in table[p * SPAN:(p + 1) * SPAN]) for p in range(PHASES))
        if worst <= LIMIT:
            return table
        scale *= 0.9999


def polar(r: float, turns: float) -> tuple[int, int]:
    return (round(r * math.cos(2 * math.pi * turns)), round(r * math.sin(2 * math.pi * turns)))


# Index = the bits of the symbol, first bit is the MSB of the index.
# 8PSK, 16APSK: DVB-S2 labelling (EN 302 307-1 figures 10, 11), angles in
# units of pi/12 checked against gr-dtv's modulator.
def points() -> dict[str, tuple[str, list[tuple[int, int]]]]:
    out = {}
    out["ang8"] = ("8 points at k x 45 degrees, for DQPSK",
                   [polar(RADIUS, k / 8) for k in range(8)])
    psk8_angle = (1, 0, 4, 5, 2, 7, 3, 6)  # x 45 degrees
    out["psk8"] = ("8PSK, DVB-S2", [polar(RADIUS, psk8_angle[i] / 8) for i in range(8)])

    r1 = RADIUS / 2.57
    outer16 = (3, -3, 9, -9, 1, -1, 11, -11, 5, -5, 7, -7)  # x pi/12
    inner16 = (3, -3, 9, -9)
    apsk16 = [polar(RADIUS, a / 24) for a in outer16] + [polar(r1, a / 24) for a in inner16]
    out["apsk16"] = ("16APSK, DVB-S2, gamma = 2.57", apsk16)

    # Gray per axis: first bit = sign (1 = +), second bit 0 = outer level
    level = {0b10: RADIUS, 0b11: RADIUS // 3, 0b01: -(RADIUS // 3), 0b00: -RADIUS}
    out["qam16"] = ("16QAM, bits 0-1 on I, bits 2-3 on Q",
                    [(level[i >> 2], level[i & 3]) for i in range(16)])
    return out


def header_start(guard: str, lines: list[str]) -> list[str]:
    return ["/*"] + [" * " + ln if ln else " *" for ln in lines] + [
        " * GPL-3.0-or-later.", " */", "", f"#ifndef {guard}", f"#define {guard}", "",
        "#include <cstdint>", "", "namespace satellite_tx {", ""]


def render_rrc() -> str:
    out = header_start("SATELLITE_TX_RRC_HPP", [
        "Root raised cosine pulse, 6 symbols, 64 phases per symbol.",
        "Index 6 * p + k: phase p/64 of the symbol, k = how",
        "many symbols back. Rows 0..32 only: phase 64 - p is row p read backwards.",
        "Worst-case sum of |tap| per row <= 16384.",
    ])
    out.append(f"constexpr uint32_t rrc_phases = {PHASES};")
    out.append(f"constexpr uint32_t rrc_span = {SPAN};")
    out.append(f"constexpr uint32_t rrc_rows = {ROWS};")
    out.append("")
    for name, a in ALPHAS:
        t = rrc_table(a)
        out.append(f"// alpha = {a}")
        out.append(f"constexpr int16_t {name}[{ROWS * SPAN}] = {{")
        rows = [", ".join(str(v) for v in t[k:k + SPAN]) for k in range(0, len(t), SPAN)]
        out.append("    " + ",\n    ".join(rows))
        out.append("};")
        out.append("")
    out += ["}  // namespace satellite_tx", "", "#endif  // SATELLITE_TX_RRC_HPP", ""]
    return "\n".join(out)


def render_points() -> str:
    out = header_start("SATELLITE_TX_POINTS_HPP", [
        "Constellation points {I, Q}, outer ring 120.",
        "The symbol bits form the index, first bit = MSB.",
    ])
    for name, (comment, pts) in points().items():
        out.append(f"// {comment}")
        out.append(f"constexpr int8_t {name}[{len(pts)}][2] = {{")
        out.append("    " + ", ".join(f"{{{i}, {q}}}" for i, q in pts))
        out.append("};")
        out.append("")
    out += ["}  // namespace satellite_tx", "", "#endif  // SATELLITE_TX_POINTS_HPP", ""]
    return "\n".join(out)


def clang_format(text: str, path: Path) -> str:
    cf = REPO / "tools" / "clang-format.sh"
    res = subprocess.run([str(cf), "--style=file", f"--assume-filename={path}"],
                         input=text, capture_output=True, text=True, check=True, cwd=REPO)
    return res.stdout


def main() -> int:
    stale = False
    for path, text in ((RRC_HEADER, render_rrc()), (POINTS_HEADER, render_points())):
        text = clang_format(text, path)
        if "--check" in sys.argv:
            if not path.exists() or path.read_text(encoding="utf-8") != text:
                print(f"STALE: {path}", file=sys.stderr)
                stale = True
        else:
            path.write_text(text, encoding="utf-8")
            print(f"wrote {path}")
    if "--check" in sys.argv and not stale:
        print("headers are up to date")
    return 1 if stale else 0


if __name__ == "__main__":
    sys.exit(main())
