#!/usr/bin/env python3
"""Parity test: firmware tx_guard.hpp against tools/band_check.py.

Builds the firmware guard with the system g++ and compares its verdict with
the PC gate for many (region, frequency, bandwidth) cases. Also checks that
the generated region header matches rfc/regions.json, and the duty-cycle and
airtime rules. Run: python3 tools/test_fw_guard.py (exit 1 on any difference).
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from band_check import check, load_table
from gen_regions_header import HEADER, clang_format, firmware_regions, render

APP = HEADER.parent

CPP = r"""
#include "tx_guard.hpp"
#include <cstdio>
#include <initializer_list>
#include <cstdlib>
using namespace ui::external_app::satellite_tx::guard;

// rows move when regions.json changes, so look them up by name
constexpr uint8_t region_of(const char* id) {
    for (uint8_t i = 0; i < region_count; i++) {
        uint8_t k = 0;
        while (id[k] != 0 && id[k] == regions[i].name[k]) k++;
        if (id[k] == 0 && regions[i].name[k] == 0) return i;
    }
    return region_count;
}
constexpr uint8_t eu433 = region_of("EU433-LP");
constexpr uint8_t custom = region_of("CUSTOM");

// compile-time checks: the guard is usable in constant expressions
static_assert(check_frequency(433920000, 12000, eu433) == Verdict::Allowed);
static_assert(check_frequency(406050000, 0, 0) == Verdict::Denied);
static_assert(check_frequency(433920000, 0, region_count) == Verdict::BadRegion);
static_assert(tx_gain_cap_db(region_count) == 0);

// CUSTOM: anything from 1 MHz to 6 GHz on a cable, the deny list still wins
static_assert(regions[custom].lab && !regions[eu433].lab);
static_assert(tx_gain_cap_db(custom) == 47);
static_assert(check_frequency(10000000, 12000, custom) == Verdict::Allowed);
static_assert(check_frequency(5800000000LL, 12000, custom) == Verdict::Allowed);
static_assert(check_frequency(1575420000, 12000, custom) == Verdict::Denied);
static_assert(check_frequency(406050000, 0, custom) == Verdict::Denied);
static_assert(check_frequency(6000000001LL, 0, custom) == Verdict::OutOfBand);
static_assert(check_frequency(999999, 0, custom) == Verdict::OutOfBand);

