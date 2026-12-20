#!/usr/bin/env python3
"""band_check.py - Satellite TX frequency whitelist gate.

Exit codes:
  0 - the (frequency, region, mode) combination is allowed
  1 - refused (band, power, bandwidth, duty or region problem); reason printed

Reference for the firmware guard (tx_guard.hpp). Both use rfc/regions.json.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

REGIONS_JSON = Path(__file__).resolve().parent.parent / "rfc" / "regions.json"


def load_table(path: Path = REGIONS_JSON) -> dict:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


# Worst-case output of a HackRF One with the RF amp off, at 47 dB TX VGA gain,
# in the 400-1000 MHz range: about +4 dBm (GSG spec: 5-15 dBm with the amp,
# which adds ~11 dB). Not measured on this board yet.
HACKRF_MAX_DBM_AMP_OFF = 4.0
GAIN_MARGIN_DB = 6.0  # for the missing calibration and antenna gain


def tx_gain_cap_db(region: dict, power_cap_mw: float = 1.0) -> int:
    """Highest TX VGA gain (amp off) that keeps the estimated ERP under the
    region's limit and the bench cap, with GAIN_MARGIN_DB to spare.
    A row can set tx_gain_cap_db itself (lab rows: the signal goes into a
    cable and an attenuator, not into the air)."""
    if "tx_gain_cap_db" in region:
        return int(region["tx_gain_cap_db"])
    limit_mw = min(region["max_erp_mw"], power_cap_mw)
    limit_dbm = 10 * math.log10(limit_mw)
    gain = math.floor(limit_dbm - (HACKRF_MAX_DBM_AMP_OFF - 47) - GAIN_MARGIN_DB)
    return max(0, min(47, gain))


def _span(hz: float, bw_hz: float | None) -> tuple[float, float]:
    """Lowest and highest occupied frequency. Integer half-width, as in the firmware."""
    half = int(bw_hz) // 2 if bw_hz else 0
    return hz - half, hz + half


def _in_bands(lo: float, hi: float, bands: list[dict]) -> bool:
    """True when the full occupied span is inside one band."""
    return any(b["lo_hz"] <= lo and hi <= b["hi_hz"] for b in bands)


def _in_deny(lo: float, hi: float, deny: list[dict]) -> dict | None:
    """The first deny row that the occupied span overlaps."""
    for d in deny:
        if lo <= d["hi_hz"] and hi >= d["lo_hz"]:
            return d
    return None


def check(
    freq_hz: float,
    region_id: str,
    table: dict,
    mode: str = "CABLE",
    erp_mw: float | None = None,
    bw_hz: float | None = None,
) -> tuple[bool, str]:
    """True + '' when allowed; False + reason when refused."""
    regions = {r["id"]: r for r in table["regions"]}
    if region_id not in regions:
        return False, f"unknown region '{region_id}'"
    region = regions[region_id]

    if mode not in ("CABLE", "BENCH"):
        return False, f"unknown mode '{mode}'"
    if not region["verified"]:
        return False, f"region '{region_id}' is not verified (ships disabled)"
    if mode == "BENCH" and not region["enabled"]:
        return False, f"region '{region_id}' is disabled for antenna use"
    if mode == "BENCH" and region.get("lab"):
        return False, f"region '{region_id}' is for cable loopback only; select a band region for antenna use"

    lo, hi = _span(freq_hz, bw_hz)
    deny = _in_deny(lo, hi, table["deny_list"])
    if deny is not None:
        return False, f"frequency {freq_hz/1e6:.6f} MHz is DENIED: {deny['why']}"

    if not _in_bands(lo, hi, region["bands"]):
        return False, (
            f"frequency {freq_hz/1e6:.6f} MHz (occupied {lo/1e6:.6f}-{hi/1e6:.6f} MHz) "
            f"outside region '{region_id}' bands"
        )

    cap = region["max_erp_mw"]
    if mode == "BENCH" and erp_mw is None:
        return False, "BENCH mode needs the planned ERP (--erp-mw); the gate does not assume a power"
    if erp_mw is not None:
        # bench cap: never above 1 mW ERP even if the region row allows more
        bench_cap = min(cap, table["power_cap_mw_erp"]) if mode == "BENCH" else cap
        if erp_mw > bench_cap + 1e-9:
            return False, f"ERP {erp_mw} mW above cap {bench_cap} mW (region {region_id}, mode {mode})"
    if bw_hz is not None and region.get("max_bw_hz") and bw_hz > region["max_bw_hz"]:
        return False, f"occupied bandwidth {bw_hz} Hz above class limit {region['max_bw_hz']} Hz"

    if region.get("needs_callsign") and mode == "BENCH":
        return False, f"region '{region_id}' needs a callsign (amateur licence); not checked here"
    return True, ""


def main() -> int:
    ap = argparse.ArgumentParser(description="Satellite TX band check (exit 0 allowed / 1 refused)")
    ap.add_argument("--freq", required=True, type=float, help="TX frequency in Hz")
    ap.add_argument("--region", required=True, help="region id from rfc/regions.json")
    ap.add_argument("--mode", default="CABLE", choices=["CABLE", "BENCH"])
    ap.add_argument("--erp-mw", type=float, default=None, help="planned ERP in mW")
    ap.add_argument("--bw-hz", type=float, default=None, help="occupied bandwidth in Hz")
    args = ap.parse_args()

    table = load_table()
    ok, reason = check(args.freq, args.region, table, args.mode, args.erp_mw, args.bw_hz)
    if ok:
        print(f"ALLOW {args.freq/1e6:.6f} MHz region={args.region} mode={args.mode}")
        return 0
    print(f"REFUSE: {reason}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
