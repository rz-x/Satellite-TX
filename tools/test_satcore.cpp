/*
 * Host test for satcore. Not part of the firmware build.
 * Run: python3 tools/test_satcore.py
 *
 * HDLC is checked with a separate receiver that decodes the bit stream.
 * The CCSDS and code outputs, and every Data frame parameter, are
 * printed for test_satcore.py, which checks them against references written
 * from the standards.
 *
 * Copyright (C) 2026 radon. GPL-3.0-or-later.
 */

#include "satcore.hpp"

#include <cstdio>
#include <initializer_list>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>

using namespace ui::external_app::satellite_tx;

static int fails = 0;
static int total = 0;
static void check(const char* name, bool ok) {
    printf("%s %s\n", ok ? "PASS" : "FAIL", name);
    total++;
    if (!ok) fails++;
}

// ---- reference HDLC receiver ----
struct RxResult {
    bool found;
    std::vector<uint8_t> frame;
};
static RxResult hdlc_receive(const uint8_t* packed, size_t nbits, bool nrzi, bool g3ruh, uint32_t state = 0) {
    std::vector<uint8_t> bits;
    uint32_t lfsr = state;  // what the descrambler heard before the burst
    uint8_t prev = 0;
    for (size_t i = 0; i < nbits; i++) {
        uint8_t b = (packed[i >> 3] >> (7 - (i & 7))) & 1;
        if (g3ruh) {
            const uint8_t d = (b ^ (lfsr >> 16) ^ (lfsr >> 11)) & 1;
            lfsr = (lfsr << 1) | b;
            b = d;
        }
        if (nrzi) {
            const uint8_t d = (b == prev) ? 1 : 0;
            prev = b;
            b = d;
        }
        bits.push_back(b);
    }
    // find flags, collect the bits between the last opening and first closing flag
    RxResult res{false, {}};
    std::vector<uint8_t> cur;
    uint8_t sr = 0;
    bool in_frame = false;
    int ones = 0;
    for (size_t i = 0; i < bits.size(); i++) {
        sr = (uint8_t)((sr >> 1) | (bits[i] << 7));
        if (sr == 0x7E) {
            if (in_frame && cur.size() >= 7 + 16 * 8) {
                cur.resize(cur.size() - 7);  // drop the flag bits already taken
                if (cur.size() % 8 == 0) {
                    res.found = true;
                    for (size_t k = 0; k < cur.size(); k += 8) {
                        uint8_t v = 0;
                        for (int b = 0; b < 8; b++) v |= cur[k + b] << b;
                        res.frame.push_back(v);
                    }
                    return res;
                }
            }
            in_frame = true;
            cur.clear();
            ones = 0;
            continue;
        }
        if (!in_frame) continue;
        if (ones == 5) {
            ones = bits[i] ? 6 : 0;
            if (!bits[i]) continue;  // stuffed zero
        } else {
            ones = bits[i] ? ones + 1 : 0;
        }
        cur.push_back(bits[i]);
    }
    return res;
}

using satcore::Coding;
using satcore::Crc;
using satcore::FrameParams;
using satcore::Framing;
using satcore::Scrambler;

static uint8_t work[satcore::frame_work_size];

static size_t frames(Framing f, Coding c, const FrameParams& fp, const uint8_t* p, size_t len, uint8_t* out, size_t cap) {
    return satcore::build_frames(f, c, fp, p, len, work, out, cap);
}

static size_t tm_frame(bool rs, bool rnd, uint8_t count, const uint8_t* p, size_t len, uint8_t* out, size_t cap) {
    FrameParams fp = satcore::standard_frame(Framing::CcsdsTm, 9600);
    fp.counter = count;
    fp.scrambler = rnd ? Scrambler::Ccsds : Scrambler::None;
    return frames(Framing::CcsdsTm, rs ? Coding::Rs : Coding::Crc, fp, p, len, out, cap);
}

static size_t ax25_frame(const FrameParams& fp, const uint8_t* p, size_t len, uint8_t* out, size_t cap) {
    return frames(Framing::Ax25, Coding::None, fp, p, len, out, cap);
}