int main(int argc, char** argv) {
    if (argc == 2 && argv[1][0] == 'd') {
        // duty-cycle account: 1 % region = 36 s per hour
        int bad = 0;
        uint8_t eu868 = 255;
        for (uint8_t i = 0; i < region_count; i++)
            if (regions[i].duty_pct == 1) eu868 = i;
        const uint32_t budget = duty_budget_ms(eu868);
        bad += budget != 36000;
        TxAccount acc;
        bad += acc.wait_ms(1000, 20000, eu868) != 0;
        acc.add(1000, 20000, eu868);
        bad += acc.wait_ms(30000, 16000, eu868) != 0;         // 36 s total: allowed
        bad += acc.wait_ms(30000, 16001, eu868) != 3571000;  // over: wait for the window end
        acc.add(30000, 16000, eu868);
        bad += acc.wait_ms(3600999, 1, eu868) == 0;           // window still open
        bad += acc.wait_ms(3601000, 1, eu868) != 0;           // window ended
        bad += acc.used_ms != 0;

        // silent period: US433 (15.231(e)) and CA433 (RSS-210 A.1.5)
        for (uint8_t r = 0; r < region_count; r++) {
            if (regions[r].gap_factor == 0) continue;
            bad += max_tx_ms(r) != 1000;
            bad += check_tx(433920000, 12000, r, 1000) != Verdict::Allowed;
            bad += check_tx(433920000, 12000, r, 1001) != Verdict::TooLong;
            TxAccount g;
            bad += g.wait_ms(5000, 500, r) != 0;
            g.add(5000, 500, r);
            bad += g.wait_ms(5500, 500, r) != 15000;     // 30 x 500 ms after the end
            bad += g.wait_ms(20499, 500, r) != 1;
            bad += g.wait_ms(20500, 500, r) != 0;
            bad += g.wait_ms(20500, 900, r) != 12000;    // next TX is longer: 27 s gap, 15 s elapsed
            bad += g.wait_ms(5200, 500, r) != 15300;     // asked during the TX
            TxAccount m;
            m.add(5000, 200, r);
            bad += m.wait_ms(15199, 200, r) != 1;        // minimum 10 s
            bad += m.wait_ms(15200, 200, r) != 0;
            bad += m.wait_ms(5300, 200, eu433) != 9900;  // other region: the last burst still owes its gap
            bad += m.wait_ms(15200, 200, eu433) != 0;
            for (uint8_t o = 0; o < region_count; o++)     // e.g. US433 -> CA433
                bad += m.wait_ms(5300, 200, o) != 9900;
            TxAccount e;
            e.add(5000, 200, eu433);
            bad += e.wait_ms(5300, 200, r) != 0;         // EU433 owes no gap
        }
        // the app's own stop when the baseband's "done" is lost
        bad += tx_overdue(1499, 1000, 0) || !tx_overdue(1500, 1000, 0);
        bad += tx_overdue(61499, 1000, 60000) || !tx_overdue(61500, 1000, 60000);
        bad += tx_overdue(100, 0xFFFFFF00u, 60000) || !tx_overdue(60400, 0xFFFFFF00u, 60000);  // tick wrap
        bad += duty_budget_ms(0) != 0;                          // CUSTOM: no limit
        bad += check_tx(868300000, 12000, eu868, 36001) != Verdict::DutyCycle;
        bad += check_tx(433920000, 12000, eu433, 60001) != Verdict::TooLong;
        bad += check_tx(433920000, 12000, eu433, 60000) != Verdict::Allowed;
        // clamp: the result is always inside a band when one is wide enough
        // (it may still be denied - CUSTOM spans the deny list)
        for (uint8_t r = 0; r < region_count; r++)
            for (int64_t f = 0; f < 6500000000LL; f += 7654321) {
                const int64_t c = clamp_to_region(f, 12000, r);
                if (check_frequency(c, 12000, r) == Verdict::OutOfBand) bad++;
                if (!regions[r].lab && check_frequency(c, 12000, r) != Verdict::Allowed) bad++;
            }
        bad += clamp_to_region(433920000, 12000, eu433) != 433920000;  // in band: unchanged
        bad += clamp_to_region(1575420000, 12000, custom) != 1575420000;  // in band, denied: unchanged
        bad += clamp_to_region(7000000000LL, 12000, custom) != 6000000000LL - 6000;
        // grid snap: always on the 5 kHz grid and still allowed
        for (uint8_t r = 0; r < region_count; r++)
            for (int64_t f = 400000000; f < 2500000000LL; f += 3456789)
                for (uint32_t bw : {500u, 12000u, 28800u}) {
                    const int64_t c = snap_to_region(f, bw, r);
                    if (check_frequency(clamp_to_region(f, bw, r), bw, r) != Verdict::Allowed) continue;
                    if (c % channel_step_hz != 0 || check_frequency(c, bw, r) != Verdict::Allowed) bad++;
                }
        bad += snap_to_region(434789750, 500, eu433) != 434785000;

        // Doppler: both ends of the walk are checked
        auto swept = [](int64_t f, int32_t offset, int32_t drift, uint32_t ms, uint8_t r) {
            const Sweep s = sweep(f, 12000, offset, drift, ms);
            return check_frequency(s.freq_hz, s.bw_hz, r);
        };
        bad += sweep(433920000, 12000, 0, 0, 60000).freq_hz != 433920000 || sweep(433920000, 12000, 0, 0, 60000).bw_hz != 12000;
        uint8_t sar = deny_count;
        for (uint8_t i = 0; i < deny_count; i++)
            if (hz(deny_list[i].lo_khz) <= 406050000 && hz(deny_list[i].hi_khz) >= 406050000) sar = i;
        bad += sar == deny_count;
        const int64_t below = hz(deny_list[sar].lo_khz) - 6000 - 2000;  // signal ends 2 kHz under the band
        bad += swept(below, 0, 0, 10000, custom) != Verdict::Allowed;
        bad += swept(below, 0, 300, 10000, custom) != Verdict::Denied;     // walks 3 kHz up into it
        bad += swept(below, 0, 1999, 1000, custom) != Verdict::Allowed;    // odd walk, ends 1 Hz short
        bad += swept(below, 0, 2000, 1000, custom) != Verdict::Denied;     // ends on the edge
        bad += swept(below, 1, 1999, 1000, custom) != Verdict::Denied;     // odd walk that ends on the edge
        bad += swept(below, 2000, 0, 1000, custom) != Verdict::Denied;     // starts on the edge
        bad += swept(below, -1000, -300, 60000, custom) != Verdict::Allowed;  // walks away
        bad += swept(below + 30000, 0, -400, 60000, custom) != Verdict::Denied;  // starts above, walks down across it
        int64_t top = 0;
        for (uint8_t i = 0; i < regions[eu433].band_count; i++)
            if (hz(regions[eu433].bands[i].lo_khz) <= 433920000 && hz(regions[eu433].bands[i].hi_khz) >= 433920000)
                top = hz(regions[eu433].bands[i].hi_khz) - 6000 - 1000;  // 1 kHz under the top edge
        bad += swept(top, 0, 0, 30000, eu433) != Verdict::Allowed;
        bad += swept(top, 0, 33, 30000, eu433) != Verdict::Allowed;        // 990 Hz up
        bad += swept(top, 0, 34, 30000, eu433) != Verdict::OutOfBand;      // 1020 Hz up: past the edge
        bad += swept(top, 1001, 0, 30000, eu433) != Verdict::OutOfBand;
        bad += swept(top, 0, -200, 30000, eu433) != Verdict::Allowed;
        {
            const Sweep s = sweep(top, 12000, 0, 34, 30000);
            bad += check_tx(s.freq_hz, s.bw_hz, eu433, 30000) != Verdict::OutOfBand;
            // the clamp pulls the whole walk back inside
            const int64_t c = snap_to_region(s.freq_hz, s.bw_hz, eu433);
            bad += check_frequency(c, s.bw_hz, eu433) != Verdict::Allowed;
        }
        bad += snap_to_region(433920000, 28800, eu433) != 433920000;
        printf("%d\n", bad);
        return 0;
    }
    long long f;
    unsigned bw, region;
    while (scanf("%u %lld %u", &region, &f, &bw) == 3)
        printf("%d\n", (int)check_frequency(f, bw, (uint8_t)region));
    return 0;
}
"""


def main() -> int:
    table = load_table()
    failures = 0

    if not HEADER.exists() or HEADER.read_text(encoding="utf-8") != clang_format(render(table)):
        print("FAIL generated header is stale: run tools/gen_regions_header.py")
        failures += 1
    else:
        print("PASS generated header matches rfc/regions.json")

    regions = firmware_regions(table)
    cases = []
    for idx, region in enumerate(regions):
        freqs = set()
        edges = [b[k] for b in region["bands"] for k in ("lo_hz", "hi_hz")]
        edges += [d[k] for d in table["deny_list"] for k in ("lo_hz", "hi_hz")]
        for e in edges:
            for off in (-30000, -12501, -12500, -10000, -6000, -1, 0, 1, 6000, 10000, 12500, 12501, 30000):
                freqs.add(e + off)
        freqs.update(range(100_000_000, 2_400_000_000, 9_870_000))
        freqs.update((0, 1, 5000, 999_999, 1_000_000, 10_000_000, 433_920_000, 868_300_000, 915_000_000,
                      1_575_420_000, 4_000_000_000, 5_800_000_000, 6_000_000_000, 6_000_000_001))
        for f in sorted(freqs):
            for bw in (0, 1, 12000, 20001, 25000, 25001, 100000):
                if f >= 0:
                    cases.append((idx, region["id"], f, bw))

    with tempfile.TemporaryDirectory() as td:
        src = Path(td) / "guard.cpp"
        exe = Path(td) / "guard"
        src.write_text(CPP)
        build = subprocess.run(
            ["g++", "-std=c++17", "-O1", "-Wall", "-Wextra", "-Werror", f"-I{APP}", str(src), "-o", str(exe)],
            capture_output=True, text=True)
        if build.returncode != 0:
            print(build.stderr)
            return 1
        stdin = "".join(f"{idx} {f} {bw}\n" for idx, _, f, bw in cases)
        out = subprocess.run([str(exe)], input=stdin, capture_output=True, text=True).stdout.split()
        duty = subprocess.run([str(exe), "d"], capture_output=True, text=True).stdout.strip()

    if len(out) != len(cases):
        print(f"FAIL guard printed {len(out)} verdicts for {len(cases)} cases")
        return 1

    diffs = 0
    for (idx, rid, f, bw), verdict in zip(cases, out):
        # the firmware has no ERP input: compare the frequency rules without an ERP
        py_ok, reason = check(f, rid, table, "CABLE", None, bw if bw else None)
        fw_ok = verdict == "0"
        if py_ok != fw_ok:
            diffs += 1
            if diffs <= 10:
                print(f"FAIL {rid} {f} Hz bw {bw}: PC {'allow' if py_ok else 'refuse'} ({reason}), firmware verdict {verdict}")
    if diffs:
        failures += 1
    else:
        print(f"PASS firmware guard = PC gate on {len(cases)} cases")

    if duty != "0":
        print(f"FAIL duty-cycle / airtime / clamp checks: {duty} wrong")
        failures += 1
    else:
        print("PASS duty-cycle account, airtime cap, clamp, Doppler walk")

    print()
    if failures:
        print(f"FAILED: {failures} group(s)")
        return 1
    print("ALL FIRMWARE GUARD TESTS PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
