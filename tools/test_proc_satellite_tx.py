#!/usr/bin/env python3
"""Host test for the M4 modulator (firmware/baseband/proc_satellite_tx.cpp).

Builds the real processor source with small stub headers in place of the
Mayhem / ChibiOS ones, runs it on the PC, and demodulates the IQ output:
  - FSK: sign of the phase rotation at the centre of each bit;
  - BPSK: sign of I in the second half of each bit.
The SatelliteTxConfigureMessage class is copied from the real message.hpp, so the
test fails to build if the app and the processor disagree on it.

Run: python3 tools/test_proc_satellite_tx.py (exit 1 on any failure).
"""
from __future__ import annotations

import re
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
BASEBAND = REPO / "firmware" / "baseband"
COMMON = REPO / "firmware" / "common"

STUBS = {
    "baseband_processor.hpp": r"""
#pragma once
#include <cstdint>
#include <cstddef>
#include <memory>
struct complex8_t { int8_t re; int8_t im; };
struct buffer_c8_t { complex8_t* p; size_t count; };
class Message;
class BasebandProcessor {
   public:
    virtual ~BasebandProcessor() = default;
    virtual void execute(const buffer_c8_t& buffer) = 0;
    virtual void on_message(const Message* const message) = 0;
};
""",
    "baseband_thread.hpp": r"""
#pragma once
#include "baseband_processor.hpp"
namespace baseband { enum class Direction { Receive, Transmit }; }
struct BasebandThread { BasebandThread(uint32_t, BasebandProcessor*, baseband::Direction) {} };
""",
    "event_m4.hpp": r"""
#pragma once
#include "baseband_processor.hpp"
struct EventDispatcher {
    EventDispatcher(std::unique_ptr<BasebandProcessor>) {}
    void run() {}
};
""",
    "portapack_shared_memory.hpp": r"""
#pragma once
#include "message.hpp"
#include <vector>
struct StubQueue {
    std::vector<TXProgressMessage> sent;
    void push(const TXProgressMessage& m) { sent.push_back(m); }
};
struct StubShared {
    struct { uint8_t data[512]; } bb_data;
    StubQueue application_queue;
};
extern StubShared shared_memory;
""",
}

MESSAGE_HEAD = r"""
#pragma once
#include <cstdint>
class Message {
   public:
    enum class ID : uint32_t { TXProgress = 1, SatelliteTxConfigure = 153, Other = 7 };
    constexpr Message(ID id) : id{id} {}
    ID id;
};
class TXProgressMessage : public Message {
   public:
    constexpr TXProgressMessage() : Message{ID::TXProgress} {}
    uint32_t progress = 0;
    bool done = false;
};
"""