static void test_hdlc(const char* name, Scrambler scrambler, bool decodable) {
    // payload with long runs of ones: forces bit stuffing
    uint8_t payload[40];
    for (int i = 0; i < 40; i++) payload[i] = (i % 3 == 0) ? 0xFF : (uint8_t)(i * 37);
    FrameParams fp = satcore::standard_frame(Framing::Ax25, 1200);
    fp.scrambler = scrambler;
    strcpy(fp.src, "n0call");
    fp.src_ssid = 7;
    uint8_t stream[512];
    memset(stream, 0xA5, sizeof(stream));
    const size_t nbits = ax25_frame(fp, payload, 40, stream, sizeof(stream));

    char label[96];
    snprintf(label, sizeof(label), "hdlc %s: bits produced", name);
    check(label, nbits > (4 + 2 + 18 + 40) * 8);

    const RxResult rx = hdlc_receive(stream, nbits, true, scrambler == Scrambler::G3ruh);
    snprintf(label, sizeof(label), "hdlc %s: receiver finds the frame", name);
    check(label, rx.found == decodable && (!decodable || rx.frame.size() == 18 + 40));
    if (!decodable || rx.frame.size() != 58) return;
    const uint8_t* f = rx.frame.data();
    snprintf(label, sizeof(label), "hdlc %s: addresses, UI, PID, payload", name);
    check(label, f[0] == ('C' << 1) && f[1] == ('Q' << 1) && f[2] == (' ' << 1) && f[5] == (' ' << 1) && f[6] == 0x60 &&
                     f[7] == ('N' << 1) && f[8] == ('0' << 1) && f[13] == (0x60 | (7 << 1) | 1) && f[14] == 0x03 &&
                     f[15] == 0xF0 && memcmp(f + 16, payload, 40) == 0);
    // residue: CRC-16/X.25 register over frame + FCS gives the magic value 0x0F47
    snprintf(label, sizeof(label), "hdlc %s: FCS residue = 0x0F47", name);
    check(label, satcore::crc_x25(f, 58) == 0x0F47);
}

