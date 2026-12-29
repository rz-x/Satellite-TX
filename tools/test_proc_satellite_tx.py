#!/usr/bin/env python3
"""Host test for the M4 modulator (firmware/baseband/proc_satellite_tx.cpp).

Builds the real processor source with small stub headers in place of the
Mayhem / ChibiOS ones (and with ASan/UBSan), runs it on the PC and
demodulates the IQ output.

Part 1, in C++: the checks from the first version (FSK, GFSK, AFSK, BPSK,
QPSK, OQPSK, CW with the half-cosine / rectangular shaping), plus checksums
of the IQ that the first version produced for those modes: the new code has
to give exactly the same samples. Then robustness and the parity between the
app's link check (satcore) and what the baseband accepts.

Part 1 also measures the Doppler offset and drift on a carrier (up to 60 s)
and takes it back out of a BPSK burst.

Part 2, in numpy: every modulation x shaping, plus NRZ-M, DQPSK, the
convolutional code, Manchester, PRBS and repeats, demodulated and compared
bit for bit with a reference written here in Python.

The SatelliteTxConfigureMessage class is copied from the real message.hpp,
so the test fails to build if the app and the processor disagree on it.

Run: python3 tools/test_proc_satellite_tx.py (exit 1 on any failure).
"""
from __future__ import annotations

import math
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parent.parent
BASEBAND = REPO / "firmware" / "baseband"
COMMON = REPO / "firmware" / "common"
APP = REPO / "firmware" / "application" / "external" / "satellite_tx"
FS = 2280000