HARNESS = r"""
#include "proc_satellite_tx.hpp"
#include "portapack_shared_memory.hpp"
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <vector>

StubShared shared_memory;

static int fails = 0, total = 0;
static void check(const char* name, bool ok) {
    printf("%s %s\n", ok ? "PASS" : "FAIL", name);
    total++;
    if (!ok) fails++;
}

static const double FS = 2280000.0;

static int get_bit(size_t i) { return (shared_memory.bb_data.data[i >> 3] >> (7 - (i & 7))) & 1; }

// Runs the processor until it stops (or max samples). Returns the IQ samples.
static std::vector<complex8_t> run(SatelliteTxProcessor& proc, const SatelliteTxConfigureMessage& msg, size_t max_samples) {
    shared_memory.application_queue.sent.clear();
    proc.on_message(&msg);
    std::vector<complex8_t> iq;
    complex8_t block[2048];
    const buffer_c8_t buf{block, 2048};
    while (iq.size() < max_samples) {
        proc.execute(buf);
        iq.insert(iq.end(), block, block + 2048);
        bool done = false;
        for (auto& m : shared_memory.application_queue.sent) done = done || m.done;
        if (done) {
            proc.execute(buf);  // one more block: must be silence
            iq.insert(iq.end(), block, block + 2048);
            break;
        }
    }
    return iq;
}

// plain numbers for the Mod enum from message.hpp
enum {
    FSK = (int)SatelliteTxConfigureMessage::Mod::FSK,
    BPSK = (int)SatelliteTxConfigureMessage::Mod::BPSK,
    GFSK_BT05 = (int)SatelliteTxConfigureMessage::Mod::GFSK_BT05,
    GFSK_BT03 = (int)SatelliteTxConfigureMessage::Mod::GFSK_BT03,
    AFSK = (int)SatelliteTxConfigureMessage::Mod::AFSK,
    QPSK = (int)SatelliteTxConfigureMessage::Mod::QPSK,
    OQPSK = (int)SatelliteTxConfigureMessage::Mod::OQPSK,
    CW = (int)SatelliteTxConfigureMessage::Mod::CW,
};

// mean rotation in Hz over [k - span, k + span]
static double freq_at(const std::vector<complex8_t>& iq, size_t k, size_t span) {
    const double a0 = std::atan2((double)iq[k - span].im, (double)iq[k - span].re);
    const double a1 = std::atan2((double)iq[k + span].im, (double)iq[k + span].re);
    double d = a1 - a0;
    while (d > M_PI) d -= 2 * M_PI;
    while (d < -M_PI) d += 2 * M_PI;
    return d / (2 * M_PI) * FS / (2.0 * span);
}

static void test_mode(const char* name, uint8_t mod, uint32_t baud, uint32_t dev, uint32_t nbits) {
    char label[128];
    SatelliteTxProcessor proc;
    const SatelliteTxConfigureMessage msg{baud, dev, mod, nbits, 16};
    const int bps = (mod == QPSK || mod == OQPSK) ? 2 : 1;
    const double sps = FS * bps / baud;  // samples per symbol
    const uint32_t nsym = (nbits + bps - 1) / bps;
    const size_t expect_samples = (size_t)std::llround(nsym * sps);
    auto iq = run(proc, msg, expect_samples * 2 + 8192);

    int done_count = 0;
    uint32_t last_progress = 0;
    for (auto& m : shared_memory.application_queue.sent) {
        done_count += m.done;
        last_progress = m.progress;
    }
    snprintf(label, sizeof(label), "%s: 'done' sent exactly one time", name);
    check(label, done_count == 1);
    snprintf(label, sizeof(label), "%s: progress count = bits / notice", name);
    check(label, last_progress == (nsym * bps) / 16);

    bool silent = true;
    // the symbol clock step is truncated to 32 bits: allow 100 ppm
    for (size_t i = expect_samples + expect_samples / 10000 + 4; i < iq.size(); i++) silent = silent && iq[i].re == 0 && iq[i].im == 0;
    snprintf(label, sizeof(label), "%s: silence after the last symbol", name);
    check(label, silent);
    if (mod != CW) {
        size_t last = 0;
        for (size_t i = 0; i < iq.size(); i++)
            if (iq[i].re != 0 || iq[i].im != 0) last = i;
        snprintf(label, sizeof(label), "%s: burst length matches the rate (within 0.1 symbol)", name);
        check(label, std::fabs((double)(last + 1) - (double)expect_samples) < 0.1 * sps);
    }

    int errors = 0;
    double min_power = 1e9, max_power = 0;
    for (uint32_t sym = 0; sym < nsym; sym++) {
        const size_t k = (size_t)((sym + 0.75) * sps);  // after a shaped transition
        const uint32_t b = sym * bps;
        const double pw = (double)iq[k].re * iq[k].re + (double)iq[k].im * iq[k].im;
        switch (mod) {
            case BPSK:
                if ((iq[k].re > 0) != get_bit(b) || iq[k].im != 0) errors++;
                break;
            case CW:
                if ((pw > 60.0 * 60.0) != (bool)get_bit(b)) errors++;
                break;
            case QPSK:
                if ((iq[k].re > 0) != get_bit(b)) errors++;
                if (b + 1 < nbits && (iq[k].im > 0) != get_bit(b + 1)) errors++;
                break;
            case OQPSK: {
                if ((iq[k].re > 0) != get_bit(b)) errors++;
                // Q changes at the middle of the symbol: sample near its end
                const size_t kq = (size_t)((sym + 0.95) * sps);
                if (b + 1 < nbits && (iq[kq].im > 0) != get_bit(b + 1)) errors++;
                break;
            }
            case AFSK: {
                // FM demodulate, then compare the energy at 1200 Hz and 2200 Hz in the bit
                const size_t start = (size_t)(sym * sps) + 8, stop = (size_t)((sym + 1) * sps) - 8;
                double m_re = 0, m_im = 0, s_re = 0, s_im = 0;
                for (size_t n = start; n < stop; n += 4) {
                    const double f = freq_at(iq, n, 4);
                    const double t = (double)n / FS;
                    m_re += f * std::cos(2 * M_PI * 1200 * t);
                    m_im += f * std::sin(2 * M_PI * 1200 * t);
                    s_re += f * std::cos(2 * M_PI * 2200 * t);
                    s_im += f * std::sin(2 * M_PI * 2200 * t);
                }
                const bool mark = (m_re * m_re + m_im * m_im) > (s_re * s_re + s_im * s_im);
                if (mark != (bool)get_bit(b)) errors++;
                break;
            }
            default: {  // FSK family: sign of the rotation
                // The sine table has 256 phase steps, so a frequency measured over
                // 2*span samples is only good to about +-2 steps.
                const bool gauss = (mod == GFSK_BT05 || mod == GFSK_BT03);
                const size_t span = (size_t)(sps / 8);
                const double tol = FS / (256.0 * span);
                const size_t kc = (size_t)((sym + (gauss ? 0.5 : 0.75)) * sps);
                const double hz = freq_at(iq, kc, span);
                if ((hz > 0) != (bool)get_bit(b)) errors++;
                if (!gauss) {
                    if (std::fabs(std::fabs(hz) - dev) > 0.05 * dev + tol) errors++;
                } else {
                    if (std::fabs(hz) > 1.05 * dev + tol) errors++;
                    // inside a run of 3 equal bits the middle bit sits at full deviation
                    const bool run3 = sym > 0 && sym + 1 < nsym && get_bit(b - 1) == get_bit(b) && get_bit(b + 1) == get_bit(b);
                    if (run3) {
                        const size_t wide = (size_t)(sps * 0.45);
                        const double mid = freq_at(iq, (size_t)((sym + 0.5) * sps), wide);
                        if (std::fabs(std::fabs(mid) - dev) > 0.03 * dev + FS / (256.0 * wide)) errors++;
                    }
                }
                break;
            }
        }
        if (pw < min_power) min_power = pw;
        if (pw > max_power) max_power = pw;
    }
    snprintf(label, sizeof(label), "%s: all %u bits demodulate correctly", name, nbits);
    check(label, errors == 0);

    if (mod != CW && mod != OQPSK) {
        snprintf(label, sizeof(label), "%s: full envelope at the sample points, no clipping", name);
        check(label, min_power > 100.0 * 100.0 && max_power <= 127.0 * 127.0 * 2);
    }
    const bool constant_envelope = mod == FSK || mod == GFSK_BT05 || mod == GFSK_BT03 || mod == AFSK;
    if (constant_envelope) {
        double lo = 1e9, hi = 0;
        for (size_t i = 0; i < expect_samples; i++) {
            const double pw = (double)iq[i].re * iq[i].re + (double)iq[i].im * iq[i].im;
            lo = pw < lo ? pw : lo;
            hi = pw > hi ? pw : hi;
        }
        snprintf(label, sizeof(label), "%s: constant envelope on every sample", name);
        check(label, lo > 120.0 * 120.0 && hi < 131.0 * 131.0);
    }
    if (mod == BPSK) {
        long pos = 0, neg = 0;
        for (size_t i = 0; i < expect_samples; i++) (iq[i].re > 0 ? pos : neg)++;
        snprintf(label, sizeof(label), "%s: both carrier phases are present", name);
        check(label, pos > (long)expect_samples / 4 && neg > (long)expect_samples / 4);
    }
    if (mod == BPSK || mod == QPSK || mod == OQPSK || mod == CW) {
        int max_step = 0;
        for (size_t i = 1; i < expect_samples; i++) {
            const int s = std::abs(iq[i].re - iq[i - 1].re) + std::abs(iq[i].im - iq[i - 1].im);
            if (s > max_step) max_step = s;
        }
        snprintf(label, sizeof(label), "%s: no amplitude step at a symbol boundary", name);
        check(label, max_step < 24);
    }
    if (mod == OQPSK) {
        // offset keying: I and Q never change in the same half symbol, so the envelope never goes near zero
        double lo = 1e9;
        for (size_t i = 0; i < expect_samples; i++) {
            const double pw = (double)iq[i].re * iq[i].re + (double)iq[i].im * iq[i].im;
            lo = pw < lo ? pw : lo;
        }
        snprintf(label, sizeof(label), "%s: envelope stays above 60 %% (no zero crossing)", name);
        check(label, lo > 0.6 * 0.6 * 120.0 * 120.0);
    }
}

int main() {
    srand(3);
    for (int i = 0; i < 512; i++) shared_memory.bb_data.data[i] = (uint8_t)rand();

    test_mode("FSK 1200", FSK, 1200, 600, 300);
    test_mode("FSK 9600", FSK, 9600, 2400, 4096);
    test_mode("BPSK 1200", BPSK, 1200, 0, 300);
    test_mode("BPSK 9600", BPSK, 9600, 0, 4096);
    test_mode("BPSK 19200", BPSK, 19200, 0, 1000);
    test_mode("GFSK BT0.5 9600", GFSK_BT05, 9600, 2400, 4096);
    test_mode("GMSK BT0.5 9600 (dev = baud/4)", GFSK_BT05, 9600, 2400, 1001);
    test_mode("GFSK BT0.3 4800", GFSK_BT03, 4800, 1200, 2000);
    test_mode("GFSK BT0.3 19200", GFSK_BT03, 19200, 4800, 4096);
    test_mode("MSK 1200 (FSK, dev = baud/4)", FSK, 1200, 300, 300);
    test_mode("AFSK 1200", AFSK, 1200, 3000, 400);
    test_mode("QPSK 9600", QPSK, 9600, 0, 4096);
    test_mode("QPSK 1200, odd bit count", QPSK, 1200, 0, 301);
    test_mode("OQPSK 9600", OQPSK, 9600, 0, 4096);
    test_mode("CW 20 Bd", CW, 20, 0, 40);

    // --- robustness ---
    {
        SatelliteTxProcessor proc;
        complex8_t block[512];
        const buffer_c8_t buf{block, 512};
        memset(block, 0x55, sizeof(block));
        proc.execute(buf);
        bool silent = true;
        for (auto& s : block) silent = silent && s.re == 0 && s.im == 0;
        check("not configured: output is silence", silent);

        // unknown message: ignored
        const Message other{Message::ID::Other};
        proc.on_message(&other);
        memset(block, 0x55, sizeof(block));
        proc.execute(buf);
        silent = true;
        for (auto& s : block) silent = silent && s.re == 0 && s.im == 0;
        check("unrelated message does not start a transmission", silent);

        // progress_notice = 0 must not divide by zero, and sends only 'done'
        const SatelliteTxConfigureMessage no_progress{9600, 2400, 0, 64, 0};
        auto iq = run(proc, no_progress, 100000);
        check("progress_notice 0: only the 'done' message", shared_memory.application_queue.sent.size() == 1 && shared_memory.application_queue.sent[0].done);

        // stream longer than the buffer: clamped to 4096 bits
        const SatelliteTxConfigureMessage too_long{19200, 2400, 0, 1000000, 0};
        iq = run(proc, too_long, 4000000);
        size_t last = 0;
        for (size_t i = 0; i < iq.size(); i++)
            if (iq[i].re != 0 || iq[i].im != 0) last = i;
        check("stream length is clamped to 4096 bits", std::fabs((double)last - 4096 * FS / 19200) < FS / 19200);

        // stop command during a transmission
        const SatelliteTxConfigureMessage start{1200, 600, 0, 4096, 0};
        proc.on_message(&start);
        proc.execute(buf);
        const SatelliteTxConfigureMessage stop{0, 0, 0, 0, 0};
        proc.on_message(&stop);
        memset(block, 0x55, sizeof(block));
        proc.execute(buf);
        silent = true;
        for (auto& s : block) silent = silent && s.re == 0 && s.im == 0;
        check("stop command gives silence at once", silent);

        // repeat: the buffer plays 3 times, 'done' once, bits right in every pass
        {
            const double sps = FS / 1200;
            const SatelliteTxConfigureMessage rep{1200, 0, (uint8_t)SatelliteTxConfigureMessage::Mod::BPSK, 50, 10, 3};
            auto iq3 = run(proc, rep, 400000);
            size_t last3 = 0;
            for (size_t i = 0; i < iq3.size(); i++)
                if (iq3[i].re != 0 || iq3[i].im != 0) last3 = i;
            check("repeat 3: burst is 3 x 50 bits long", std::fabs((double)(last3 + 1) - 150 * sps) < 0.1 * sps);
            int errs = 0;
            for (uint32_t k = 0; k < 150; k++)
                if ((iq3[(size_t)((k + 0.75) * sps)].re > 0) != (bool)get_bit(k % 50)) errs++;
            check("repeat 3: every pass carries the same bits", errs == 0);
            int dones = 0;
            uint32_t prog = 0;
            for (auto& m : shared_memory.application_queue.sent) {
                dones += m.done;
                prog = m.progress;
            }
            check("repeat 3: one 'done', progress over all passes", dones == 1 && prog == 15);
            const SatelliteTxConfigureMessage rep0{1200, 0, (uint8_t)SatelliteTxConfigureMessage::Mod::BPSK, 50, 0, 0};
            iq3 = run(proc, rep0, 400000);
            last3 = 0;
            for (size_t i = 0; i < iq3.size(); i++)
                if (iq3[i].re != 0 || iq3[i].im != 0) last3 = i;
            check("repeat 0 is treated as 1", std::fabs((double)(last3 + 1) - 50 * sps) < 0.1 * sps);
        }

        // unknown modulation number: refused
        const SatelliteTxConfigureMessage bad_mod{9600, 2400, 200, 100, 0};
        proc.on_message(&bad_mod);
        memset(block, 0x55, sizeof(block));
        proc.execute(buf);
        silent = true;
        for (auto& s : block) silent = silent && s.re == 0 && s.im == 0;
        check("unknown modulation is refused", silent);

        // zero baud: refused, no division by zero
        const SatelliteTxConfigureMessage zero_baud{0, 600, 0, 100, 0};
        proc.on_message(&zero_baud);
        proc.execute(buf);
        silent = true;
        for (auto& s : block) silent = silent && s.re == 0 && s.im == 0;
        check("zero baud rate is refused", silent);
    }

    printf("\n%d/%d PASS\n", total - fails, total);
    return fails ? 1 : 0;
}
"""