// Today's output (before the Data frame screen) of every framing with its
// standard settings: framing, coding, scrambler, payload length, counter,
// rate, bits, FNV-1a of the bytes and the bit count.
struct Golden {
    int framing, coding, scrambler;
    size_t len;
    unsigned counter, rate;
    size_t bits;
    uint32_t hash;
};
static const Golden golden[] = {
    {0, 0, 0, 1, 0, 9600, 8u, 0x5f8cd8e6u},
    {0, 0, 0, 17, 0, 9600, 136u, 0x04f5ffc6u},
    {0, 0, 0, 100, 0, 9600, 800u, 0x00e60bf3u},
    {0, 0, 0, 215, 0, 9600, 1720u, 0x7f0d9543u},
    {0, 0, 0, 252, 0, 9600, 2016u, 0xde30b073u},
    {0, 0, 0, 256, 0, 9600, 2048u, 0xc045b31fu},
    {0, 0, 0, 413, 0, 9600, 3304u, 0xd4f8f31eu},
    {0, 0, 0, 484, 0, 9600, 3872u, 0x79dc6b73u},
    {0, 0, 0, 512, 0, 9600, 4096u, 0xb704a91fu},
    {5, 1, 0, 1, 0, 9600, 232u, 0xb9f945acu},
    {5, 1, 0, 1, 5, 9600, 232u, 0x2bf1b7e9u},
    {5, 1, 0, 17, 0, 9600, 360u, 0xd0c966e5u},
    {5, 1, 0, 17, 5, 9600, 360u, 0x0d51a5f2u},
    {5, 1, 0, 100, 0, 9600, 1024u, 0xac09d10fu},
    {5, 1, 0, 100, 5, 9600, 1024u, 0x2ffd981au},
    {5, 1, 0, 215, 0, 9600, 1944u, 0xe1c6f0c1u},
    {5, 1, 0, 215, 5, 9600, 1944u, 0xe2cedd00u},
    {5, 1, 0, 252, 0, 9600, 2240u, 0x3d0944efu},
    {5, 1, 0, 252, 5, 9600, 2240u, 0xb7cee705u},
    {5, 1, 0, 256, 0, 9600, 2272u, 0xa18794ccu},
    {5, 1, 0, 256, 5, 9600, 2272u, 0x10af5e57u},
    {5, 1, 0, 413, 0, 9600, 3528u, 0x7621b3c8u},
    {5, 1, 0, 413, 5, 9600, 3528u, 0x69c0ec18u},
    {5, 1, 0, 484, 0, 9600, 4096u, 0x01df96aeu},
    {5, 1, 0, 484, 5, 9600, 4096u, 0xfdc2ba18u},
    {5, 1, 1, 1, 0, 9600, 232u, 0xdbc3d192u},
    {5, 1, 1, 1, 5, 9600, 232u, 0x6c3448e7u},
    {5, 1, 1, 17, 0, 9600, 360u, 0xd99dc378u},
    {5, 1, 1, 17, 5, 9600, 360u, 0x14b23c73u},
    {5, 1, 1, 100, 0, 9600, 1024u, 0x63f742dcu},
    {5, 1, 1, 100, 5, 9600, 1024u, 0x1cde0da9u},
    {5, 1, 1, 215, 0, 9600, 1944u, 0x2dcc79e0u},
    {5, 1, 1, 215, 5, 9600, 1944u, 0x6cab20f5u},
    {5, 1, 1, 252, 0, 9600, 2240u, 0x46de4d2cu},
    {5, 1, 1, 252, 5, 9600, 2240u, 0xa2e004b2u},
    {5, 1, 1, 256, 0, 9600, 2272u, 0xfb15d17au},
    {5, 1, 1, 256, 5, 9600, 2272u, 0x38b88fb1u},
    {5, 1, 1, 413, 0, 9600, 3528u, 0xd6170703u},
    {5, 1, 1, 413, 5, 9600, 3528u, 0x72005053u},
    {5, 1, 1, 484, 0, 9600, 4096u, 0xcf58b2c4u},
    {5, 1, 1, 484, 5, 9600, 4096u, 0xdbbecceeu},
    {5, 2, 0, 1, 0, 9600, 2200u, 0xf8c44f8au},
    {5, 2, 0, 1, 5, 9600, 2200u, 0xe3102be9u},
    {5, 2, 0, 17, 0, 9600, 2200u, 0xff91339fu},
    {5, 2, 0, 17, 5, 9600, 2200u, 0xc6b5f19cu},
    {5, 2, 0, 100, 0, 9600, 2200u, 0xd7c00354u},
    {5, 2, 0, 100, 5, 9600, 2200u, 0x1a350ec7u},
    {5, 2, 0, 215, 0, 9600, 2200u, 0x5024cc7cu},
    {5, 2, 0, 215, 5, 9600, 2200u, 0x52e41123u},
    {5, 2, 1, 1, 0, 9600, 2200u, 0x12be329au},
    {5, 2, 1, 1, 5, 9600, 2200u, 0xd6730c85u},
    {5, 2, 1, 17, 0, 9600, 2200u, 0x46191d77u},
    {5, 2, 1, 17, 5, 9600, 2200u, 0x9106d750u},
    {5, 2, 1, 100, 0, 9600, 2200u, 0xdd0a58d0u},
    {5, 2, 1, 100, 5, 9600, 2200u, 0x36dd4457u},
    {5, 2, 1, 215, 0, 9600, 2200u, 0x5641b458u},
    {5, 2, 1, 215, 5, 9600, 2200u, 0x8c3e1113u},
    {4, 0, 0, 1, 0, 1200, 225u, 0x09335e5fu},
    {4, 0, 0, 1, 0, 9600, 649u, 0x523851c3u},
    {4, 0, 0, 1, 0, 19200, 1129u, 0x08963b73u},
    {4, 0, 0, 17, 0, 1200, 355u, 0x02d7852du},
    {4, 0, 0, 17, 0, 9600, 779u, 0x3ea89559u},
    {4, 0, 0, 17, 0, 19200, 1259u, 0x46c46c09u},
    {4, 0, 0, 100, 0, 1200, 1029u, 0x61dca53fu},
    {4, 0, 0, 100, 0, 9600, 1453u, 0xd7493d03u},
    {4, 0, 0, 100, 0, 19200, 1933u, 0x9b26c5f3u},
    {4, 0, 0, 215, 0, 1200, 1967u, 0xfe278596u},
    {4, 0, 0, 215, 0, 9600, 2391u, 0x04dcfc3au},
    {4, 0, 0, 215, 0, 19200, 2871u, 0xc1e961aau},
    {4, 0, 0, 252, 0, 1200, 2266u, 0xa0e63b37u},
    {4, 0, 0, 252, 0, 9600, 2690u, 0x64016ff3u},
    {4, 0, 0, 252, 0, 19200, 3170u, 0x333619e3u},
    {4, 0, 0, 256, 0, 1200, 2298u, 0x9eac1925u},
    {4, 0, 0, 256, 0, 9600, 2722u, 0xc4e7f4e9u},
    {4, 0, 0, 256, 0, 19200, 3202u, 0x971c1c59u},
    {4, 0, 1, 1, 0, 1200, 225u, 0x378b9b15u},
    {4, 0, 1, 1, 0, 9600, 649u, 0x6a416eaau},
    {4, 0, 1, 1, 0, 19200, 1129u, 0x49086099u},
    {4, 0, 1, 17, 0, 1200, 355u, 0x3cf03329u},
    {4, 0, 1, 17, 0, 9600, 779u, 0x61d2453bu},
    {4, 0, 1, 17, 0, 19200, 1259u, 0xdcbd7f80u},
    {4, 0, 1, 100, 0, 1200, 1029u, 0x8d966218u},
    {4, 0, 1, 100, 0, 9600, 1453u, 0x3dbf814au},
    {4, 0, 1, 100, 0, 19200, 1933u, 0x35ef73f2u},
    {4, 0, 1, 215, 0, 1200, 1967u, 0x12c98ed6u},
    {4, 0, 1, 215, 0, 9600, 2391u, 0xc9184cbdu},
    {4, 0, 1, 215, 0, 19200, 2871u, 0x68c27278u},
    {4, 0, 1, 252, 0, 1200, 2266u, 0x43051ce8u},
    {4, 0, 1, 252, 0, 9600, 2690u, 0x08c6b7d5u},
    {4, 0, 1, 252, 0, 19200, 3170u, 0xf33a6e3au},
    {4, 0, 1, 256, 0, 1200, 2298u, 0x84878bb9u},
    {4, 0, 1, 256, 0, 9600, 2722u, 0x33adebb5u},
    {4, 0, 1, 256, 0, 19200, 3202u, 0xf60e9d5du},
};

