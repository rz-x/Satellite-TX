#!/usr/bin/env python3
"""gen_rrc_table.py - pulse and constellation tables for proc_satellite_tx.

rrc035: root raised cosine taps for alpha 0.35,
span 6 symbols, 64 phases per symbol. Row p holds the 6 taps for a sample
p/64 of a symbol after the newest symbol came in; tap k weighs the symbol k
places back, so the pulse peak of a symbol shows up 3 symbols after it
entered. The pulse is symmetric, so row 64 - p is row p backwards and only
rows 0..32 are stored. 32 phases left timing spurs near -38 dBc. Each table is scaled so the worst row has sum(|tap|) <= 16384:
symbols of at most 120 per axis can then never drive the output past 120.

ang8, psk8, apsk16, qam16: constellation points, int8 I/Q, outer ring 120.

Usage: python3 tools/gen_rrc_table.py [--check]
"""
from __future__ import annotations

import math
import sys

from proc_tables import update

# rrc_phases, rrc_rows and rrc_span in the baseband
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
def points() -> dict[str, list[tuple[int, int]]]:
    out = {}
    out["ang8"] = [polar(RADIUS, k / 8) for k in range(8)]  # DQPSK
    psk8_angle = (1, 0, 4, 5, 2, 7, 3, 6)  # x 45 degrees
    out["psk8"] = [polar(RADIUS, psk8_angle[i] / 8) for i in range(8)]

    r1 = RADIUS / 2.57
    outer16 = (3, -3, 9, -9, 1, -1, 11, -11, 5, -5, 7, -7)  # x pi/12
    inner16 = (3, -3, 9, -9)
    out["apsk16"] = [polar(RADIUS, a / 24) for a in outer16] + [polar(r1, a / 24) for a in inner16]

    # Gray per axis: first bit = sign (1 = +), second bit 0 = outer level
    level = {0b10: RADIUS, 0b11: RADIUS // 3, 0b01: -(RADIUS // 3), 0b00: -RADIUS}
    out["qam16"] = [(level[i >> 2], level[i & 3]) for i in range(16)]
    return out


def main() -> int:
    tables = {}
    for name, a in ALPHAS:
        t = rrc_table(a)
        rows = [", ".join(str(v) for v in t[k:k + SPAN]) for k in range(0, len(t), SPAN)]
        tables[name] = (f"constexpr int16_t {name}[{ROWS * SPAN}]", ",\n".join(rows))
    for name, pts in points().items():
        tables[name] = (f"constexpr int8_t {name}[{len(pts)}][2]", ",\n".join(f"{{{i}, {q}}}" for i, q in pts))
    return update(tables, {"rrc_phases": PHASES, "rrc_span": SPAN, "rrc_rows": ROWS})


if __name__ == "__main__":
    sys.exit(main())