def main() -> int:
    message_hpp = (COMMON / "message.hpp").read_text(encoding="utf-8")
    m = re.search(r"class SatelliteTxConfigureMessage : public Message \{.*?\n\};\n", message_hpp, re.S)
    if not m:
        print("FAIL: SatelliteTxConfigureMessage not found in firmware/common/message.hpp")
        return 1

    with tempfile.TemporaryDirectory() as td:
        tdp = Path(td)
        for name, text in STUBS.items():
            (tdp / name).write_text(text)
        (tdp / "message.hpp").write_text(MESSAGE_HEAD + m.group(0))
        (tdp / "satellite_tx_gauss.hpp").write_text((BASEBAND / "satellite_tx_gauss.hpp").read_text(encoding="utf-8"))
        (tdp / "sine_table_int8.hpp").write_text((COMMON / "sine_table_int8.hpp").read_text(encoding="utf-8"))
        # copies: a quoted #include looks in the directory of the source file first
        for name in ("proc_satellite_tx.cpp", "proc_satellite_tx.hpp"):
            (tdp / name).write_text((BASEBAND / name).read_text(encoding="utf-8"))
        (tdp / "harness.cpp").write_text(HARNESS)
        exe = tdp / "proc_test"
        build = subprocess.run(
            ["g++", "-std=c++17", "-O1", "-Wall", "-Wextra", "-fsanitize=address,undefined",
             "-fno-sanitize-recover=undefined", f"-I{tdp}",
             "-Dmain=proc_satellite_tx_main", "-c", str(tdp / "proc_satellite_tx.cpp"), "-o", str(tdp / "proc.o")],
            capture_output=True, text=True)
        if build.returncode == 0:
            build = subprocess.run(
                ["g++", "-std=c++17", "-O1", "-Wall", "-Wextra", "-fsanitize=address,undefined",
                 "-fno-sanitize-recover=undefined", f"-I{tdp}",
                 str(tdp / "harness.cpp"), str(tdp / "proc.o"), "-o", str(exe)],
                capture_output=True, text=True)
        if build.returncode != 0:
            print(build.stderr)
            return 1
        run = subprocess.run([str(exe)], capture_output=True, text=True)
        print(run.stdout, end="")
        if run.stderr:
            print(run.stderr, end="")
        return run.returncode


if __name__ == "__main__":
    sys.exit(main())