static uint32_t fnv(const uint8_t* p, size_t nbits) {
    uint32_t h = 2166136261u;
    for (size_t i = 0; i < (nbits + 7) / 8; i++) {
        h ^= p[i];
        h *= 16777619u;
    }
    h ^= (uint32_t)nbits;
    return h * 16777619u;
}

// Every profile on every framing: the field values the profile sets, and
// the expectation the summary line shows. The app turns a profile into
// "broken" (wrong CRC, sync word) and "nonstandard" (short preamble,
// polarity) the same way. Letters: D decode, E edge, R reject, N reject
// (no FEC). Documented in README.md.
static void test_profiles() {
    struct Case {
        const char* name;
        Framing f;
        Coding c;
        const char* want;  // one letter per profile, in table order
    };
    static const Case cases[] = {
        {"CCSDS TM RS", Framing::CcsdsTm, Coding::Rs, "DDDEEEERRR"},
        {"CCSDS TM Conv", Framing::CcsdsTm, Coding::Conv, "DDDEEEERRR"},
        {"CCSDS TM RS+Conv", Framing::CcsdsTm, Coding::RsConv, "DDDEEEERRR"},
        {"Raw Conv", Framing::Raw, Coding::Conv, "DDDEEEDDRD"},
        {"CCSDS TM CRC", Framing::CcsdsTm, Coding::Crc, "DNNNNENRNR"},
        {"Raw", Framing::Raw, Coding::None, "DNNNNENDND"},
        {"AX.25", Framing::Ax25, Coding::None, "DNNNNDNRND"},
    };
    static const char letters[] = "DERN";
    check("profiles: 10, Standard first, red ones not saved",
          satcore::profile_count == 10 && strcmp(satcore::profiles[0].name, "Standard") == 0 &&
              (satcore::profiles[0].changes & satcore::profile_saved) && (satcore::profiles[5].changes & satcore::profile_saved));
    int saved = 0;
    for (const auto& p : satcore::profiles) saved += (p.changes & satcore::profile_saved) != 0;
    check("profiles: only Standard and Polarity flip survive a restart (Doppler has its own screen)", saved == 2);
    const uint8_t errors[] = {0, 3, 1, 2, 4, 0, 3, 0, 5, 0};
    const uint8_t bits[] = {0, 0, 4, 24, 0, 0, 0, 0, 0, 0};
    for (uint8_t i = 0; i < satcore::profile_count; i++) {
        char label[96];
        snprintf(label, sizeof(label), "profile %s: errors %u, %u bits", satcore::profiles[i].name, errors[i], bits[i]);
        check(label, satcore::profiles[i].errors == errors[i] && satcore::profiles[i].error_bits == bits[i]);
    }
    for (const Case& c : cases) {
        const FrameParams sf = satcore::standard_frame(c.f, 9600);
        std::string got;
        for (const auto& p : satcore::profiles) {
            const bool broken = ((p.changes & satcore::profile_wrong_crc) && sf.crc != Crc::None) ||
                                ((p.changes & satcore::profile_wrong_sync) && sf.sync_bits != 0);
            const uint8_t min_preamble = c.f == Framing::Ax25 ? 1 : 0;
            const bool nonstandard = ((p.changes & satcore::profile_weak_sync) && sf.preamble > min_preamble) ||
                                     ((p.changes & satcore::profile_invert) && c.f != Framing::Ax25);  // NRZ-I does not care
            got += letters[(int)satcore::expectation(satcore::has_fec(c.f, c.c), broken, p.errors, p.error_bits ? p.error_bits : 4,
                                                     nonstandard)];
        }
        char label[96];
        snprintf(label, sizeof(label), "profiles on %s: %s (want %s)", c.name, got.c_str(), c.want);
        check(label, got == c.want);
    }
}

static void test_golden() {
    uint8_t payload[512];
    for (int i = 0; i < 512; i++) payload[i] = (uint8_t)(i * 37 + 11);
    int bad = 0;
    for (const Golden& g : golden) {
        uint8_t out[512];
        memset(out, 0, sizeof(out));
        const Framing f = (Framing)g.framing;
        FrameParams fp = satcore::standard_frame(f, g.rate);
        fp.counter = (uint8_t)g.counter;
        if (f == Framing::Ax25)
            fp.scrambler = g.scrambler ? Scrambler::G3ruh : Scrambler::None;
        else if (f != Framing::Raw)
            fp.scrambler = g.scrambler ? Scrambler::Ccsds : Scrambler::None;
        const size_t bits = frames(f, (Coding)g.coding, fp, payload, g.len, out, 512);
        bad += bits != g.bits || fnv(out, bits) != g.hash;
    }
    char label[96];
    snprintf(label, sizeof(label), "standard frames bit-identical to the v2 framers (%zu cases)", sizeof(golden) / sizeof(golden[0]));
    check(label, bad == 0);
}

