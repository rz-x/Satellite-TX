/*
 * Host test for satcore. Not part of the firmware build.
 * Run: python3 tools/test_satcore.py
 *
 * HDLC is checked with a separate receiver that decodes the bit stream.
 *
 * Copyright (C) 2026 radon. GPL-3.0-or-later.
 */

#include "satcore.hpp"

#include <cstdio>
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
static RxResult hdlc_receive(const uint8_t* packed, size_t nbits, bool nrzi, bool g3ruh) {
    std::vector<uint8_t> bits;
    uint32_t lfsr = 0;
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

static void test_hdlc(const char* name, bool nrzi, bool g3ruh) {
    // payload with long runs of ones: forces bit stuffing
    uint8_t payload[40];
    for (int i = 0; i < 40; i++) payload[i] = (i % 3 == 0) ? 0xFF : (uint8_t)(i * 37);
    uint8_t frame[80];
    const size_t flen = satcore::ax25_ui_frame("CQ", 0, "n0call", 7, payload, 40, frame, sizeof(frame));
    uint8_t stream[512];
    memset(stream, 0xA5, sizeof(stream));
    const satcore::HdlcConfig cfg{20, 3, nrzi, g3ruh};
    const size_t nbits = satcore::hdlc_encode(frame, flen, cfg, stream, sizeof(stream));

    char label[96];
    snprintf(label, sizeof(label), "hdlc %s: bits produced", name);
    check(label, nbits > (20 + 3 + flen) * 8);

    const RxResult rx = hdlc_receive(stream, nbits, nrzi, g3ruh);
    snprintf(label, sizeof(label), "hdlc %s: receiver finds the frame", name);
    check(label, rx.found && rx.frame.size() == flen);
    snprintf(label, sizeof(label), "hdlc %s: frame bytes match", name);
    check(label, rx.found && rx.frame.size() == flen && memcmp(rx.frame.data(), frame, flen) == 0);
    if (rx.found && rx.frame.size() >= 2) {
        const uint16_t v = satcore::crc_x25(rx.frame.data(), rx.frame.size() - 2);
        snprintf(label, sizeof(label), "hdlc %s: received FCS is correct", name);
        check(label, rx.frame[rx.frame.size() - 2] == (v & 0xFF) && rx.frame[rx.frame.size() - 1] == (v >> 8));
    }
}

int main() {
    // reveng catalogue, input "123456789"
    check("crc_x25 = 0x906E", satcore::crc_x25((const uint8_t*)"123456789", 9) == 0x906E);

    // --- AX.25 UI frame ---
    {
        uint8_t guarded[64];
        memset(guarded, 0xAA, sizeof(guarded));
        const char* text = "hello";
        const size_t n = satcore::ax25_ui_frame("CQ", 0, "N0CALL", 5, (const uint8_t*)text, 5, guarded, 23);
        check("ax25 length = 18 + payload", n == 23);
        check("ax25 writes nothing after out_cap", guarded[23] == 0xAA);
        check("ax25 refuses a buffer 1 byte too small",
              satcore::ax25_ui_frame("CQ", 0, "N0CALL", 5, (const uint8_t*)text, 5, guarded, 22) == 0);
        check("ax25 dst callsign shifted + space padded",
              guarded[0] == ('C' << 1) && guarded[1] == ('Q' << 1) && guarded[2] == (' ' << 1) && guarded[5] == (' ' << 1));
        check("ax25 dst ssid byte, extension bit clear", guarded[6] == 0x60);
        check("ax25 src ssid byte, extension bit set", guarded[13] == (0x60 | (5 << 1) | 1));
        check("ax25 control UI + PID F0", guarded[14] == 0x03 && guarded[15] == 0xF0);
        // residue: CRC-16/X.25 register over frame + FCS gives the magic value 0x0F47
        check("ax25 FCS residue = 0x0F47", satcore::crc_x25(guarded, n) == 0x0F47);
    }

    // --- HDLC bit stream, decoded by the reference receiver ---
    test_hdlc("plain", false, false);
    test_hdlc("nrzi", true, false);
    test_hdlc("nrzi+g3ruh", true, true);
    {
        uint8_t frame[30] = {0};
        uint8_t small[8];
        const satcore::HdlcConfig cfg{4, 1, true, false};
        check("hdlc refuses a buffer that is too small", satcore::hdlc_encode(frame, 30, cfg, small, sizeof(small)) == 0);
        uint8_t one[3];
        const satcore::HdlcConfig only_flag{1, 0, false, false};
        const uint8_t none = 0;
        check("hdlc flag = 01111110, MSB-first packing",
              satcore::hdlc_encode(&none, 0, only_flag, one, sizeof(one)) == 8 && one[0] == 0x7E);
    }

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

    printf("\n%d/%d PASS\n", total - fails, total);
    return fails ? 1 : 0;
}