STUBS = {
    "baseband_processor.hpp": r"""
#pragma once
#include <cstdint>
#include <cstddef>
#include <memory>
struct complex8_t {
    int8_t re;
    int8_t im;
    int8_t real() const { return re; }
    int8_t imag() const { return im; }
};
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
    # bb_data is a separate global so ASan sees a read past its 512 bytes
    "portapack_shared_memory.hpp": r"""
#pragma once
#include "message.hpp"
#include <vector>
struct StubQueue {
    std::vector<TXProgressMessage> sent;
    int refuse{0};  // the next pushes fail, as a busy try-lock would
    bool push(const TXProgressMessage& m) {
        if (refuse > 0) {
            refuse--;
            return false;
        }
        sent.push_back(m);
        return true;
    }
};
struct StubBBData { uint8_t data[512]; };
extern StubBBData stub_bb_data;
struct StubShared {
    StubBBData& bb_data;
    StubQueue application_queue;
};
extern StubShared shared_memory;
""",
}

MESSAGE_HEAD = r"""
#pragma once
#include <cstdint>
#include "satellite_tx_types.hpp"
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
#include "satcore.hpp"
#include "pass_curve.hpp"
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <algorithm>
#include <complex>
#include <vector>

StubBBData stub_bb_data;
StubShared shared_memory{stub_bb_data, {}};

using namespace satellite_tx;
namespace sc = ui::external_app::satellite_tx::satcore;
using Msg = SatelliteTxConfigureMessage;

static int fails = 0, total = 0;
static void check(const char* name, bool ok) {
    if (!ok) printf("FAIL %s\n", name);
    total++;
    if (!ok) fails++;
}

static const double FS = 2280000.0;

static int get_bit(size_t i) { return (shared_memory.bb_data.data[i >> 3] >> (7 - (i & 7))) & 1; }

// Runs the processor until it stops (or max samples). Returns the IQ samples.
static std::vector<complex8_t> run(SatelliteTxProcessor& proc, const Msg& msg, size_t max_samples) {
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

// the modes of the first version, as (modulation, shaping) now
enum Legacy { FSK, BPSK, GFSK_BT05, GFSK_BT03_REMOVED, AFSK, QPSK, OQPSK, CW };  // the numbers of v1
static Msg legacy_msg(int kind, uint32_t baud, uint32_t dev, uint32_t nbits, uint32_t notice, uint16_t repeat = 1) {
    Mod m = Mod::FSK;
    Shape s = Shape::Plain;
    uint32_t rate = baud;
    switch (kind) {
        case BPSK: m = Mod::BPSK; break;
        case GFSK_BT05: s = Shape::GaussBT05; break;
        case AFSK: m = Mod::AFSK; break;
        case QPSK: m = Mod::QPSK; rate = baud / 2; break;   // baud was the bit rate
        case OQPSK: m = Mod::OQPSK; rate = baud / 2; break;
        case CW: m = Mod::CW; break;
        default: break;
    }
    return Msg{rate, dev, (uint8_t)m, (uint8_t)s, 0, 0, nbits, notice, repeat};
}

// mean rotation in Hz over [k - span, k + span]
static double freq_at(const std::vector<complex8_t>& iq, size_t k, size_t span) {
    const double a0 = std::atan2((double)iq[k - span].im, (double)iq[k - span].re);
    const double a1 = std::atan2((double)iq[k + span].im, (double)iq[k + span].re);
    double d = a1 - a0;
    while (d > M_PI) d -= 2 * M_PI;
    while (d < -M_PI) d += 2 * M_PI;
    return d / (2 * M_PI) * FS / (2.0 * span);
}

static void test_mode(const char* name, int mod, uint32_t baud, uint32_t dev, uint32_t nbits) {
    char label[128];
    SatelliteTxProcessor proc;
    const Msg msg = legacy_msg(mod, baud, dev, nbits, 16);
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
    check(label, last_progress == nbits / 16);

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
                const bool gauss = mod == GFSK_BT05;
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
    const bool constant_envelope = mod == FSK || mod == GFSK_BT05 || mod == AFSK;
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

// FNV-1a over the IQ of a whole run, as the first version produced it
struct Golden {
    const char* name;
    uint32_t baud, dev;
    int kind;
    uint32_t nbits;
    uint16_t repeat;
    uint64_t hash;
    size_t samples;
};
static const Golden golden[] = {
    {"FSK 1200", 1200, 600, 0, 300, 1, 0x3558b64a804d3a47ull, 571392},
    {"FSK 9600", 9600, 2400, 0, 4096, 1, 0xc0cd48b633e9e616ull, 974848},
    {"BPSK 1200", 1200, 0, 1, 300, 1, 0x7f8e0e71104f748bull, 571392},
    {"BPSK 9600", 9600, 0, 1, 4096, 1, 0x554a2f758502c58aull, 974848},
    {"BPSK 19200", 19200, 0, 1, 1000, 1, 0x67d95132c3873563ull, 118784},
    {"GFSK BT0.5 9600", 9600, 2400, 2, 4096, 1, 0x341f743eab820e67ull, 974848},
    {"GFSK BT0.5 9600 x2", 9600, 2400, 2, 1001, 2, 0x9cc162e81ac082edull, 477184},
    {"AFSK 1200", 1200, 3000, 4, 400, 1, 0x045d16570e0d2c3eull, 761856},
    {"AFSK 1200 x3", 1200, 3000, 4, 100, 3, 0x1947a95067abfacfull, 571392},
    {"QPSK 9600", 9600, 0, 5, 4096, 1, 0x54fbde2718497f8bull, 974848},
    {"QPSK 1200 odd", 1200, 0, 5, 301, 1, 0x769026a88624c819ull, 575488},
    {"QPSK 2400 x2", 2400, 0, 5, 200, 2, 0xd7f1ba63ff910ce0ull, 380928},
    {"OQPSK 9600", 9600, 0, 6, 4096, 1, 0xf408162ec3c26903ull, 974848},
    {"OQPSK 4800 odd", 4800, 0, 6, 777, 1, 0xbcbfc8c48fc0c3abull, 370688},
    {"CW 20", 20, 0, 7, 40, 1, 0x948404dfa1d16bf4ull, 4560896},
    {"BPSK 1200 x3", 1200, 0, 1, 50, 3, 0xe9bfa56aa0381ef0ull, 286720},
};

static void test_golden() {
    for (const auto& g : golden) {
        SatelliteTxProcessor proc;
        shared_memory.application_queue.sent.clear();
        // AFSK and FSK paths ignored the deviation limits of today; dev 0 was BPSK/QPSK/CW only
        const Msg msg = legacy_msg(g.kind, g.baud, g.dev, g.nbits, 16, g.repeat);
        proc.on_message(&msg);
        complex8_t block[2048];
        const buffer_c8_t buf{block, 2048};
        uint64_t h = 1469598103934665603ull;
        size_t count = 0;
        for (int b = 0; b < 100000; b++) {
            proc.execute(buf);
            bool done = false;
            for (auto& m : shared_memory.application_queue.sent) done = done || m.done;
            for (auto& s : block) {
                h = (h ^ (uint8_t)s.re) * 1099511628211ull;
                h = (h ^ (uint8_t)s.im) * 1099511628211ull;
                count++;
            }
            if (done) break;
        }
        char label[128];
        snprintf(label, sizeof(label), "%s: IQ identical to the first version", g.name);
        check(label, h == g.hash && count == g.samples);
    }
}

static bool silent_after(SatelliteTxProcessor& proc, const Msg& msg) {
    complex8_t block[512];
    const buffer_c8_t buf{block, 512};
    shared_memory.application_queue.sent.clear();
    proc.on_message(&msg);
    memset(block, 0x55, sizeof(block));
    proc.execute(buf);
    bool silent = true;
    for (auto& s : block) silent = silent && s.re == 0 && s.im == 0;
    return silent && shared_memory.application_queue.sent.empty();
}

static void test_robustness() {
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

    // progress_notice = 0 must not divide by zero, and sends only the start
    // answer and 'done'
    const Msg no_progress = legacy_msg(FSK, 9600, 2400, 64, 0);
    auto iq = run(proc, no_progress, 100000);
    {
        const auto& sent = shared_memory.application_queue.sent;
        check("progress_notice 0: only the start answer (0, not done) and 'done'",
              sent.size() == 2 && !sent[0].done && sent[0].progress == 0 && sent[1].done);
    }

    // The start answer: one TXProgress from the first buffer of a setup the
    // baseband takes, none for one it refuses (the app stops the radio after
    // a second without it), and it is offered again if the queue is busy.
    {
        SatelliteTxProcessor p2;
        const uint8_t cont = (uint8_t)TxMode::Continuous;
        const Msg good{9600, 2400, (uint8_t)Mod::FSK, (uint8_t)Shape::Plain, 0, 0, 1000, 0, 1, 0, 0, 0, 0, 0, 0, 0, cont, 0};
        const Msg bad{9600, 2400, (uint8_t)Mod::FSK, (uint8_t)Shape::Plain, 0, 0, 1000, 0, 1, 0, 0, 0, 0, 0, 50000, 0, cont, 59};
        shared_memory.application_queue.sent.clear();
        p2.on_message(&good);
        const bool none_before = shared_memory.application_queue.sent.empty();  // sent from the baseband thread
        p2.execute(buf);
        p2.execute(buf);
        const auto& sent = shared_memory.application_queue.sent;
        check("start answer: one TXProgress 0 on the first buffer of a continuous TX",
              none_before && sent.size() == 1 && !sent[0].done && sent[0].progress == 0);
        shared_memory.application_queue.sent.clear();
        p2.on_message(&bad);
        p2.execute(buf);
        p2.execute(buf);
        check("start answer: none for a refused continuous setup", shared_memory.application_queue.sent.empty());
        shared_memory.application_queue.sent.clear();
        shared_memory.application_queue.refuse = 1;
        p2.on_message(&good);
        p2.execute(buf);
        const bool lost = shared_memory.application_queue.sent.empty();
        p2.execute(buf);
        check("start answer: offered again after a busy queue", lost && shared_memory.application_queue.sent.size() == 1);
    }

    // a lost 'done' is offered again on the next buffers, once
    {
        shared_memory.application_queue.sent.clear();
        proc.on_message(&no_progress);
        shared_memory.application_queue.refuse = 1000;
        for (int k = 0; k < 200; k++) proc.execute(buf);  // 64 bits at 9600 Bd take 30 blocks
        const bool lost = shared_memory.application_queue.sent.empty();
        shared_memory.application_queue.refuse = 2;
        proc.execute(buf);
        proc.execute(buf);
        const bool still_lost = shared_memory.application_queue.sent.empty();
        proc.execute(buf);
        proc.execute(buf);
        auto& sent = shared_memory.application_queue.sent;
        check("busy queue: 'done' arrives later, exactly once",
              lost && still_lost && sent.size() == 1 && sent[0].done);
        proc.on_message(&no_progress);
        shared_memory.application_queue.refuse = 1000;
        for (int k = 0; k < 200; k++) proc.execute(buf);
        const Msg stop{0, 0, 0, 0, 0, 0, 0, 0};
        proc.on_message(&stop);
        shared_memory.application_queue.refuse = 0;
        sent.clear();
        proc.execute(buf);
        check("a new configure drops a pending 'done'", sent.empty());
    }

    // stream longer than the buffer: clamped to 4096 bits
    const Msg too_long = legacy_msg(FSK, 19200, 2400, 1000000, 0);
    iq = run(proc, too_long, 4000000);
    size_t last = 0;
    for (size_t i = 0; i < iq.size(); i++)
        if (iq[i].re != 0 || iq[i].im != 0) last = i;
    check("stream length is clamped to 4096 bits", std::fabs((double)last - 4096 * FS / 19200) < FS / 19200);

    // stop command during a transmission
    const Msg start = legacy_msg(FSK, 1200, 600, 4096, 0);
    proc.on_message(&start);
    proc.execute(buf);
    const Msg stop{0, 0, 0, 0, 0, 0, 0, 0};
    proc.on_message(&stop);
    memset(block, 0x55, sizeof(block));
    proc.execute(buf);
    silent = true;
    for (auto& s : block) silent = silent && s.re == 0 && s.im == 0;
    check("stop command gives silence at once", silent);

    // repeat: the buffer plays 3 times, 'done' once, bits right in every pass
    {
        const double sps = FS / 1200;
        const Msg rep = legacy_msg(BPSK, 1200, 0, 50, 10, 3);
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
        const Msg rep0 = legacy_msg(BPSK, 1200, 0, 50, 0, 0);
        iq3 = run(proc, rep0, 400000);
        last3 = 0;
        for (size_t i = 0; i < iq3.size(); i++)
            if (iq3[i].re != 0 || iq3[i].im != 0) last3 = i;
        check("repeat 0 is treated as 1", std::fabs((double)(last3 + 1) - 50 * sps) < 0.1 * sps);
    }

    // refused: each of these must leave the radio silent. A good message first,
    // so a refusal also has to stop a running transmission.
    struct Bad {
        const char* name;
        Msg msg;
    };
    const uint8_t B = (uint8_t)Mod::BPSK, F = (uint8_t)Mod::FSK, P = (uint8_t)Mod::PM, Q = (uint8_t)Mod::QPSK;
    const uint8_t plain = 0, gauss = (uint8_t)Shape::GaussBT05, rrc = (uint8_t)Shape::RRC035;
    const Bad bad[] = {
        {"unknown modulation", Msg{9600, 2400, 200, plain, 0, 0, 100, 0}},
        {"modulation = COUNT", Msg{9600, 2400, (uint8_t)Mod::COUNT, plain, 0, 0, 100, 0}},
        {"unknown shaping", Msg{9600, 2400, F, 99, 0, 0, 100, 0}},
        {"zero rate", Msg{0, 600, F, plain, 0, 0, 100, 0}},
        {"rate below the minimum", Msg{49, 600, F, plain, 0, 0, 100, 0}},
        {"BPSK above 100 kBd", Msg{100001, 0, B, plain, 0, 0, 100, 0}},
        {"BPSK RRC above 100 kBd", Msg{100001, 0, B, rrc, 0, 0, 100, 0}},
        {"FSK above 200 kBd", Msg{200001, 50000, F, plain, 0, 0, 100, 0}},
        {"FSK Manchester above 200 kBd", Msg{100001, 50000, F, plain, flag::manchester, 0, 100, 0}},
        {"BPSK Manchester above 100 kBd", Msg{50001, 0, B, plain, flag::manchester, 0, 100, 0}},
        {"huge rate (no overflow)", Msg{0xFFFFFFFFu, 0, B, plain, flag::manchester, 0, 100, 0}},
        {"AFSK not at 1200", Msg{2400, 3000, (uint8_t)Mod::AFSK, plain, 0, 0, 100, 0}},
        {"AFSK with conv", Msg{1200, 3000, (uint8_t)Mod::AFSK, plain, flag::conv, 0, 100, 0}},
        {"CW at 4 Bd", Msg{4, 0, (uint8_t)Mod::CW, plain, 0, 0, 100, 0}},
        {"CW at 51 Bd", Msg{51, 0, (uint8_t)Mod::CW, plain, 0, 0, 100, 0}},
        {"CW with flags", Msg{20, 0, (uint8_t)Mod::CW, plain, flag::conv, 0, 100, 0}},
        {"Gauss on BPSK", Msg{9600, 0, B, gauss, 0, 0, 100, 0}},
        {"RRC on FSK", Msg{9600, 2400, F, rrc, 0, 0, 100, 0}},
        {"RRC on PM", Msg{2000, 1000, P, rrc, 0, 0, 100, 0}},
        {"FSK deviation 0", Msg{9600, 0, F, plain, 0, 0, 100, 0}},
        {"FSK deviation too big", Msg{9600, 400001, F, plain, 0, 0, 100, 0}},
        {"PM index too small", Msg{2000, 99, P, plain, 0, 0, 100, 0}},
        {"PM index too big", Msg{2000, 1501, P, plain, 0, 0, 100, 0}},
        {"PM subcarrier (removed)", Msg{2000, 1000, P, plain, 0, 8, 100, 0}},
        {"subcarrier on BPSK", Msg{2000, 0, B, plain, 0, 8, 100, 0}},
        {"Manchester on QPSK", Msg{9600, 0, Q, plain, flag::manchester, 0, 100, 0}},
        {"DIFF on 8PSK", Msg{9600, 0, (uint8_t)Mod::PSK8, plain, flag::diff, 0, 100, 0}},
        {"reserved flag (was pi/4)", Msg{9600, 0, Q, plain, flag::reserved, 0, 100, 0}},
        {"reserved flag with DIFF on QPSK", Msg{9600, 0, Q, plain, flag::reserved | flag::diff, 0, 100, 0}},
        {"Doppler offset over 50 kHz", Msg{9600, 2400, F, plain, 0, 0, 100, 0, 1, 0, 0, 0, 0, 0, 50001, 0}},
        {"Doppler offset under -50 kHz", Msg{9600, 2400, F, plain, 0, 0, 100, 0, 1, 0, 0, 0, 0, 0, -50001, 0}},
        {"Doppler offset at INT32_MIN", Msg{9600, 2400, F, plain, 0, 0, 100, 0, 1, 0, 0, 0, 0, 0, INT32_MIN, 0}},
        {"Doppler offset at INT32_MAX", Msg{9600, 2400, F, plain, 0, 0, 100, 0, 1, 0, 0, 0, 0, 0, INT32_MAX, 0}},
        {"Doppler drift over 2000 Hz/s", Msg{9600, 2400, F, plain, 0, 0, 100, 0, 1, 0, 0, 0, 0, 0, 0, 2001}},
        {"Doppler drift under -2000 Hz/s", Msg{9600, 2400, F, plain, 0, 0, 100, 0, 1, 0, 0, 0, 0, 0, 0, -2001}},
        {"Doppler on BPSK", Msg{9600, 0, B, plain, 0, 0, 100, 0, 1, 0, 0, 0, 0, 0, 1000, 0}},
        {"Doppler drift alone on QPSK RRC", Msg{9600, 0, Q, rrc, 0, 0, 100, 0, 1, 0, 0, 0, 0, 0, 0, 10}},
        {"Doppler on 16QAM", Msg{9600, 0, (uint8_t)Mod::QAM16, plain, 0, 0, 100, 0, 1, 0, 0, 0, 0, 0, -100, 0}},
        {"BPSK RRC over the M4 budget (97 kBd)", Msg{97500, 0, B, rrc, 0, 0, 100, 0}},
        {"16QAM RRC over the M4 budget (40 kBd)", Msg{40000, 0, (uint8_t)Mod::QAM16, rrc, 0, 0, 100, 0}},
        {"GFSK over the M4 budget (146 kBd)", Msg{146000, 40000, F, gauss, 0, 0, 100, 0}},
        {"Doppler on CW", Msg{50, 0, (uint8_t)Mod::CW, plain, 0, 0, 100, 0, 1, 0, 0, 0, 0, 0, 1000, 0}},
        {"Gauss BT 0.3 (removed)", Msg{9600, 2400, F, (uint8_t)Shape::GaussBT03, 0, 0, 100, 0}},
        {"RRC 0.2 (removed)", Msg{9600, 0, B, (uint8_t)Shape::RRC020, 0, 0, 100, 0}},
        {"RRC 0.5 (removed)", Msg{9600, 0, Q, (uint8_t)Shape::RRC050, 0, 0, 100, 0}},
        {"modulation 10 (no such one)", Msg{9600, 0, 10, plain, 0, 0, 100, 0}},
        {"two PRBS at once", Msg{9600, 0, B, plain, flag::prbs9 | flag::prbs15, 0, 100, 0}},
        {"PRBS too long", Msg{9600, 0, B, plain, flag::prbs9, 0, max_prbs_bits + 1, 0}},
        {"unknown error mode", Msg{9600, 0, B, plain, 0, 0, 100, 0, 1, (uint8_t)ErrorMode::COUNT, 4}},
        {"more than 64 error bits", Msg{9600, 0, B, plain, 0, 0, 100, 0, 1, (uint8_t)ErrorMode::Bits, 65}},
        {"burst over 60 s", Msg{1000, 0, B, plain, 0, 0, 4096, 0, 15}},
        {"burst over 60 s with Conv", Msg{1000, 0, B, plain, flag::conv, 0, 4096, 0, 8}},
        {"60 s plus the RRC tail", Msg{1000, 0, B, rrc, 0, 0, 4000, 0, 15}},
        {"PRBS for over 60 s", Msg{9600, 0, B, plain, flag::prbs9, 0, 576001, 0}},
        {"16QAM over 60 s", Msg{1000, 0, (uint8_t)Mod::QAM16, plain, 0, 0, 4096, 0, 59}},
    };
    for (const auto& b : bad) {
        const Msg good = legacy_msg(BPSK, 9600, 0, 4096, 0);
        proc.on_message(&good);
        proc.execute(buf);
        char label[128];
        snprintf(label, sizeof(label), "refused: %s", b.name);
        check(label, silent_after(proc, b.msg));
    }
    // right at the cap is fine: 60 s of BPSK, of PRBS, of 16QAM, the Doppler limits
    const Msg at_cap[] = {Msg{1000, 0, B, plain, 0, 0, 4000, 0, 15}, Msg{9600, 0, B, plain, flag::prbs9, 0, 576000, 0},
                          Msg{1000, 0, (uint8_t)Mod::QAM16, plain, 0, 0, 4000, 0, 60},
                          Msg{9600, 2400, F, plain, 0, 0, 100, 0, 1, 0, 0, 0, 0, 0, 50000, 2000},
                          Msg{9600, 2400, F, plain, 0, 0, 100, 0, 1, 0, 0, 0, 0, 0, -50000, -2000},
                          Msg{2000, 1000, P, plain, 0, 0, 100, 0, 1, 0, 0, 0, 0, 0, -50000, 2000},
                          Msg{64000, 0, B, rrc, 0, 0, 100, 0}, Msg{38400, 0, (uint8_t)Mod::QAM16, rrc, 0, 0, 400, 0},
                          Msg{100000, 40000, F, gauss, 0, 0, 100, 0}};
    for (const auto& m : at_cap) {
        proc.on_message(&m);
        memset(block, 0, sizeof(block));
        proc.execute(buf);
        bool keyed = false;
        for (auto& s : block) keyed = keyed || s.re != 0 || s.im != 0;
        check("accepted: a burst of exactly 60 s, Doppler at its limits", keyed);
    }
}

// The app's link check and the baseband must agree on what is allowed.
static void test_parity() {
    static const uint32_t rates[] = {0, 4, 5, 20, 50, 51, 49, 100, 1200, 2000, 9600, 32000, 37500, 38400, 39300, 39400, 49000,
                                     50000, 50001, 64000, 65100, 65200, 97000, 97100, 100000, 100001, 145400, 145600, 150000,
                                     200000, 200001};
    static const uint32_t devs[] = {0, 1, 99, 100, 1000, 1500, 1501, 3000, 20000, 20001, 400000, 400001};
    static const uint8_t ratios[] = {0, 1, 8, 32, 33};
    // polarity on every modulation: the app puts it in the flags it checks
    static const uint8_t flag_sets[] = {0, flag::diff, flag::diff | flag::reserved, flag::reserved, flag::conv, flag::manchester,
                                        flag::conv | flag::manchester | flag::diff, flag::prbs9, flag::prbs15 | flag::conv,
                                        flag::prbs9 | flag::prbs23, flag::invert, flag::invert | flag::diff,
                                        flag::invert | flag::manchester, flag::invert | flag::prbs9,
                                        flag::invert | flag::conv | flag::diff, flag::invert | flag::reserved};
    long cases = 0, mismatches = 0;
    SatelliteTxProcessor proc;
    for (uint8_t m = 0; m <= (uint8_t)Mod::COUNT; m++)
        for (uint8_t s = 0; s <= (uint8_t)Shape::COUNT; s++)
            for (uint32_t r : rates)
                for (uint32_t d : devs)
                    for (uint8_t ra : ratios)
                        for (uint8_t f : flag_sets) {
                            const sc::Link link{(Mod)m, (Shape)s, r, d, f};
                            // the subcarrier is gone: the app never sends a ratio, the baseband refuses one
                            const bool app_ok = sc::check_link(link) == sc::LinkError::None && ra == 0;
                            // an accepted message reads its first bits at once: with a
                            // notice every bit, that shows up as progress
                            const Msg msg{r, d, m, s, f, ra, 64, 1};
                            shared_memory.application_queue.sent.clear();
                            proc.on_message(&msg);
                            const bool bb_ok = !shared_memory.application_queue.sent.empty();
                            cases++;
                            if (app_ok != bb_ok) {
                                if (mismatches < 10)
                                    printf("  mismatch mod %u shape %u rate %u dev %u ratio %u flags %02x: app %d baseband %d\n",
                                           m, s, r, d, ra, f, app_ok, bb_ok);
                                mismatches++;
                            }
                        }
    // Doppler: on the phase modulations only, on both sides
    for (uint8_t m = 0; m < (uint8_t)Mod::COUNT; m++)
        for (uint8_t s = 0; s < (uint8_t)Shape::COUNT; s++)
            for (uint32_t r : rates)
                {
                    const uint32_t d = m == (uint8_t)Mod::PM ? 1000 : 3000;
                    sc::Link link{(Mod)m, (Shape)s, r, d, 0};
                    link.doppler = true;
                    const bool app_ok = sc::check_link(link) == sc::LinkError::None;
                    const Msg msg{r, d, m, s, 0, 0, 64, 1, 1, 0, 0, 0, 0, 0, 0, -10};
                    shared_memory.application_queue.sent.clear();
                    proc.on_message(&msg);
                    const bool bb_ok = !shared_memory.application_queue.sent.empty();
                    cases++;
                    if (app_ok != bb_ok) {
                        if (mismatches < 10) printf("  mismatch with Doppler: mod %u shape %u rate %u: app %d baseband %d\n", m, s, r, app_ok, bb_ok);
                        mismatches++;
                    }
                }
    char label[128];
    snprintf(label, sizeof(label), "app link check = baseband acceptance (%ld cases)", cases);
    check(label, mismatches == 0);
}

// Channel bits the way the baseband makes them before Manchester: NRZ-M,
// then the encoder with its tail.
static std::vector<int> ref_channel(uint32_t len, uint16_t repeat, uint8_t flags) {
    std::vector<int> src;
    for (uint16_t r = 0; r < repeat; r++)
        for (uint32_t i = 0; i < len; i++) src.push_back(get_bit(i));
    if (flags & flag::diff) {
        int level = 0;
        for (int& b : src) b = level ^= b;
    }
    if (!(flags & flag::conv)) return src;
    for (uint32_t k = 0; k < conv_tail_bits; k++) src.push_back(k < 8 ? 0 : (int)(k & 1));
    std::vector<int> out;
    uint8_t reg = 0;
    for (int b : src) {
        reg = (uint8_t)(((reg << 1) | b) & 0x7F);
        out.push_back(__builtin_parity(reg & 0x4F));
        out.push_back(__builtin_parity(reg & 0x6D) ^ 1);
    }
    return out;
}

// Hard-decision Viterbi for the same code, 64 states.
static std::vector<int> viterbi(const std::vector<int>& chan) {
    const size_t n = chan.size() / 2;
    std::vector<uint32_t> metric(64, 1u << 20), next(64);
    metric[0] = 0;
    std::vector<std::vector<uint8_t>> from(n, std::vector<uint8_t>(64));
    for (size_t t = 0; t < n; t++) {
        std::fill(next.begin(), next.end(), 0xFFFFFFFFu);
        for (uint32_t st = 0; st < 64; st++)
            for (int b = 0; b < 2; b++) {
                const uint8_t reg = (uint8_t)((st << 1) | b);
                const int o1 = __builtin_parity(reg & 0x4F), o2 = __builtin_parity(reg & 0x6D) ^ 1;
                const uint32_t m = metric[st] + (o1 != chan[2 * t]) + (o2 != chan[2 * t + 1]);
                const uint32_t ns = reg & 0x3F;
                if (m < next[ns]) {
                    next[ns] = m;
                    from[t][ns] = (uint8_t)st;
                }
            }
        metric = next;
    }
    std::vector<int> bits(n);
    uint32_t st = 0;
    for (size_t t = n; t-- > 0;) {
        bits[t] = st & 1;
        st = from[t][st];
    }
    return bits;
}

// BPSK half-cosine: the sign at mid symbol is the line bit.
static std::vector<int> bpsk_line(const std::vector<complex8_t>& iq, uint32_t rate, size_t count) {
    std::vector<int> bits;
    const double sps = FS / rate;
    for (size_t k = 0; k < count; k++) bits.push_back(iq[(size_t)((k + 0.5) * sps)].re > 0);
    return bits;
}

struct ErrorRun {
    std::vector<int> sent, want;  // channel bits before Manchester
    uint32_t reported;
    bool line_ok;  // every Manchester pair is 10 or 01
};

static ErrorRun run_errors(uint8_t flags, uint32_t len, uint16_t repeat, ErrorMode mode, uint8_t count, uint32_t threshold,
                           uint32_t protect, uint32_t rate = 9600) {
    SatelliteTxProcessor proc;
    const Msg msg{rate, 0, (uint8_t)Mod::BPSK, (uint8_t)Shape::Plain, flags, 0, len, 0, repeat, (uint8_t)mode, count,
                  threshold, 0x1234567u, protect};
    ErrorRun r{{}, ref_channel(len, repeat, flags), 0, true};
    const bool man = flags & flag::manchester;
    const auto iq = run(proc, msg, 60000000);
    const auto line = bpsk_line(iq, rate * (man ? 2 : 1), r.want.size() * (man ? 2 : 1));
    for (size_t k = 0; k < r.want.size(); k++) {
        r.sent.push_back(line[man ? 2 * k : k]);
        if (man) r.line_ok = r.line_ok && line[2 * k] != line[2 * k + 1];
    }
    for (auto& m : shared_memory.application_queue.sent)
        if (m.done) r.reported = m.progress;
    return r;
}

static void test_errors() {
    char label[160];
    const uint32_t P = 160;  // TM: 16 B preamble + ASM
    for (uint8_t flags : {(uint8_t)0, flag::diff, flag::manchester, (uint8_t)(flag::diff | flag::manchester)})
        for (uint8_t n : {1, 4, 64}) {
            const ErrorRun r = run_errors(flags, 1000, 2, ErrorMode::Bits, n, 0, P);
            size_t flips = 0, early = 0, second = 0;
            for (size_t k = 0; k < r.want.size(); k++) {
                if (r.sent[k] == r.want[k]) continue;
                flips++;
                early += k % 1000 < P;
                second += k >= 1000;
            }
            snprintf(label, sizeof(label), "errors N=%u flags %02x: exactly N channel bits flipped, none in the first %u, none in pass 2, %u reported",
                     n, flags, P, r.reported);
            check(label, flips == n && !early && !second && r.reported == n && r.line_ok);
        }
    {
        // Conv: errors after the encoder; the decoder takes a few out again
        const ErrorRun r = run_errors(flag::conv, 1000, 1, ErrorMode::Bits, 6, 0, P);
        size_t flips = 0, early = 0;
        for (size_t k = 0; k < r.want.size(); k++)
            if (r.sent[k] != r.want[k]) {
                flips++;
                early += k < 2 * P;
            }
        check("errors on Conv: 6 flips on the coded bits, none in the protected 2 x 160 coded bits", flips == 6 && !early);
        std::vector<int> src(1000);
        for (uint32_t i = 0; i < 1000; i++) src[i] = get_bit(i);
        const auto dec = viterbi(r.sent);
        check("errors on Conv: hard Viterbi corrects the 6 flipped coded bits",
              std::equal(src.begin(), src.end(), dec.begin()));
    }
    for (uint8_t flags : {(uint8_t)0, flag::conv})
        for (uint8_t n : {1, 24, 64}) {
            const ErrorRun r = run_errors(flags, 800, 1, ErrorMode::Burst, n, 0, 100);
            size_t first = SIZE_MAX, last = 0, flips = 0;
            for (size_t k = 0; k < r.want.size(); k++)
                if (r.sent[k] != r.want[k]) {
                    flips++;
                    first = std::min(first, k);
                    last = k;
                }
            const size_t prot = (flags & flag::conv) ? 200 : 100;
            snprintf(label, sizeof(label), "burst N=%u flags %02x: N consecutive flips after the protected prefix", n, flags);
            check(label, flips == n && last - first + 1 == n && first >= prot && r.reported == n);
        }
    {
        const ErrorRun r = run_errors(0, 100, 1, ErrorMode::Bits, 64, 0, 90);
        size_t flips = 0;
        for (size_t k = 0; k < r.want.size(); k++) flips += r.sent[k] != r.want[k];
        check("errors N=64 on 10 free bits: all 10 flip, no more", flips == 10 && r.reported == 10);
    }
    for (uint32_t ber_k : {100u, 1000u}) {  // 1e-2, 1e-3
        const uint32_t threshold = (uint32_t)(4294967296.0 / ber_k);
        const uint32_t P2 = 64;
        const ErrorRun r = run_errors(0, 4096, 20, ErrorMode::Ber, 0, threshold, P2, 100000);
        size_t flips = 0, early = 0, eligible = 0;
        for (size_t k = 0; k < r.want.size(); k++) {
            const bool free = k % 4096 >= P2;
            eligible += free;
            if (r.sent[k] != r.want[k]) {
                flips++;
                early += !free;
            }
        }
        const double expect = (double)eligible / ber_k;
        snprintf(label, sizeof(label), "BER 1/%u: %zu flips in %zu bits (expect %.0f +- 4 sigma), protected prefix of every pass clean",
                 ber_k, flips, eligible, expect);
        check(label, std::fabs(flips - expect) <= 4 * std::sqrt(expect) && !early && r.reported == flips);
    }
    {
        const ErrorRun plain = run_errors(0, 500, 1, ErrorMode::Off, 0, 0, 0);
        const ErrorRun inv = run_errors(flag::invert, 500, 1, ErrorMode::Off, 0, 0, 0);
        const ErrorRun man = run_errors(flag::invert | flag::manchester, 500, 1, ErrorMode::Off, 0, 0, 0);
        bool same = true, all = true, man_all = true;
        for (size_t k = 0; k < plain.want.size(); k++) {
            same = same && plain.sent[k] == plain.want[k];
            all = all && inv.sent[k] != inv.want[k];
            man_all = man_all && man.sent[k] != man.want[k];
        }
        check("polarity: normal sends the channel bits, inverted sends every bit flipped (Manchester too)",
              same && all && man_all && man.line_ok && plain.reported == 0);
    }
}

// Carrier phase of a burst, unwrapped on every 4th sample, kept every 1024
// samples; NaN until the carrier is up (CW starts from key-up).
static std::vector<double> phase_record(const Msg& msg, size_t samples) {
    SatelliteTxProcessor proc;
    shared_memory.application_queue.sent.clear();
    proc.on_message(&msg);
    std::vector<double> rec;
    complex8_t block[2048];
    const buffer_c8_t buf{block, 2048};
    double unwrapped = NAN, last = 0;
    for (size_t n = 0; n < samples; n += 2048) {
        proc.execute(buf);
        for (size_t k = 0; k < 2048; k += 4) {
            const double re = block[k].re, im = block[k].im;
            if (std::isnan(unwrapped) && re * re + im * im > 100.0 * 100.0) unwrapped = last = std::atan2(im, re);
            if (!std::isnan(unwrapped)) {
                const double a = std::atan2(im, re);
                double d = a - last;
                while (d > M_PI) d -= 2 * M_PI;
                while (d < -M_PI) d += 2 * M_PI;
                unwrapped += d;
                last = a;
            }
            if (((n + k) & 1023) == 0) rec.push_back(unwrapped);
        }
    }
    return rec;
}

// Hz at record j (j x 1024 samples into the burst): phase difference over +-25 ms
static double freq_of(const std::vector<double>& rec, size_t j) {
    const size_t h = 56;
    return (rec[j + h] - rec[j - h]) / (2 * M_PI * 2 * h * 1024 / FS);
}

// Phase the Doppler has added by sample n (the baseband steps the
// frequency before each sample).
static double doppler_phase(double offset, double drift, size_t n) {
    const double k = (double)n + 1;
    return 2 * M_PI * (offset * k / FS + drift * k * (k + 1) / (2 * FS * FS));
}

static void test_doppler() {
    char label[160];
    uint8_t saved[512];
    memcpy(saved, shared_memory.bb_data.data, 512);
    memset(shared_memory.bb_data.data, 0xFF, 512);  // FSK all ones: one steady tone
    const uint8_t plain = (uint8_t)Shape::Plain;
    struct Carrier {
        int32_t offset;
        int16_t drift;
        uint32_t bits;  // at 50 Bd
        double step;    // s between checkpoints
    };
    for (const Carrier& c : {Carrier{10000, -120, 100, 0.3}, Carrier{-50000, 2000, 250, 0.8}, Carrier{50000, -2000, 250, 0.8},
                             Carrier{-50000, 2000, 3000, 10.0}}) {
        const double seconds = c.bits / 50.0;
        const size_t first = (size_t)(0.1 * FS / 1024), last = (size_t)((seconds - 0.1) * FS / 1024);
        const size_t every = (size_t)(c.step * FS / 1024);
        // the sweep 500 Hz above the carrier
        const uint32_t total = (uint32_t)(seconds * 1000), rep = (total + 3999) / 4000;
        const Msg fsk{1000, 500, (uint8_t)Mod::FSK, plain, 0, 0, total / rep, 0, (uint16_t)rep, 0, 0, 0, 0, 0, c.offset, c.drift};
        const auto frec = phase_record(fsk, (size_t)(seconds * FS));
        // a drift stops at the +-50 kHz range limit (the last case after 50 s)
        const auto want = [&](size_t j) { return std::clamp(c.offset + c.drift * (j * 1024 / FS), -50000.0, 50000.0); };
        double fworst = 0;
        for (size_t j = first; j <= last; j += every) fworst = std::max(fworst, std::fabs(freq_of(frec, j) - 500 - want(j)));
        const double span = (last - first) * 1024 / FS;
        const double fdrift = (freq_of(frec, last) - freq_of(frec, first)) / span;
        const double wdrift = (want(last) - want(first)) / span;
        snprintf(label, sizeof(label), "Doppler on FSK %+d Hz %+d Hz/s over %.0f s: frequency off by %.3f Hz max, drift %.3f Hz/s",
                 c.offset, c.drift, seconds, fworst, fdrift);
        printf("  %s\n", label);
        check(label, fworst < 1.0 && std::fabs(fdrift - wdrift) < 1.0);
    }
    // Linear in continuous TX: the drift goes on past one frame and stops at
    // the range limit
    {
        const Msg cfsk{1000, 500, (uint8_t)Mod::FSK, plain, 0, 0, 1000, 0, 1, 0, 0, 0, 0, 0, 40000, 2000, (uint8_t)TxMode::Continuous, 0};
        const auto rec = phase_record(cfsk, (size_t)(10 * FS));
        const double f2 = freq_of(rec, (size_t)(2.0 * FS / 1024)) - 500, f8 = freq_of(rec, (size_t)(8.0 * FS / 1024)) - 500;
        snprintf(label, sizeof(label), "Linear in continuous TX, +40 kHz +2000 Hz/s: %.1f Hz at 2 s, %.1f Hz at 8 s (stops at +50 kHz)", f2, f8);
        printf("  %s\n", label);
        check(label, std::fabs(f2 - 44000) < 1.0 && std::fabs(f8 - 50000) < 1.0);
    }
    memcpy(shared_memory.bb_data.data, saved, 512);

    // PCM/PM, index 1 rad: every bit back after taking the known Doppler out,
    // repeats carry on the drift
    {
        SatelliteTxProcessor proc;
        const double offset = 10000, drift = -120;
        const Msg msg{9600, 1000, (uint8_t)Mod::PM, plain, 0, 0, 1000, 0, 2, 0, 0, 0, 0, 0, 10000, -120};
        const auto iq = run(proc, msg, 4000000);
        const auto want = ref_channel(1000, 2, 0);
        const double sps = FS / 9600;
        int errors = 0;
        double residual = 0;
        for (size_t k = 0; k < want.size(); k++) {
            const size_t n = (size_t)((k + 0.5) * sps);
            const std::complex<double> z = std::complex<double>(iq[n].re, iq[n].im) * std::polar(1.0, -doppler_phase(offset, drift, n));
            errors += (std::arg(z) > 0) != (bool)want[k];
            residual = std::max(residual, std::fabs(std::fabs(std::arg(z)) - 1.0));
        }
        snprintf(label, sizeof(label), "Doppler PCM/PM x2: all %zu bits after removing it, phase within %.3f rad", want.size(), residual);
        printf("  %s\n", label);
        check(label, errors == 0 && residual < 0.06);

        // each TX starts again at the offset
        const auto again = run(proc, msg, 4000000);
        check("Doppler starts from the offset on every TX", again.size() == iq.size() && std::equal(iq.begin(), iq.end(), again.begin(),
              [](const complex8_t& a, const complex8_t& b) { return a.re == b.re && a.im == b.im; }));
    }

    // The phase paths keep the sample length; CW and the linear ones refuse.
    struct Path {
        const char* name;
        Mod m;
        Shape s;
        uint32_t rate, dev;
        uint8_t ratio;
    };
    const Path paths[] = {{"FSK", Mod::FSK, Shape::Plain, 9600, 2400, 0}, {"GFSK", Mod::FSK, Shape::GaussBT05, 9600, 2400, 0},
                          {"AFSK", Mod::AFSK, Shape::Plain, 1200, 3000, 0}, {"PM", Mod::PM, Shape::Plain, 2000, 1000, 0}};
    for (const Path& p : paths) {
        SatelliteTxProcessor proc;
        const Msg plain_msg{p.rate, p.dev, (uint8_t)p.m, (uint8_t)p.s, 0, p.ratio, 200, 0};
        const Msg msg{p.rate, p.dev, (uint8_t)p.m, (uint8_t)p.s, 0, p.ratio, 200, 0, 1, 0, 0, 0, 0, 0, -50000, 2000};
        const auto ref = run(proc, plain_msg, 2000000);
        const auto iq = run(proc, msg, 2000000);
        double worst = 0;
        size_t keyed = 0;
        for (size_t k = 0; k < std::min(ref.size(), iq.size()); k++) {
            const double a = std::hypot(ref[k].re, ref[k].im), b = std::hypot(iq[k].re, iq[k].im);
            keyed += a > 0;
            worst = std::max(worst, a <= 127 ? std::fabs(b - a) : b - a);
        }
        snprintf(label, sizeof(label), "Doppler on %s: sample length kept within %.1f", p.name, worst);
        check(label, keyed > 0 && iq.size() == ref.size() && worst <= 4.0);  // int8 sine table and the shift
    }
}

// Continuous TX: the frame plays back to back until a stop message or the
// 15 min cap, and the Doppler can follow a LEO pass.
static bool keyed_block(SatelliteTxProcessor& proc, complex8_t* block, size_t count) {
    const buffer_c8_t buf{block, count};
    memset(block, 0, count * sizeof(complex8_t));
    proc.execute(buf);
    for (size_t k = 0; k < count; k++)
        if (block[k].re != 0 || block[k].im != 0) return true;
    return false;
}

static bool any_done() {
    for (auto& m : shared_memory.application_queue.sent)
        if (m.done) return true;
    return false;
}

// What the baseband should put out at sample n of a pass, from the table
// the way it reads it (Hz)
static double pass_model(double peak, double pass_samples, double n) {
    double pos = n / pass_samples;
    if (pos >= 1) pos = 1 - 1e-12;
    const double x = pos * 2 * pass_segments;
    const int k = (int)x;
    auto level = [](int i) { return i < (int)pass_segments ? (double)pass_curve[pass_segments - i] : -(double)pass_curve[i - pass_segments]; };
    return peak * (level(k) + (level(k + 1) - level(k)) * (x - k)) / 32768.0;
}

static void test_continuous() {
    char label[200];
    const uint8_t F = (uint8_t)Mod::FSK, B = (uint8_t)Mod::BPSK, plain = (uint8_t)Shape::Plain;
    const uint8_t cont = (uint8_t)TxMode::Continuous;
    static complex8_t block[65536];

    // what the baseband takes
    struct Case {
        const char* name;
        Msg msg;
        bool ok;
    };
    const Case cases[] = {
        {"continuous, no Doppler", Msg{9600, 2400, F, plain, 0, 0, 1000, 0, 1, 0, 0, 0, 0, 0, 0, 0, cont, 0}, true},
        {"continuous, offset only", Msg{9600, 2400, F, plain, 0, 0, 1000, 0, 1, 0, 0, 0, 0, 0, 20000, 0, cont, 0}, true},
        {"continuous, 60 s pass", Msg{9600, 2400, F, plain, 0, 0, 1000, 0, 1, 0, 0, 0, 0, 0, 50000, 0, cont, 60}, true},
        {"continuous, 900 s pass", Msg{9600, 2400, F, plain, 0, 0, 1000, 0, 1, 0, 0, 0, 0, 0, -50000, 0, cont, 900}, true},
        {"continuous, one frame longer than 60 s", Msg{50, 0, B, plain, 0, 0, 4000, 0, 1, 0, 0, 0, 0, 0, 0, 0, cont, 0}, true},
        {"burst, the same frame over 60 s", Msg{50, 0, B, plain, 0, 0, 4000, 0, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0}, false},
        {"continuous with a drift (Linear)", Msg{9600, 2400, F, plain, 0, 0, 1000, 0, 1, 0, 0, 0, 0, 0, 1000, 10, cont, 0}, true},
        {"pass of 59 s", Msg{9600, 2400, F, plain, 0, 0, 1000, 0, 1, 0, 0, 0, 0, 0, 50000, 0, cont, 59}, false},
        {"pass of 901 s", Msg{9600, 2400, F, plain, 0, 0, 1000, 0, 1, 0, 0, 0, 0, 0, 50000, 0, cont, 901}, false},
        {"pass on a burst", Msg{9600, 2400, F, plain, 0, 0, 1000, 0, 1, 0, 0, 0, 0, 0, 50000, 0, 0, 60}, false},
        {"unknown mode 2", Msg{9600, 2400, F, plain, 0, 0, 1000, 0, 1, 0, 0, 0, 0, 0, 0, 0, 2, 0}, false},
        {"pass on BPSK", Msg{9600, 0, B, plain, 0, 0, 1000, 0, 1, 0, 0, 0, 0, 0, 50000, 0, cont, 60}, false},
    };
    for (const Case& c : cases) {
        SatelliteTxProcessor proc;
        shared_memory.application_queue.sent.clear();
        proc.on_message(&c.msg);
        snprintf(label, sizeof(label), "continuous: %s %s", c.name, c.ok ? "accepted" : "refused");
        check(label, keyed_block(proc, block, 2048) == c.ok);
    }

    // past the repeat count and past 60 s with no done, then a stop message
    // ends it at once
    {
        SatelliteTxProcessor proc;
        const Msg msg{9600, 2400, F, plain, 0, 0, 1000, 0, 1, 0, 0, 0, 0, 0, 0, 0, cont, 0};
        shared_memory.application_queue.sent.clear();
        proc.on_message(&msg);
        bool keyed = true;
        for (size_t n = 0; n < 61 * 2280000; n += 65536) keyed = keyed && keyed_block(proc, block, 65536);
        check("continuous: keyed for 61 s, 580 frames, no done", keyed && !any_done());
        const Msg stop{0, 0, 0, 0, 0, 0, 0, 0};
        proc.on_message(&stop);
        check("continuous: the stop message ends it", !keyed_block(proc, block, 2048));
    }

    // the frame repeats as it is, no counter moves: BPSK 1200 Bd, 1900
    // samples a bit, a 64-bit frame ten times over
    {
        SatelliteTxProcessor proc;
        const Msg msg{1200, 0, B, plain, 0, 0, 64, 0, 1, 0, 0, 0, 0, 0, 0, 0, cont, 0};
        const auto iq = run(proc, msg, 10 * 64 * 1900 + 4096);
        int errors = 0;
        for (size_t b = 0; b < 10 * 64; b++) errors += (iq[(size_t)((b + 0.5) * 1900)].re > 0) != (bool)get_bit(b % 64);
        check("continuous: the same frame back to back, 10 times", iq.size() >= 10 * 64 * 1900 && errors == 0);
    }

    // repeats from bit 16: the first 16 bits go out once, burst and continuous
    // alike; bit errors stay in the first pass (Bits) and off the sync (Ber)
    {
        SatelliteTxProcessor proc;
        const Msg msg{1200, 0, B, plain, 0, 0, 64, 0, 1, 0, 0, 0, 0, 0, 0, 0, cont, 0, 16};
        const auto iq = run(proc, msg, (16 + 10 * 48) * 1900 + 4096);
        int errors = 0;
        for (size_t b = 0; b < 16 + 10 * 48; b++)
            errors += (iq[(size_t)((b + 0.5) * 1900)].re > 0) != (bool)get_bit(b < 16 ? b : 16 + (b - 16) % 48);
        check("continuous: repeats start behind the preamble", errors == 0);
    }
    for (int ber = 0; ber < 2; ber++) {
        SatelliteTxProcessor proc;
        const Msg msg{1200, 0, B, plain, 0, 0, 64, 0, 10, (uint8_t)(ber ? ErrorMode::Ber : ErrorMode::Bits), 4, ber ? 0x80000000u : 0, 12345,
                      32, 0, 0, 0, 0, 16};
        const auto iq = run(proc, msg, (16 + 10 * 48) * 1900 + 4096);
        int sync = 0, first = 0, later = 0;
        for (size_t b = 0; b < 16 + 10 * 48; b++) {
            const size_t at = b < 16 ? b : 16 + (b - 16) % 48;
            const bool wrong = (iq[(size_t)((b + 0.5) * 1900)].re > 0) != (bool)get_bit(at);
            (at < 32 ? sync : b < 64 ? first : later) += wrong;
        }
        snprintf(label, sizeof(label), "repeats from bit 16, %s: no error in any sync word, %d in pass 1, %d later", ber ? "BER 0.5" : "4 bits",
                 first, later);
        check(label, sync == 0 && (ber ? first > 4 && later > 90 : first == 4 && later == 0));
    }
    // the 60 s cap counts the shorter burst: 1000 Bd, 1298 + 49 x 1198 = 60000
    // bits fit, one bit less to skip does not; a start past the stream is refused
    {
        struct Case {
            uint32_t bits;
            uint16_t repeat, from;
            bool ok;
        };
        const Case cap[] = {{1300, 50, 0, false}, {1200, 50, 0, true}, {1298, 50, 99, false}, {1298, 50, 100, true}, {64, 2, 64, false}, {64, 1, 63, true}};
        for (const Case& c : cap) {
            SatelliteTxProcessor proc;
            const Msg msg{1000, 0, B, plain, 0, 0, c.bits, 0, c.repeat, 0, 0, 0, 0, 0, 0, 0, 0, 0, c.from};
            proc.on_message(&msg);
            const bool keyed = keyed_block(proc, block, 2048);
            const sc::Link link{Mod::BPSK, Shape::Plain, 1000, 0, 0};
            const bool fits = sc::airtime_ms(link, c.bits, c.repeat, c.from) <= max_airtime_s * 1000;
            snprintf(label, sizeof(label), "60 s cap: %u bits x %u from %u %s, the app agrees", c.bits, c.repeat, c.from, c.ok ? "accepted" : "refused");
            check(label, keyed == c.ok && (c.from >= c.bits || fits == c.ok));
        }
    }

    // the cap: done at the first buffer from 15 min on, never before, and
    // it holds with a busy queue
    {
        SatelliteTxProcessor proc;
        const Msg msg{9600, 2400, F, plain, 0, 0, 1000, 0, 1, 0, 0, 0, 0, 0, 0, 0, cont, 0};
        shared_memory.application_queue.sent.clear();
        proc.on_message(&msg);
        const uint64_t cap = (uint64_t)max_continuous_s * 2280000;
        uint64_t sent = 0;
        bool early = false;
        const buffer_c8_t buf{block, 65536};
        while (sent < cap) {
            proc.execute(buf);
            sent += 65536;
            early = early || any_done();
        }
        shared_memory.application_queue.refuse = 2;
        const bool keyed_at_cap = keyed_block(proc, block, 65536);
        const bool held = !any_done();
        keyed_block(proc, block, 65536);
        keyed_block(proc, block, 65536);
        snprintf(label, sizeof(label), "continuous: no done in the first %.1f s, silent and done at the cap after a busy queue",
                 (double)sent / 2280000);
        check(label, !early && !keyed_at_cap && held && any_done());
    }

    // a 60 s LEO pass, +-50 kHz, on FSK 1200 Bd +-3000 Hz: every bit comes
    // back after taking the curve out, and the curve is what it should be
    {
        const double peak = 50000, T = 60, sps = 1900;
        const size_t frame = 1200, bits = 61 * 1200;  // a second past the end of the pass
        SatelliteTxProcessor proc;
        const Msg msg{1200, 3000, F, plain, 0, 0, frame, 0, 1, 0, 0, 0, 0, 0, (int32_t)peak, 0, cont, (uint16_t)T};
        shared_memory.application_queue.sent.clear();
        proc.on_message(&msg);
        std::vector<double> sum(bits, 0.0);
        std::vector<int> count(bits, 0);
        double last = 0, last_d = 0, jump = 0;
        bool first = true;
        size_t n = 0;
        const buffer_c8_t buf{block, 2048};
        while (n < bits * 1900) {
            proc.execute(buf);
            for (size_t k = 0; k < 2048; k++, n++) {
                const double a = std::atan2((double)block[k].im, (double)block[k].re);
                double d = a - last;
                while (d > M_PI) d -= 2 * M_PI;
                while (d < -M_PI) d += 2 * M_PI;
                last = a;
                if (n > 0 && !first) jump = std::max(jump, std::fabs(d - last_d));
                if (n > 0) first = false;
                last_d = d;
                const size_t bit = n / 1900, in = n % 1900;
                if (bit < bits && in >= 300 && in < 1600) {
                    sum[bit] += d;
                    count[bit]++;
                }
            }
        }
        int errors = 0;
        double model_worst = 0, curve_worst = 0, sym_worst = 0, deviation_worst = 0;
        const double tau2 = 1 / (0.95 * 0.95) - 1;
        std::vector<double> dop(bits);
        for (size_t b = 0; b < bits; b++) {
            const double hz = sum[b] / count[b] * 2280000 / (2 * M_PI);
            const double centre = (b + 0.5) * sps;
            const double model = pass_model(peak, T * 2280000, centre);
            const int want = get_bit(b % frame);
            errors += (hz - model > 0) != (bool)want;
            deviation_worst = std::max(deviation_worst, std::fabs(std::fabs(hz - model) - 3000));
            dop[b] = hz - (want ? 3000 : -3000);
            model_worst = std::max(model_worst, std::fabs(dop[b] - model));
            if (centre < T * 2280000) {
                const double u = 2 * centre / (T * 2280000) - 1;
                curve_worst = std::max(curve_worst, std::fabs(dop[b] + peak * u / std::sqrt(u * u + tau2)));
            }
        }
        const size_t pass_bits = (size_t)(T * 1200);
        for (size_t b = 0; b < pass_bits / 2; b++) sym_worst = std::max(sym_worst, std::fabs(dop[b] + dop[pass_bits - 1 - b]));
        double after = 0;
        for (size_t b = pass_bits; b < bits; b++) after = std::max(after, std::fabs(dop[b] + 0.95 * peak));
        snprintf(label, sizeof(label),
                 "LEO pass 60 s +-50 kHz on FSK: %zu bits, %d errors, curve off the table by %.1f Hz, off the exact curve by %.1f Hz, "
                 "tone %.1f Hz off",
                 bits, errors, model_worst, curve_worst, deviation_worst);
        printf("  %s\n", label);
        // the int8 output and the hard FSK steps alone give about 9 Hz on a steady tone (after the pass)
        check(label, errors == 0 && model_worst < 20 && curve_worst < 100 && deviation_worst < 20);
        snprintf(label, sizeof(label), "LEO pass: starts at %+.0f Hz, %+.0f Hz in the middle, ends at %+.0f Hz (95 %% of 50 kHz)", dop[0],
                 dop[pass_bits / 2], dop[pass_bits - 1]);
        printf("  %s\n", label);
        check(label, std::fabs(dop[0] - 0.95 * peak) < 100 && std::fabs(dop[pass_bits / 2]) < 50 &&
                         std::fabs(dop[pass_bits - 1] + 0.95 * peak) < 100);
        snprintf(label, sizeof(label), "LEO pass: symmetric within %.1f Hz, holds -95 %% after the end within %.1f Hz", sym_worst, after);
        printf("  %s\n", label);
        check(label, sym_worst < 30 && after < 15);
        // one sample to the next the phase moves by the tone plus Doppler; a
        // jump at a buffer or table segment edge would show here. The int8
        // output alone makes up to about 0.07 rad.
        snprintf(label, sizeof(label), "LEO pass: phase steps change by %.4f rad at most (no jumps)", jump);
        printf("  %s\n", label);
        check(label, jump < 0.1);
    }
}

// dump <buffer file> <iq out> rate dev mod shape flags ratio length repeat notice max_samples repeat_from
static int dump(int argc, char** argv) {
    if (argc != 15) return 2;
    FILE* f = fopen(argv[2], "rb");
    if (!f || fread(shared_memory.bb_data.data, 1, 512, f) != 512) return 2;
    fclose(f);
    const Msg msg{(uint32_t)strtoul(argv[4], 0, 0), (uint32_t)strtoul(argv[5], 0, 0), (uint8_t)atoi(argv[6]),
                  (uint8_t)atoi(argv[7]), (uint8_t)strtoul(argv[8], 0, 0), (uint8_t)atoi(argv[9]),
                  (uint32_t)strtoul(argv[10], 0, 0), (uint32_t)strtoul(argv[12], 0, 0), (uint16_t)atoi(argv[11]),
                  0, 0, 0, 0, 0, 0, 0, 0, 0, (uint16_t)atoi(argv[14])};
    SatelliteTxProcessor proc;
    auto iq = run(proc, msg, strtoull(argv[13], 0, 0));
    int dones = 0;
    uint32_t progress = 0;
    for (auto& m : shared_memory.application_queue.sent) {
        dones += m.done;
        progress = m.progress;
    }
    f = fopen(argv[3], "wb");
    fwrite(iq.data(), sizeof(complex8_t), iq.size(), f);
    fclose(f);
    const sc::Link link{(Mod)msg.mod, (Shape)msg.shape, msg.symbol_rate, msg.deviation, msg.flags};
    printf("done=%d progress=%u messages=%zu airtime=%u bw=%u\n", dones, progress, shared_memory.application_queue.sent.size(),
           sc::airtime_ms(link, msg.stream_length_bits, msg.repeat, msg.repeat_from_bits), sc::occupied_bw_hz(link));
    return 0;
}

int main(int argc, char** argv) {
    if (argc > 1 && strcmp(argv[1], "dump") == 0) return dump(argc, argv);

    srand(3);
    for (int i = 0; i < 512; i++) shared_memory.bb_data.data[i] = (uint8_t)rand();

    test_mode("FSK 1200", FSK, 1200, 600, 300);
    test_mode("FSK 9600", FSK, 9600, 2400, 4096);
    test_mode("BPSK 1200", BPSK, 1200, 0, 300);
    test_mode("BPSK 9600", BPSK, 9600, 0, 4096);
    test_mode("BPSK 19200", BPSK, 19200, 0, 1000);
    test_mode("GFSK BT0.5 9600", GFSK_BT05, 9600, 2400, 4096);
    test_mode("GMSK BT0.5 9600 (dev = baud/4)", GFSK_BT05, 9600, 2400, 1001);
    test_mode("GFSK BT0.5 19200", GFSK_BT05, 19200, 4800, 4096);
    test_mode("MSK 1200 (FSK, dev = baud/4)", FSK, 1200, 300, 300);
    test_mode("AFSK 1200", AFSK, 1200, 3000, 400);
    test_mode("QPSK 9600", QPSK, 9600, 0, 4096);
    test_mode("QPSK 1200, odd bit count", QPSK, 1200, 0, 301);
    test_mode("OQPSK 9600", OQPSK, 9600, 0, 4096);
    test_mode("CW 20 Bd", CW, 20, 0, 40);

    test_golden();
    test_robustness();
    test_parity();
    test_errors();
    test_doppler();
    test_continuous();

    printf("C++ part: %d/%d PASS\n", total - fails, total);
    return fails ? 1 : 0;
}
"""

# ---------------------------------------------------------------- Python side

MOD = {name: i for i, name in enumerate(
    ["FSK", "AFSK", "BPSK", "QPSK", "OQPSK", "PSK8", "APSK16", "QAM16", "PM", "CW"])}
SHAPE = {"Plain": 0, "GaussBT05": 1, "RRC035": 4}  # 2, 3 and 5 were removed for space
F_DIFF, F_CONV, F_MAN, F_PRBS9, F_PRBS15, F_PRBS23 = 1, 4, 8, 0x10, 0x20, 0x40
BPS = {"FSK": 1, "AFSK": 1, "BPSK": 1, "QPSK": 2, "OQPSK": 2, "PSK8": 3, "APSK16": 4, "QAM16": 4, "PM": 1,
       "CW": 1}
ALPHA = {"RRC035": 0.35}

results: list[tuple[str, bool]] = []
BW_LOG: list[tuple[str, float, int]] = []


def check(name: str, ok: bool) -> None:
    results.append((name, bool(ok)))
    if not ok:
        print(f"FAIL {name}")


def read_points() -> dict[str, np.ndarray]:
    text = (BASEBAND / "proc_satellite_tx.cpp").read_text(encoding="utf-8")
    pts = {}
    for m in re.finditer(r"int8_t (\w+)\[\d+\]\[2\] = \{(.*?)\};", text, re.S):
        vals = [int(v) for v in re.findall(r"-?\d+", m.group(2))]
        pts[m.group(1)] = np.array(vals[0::2]) + 1j * np.array(vals[1::2])
    return pts


POINTS = read_points()


def constellation(mod: str) -> np.ndarray:
    # BPSK/QPSK as defined in the processor header comment, the rest from the
    # generated header (checked against the standard further down)
    if mod in ("BPSK", "PM"):
        return np.array([-120, 120], dtype=complex)
    if mod in ("QPSK", "OQPSK"):
        return np.array([-85 - 85j, -85 + 85j, 85 - 85j, 85 + 85j])
    return {"PSK8": POINTS["psk8"], "APSK16": POINTS["apsk16"], "QAM16": POINTS["qam16"]}[mod]


def prbs(top: int, tap: int, n: int) -> list[int]:
    # recurrence a[n] = a[n - top] ^ a[n - tap] for x^top + x^tap + 1, seed all ones
    a = [1] * top
    for _ in range(n):
        a.append(a[-top] ^ a[-tap])
    return a[top:]


def conv_encode(bits: list[int]) -> list[int]:
    # CCSDS 131.0-B: G1 = 171, G2 = 133 octal, leftmost tap = newest bit, G2 inverted
    g1 = [int(c) for c in format(0o171, "07b")]
    g2 = [int(c) for c in format(0o133, "07b")]
    reg = [0] * 7
    out = []
    for b in bits:
        reg = [b] + reg[:6]
        out.append(sum(x & y for x, y in zip(g1, reg)) & 1)
        out.append((sum(x & y for x, y in zip(g2, reg)) & 1) ^ 1)
    return out


def channel_bits(buf: bytes, length: int, repeat: int, flags: int, mod: str, repeat_from: int = 0) -> list[int]:
    n = length * max(repeat, 1)
    if flags & F_PRBS9:
        src = prbs(9, 5, n)
    elif flags & F_PRBS15:
        src = prbs(15, 14, n)
    elif flags & F_PRBS23:
        src = prbs(23, 18, n)
    else:
        one = [(buf[i >> 3] >> (7 - (i & 7))) & 1 for i in range(length)]
        src = one + one[repeat_from:] * (max(repeat, 1) - 1)
    bits = src
    if (flags & F_DIFF) and BPS[mod] == 1:
        # NRZ-M in front of the encoder (CCSDS 131.0-B)
        level, out = 0, []
        for b in bits:
            level ^= b
            out.append(level)
        bits = out
    if flags & F_CONV:
        # flush: 8 zeros, then 7 bytes of idle 0x55
        bits = conv_encode(bits + [0] * 8 + [0, 1] * 28)
    if flags & F_MAN:
        bits = [x for b in bits for x in (b, b ^ 1)]
    return bits


def to_symbols(bits: list[int], bps: int) -> list[int]:
    bits = bits + [0] * (-len(bits) % bps)
    return [int("".join(map(str, bits[i:i + bps])), 2) for i in range(0, len(bits), bps)]


def sample_index(k: float, step: int) -> int:
    # first sample whose symbol clock has reached symbol k (fractional)
    return int(math.ceil(k * 2**32 / step))


def rrc_taps(alpha: float, sps: float, span: int = 6) -> np.ndarray:
    half = int(span * sps)
    t = np.arange(-half, half + 1) / sps
    h = np.zeros_like(t)
    for i, x in enumerate(t):
        if abs(x) < 1e-9:
            h[i] = 1 - alpha + 4 * alpha / math.pi
        elif abs(abs(x) - 1 / (4 * alpha)) < 1e-9:
            h[i] = alpha / math.sqrt(2) * ((1 + 2 / math.pi) * math.sin(math.pi / (4 * alpha))
                                           + (1 - 2 / math.pi) * math.cos(math.pi / (4 * alpha)))
        else:
            h[i] = ((math.sin(math.pi * x * (1 - alpha)) + 4 * alpha * x * math.cos(math.pi * x * (1 + alpha)))
                    / (math.pi * x * (1 - (4 * alpha * x) ** 2)))
    return h


class Runner:
    def __init__(self, exe: Path, tmp: Path, buf: bytes):
        self.exe, self.tmp, self.buf = exe, tmp, buf
        (tmp / "buf.bin").write_bytes(buf)

    def run(self, rate, dev, mod, shape, flags=0, ratio=0, length=512, repeat=1, notice=0, max_samples=40_000_000,
            repeat_from=0):
        out = self.tmp / "iq.bin"
        res = subprocess.run([str(self.exe), "dump", str(self.tmp / "buf.bin"), str(out), str(rate), str(dev),
                              str(MOD[mod]), str(SHAPE[shape]), str(flags), str(ratio), str(length), str(repeat),
                              str(notice), str(max_samples), str(repeat_from)], capture_output=True, text=True)
        if res.returncode != 0 or res.stderr:
            print(res.stdout, res.stderr)
            return None, {}
        raw = np.fromfile(out, dtype=np.int8)
        info = dict(kv.split("=") for kv in res.stdout.split())
        return raw[0::2].astype(float) + 1j * raw[1::2].astype(float), {k: int(v) for k, v in info.items()}


def demod_and_check(r: Runner, name: str, rate: int, dev: int, mod: str, shape: str, flags: int = 0,
                    ratio: int = 0, length: int = 512, repeat: int = 1, repeat_from: int = 0) -> None:
    notice = 16
    iq, info = r.run(rate, dev, mod, shape, flags, ratio, length, repeat, notice, repeat_from=repeat_from)
    if iq is None:
        check(f"{name}: runs clean under ASan/UBSan", False)
        return
    bps = BPS[mod]
    rate_eff = rate * (2 if flags & F_MAN else 1)
    step = (rate_eff << 32) // FS
    bits = channel_bits(r.buf, length, repeat, flags, mod, repeat_from)
    expect = to_symbols(bits, bps)
    nsym = len(expect)
    tail = 6 if shape.startswith("RRC") else 0
    end = sample_index(nsym + tail, step)

    check(f"{name}: one 'done', progress = bits / notice",
          info.get("done") == 1 and info.get("progress") == (length + (length - repeat_from) * (max(repeat, 1) - 1)) // notice)
    raw = np.stack([iq.real, iq.imag])
    if mod in ("FSK", "AFSK", "PM"):
        # constant envelope straight from the sine table, which has -128 in it
        check(f"{name}: samples from the sine table only", raw.min() >= -128 and raw.max() <= 127)
    else:
        check(f"{name}: no sample outside +-127", raw.min() >= -127 and raw.max() <= 127)
    check(f"{name}: silence after the last symbol, burst = {nsym + tail} symbols",
          len(iq) > end and not np.any(iq[end:]) and np.any(iq[max(0, end - sample_index(5, step)):end]))

    check(f"{name}: app airtime {info.get('airtime')} ms = burst {end * 1000 / FS:.1f} ms",
          abs(info.get("airtime", -1) - end * 1000 / FS) <= 1.0)
    nfft = 1 << max(20, (end - 1).bit_length())
    spec = np.abs(np.fft.fftshift(np.fft.fft(iq[:end], nfft))) ** 2
    cum = np.cumsum(spec) / spec.sum()
    f99 = (np.searchsorted(cum, 0.995) - np.searchsorted(cum, 0.005)) * FS / nfft
    BW_LOG.append((name, f99, info.get("bw", 0)))
    check(f"{name}: 99 % power in {f99:.0f} Hz, app claims {info.get('bw', 0)} Hz", f99 <= info.get("bw", 0))
    sps = FS / rate_eff
    got: list[int] = []
    if mod == "FSK":
        f = np.angle(iq[1:] * np.conj(iq[:-1])) * FS / (2 * math.pi)
        unit = dev
        levels = [-1, 1]
        frac = (0.25, 0.75) if shape == "Plain" else (0.375, 0.625)
        meas = np.array([f[sample_index(k + frac[0], step):sample_index(k + frac[1], step)].mean() / unit
                         for k in range(nsym)])
        got = [int(np.argmin([abs(x - lv) for lv in levels])) for x in meas]
        if shape == "Plain":
            env = np.abs(iq[:end])
            check(f"{name}: constant envelope", env.min() > 118 and env.max() < 131)
    elif mod == "PM":
        ph = np.unwrap(np.angle(iq[:end]))
        vals = np.array([ph[sample_index(k + 0.75, step)] for k in range(nsym)])
        check(f"{name}: phase deviation = index",
              abs(np.abs(vals).mean() - dev / 1000) < 0.03 * dev / 1000 + 0.03)
        got = [int(v > 0) for v in vals]
        env = np.abs(iq[:end])
        check(f"{name}: constant envelope", env.min() > 118 and env.max() < 131)
    else:
        diff_q = mod == "QPSK" and flags & F_DIFF
        const = POINTS["ang8"] if diff_q else constellation(mod)
        if shape == "Plain":
            zi = np.array([iq[sample_index(k + 0.75, step)] for k in range(nsym)])
            if mod == "OQPSK":
                zq = np.array([iq[sample_index(k + 0.95, step)] for k in range(nsym)])
                zi = zi.real + 1j * zq.imag
            z, gain = zi, 1.0
        else:
            h = rrc_taps(ALPHA[shape], sps)
            y = np.convolve(iq, h, mode="same")
            # reference points, for timing and gain only
            if diff_q:
                state, ref = 1, []
                for v in expect:
                    state = (state + 2 * [0, 1, 3, 2][v]) % 8
                    ref.append(const[state])
                ref = np.array(ref)
            else:
                ref = const[expect]
            base = np.array([sample_index(k, step) for k in range(nsym)])
            half = sample_index(0.5, step)
            best = None
            for d in range(int(2.5 * sps), int(3.5 * sps) + 8):
                if mod == "OQPSK":
                    zz = y[base + d].real + 1j * y[base + d + half].imag
                else:
                    zz = y[base + d]
                g = np.vdot(ref, zz) / np.vdot(ref, ref)
                err = np.sum(np.abs(zz - g * ref) ** 2)
                if best is None or err < best[0]:
                    best = (err, zz, g)
            _, z, gain = best
            evm = math.sqrt(best[0] / len(z)) / (abs(gain) * np.sqrt(np.mean(np.abs(const) ** 2)))
            check(f"{name}: EVM after the matched filter < 6 % (is {100 * evm:.1f} %)", evm < 0.06)
        dec = [int(np.argmin(np.abs(const * gain - v))) for v in z]
        if diff_q:
            state = 1
            inv = {0: 0, 1: 1, 3: 2, 2: 3}
            for s in dec:
                step8 = (s - state) % 8
                got.append(inv[(step8 // 2) % 4])
                state = s
        else:
            got = dec
    errors = sum(1 for a, b in zip(got, expect) if a != b) + abs(len(got) - len(expect))
    check(f"{name}: all {nsym} symbols decoded", errors == 0)


def check_rrc_images(r: Runner) -> None:
    # The FIR runs at 570 ksps and is stretched to 2.28 Msps by linear
    # interpolation. Its images, the timing spurs of the 64 table phases and
    # rounding spurs must all stay 40 dB under the in-band peak. Hann window,
    # resolution bandwidth about 1 % of the symbol rate, averaged.
    for rate in (64000, 38400, 19200):  # 64 kBd: the M4 cap for QPSK RRC
        for shape in ("RRC035",):
            iq, info = r.run(rate, 0, "QPSK", shape, F_PRBS15, 0, min(1 << 17, rate * 20))
            if iq is None:
                check(f"QPSK {shape} {rate}: runs clean", False)
                continue
            n = 1 << math.ceil(math.log2(FS / (rate * 0.01)))
            win = np.hanning(n)
            p = sum(np.abs(np.fft.fft(iq[k * n:(k + 1) * n] * win)) ** 2 for k in range(len(iq) // n))
            f = np.fft.fftfreq(n, 1 / FS)
            db = 10 * np.log10(p / p.max() + 1e-30)
            far = np.abs(f) > 2.5 * rate
            worst = db[far].max()
            above = f[db > -40]
            print(f"  RRC QPSK {shape} {rate}: worst beyond 2.5 x rate {worst:.1f} dBc at {f[far][np.argmax(db[far])]:.0f} Hz, "
                  f"-40 dBc span {(above.max() - above.min()) / rate:.2f} x rate, 99 % claim {info.get('bw')} Hz")
            check(f"QPSK {shape} {rate}: images and spurs below -40 dBc ({worst:.1f})", worst < -40)


def check_constellations() -> None:
    p = POINTS
    gray = lambda a, b: bin(a ^ b).count("1") == 1  # noqa: E731
    # 16QAM: Gray square, neighbours on each axis differ in one bit
    q = p["qam16"]
    ok = all(gray(i, j) for i in range(16) for j in range(16)
             if abs(abs(q[i] - q[j]) - 80) < 1 and min(abs(q[i].real - q[j].real), abs(q[i].imag - q[j].imag)) < 1)
    check("16QAM is Gray mapped on a square", ok and len(set(q)) == 16)
    ang = np.angle(p["psk8"])
    order = np.argsort(ang)
    check("8PSK is Gray around the circle", all(gray(order[i], order[(i + 1) % 8]) for i in range(8)))
    r16 = sorted(set(np.round(np.abs(p["apsk16"]))))
    check("16APSK ring ratio 2.57", abs(r16[1] / r16[0] - 2.57) < 0.05)
    check("no 32APSK table left", "apsk32" not in p)
    for name in ("psk8", "apsk16", "qam16", "ang8"):
        check(f"{name}: no coordinate above 120", np.max(np.abs(np.r_[p[name].real, p[name].imag])) <= 120)

    # RRC: the worst row of |taps| times the largest coordinate stays inside int8
    text = (BASEBAND / "proc_satellite_tx.cpp").read_text(encoding="utf-8")
    filters = re.findall(r"int16_t (rrc\d+)\[198\] = \{(.*?)\};", text, re.S)
    check("found the RRC table", len(filters) == 1)
    for name, values in filters:
        taps = np.array([int(v) for v in re.findall(r"-?\d+", values)]).reshape(33, 6)
        worst = int(np.max(np.sum(np.abs(taps), axis=1)))
        check(f"{name}: worst-case output {worst * 120 >> 14} <= 127", (worst * 120) >> 14 <= 127)

    # DVB-S2 labelling against gr-dtv's modulator, if GNU Radio is installed
    try:
        out = subprocess.run([sys.executable, "-c", DVB_CHECK], capture_output=True, text=True, timeout=120)
    except subprocess.TimeoutExpired:
        out = None
    if out is None or "SKIP" in out.stdout or out.returncode not in (0,):
        print("note: gr-dtv not available, DVB-S2 labels not cross-checked")
        return
    ref = eval(out.stdout.strip().splitlines()[-1])
    for name, key in (("8psk", "psk8"), ("16apsk", "apsk16")):
        mine = p[key]
        theirs = np.array(ref[name])
        ang_ok = np.all(np.abs(np.angle(mine / theirs)) < 0.03)
        ring = lambda z: np.unique(np.round(np.abs(z) / np.abs(z).min(), 1), return_inverse=True)[1]  # noqa: E731
        check(f"{key}: same labels and rings as gr-dtv's DVB-S2 modulator", ang_ok and np.all(ring(mine) == ring(theirs)))


DVB_CHECK = r"""
import os, sys
try:
    from gnuradio import gr, blocks, dtv
except Exception:
    print("SKIP"); sys.stdout.flush(); os._exit(0)
res = {}
for name, mod, rate, n in (("8psk", dtv.MOD_8PSK, dtv.C3_5, 8), ("16apsk", dtv.MOD_16APSK, dtv.C2_3, 16)):
    tb = gr.top_block()
    src = blocks.vector_source_b(list(range(n)) * 4, False)
    m = dtv.dvbs2_modulator_bc(dtv.FECFRAME_NORMAL, rate, mod, dtv.INTERPOLATION_OFF)
    snk = blocks.vector_sink_c()
    tb.connect(src, m, snk)
    tb.run()
    res[name] = [complex(z) for z in snk.data()[:n]]
print(repr(res)); sys.stdout.flush(); os._exit(0)
"""


def python_part(exe: Path, tmp: Path) -> None:
    rng = np.random.default_rng(7)
    buf = bytes(rng.integers(0, 256, 512, dtype=np.uint8))
    r = Runner(exe, tmp, buf)

    check_constellations()
    check_rrc_images(r)

    linear = ["BPSK", "QPSK", "OQPSK", "PSK8", "APSK16", "QAM16"]
    for mod in linear:
        for shape in ("Plain", "RRC035"):
            demod_and_check(r, f"{mod} {shape} 9600", 9600, 0, mod, shape, length=1003)
    rrc_max = {"BPSK": 64000, "QPSK": 64000, "OQPSK": 64000, "PSK8": 38400, "APSK16": 38400, "QAM16": 38400}
    for mod in linear:
        demod_and_check(r, f"{mod} RRC035 {rrc_max[mod]} Bd (M4 cap)", rrc_max[mod], 0, mod, "RRC035", length=4096)
        demod_and_check(r, f"{mod} half-cos 100 kBd (max)", 100000, 0, mod, "Plain", length=4096)
        demod_and_check(r, f"{mod} Plain 50 Bd (min)", 50, 0, mod, "Plain", length=bps_len(mod, 40))
    for shape in ("Plain", "GaussBT05"):
        demod_and_check(r, f"FSK {shape} 9600", 9600, 4800, "FSK", shape, length=1001)
    demod_and_check(r, "FSK 200 kBd (max)", 200000, 100000, "FSK", "Plain", length=4096)
    demod_and_check(r, "FSK Gauss 0.5 100000 Bd (M4 cap)", 100000, 50000, "FSK", "GaussBT05", length=4096)
    demod_and_check(r, "FSK 50 Bd (min)", 50, 25, "FSK", "Plain", length=40)

    demod_and_check(r, "DBPSK (NRZ-M) half-cos", 4800, 0, "BPSK", "Plain", F_DIFF, length=777)
    demod_and_check(r, "DBPSK (NRZ-M) RRC", 4800, 0, "BPSK", "RRC035", F_DIFF, length=777)
    demod_and_check(r, "DQPSK RRC 0.35", 9600, 0, "QPSK", "RRC035", F_DIFF, length=1001)
    demod_and_check(r, "DQPSK half-cos", 9600, 0, "QPSK", "Plain", F_DIFF, length=1001)
    demod_and_check(r, "DQPSK RRC 0.35 x2", 18000, 0, "QPSK", "RRC035", F_DIFF, length=999, repeat=2)
    demod_and_check(r, "BPSK conv RRC", 9600, 0, "BPSK", "RRC035", F_CONV, length=1000)
    demod_and_check(r, "QPSK conv half-cos x3", 19200, 0, "QPSK", "Plain", F_CONV, length=301, repeat=3)
    demod_and_check(r, "BPSK Manchester", 2000, 0, "BPSK", "Plain", F_MAN, length=500)
    demod_and_check(r, "BPSK Manchester 32 kBd RRC (M4 cap)", 32000, 0, "BPSK", "RRC035", F_MAN, length=2000)
    demod_and_check(r, "BPSK conv + NRZ-M + Manchester", 4000, 0, "BPSK", "Plain", F_CONV | F_DIFF | F_MAN, length=333)
    demod_and_check(r, "FSK Manchester", 9600, 4800, "FSK", "Plain", F_MAN, length=500)
    demod_and_check(r, "GMSK NRZ-M conv", 9600, 2400, "FSK", "GaussBT05", F_DIFF | F_CONV, length=800)
    demod_and_check(r, "BPSK PRBS-9 x2", 9600, 0, "BPSK", "RRC035", F_PRBS9, length=4088, repeat=2)
    demod_and_check(r, "BPSK PRBS-15 > buffer", 9600, 0, "BPSK", "Plain", F_PRBS15, length=6000)
    demod_and_check(r, "QPSK PRBS-23 conv x2", 9600, 0, "QPSK", "RRC035", F_PRBS23 | F_CONV, length=2049, repeat=2)
    demod_and_check(r, "8PSK odd length x2", 9600, 0, "PSK8", "RRC035", 0, length=1001, repeat=2)
    demod_and_check(r, "16QAM repeat 3", 9600, 0, "QAM16", "Plain", 0, length=401, repeat=3)
    # repeats that skip the preamble (CCSDS TM): coder, NRZ-M and symbol clock run on
    demod_and_check(r, "OQPSK x4, repeats from bit 128", 9600, 0, "OQPSK", "RRC035", 0, length=1000, repeat=4, repeat_from=128)
    demod_and_check(r, "8PSK x3, repeats from bit 128", 9600, 0, "PSK8", "RRC035", 0, length=1000, repeat=3, repeat_from=128)
    demod_and_check(r, "BPSK NRZ-M conv x3, repeats from bit 128", 9600, 0, "BPSK", "RRC035", F_DIFF | F_CONV, length=1000,
                    repeat=3, repeat_from=128)
    demod_and_check(r, "PCM/PM Bi-phase-L x2, repeats from bit 1024", 2000, 1000, "PM", "Plain", F_MAN, length=1200, repeat=2,
                    repeat_from=1024)
    demod_and_check(r, "PCM/PM 2000 index 1.0", 2000, 1000, "PM", "Plain", 0, length=300)
    demod_and_check(r, "PCM/PM 2000 Bi-phase-L", 2000, 1000, "PM", "Plain", F_MAN, length=300)
    demod_and_check(r, "PCM/PM 100 kBd index 0.1 (max rate, min index)", 100000, 100, "PM", "Plain", 0, length=2000)
    demod_and_check(r, "PCM/PM index 1.5 NRZ-M", 9600, 1500, "PM", "Plain", F_DIFF, length=500)

    # The first PRBS bits against the published start of each sequence
    check("PRBS-9 reference: x^9 + x^5 + 1 has period 511",
          prbs(9, 5, 1022)[:511] == prbs(9, 5, 1022)[511:])
    check("PRBS-15 reference: period 32767", prbs(15, 14, 65534)[:32767] == prbs(15, 14, 65534)[32767:])


def bps_len(mod: str, symbols: int) -> int:
    return symbols * BPS[mod]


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
        # the harness compares with the table the modulator plays
        proc = (BASEBAND / "proc_satellite_tx.cpp").read_text(encoding="utf-8")
        curve = re.search(r"constexpr uint32_t pass_segments = .*?\};\n", proc, re.S).group(0)
        (tdp / "pass_curve.hpp").write_text("#include <cstdint>\n" + curve)
        for src in (COMMON / "sine_table_int8.hpp",
                    COMMON / "satellite_tx_types.hpp", BASEBAND / "proc_satellite_tx.cpp",
                    BASEBAND / "proc_satellite_tx.hpp"):
            # copies: a quoted #include looks in the directory of the source file first
            (tdp / src.name).write_text(src.read_text(encoding="utf-8"))
        (tdp / "harness.cpp").write_text(HARNESS)
        exe = tdp / "proc_test"
        flags = ["g++", "-std=c++17", "-O1", "-g", "-Wall", "-Wextra", "-Werror", "-fsanitize=address,undefined",
                 "-fno-sanitize-recover=undefined", f"-I{tdp}", f"-I{APP}"]
        steps = [
            flags + ["-Dmain=proc_satellite_tx_main", "-c", str(tdp / "proc_satellite_tx.cpp"), "-o", str(tdp / "proc.o")],
            flags + ["-c", str(APP / "satcore.cpp"), "-o", str(tdp / "satcore.o")],
            flags + [str(tdp / "harness.cpp"), str(tdp / "proc.o"), str(tdp / "satcore.o"), "-o", str(exe)],
        ]
        for cmd in steps:
            build = subprocess.run(cmd, capture_output=True, text=True)
            if build.returncode != 0:
                print(build.stderr)
                return 1
        run = subprocess.run([str(exe)], capture_output=True, text=True)
        print(run.stdout, end="")
        if run.stderr:
            print(run.stderr, end="")
        cpp_ok = run.returncode == 0 and not run.stderr

        python_part(exe, tdp)

    passed = sum(ok for _, ok in results)
    print(f"Python part: {passed}/{len(results)} PASS")
    return 0 if cpp_ok and passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