// Every framer refuses a buffer one byte too small, and writes nothing
// outside the buffer it gets. The buffers are heap blocks of the exact size,
// so ASan catches any write past the end.
template <typename F>
static void test_limit(const char* name, size_t need_bytes, F framer) {
    char label[128];
    uint8_t* exact = new uint8_t[need_bytes];
    const size_t bits = framer(exact, need_bytes);
    snprintf(label, sizeof(label), "%s: fits a buffer of exactly %zu bytes", name, need_bytes);
    check(label, bits == need_bytes * 8);
    delete[] exact;
    if (need_bytes > 1) {
        uint8_t* small = new uint8_t[need_bytes - 1];
        memset(small, 0xA5, need_bytes - 1);
        const size_t none = framer(small, need_bytes - 1);
        snprintf(label, sizeof(label), "%s: refuses %zu bytes", name, need_bytes - 1);
        check(label, none == 0);
        delete[] small;
    }
}

// " tag=<hex>", and the line ends after "out"
static void hex(const char* tag, const uint8_t* p, size_t n) {
    printf(" %s=", tag);
    for (size_t i = 0; i < n; i++) printf("%02x", p[i]);
    if (strcmp(tag, "out") == 0) printf("\n");
}

static uint32_t lcg = 12345;
static void random_bytes(uint8_t* p, size_t n) {
    for (size_t i = 0; i < n; i++) {
        lcg = lcg * 1103515245u + 12345u;
        p[i] = (uint8_t)(lcg >> 16);
    }
}

// Lines for the Python side: CASE <kind> <params> payload=<hex> out=<hex>
static int print_cases() {
    static uint8_t payload[600];
    static uint8_t out[512];
    random_bytes(payload, sizeof(payload));

    for (int rs = 0; rs < 2; rs++)
        for (int rnd = 0; rnd < 2; rnd++)
            for (size_t len : {0, 1, 17, 100, 215, 484}) {
                if (rs && len > 215) continue;
                const uint8_t count = (uint8_t)(len + 1);
                const size_t bits = tm_frame(rs != 0, rnd != 0, count, payload, len, out, sizeof(out));
                printf("CASE tm rs=%d rand=%d mc=%u vc=%u bits=%zu", rs, rnd, count, count, bits);
                hex("payload", payload, len);
                hex("out", out, bits / 8);
            }
    // Data frame parameters, one change at a time on top of each standard
    // frame, plus a few combinations. "frame" lines carry every parameter.
    struct Variant {
        Framing f;
        Coding c;
    };
    const Variant bases[] = {{Framing::Raw, Coding::None}, {Framing::CcsdsTm, Coding::Crc}, {Framing::CcsdsTm, Coding::Rs}, {Framing::Ax25, Coding::None}};
    for (const Variant& v : bases)
        for (int change = 0; change < 22; change++) {
            FrameParams fp = satcore::standard_frame(v.f, v.f == Framing::Ax25 ? 9600 : 1200);
            switch (change) {
                case 1:
                    fp.preamble = 0;
                    break;
                case 2:
                    fp.preamble = 64;
                    fp.pattern = 0xAA;
                    break;
                case 3:
                    fp.preamble = 3;
                    fp.pattern = 0x00;
                    break;
                case 4:
                    fp.pattern = 0x7E;
                    break;
                case 5:
                    fp.crc = Crc::None;
                    break;
                case 6:
                    fp.crc = Crc::Ccitt;
                    break;
                case 7:
                    fp.crc = Crc::X25;
                    break;
                case 8:
                    fp.crc = Crc::Crc32;
                    break;
                case 9:
                    fp.wrong_crc = fp.crc != Crc::None;
                    break;
                case 10:
                    fp.lsb_first = !fp.lsb_first;
                    break;
                case 11:
                    fp.sync_bits = 8;
                    fp.sync = 0xA5;
                    break;
                case 12:
                    fp.sync_bits = 24;
                    fp.sync = 0xABCDEF;
                    break;
                case 13:
                    fp.sync_bits = 32;
                    fp.sync = 0xDEADBEEF;
                    break;
                case 14:
                    fp.sync_bits = 0;
                    break;
                case 15:
                    fp.scrambler = Scrambler::None;
                    break;
                case 16:
                    fp.scrambler = Scrambler::Ccsds;
                    break;
                case 17:
                    fp.scrambler = Scrambler::G3ruh;
                    break;
                case 18:
                    fp.scid = 1023;
                    fp.vcid = 7;
                    fp.counter = 200;
                    break;
                case 19:
                    strcpy(fp.dst, "APRS");
                    fp.dst_ssid = 3;
                    strcpy(fp.src, "N0CALL");
                    fp.src_ssid = 15;
                    break;
                case 20:  // everything at once
                    fp.preamble = 5;
                    fp.pattern = 0x00;
                    fp.crc = Crc::Crc32;
                    fp.lsb_first = !fp.lsb_first;
                    fp.sync_bits = 16;
                    fp.sync = 0x1234;
                    fp.scrambler = Scrambler::G3ruh;
                    fp.counter = 9;
                    break;
                case 21:  // the standard CRC, inverted, with the bit order flipped
                    fp.wrong_crc = fp.crc != Crc::None;
                    fp.lsb_first = !fp.lsb_first;
                    break;
                default:
                    break;
            }
            for (size_t len : {1, 37}) {
                const size_t bits = frames(v.f, v.c, fp, payload, len, out, sizeof(out));
                printf(
                    "CASE frame f=%d c=%d pre=%u pat=%u crc=%d wrong=%d lsb=%d sb=%u sync=%u scr=%d scid=%u vcid=%u cnt=%u "
                    "dst=%s dssid=%u src=%s sssid=%u prot=%u bits=%zu",
                    (int)v.f, (int)v.c, fp.preamble, fp.pattern, (int)fp.crc, fp.wrong_crc, fp.lsb_first, fp.sync_bits,
                    (unsigned)fp.sync, (int)fp.scrambler, fp.scid, fp.vcid, fp.counter, fp.dst, fp.dst_ssid, fp.src,
                    fp.src_ssid, (unsigned)satcore::protected_bits(v.f, fp), bits);
                hex("payload", payload, len);
                hex("out", out, (bits + 7) / 8);
            }
        }
    for (int dual = 0; dual < 2; dual++)
        for (size_t len : {1, 2, 100, 223}) {
            uint8_t block[255];
            random_bytes(block, len);
            satcore::rs_encode(block, len, dual != 0);
            printf("CASE rs dual=%d bits=%zu", dual, (len + 32) * 8);
            hex("payload", block, len);
            hex("out", block, len + 32);
        }
    {
        uint8_t zeros[300] = {0};
        satcore::ccsds_randomize(zeros, sizeof(zeros));
        printf("CASE randomizer bits=%zu", sizeof(zeros) * 8);
        hex("out", zeros, sizeof(zeros));
    }
    return 0;
}

