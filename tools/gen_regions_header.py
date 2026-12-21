#!/usr/bin/env python3
"""gen_regions_header.py - generate the firmware region table from rfc/regions.json.

The firmware guard (tx_guard.hpp) and the PC gate (band_check.py) use the same
data. Only rows the PC gate accepts for antenna use go to the firmware:
verified = true, enabled = true, needs_callsign = false.

Usage:
  python3 tools/gen_regions_header.py          write the header
  python3 tools/gen_regions_header.py --check  exit 1 when the header is stale
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from band_check import load_table, tx_gain_cap_db

REPO = Path(__file__).resolve().parent.parent
HEADER = REPO / "firmware" / "application" / "external" / "satellite_tx" / "tx_regions.hpp"
MAX_BANDS = 3
NAME_LEN = 9  # 8 characters + NUL


def khz(hz):
    if hz % 1000:
        raise SystemExit(f"band edge {hz} Hz is not a whole kHz")
    return hz // 1000


def firmware_regions(table: dict) -> list[dict]:
    return [
        r for r in table["regions"]
        if r["verified"] and r["enabled"] and not r.get("needs_callsign")
    ]


def render(table: dict) -> str:
    regions = firmware_regions(table)
    out = [
        "/*",
        " * Region and deny tables for tx_guard.hpp. Sources: ERC/REC 70-03 (EU),",
        " * 47 CFR 15.249 and 15.231(e) (US), RSS-210 Issue 11 (CA).",
        " *",
        " * GPL-3.0-or-later.",
        " */",
        "",
        "#ifndef SATELLITE_TX_REGIONS_HPP",
        "#define SATELLITE_TX_REGIONS_HPP",
        "",
        "#include <cstdint>",
        "",
        "namespace ui::external_app::satellite_tx::guard {",
        "",
        "// kHz: every edge is a whole kHz, and 32 bits keep the table small",
        "struct Band {",
        "    uint32_t lo_khz;",
        "    uint32_t hi_khz;",
        "};",
        "",
        "struct Region {",
        f"    char name[{NAME_LEN}];",
        f"    Band bands[{MAX_BANDS}];",
        "    uint8_t band_count;",
        "    uint32_t max_bw_hz;  // 0 = no class limit",
        "    uint8_t duty_pct;    // 0 = no duty-cycle limit",
        "    bool lab;            // bench row: the RF amp is allowed here",
        "    uint16_t max_tx_ms;  // one transmission; 0 = app cap (60 s)",
        "    uint8_t gap_factor;  // silence >= gap_factor x airtime; 0 = none",
        "    uint16_t min_gap_ms; // silence >= min_gap_ms; 0 = none",
        "    uint8_t tx_gain_cap_db;  // TX VGA gain cap",
        "};",
        "",
        f"inline constexpr uint8_t region_count = {len(regions)};",
        "",
        "inline constexpr Region regions[region_count] = {",
    ]
    for r in regions:
        if len(r["id"]) >= NAME_LEN:
            raise SystemExit(f"region id '{r['id']}' is longer than {NAME_LEN - 1} characters")
        if len(r["bands"]) > MAX_BANDS:
            raise SystemExit(f"region '{r['id']}' has more than {MAX_BANDS} bands")
        bands = ", ".join(f"{{{khz(b['lo_hz'])}u, {khz(b['hi_hz'])}u}}" for b in r["bands"])
        out.append(
            f"    {{\"{r['id']}\", {{{bands}}}, {len(r['bands'])}, "
            f"{r.get('max_bw_hz') or 0}u, {r.get('duty_pct') or 0}, "
            f"{'true' if r.get('lab') else 'false'}, "
            f"{r.get('max_tx_ms') or 0}, {r.get('gap_factor') or 0}, {r.get('min_gap_ms') or 0}, "
            f"{tx_gain_cap_db(r, table['power_cap_mw_erp'])}}},"
        )
    out += [
        "};",
        "",
        "// Hard deny list: wins over every region.",
        f"inline constexpr uint8_t deny_count = {len(table['deny_list'])};",
        "",
        "inline constexpr Band deny_list[deny_count] = {",
    ]
    for d in table["deny_list"]:
        out.append(f"    {{{khz(d['lo_hz'])}u, {khz(d['hi_hz'])}u}},  // {d['why']}")
    out += [
        "};",
        "",
        "}  // namespace ui::external_app::satellite_tx::guard",
        "",
        "#endif  // SATELLITE_TX_REGIONS_HPP",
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
    text = clang_format(render(load_table()))
    if "--check" in sys.argv:
        if not HEADER.exists() or HEADER.read_text(encoding="utf-8") != text:
            print(f"STALE: {HEADER} does not match rfc/regions.json", file=sys.stderr)
            return 1
        print("header is up to date")
        return 0
    HEADER.write_text(text, encoding="utf-8")
    print(f"wrote {HEADER}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