int main(int argc, char** argv) {
    if (argc > 1 && strcmp(argv[1], "cases") == 0) return print_cases();

    // reveng catalogue, input "123456789"
    check("crc_x25 = 0x906E", satcore::crc_x25((const uint8_t*)"123456789", 9) == 0x906E);

    // --- AX.25 UI frame through HDLC, decoded by the reference receiver ---
    test_hdlc("nrzi", Scrambler::None, true);
    test_hdlc("nrzi+g3ruh", Scrambler::G3ruh, true);
    test_hdlc("nrzi+ccsds (a standard receiver must not find it)", Scrambler::Ccsds, false);
    {
        FrameParams fp = satcore::standard_frame(Framing::Ax25, 1200);
        uint8_t small[8];
        check("ax25 refuses a buffer that is too small", ax25_frame(fp, work, 30, small, sizeof(small)) == 0);
        check("ax25 takes 256 bytes, not 257", satcore::payload_capacity(Framing::Ax25, Coding::None, fp) == 256);
        uint8_t one[64];
        fp.preamble = 1;
        const size_t n = ax25_frame(fp, work, 0, one, sizeof(one));
        // NRZ-I of the flag, LSB first 0 1 1 1 1 1 1 0, from level 0: a 0 toggles
        check("ax25 flag goes out NRZ-I as 11111110", n > 8 && one[0] == 0xFE);
        check("ax25 standard preamble: 4 flags at 300, 7 at 1200, 60 at 9600, 120 at 19200",
              satcore::standard_frame(Framing::Ax25, 300).preamble == 4 && satcore::standard_frame(Framing::Ax25, 1200).preamble == 7 && satcore::standard_frame(Framing::Ax25, 9600).preamble == 60 &&
                  satcore::standard_frame(Framing::Ax25, 19200).preamble == 120);
        check("ax25 standard scrambler: none at 1200, G3RUH from 4800",
              satcore::standard_frame(Framing::Ax25, 1200).scrambler == Scrambler::None &&
                  satcore::standard_frame(Framing::Ax25, 4800).scrambler == Scrambler::G3ruh);
    }
    test_golden();
    test_profiles();

    // --- Morse ---
    {
        auto as_string = [](const uint8_t* packed, size_t n) {
            std::string r;
            for (size_t i = 0; i < n; i++) r += ((packed[i >> 3] >> (7 - (i & 7))) & 1) ? '1' : '0';
            return r;
        };
        uint8_t m[64];
        size_t n = satcore::morse_encode("sos", 3, m, sizeof(m));
        check("morse SOS", as_string(m, n) ==
                               "10101"
                               "000"
                               "11101110111"
                               "000"
                               "10101"
                               "0");
        n = satcore::morse_encode("PARIS ", 6, m, sizeof(m));
        check("morse 'PARIS ' is the standard 50 units", n == 50);
        n = satcore::morse_encode("E E", 3, m, sizeof(m));
        check("morse word gap is 7 units", as_string(m, n) ==
                                               "1"
                                               "0000000"
                                               "1"
                                               "0");
        n = satcore::morse_encode("  #A", 4, m, sizeof(m));
        check("morse skips leading junk", as_string(m, n) ==
                                              "10111"
                                              "0");
        n = satcore::morse_encode("N0CALL/P", 8, m, sizeof(m));
        check("morse callsign with digit and slash",
              as_string(m, n) ==
                  "11101"
                  "000"
                  "1110111011101110111"
                  "000"
                  "11101011101"
                  "000"
                  "10111"
                  "000"
                  "101110101"
                  "000"
                  "101110101"
                  "000"
                  "1110101011101"
                  "000"
                  "10111011101"
                  "0");
        check("morse empty text gives no bits", satcore::morse_encode("", 0, m, sizeof(m)) == 0);
        uint8_t tiny[2];
        check("morse refuses a buffer that is too small", satcore::morse_encode("OOOO", 4, tiny, sizeof(tiny)) == 0);
    }

    // --- CCSDS: checksums and buffer limits ---
    check("crc16_ccitt = 0x29B1 (CRC-16/CCITT-FALSE)", satcore::crc16_ccitt((const uint8_t*)"123456789", 9) == 0x29B1);
    {
        uint8_t z[8] = {0};
        satcore::ccsds_randomize(z, 8);
        const uint8_t start[8] = {0xFF, 0x48, 0x0E, 0xC0, 0x9A, 0x0D, 0x70, 0xBC};
        check("randomizer starts FF 48 0E C0 9A 0D 70 BC", memcmp(z, start, 8) == 0);
    }
    check("crc32 = 0xCBF43926 (CRC-32/ISO-HDLC)", satcore::crc32((const uint8_t*)"123456789", 9) == 0xCBF43926u);
    check("reverse_bits 0x01 -> 0x80, 0x1D -> 0xB8", satcore::reverse_bits(0x01) == 0x80 && satcore::reverse_bits(0x1D) == 0xB8);
    static uint8_t payload[600];
    random_bytes(payload, sizeof(payload));
    for (int rs = 0; rs < 2; rs++)
        for (size_t len : {0, 1, 215, 484}) {
            if (rs && len > 215) continue;
            const size_t need = 16 + 4 + (rs ? 255 : 6 + len + 2);
            char name[64];
            snprintf(name, sizeof(name), "ccsds_tm rs=%d len=%zu", rs, len);
            test_limit(name, need, [&](uint8_t* out, size_t cap) { return tm_frame(rs != 0, true, 0, payload, len, out, cap); });
        }
    {
        uint8_t out[512];
        check("ccsds_tm with RS refuses more than 215 bytes", tm_frame(true, true, 0, payload, 216, out, sizeof(out)) == 0);
        check("ccsds_tm refuses 485 bytes into bb_data", tm_frame(false, false, 0, payload, 485, out, sizeof(out)) == 0);
    }
    {
        const FrameParams fp = satcore::standard_frame(Framing::Raw, 9600);
        check("the removed TC and AX100 slots carry nothing", satcore::payload_capacity(Framing::RemovedTc, Coding::None, fp) == 0 &&
                                                                 satcore::payload_capacity(Framing::RemovedAx100, Coding::Rs, fp) == 0);
    }
    test_limit("raw 512", 512, [&](uint8_t* out, size_t cap) {
        return frames(Framing::Raw, Coding::None, satcore::standard_frame(Framing::Raw, 9600), payload, 512, out, cap);
    });
    // every capacity the app offers has to fit bb_data, with any preamble,
    // sync word and CRC the Data frame screen allows
    {
        int bad = 0, cases = 0;
        uint8_t* out = new uint8_t[512];
        for (uint8_t f : {0, 4, 5})
            for (uint8_t c = 0; c < (uint8_t)Coding::COUNT; c++)
                for (uint8_t pre : {0, 16, 64, 128})
                    for (uint8_t sb : {0, 32})
                        for (uint8_t crc = 0; crc < (uint8_t)Crc::COUNT; crc++) {
                            const auto framing = (Framing)f;
                            FrameParams fp = satcore::standard_frame(framing, 19200);
                            fp.preamble = pre;
                            fp.sync_bits = sb;
                            fp.crc = (Crc)crc;
                            const size_t cap = satcore::payload_capacity(framing, (Coding)c, fp);
                            if (cap == 0) continue;
                            cases++;
                            const size_t bits = frames(framing, (Coding)c, fp, payload, cap, out, 512);
                            // AX.25 is the exception: stuffing and 120+ flags can go past 4096 bits
                            bad += framing != Framing::Ax25 && bits == 0;
                            bad += frames(framing, (Coding)c, fp, payload, cap + 1, out, 512) != 0;
                        }
        delete[] out;
        char label[96];
        snprintf(label, sizeof(label), "capacity fits bb_data and capacity + 1 is refused (%d cases)", cases);
        check(label, bad == 0);
    }
    {
        FrameParams fp = satcore::standard_frame(Framing::CcsdsTm, 9600);
        check("protected bits TM: 16 B preamble + 32-bit ASM", satcore::protected_bits(Framing::CcsdsTm, fp) == 160);
        fp = satcore::standard_frame(Framing::Ax25, 9600);
        check("protected bits AX.25: the leading flags", satcore::protected_bits(Framing::Ax25, fp) == 60 * 8);
    }
    // repeats: CADUs back to back behind one preamble
    {
        FrameParams fp = satcore::standard_frame(Framing::CcsdsTm, 9600, 2);
        check("a repeat starts at the ASM on CCSDS TM, at bit 0 on AX.25 and Raw",
              satcore::repeat_from_bits(Framing::CcsdsTm, fp) == 128 &&
                  satcore::repeat_from_bits(Framing::Ax25, satcore::standard_frame(Framing::Ax25, 9600)) == 0 &&
                  satcore::repeat_from_bits(Framing::Raw, fp) == 0 && satcore::repeat_from_bits(Framing::Prbs9, fp) == 0);
        const satcore::Link oqpsk{::satellite_tx::Mod::OQPSK, ::satellite_tx::Shape::RRC035, 9600, 0, 0};
        // 128 + 10 x 2072 bits, 2 a symbol, 6 symbols of RRC tail
        check("airtime: OQPSK 9600 Bd, 10 CADUs = 1087 ms", satcore::airtime_ms(oqpsk, 2200, 10, 128) == 1087);
        check("airtime: one pass does not change", satcore::airtime_ms(oqpsk, 2200, 1, 128) == satcore::airtime_ms(oqpsk, 2200, 1));
        check("airtime: a frame that does not fit (0 bits) stays short", satcore::airtime_ms(oqpsk, 0, 10, 128) <= 1);
    }

    // the shortest G3RUH preamble: a receiver finds the frame from every state
    // its descrambler can be in, and one flag less is not enough
    {
        const uint8_t least = satcore::min_preamble(Framing::Ax25, Scrambler::G3ruh);
        check("shortest preamble: 4 flags with G3RUH, 1 flag without, 0 on the other framings",
              least == 4 && satcore::min_preamble(Framing::Ax25, Scrambler::None) == 1 &&
                  satcore::min_preamble(Framing::Ax25, Scrambler::Ccsds) == 1 &&
                  satcore::min_preamble(Framing::CcsdsTm, Scrambler::G3ruh) == 0 && satcore::min_preamble(Framing::Raw, Scrambler::None) == 0);
        const uint8_t text[] = "HELLO FROM HACKRF";
        int found[2] = {0, 0};
        const uint32_t states = 1u << 17;
        for (int less = 0; less < 2; less++) {
            FrameParams fp = satcore::standard_frame(Framing::Ax25, 9600);
            fp.preamble = (uint8_t)(least - less);
            uint8_t one[512];
            const size_t n = ax25_frame(fp, text, 17, one, sizeof(one));
            for (uint32_t s = 0; s < states; s += 97) {
                const RxResult rx = hdlc_receive(one, n, true, true, s);
                found[less] += rx.found && rx.frame.size() == 35 && satcore::crc_x25(rx.frame.data(), 35) == 0x0F47;
            }
        }
        const int all = (int)((states + 96) / 97);
        char label[96];
        snprintf(label, sizeof(label), "G3RUH: 4 flags reach every receiver (%d of %d), 3 do not (%d)", found[0], all, found[1]);
        check(label, found[0] == all && found[1] < all);
    }

    // the preamble must move the carrier: no two symbols alike on 2 and 4 bit
    // symbols, at least two different ones on the rest, conv included
    {
        for (int conv = 0; conv < 2; conv++) {
            for (uint8_t bps = 1; bps <= 4; bps++) {
                const FrameParams fp = satcore::standard_frame(Framing::CcsdsTm, 9600, bps, conv);
                std::vector<int> line;
                uint8_t reg = 0;
                for (int i = 0; i < fp.preamble * 8; i++) {
                    const int bit = (fp.pattern >> (7 - (i & 7))) & 1;
                    if (!conv) {
                        line.push_back(bit);
                        continue;
                    }
                    reg = (uint8_t)(((reg << 1) | bit) & 0x7F);  // newest bit at the bottom: G1 171, G2 133 inverted
                    line.push_back(__builtin_parity(reg & 0x4F));
                    line.push_back(!__builtin_parity(reg & 0x6D));
                }
                int same = 0, last = -1;
                size_t symbols = 0;
                for (size_t i = conv ? 24 : 0; i + bps <= line.size(); i += bps) {  // 24: the coder has settled
                    int v = 0;
                    for (int k = 0; k < bps; k++) v = v * 2 + line[i + k];
                    same += v == last;
                    last = v;
                    symbols++;
                }
                char label[96];
                snprintf(label, sizeof(label), "preamble moves: %d bit symbols%s, pattern %02X", bps, conv ? ", conv" : "", fp.pattern);
                check(label, symbols > 8 && (bps % 2 == 0 ? same == 0 : same < (int)symbols * 2 / 3));
            }
        }
        check("AX.25 keeps its flags on every modulation", satcore::standard_frame(Framing::Ax25, 9600, 2).pattern == 0x7E &&
                                                               satcore::standard_frame(Framing::Ax25, 9600, 4).pattern == 0x7E);
    }

    printf("\n%d/%d PASS\n", total - fails, total);
    return fails ? 1 : 0;
}
