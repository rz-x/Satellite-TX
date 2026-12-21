#!/usr/bin/env python3
"""Host test runner for satcore: builds test_satcore.cpp with the system
g++ (-Wall -Wextra -Werror, ASan + UBSan; no ARM toolchain needed) and runs
it, then checks the CCSDS TM, RS and randomizer output against references
written here from the standards:

  CCSDS 131.0-B (TM coding: ASM, RS(255,223) with the dual basis,
  randomizer) and 132.0-B (TM frame).

If GNU Radio and gr-satellites are installed, the frames are also fed to
gr-satellites' decoders (CCSDS RS and concatenated deframers) as an
outside reference. Exit 0 = all pass.
"""
from __future__ import annotations

import json
import os
import random
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
APP = HERE.parent / "firmware" / "application" / "external" / "satellite_tx"
COMMON = HERE.parent / "firmware" / "common"

results: list[tuple[str, bool]] = []


def check(name: str, ok: bool) -> None:
    results.append((name, bool(ok)))
    if not ok:
        print(f"FAIL {name}")


# ---- GF(2^8) with x^8 + x^7 + x^2 + x + 1, by polynomial arithmetic ----

def gf_mul(a: int, b: int) -> int:
    r = 0
    for i in range(8):
        if b >> i & 1:
            r ^= a << i
    for i in range(14, 7, -1):
        if r >> i & 1:
            r ^= 0x187 << (i - 8)
    return r


def gf_pow(a: int, e: int) -> int:
    r = 1
    for _ in range(e % 255):
        r = gf_mul(r, a)
    return r


def trace(x: int) -> int:
    s, t = x, x
    for _ in range(7):
        t = gf_mul(t, t)
        s ^= t
    return s


# CCSDS dual basis: bit k (MSB first) of the Berlekamp representation of x is
# Tr(beta^k x) with beta = alpha^117.
TO_DUAL = [sum(trace(gf_mul(gf_pow(2, 117 * k), x)) << (7 - k) for k in range(8)) for x in range(256)]
FROM_DUAL = {d: x for x, d in enumerate(TO_DUAL)}
ROOTS = [gf_pow(2, 11 * j) for j in range(112, 144)]


def rs_syndromes(codeword: list[int], dual: bool) -> list[int]:
    c = [FROM_DUAL[b] for b in codeword] if dual else list(codeword)
    out = []
    for x in ROOTS:
        s = 0
        for v in c:  # Horner, c[0] is the highest power
            s = gf_mul(s, x) ^ v
        out.append(s)
    return out


def rs_fix_one(codeword: list[int], dual: bool) -> list[int] | None:
    """Corrects a single wrong byte from the syndromes, as a decoder would:
    for an error e at power d, S_j = e * (alpha^(11 j))^d."""
    c = [FROM_DUAL[b] for b in codeword] if dual else list(codeword)
    s = rs_syndromes(codeword, dual)
    if not any(s):
        return list(codeword)
    n = len(c)
    for d in range(n):
        xd = [gf_pow(x, d) if x else 0 for x in ROOTS]
        e = next((v for v in range(1, 256) if gf_mul(v, xd[0]) == s[0]), None)
        if e is not None and all(gf_mul(e, xd[j]) == s[j] for j in range(32)):
            c[n - 1 - d] ^= e
            return [TO_DUAL[b] for b in c] if dual else c
    return None


def crc16_ccitt(data: bytes) -> int:
    # remainder of (M(x) x^16 + FFFF x^(8 len)) / (x^16 + x^12 + x^5 + 1)
    m = (int.from_bytes(data, "big") << 16) ^ (0xFFFF << (8 * len(data)))
    g = 0x11021
    for i in range(m.bit_length() - 1, 15, -1):
        if m >> i & 1:
            m ^= g << (i - 16)
    return m


def randomizer(n: int) -> bytes:
    # h(x) = x^8 + x^7 + x^5 + x^3 + 1: a[k] = a[k-1] + a[k-3] + a[k-5] + a[k-8], first 8 bits ones
    a = [1] * 8
    while len(a) < 8 * n:
        k = len(a)
        a.append(a[k - 1] ^ a[k - 3] ^ a[k - 5] ^ a[k - 8])
    return bytes(int("".join(map(str, a[i:i + 8])), 2) for i in range(0, 8 * n, 8))


def xor(a: bytes, b: bytes) -> bytes:
    return bytes(x ^ y for x, y in zip(a, b))


G1 = [int(c) for c in format(0o171, "07b")]
G2 = [int(c) for c in format(0o133, "07b")]
CONV_TAIL = [0] * 8 + [0, 1] * 28  # what the baseband sends after a Conv stream


def conv_encode(bits: list[int]) -> list[int]:
    reg, out = [0] * 7, []
    for b in bits:
        reg = [b] + reg[:6]
        out.append(sum(x & y for x, y in zip(G1, reg)) & 1)
        out.append((sum(x & y for x, y in zip(G2, reg)) & 1) ^ 1)
    return out


def viterbi(chan: list[int]) -> list[int]:
    # hard decision, 64 states (the last 6 inputs), traceback from the best end state
    outputs = {}
    for state in range(64):
        for b in (0, 1):
            reg = [b] + [(state >> (5 - i)) & 1 for i in range(6)]
            o1 = sum(x & y for x, y in zip(G1, reg)) & 1
            o2 = (sum(x & y for x, y in zip(G2, reg)) & 1) ^ 1
            outputs[(state, b)] = (o1, o2, ((state >> 1) | (b << 5)))
    inf = 1 << 30
    metric = [0] + [inf] * 63
    history = []
    for k in range(0, len(chan), 2):
        new, back = [inf] * 64, [0] * 64
        for state in range(64):
            if metric[state] >= inf:
                continue
            for b in (0, 1):
                o1, o2, nxt = outputs[(state, b)]
                m = metric[state] + (o1 != chan[k]) + (o2 != chan[k + 1])
                if m < new[nxt]:
                    new[nxt], back[nxt] = m, state
        metric = new
        history.append(back)
    state = metric.index(min(metric))
    out = []
    for back in reversed(history):
        out.append((state >> 5) & 1)
        state = back[state]
    return out[::-1]


def nrzm(bits: list[int]) -> list[int]:
    level, out = 0, []
    for b in bits:
        level ^= b
        out.append(level)
    return out


def check_conv_tail(cases: list[dict]) -> None:
    # One frame as the baseband sends it: NRZ-M, Conv with its flush tail.
    # Two errors in the last 12 coded bits of the frame must still decode.
    rng = random.Random(5)
    for c in cases:
        if c["kind"] != "tm" or c["rs"] != "1":
            continue
        bits = [(b >> (7 - i)) & 1 for b in c["out"] for i in range(8)]
        chan = conv_encode(nrzm(bits) + CONV_TAIL)
        end = 2 * len(bits)
        for pos in rng.sample(range(end - 12, end), 2):
            chan[pos] ^= 1
        dec = viterbi(chan)[:len(bits)]
        back = [dec[0]] + [dec[i] ^ dec[i - 1] for i in range(1, len(dec))]
        check(f"Conv + tail: one TM frame (len={len(c['payload'])}) with 2 errors at its end decodes", back == bits)


def parse_cases(text: str) -> list[dict]:
    cases = []
    for line in text.splitlines():
        if not line.startswith("CASE "):
            continue
        parts = line.split()
        case = {"kind": parts[1]}
        for p in parts[2:]:
            k, _, v = p.partition("=")
            case[k] = v
        case["payload"] = bytes.fromhex(case.get("payload", ""))
        case["out"] = bytes.fromhex(case.get("out", ""))
        case["bits"] = int(case["bits"])
        cases.append(case)
    return cases


def check_tm(c: dict) -> list[str]:
    errs = []
    rs, rand, payload, out = c["rs"] == "1", c["rand"] == "1", c["payload"], c["out"]
    if out[:16] != b"\x55" * 16:
        errs.append("lead-in")
    if out[16:20] != bytes.fromhex("1ACFFC1D"):
        errs.append("ASM")
    block = out[20:]
    if rand:
        block = xor(block, randomizer(len(block)))
    if rs:
        if len(block) != 255:
            errs.append("codeblock length")
        if any(rs_syndromes(list(block), True)):
            errs.append("RS syndromes")
        frame = block[:223]
        data = payload + b"\x55" * (215 - len(payload))
    else:
        frame = block
        data = payload
    hdr = frame[:6]
    version = hdr[0] >> 6
    scid = ((hdr[0] & 0x3F) << 4) | (hdr[1] >> 4)
    vcid = (hdr[1] >> 1) & 7
    ocf = hdr[1] & 1
    status = (hdr[4] << 8) | hdr[5]
    if (version, scid, vcid, ocf) != (0, 0x0AB, 0, 0):
        errs.append(f"header ids {version} {scid:x} {vcid} {ocf}")
    if hdr[2] != int(c["mc"]) or hdr[3] != int(c["vc"]):
        errs.append("frame counts")
    # secondary header 0, synch 0, packet order 0, segment length id 11, FHP 7FF
    if status != (0b00011 << 11) | 0x7FF:
        errs.append(f"data field status {status:04x}")
    if frame[6:6 + len(data)] != data or len(frame) != 6 + len(data) + 2:
        errs.append("data field")
    if crc16_ccitt(frame[:-2]) != int.from_bytes(frame[-2:], "big"):
        errs.append("FECF")
    if c["bits"] != len(out) * 8:
        errs.append("bit count")
    return errs


# Data frame: every parameter, rebuilt here from the standards and compared
# bit for bit. RS parity is taken from the output and checked by syndromes.
RAW, AX25, TM = 0, 4, 5


def crc_x25(data: bytes) -> int:
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0x8408 if crc & 1 else crc >> 1
    return crc ^ 0xFFFF


def crc_bytes(kind: int, data: bytes, wrong: bool) -> bytes:
    if kind == 0:
        return b""
    if kind == 1:
        v, n, order = crc16_ccitt(data), 2, "big"
    elif kind == 2:
        v, n, order = crc_x25(data), 2, "little"
    else:
        import zlib
        v, n, order = zlib.crc32(data), 4, "little"
    if wrong:
        v ^= (1 << (8 * n)) - 1
    return v.to_bytes(n, order)


def rev(b: int) -> int:
    return int(f"{b:08b}"[::-1], 2)


def to_bits(data: bytes, lsb_first: bool = False) -> list[int]:
    return [(b >> (k if lsb_first else 7 - k)) & 1 for b in data for k in range(8)]


def to_bytes(bits: list[int]) -> bytes:
    bits = bits + [0] * (-len(bits) % 8)
    return bytes(int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8))


def g3ruh(bits: list[int]) -> list[int]:
    lfsr, out = 0, []
    for b in bits:
        o = b ^ (lfsr >> 16 & 1) ^ (lfsr >> 11 & 1)
        lfsr = (lfsr << 1) | o
        out.append(o)
    return out


def callsign(call: str, ssid: int, last: bool) -> bytes:
    return bytes((ord(ch) << 1) for ch in call.upper().ljust(6)[:6]) + bytes([0x60 | (ssid << 1) | last])


def frame_header(c: dict, payload_len: int, crc_len: int) -> bytes:
    f, scid, vcid, cnt = int(c["f"]), int(c["scid"]), int(c["vcid"]), int(c["cnt"])
    if f == TM:
        return bytes([(scid >> 4) & 0x3F, ((scid & 15) << 4) | ((vcid & 7) << 1), cnt, cnt, 0x1F, 0xFF])
    if f == AX25:
        return callsign(c["dst"], int(c["dssid"]), False) + callsign(c["src"], int(c["sssid"]), True) + b"\x03\xF0"
    return b""


def check_frame(c: dict) -> list[str]:
    errs = []
    f, rs = int(c["f"]), int(c["c"]) == 2
    pre, pat, crc, wrong = int(c["pre"]), int(c["pat"]), int(c["crc"]), c["wrong"] == "1"
    lsb, sb, sync, scr = c["lsb"] == "1", int(c["sb"]), int(c["sync"]), int(c["scr"])
    payload, out, bits = c["payload"], c["out"], c["bits"]
    crc_len = {0: 0, 1: 2, 2: 2, 3: 4}[crc]

    body = frame_header(c, len(payload), crc_len) + payload
    if f == TM and rs:
        body += b"\x55" * (223 - crc_len - len(body))
    check_field = crc_bytes(crc, body, False)
    frame = body + crc_bytes(crc, body, wrong)
    if wrong and frame[len(body):] == check_field:
        errs.append("wrong CRC passes the check")
    if lsb != (f == AX25):
        frame = bytes(rev(b) for b in frame)

    if f == AX25:
        line = to_bits(bytes([pat]) * pre, True)
        ones = 0
        for b in to_bits(frame, True):
            line.append(b)
            ones = ones + 1 if b else 0
            if ones == 5:
                line.append(0)
                ones = 0
        line += to_bits(b"\x7E\x7E", True)
        level, nrzi = 0, []
        for b in line:
            level ^= b ^ 1
            nrzi.append(level)
        if scr == 2:
            nrzi = g3ruh(nrzi)
        packed = to_bytes(nrzi)
        if scr == 1:
            packed = xor(packed, randomizer(len(packed)))
        if bits != len(nrzi) or to_bits(out)[:bits] != to_bits(packed)[:bits]:
            errs.append("AX.25 bit stream")
        if int(c["prot"]) != pre * 8:
            errs.append("protected bits")
        return errs

    head = bytes([pat]) * pre + (sync & ((1 << sb) - 1)).to_bytes(sb // 8, "big")
    at = len(head)
    if rs:
        n = len(frame) + 32
        coded = out[at:at + n]
        if scr == 1:
            coded = xor(coded, randomizer(n))
        elif scr == 2:
            coded = to_bytes(descramble_g3ruh(to_bits(coded)))
        if coded[:len(frame)] != frame:
            errs.append("RS data part")
        if any(rs_syndromes(list(coded), f == TM)):
            errs.append("RS syndromes")
        frame = coded
    data = frame
    if scr == 1:
        data = xor(data, randomizer(len(data)))
    elif scr == 2:
        data = to_bytes(g3ruh(to_bits(data)))
    want = head + data
    if bits != len(want) * 8 or out != want:
        errs.append(f"stream ({bits} bits, want {len(want) * 8})")
    if int(c["prot"]) != pre * 8 + sb:
        errs.append("protected bits")
    return errs


def descramble_g3ruh(bits: list[int]) -> list[int]:
    lfsr, out = 0, []
    for b in bits:
        out.append(b ^ (lfsr >> 16 & 1) ^ (lfsr >> 11 & 1))
        lfsr = (lfsr << 1) | b
    return out


GR_HELPER = r"""
import json, os, sys, time
try:
    import pmt
    from gnuradio import gr, blocks
    from satellites.components.deframers import ccsds_rs_deframer, ccsds_concatenated_deframer
except Exception as e:
    print(json.dumps({"skip": str(e)})); sys.stdout.flush(); os._exit(0)

def conv(bits):
    reg = [0] * 7
    g1 = [int(c) for c in format(0o171, "07b")]
    g2 = [int(c) for c in format(0o133, "07b")]
    out = []
    for b in bits:
        reg = [b] + reg[:6]
        out.append(sum(x & y for x, y in zip(g1, reg)) & 1)
        out.append((sum(x & y for x, y in zip(g2, reg)) & 1) ^ 1)
    return out

jobs = json.load(open(sys.argv[1]))
res = []
for job in jobs:
    data = bytes.fromhex(job["bits"])
    bits = [(b >> (7 - i)) & 1 for b in data for i in range(8)]
    # Four copies with idle between them: the Viterbi decoder in gr-satellites
    # needs a while to settle and does not always flush at the end of a stream.
    bits = ([0, 1] * 1000 + bits) * 4 + [0, 1] * 6000
    if job.get("diff"):
        # NRZ-M in front of the encoder, as the baseband does it
        level, out = 0, []
        for b in bits:
            level ^= b
            out.append(level)
        bits = out
    if job["conv"]:
        bits = conv(bits)
    soft = [1.0 if b else -1.0 for b in bits]
    # gr-satellites' streaming Viterbi sometimes drops a whole run; try again
    for attempt in range(4):
        tb = gr.top_block()
        src = blocks.vector_source_f(soft, False)
        if job["conv"]:
            d = ccsds_concatenated_deframer(frame_size=job["frame_size"], rs_en=job["rs"], rs_basis="dual",
                                            scrambler="CCSDS" if job["scrambler"] else "none",
                                            precoding="differential" if job.get("diff") else None)
        else:
            d = ccsds_rs_deframer(frame_size=job["frame_size"], rs_en=job["rs"], rs_basis="dual",
                                  scrambler="CCSDS" if job["scrambler"] else "none")
        dbg = blocks.message_debug()
        tb.connect(src, d)
        tb.msg_connect((d, "out"), (dbg, "store"))
        tb.start()
        tb.wait()
        time.sleep(0.5)
        tb.stop()
        tb.wait()
        frames = [bytes(pmt.u8vector_elements(pmt.cdr(dbg.get_message(i)))).hex() for i in range(dbg.num_messages())]
        if frames:
            break
    res.append(frames)
print(json.dumps({"frames": res})); sys.stdout.flush(); os._exit(0)
"""


def gr_crosscheck(cases: list[dict]) -> None:
    jobs, expect, names = [], [], []
    for c in cases:
        if c["kind"] == "tm" and len(c["payload"]) > 0:
            rs, rand = c["rs"] == "1", c["rand"] == "1"
            frame_size = 223 if rs else 6 + len(c["payload"]) + 2
            block = c["out"][20:]
            if rand:
                block = xor(block, randomizer(len(block)))
            for conv in (False, True):
                if conv and not rs:
                    continue  # gr-satellites' concatenated deframer is set up for RS here
                jobs.append({"kind": "tm", "bits": c["out"].hex(), "frame_size": frame_size, "rs": rs,
                             "scrambler": rand, "conv": conv})
                expect.append(block[:frame_size].hex())
                names.append(f"gr-satellites decodes CCSDS TM rs={int(rs)} rand={int(rand)} conv={int(conv)} "
                             f"len={len(c['payload'])}")
            if rs:
                # gr-satellites undoes NRZ-M after its Viterbi decoder
                jobs.append({"kind": "tm", "bits": c["out"].hex(), "frame_size": frame_size, "rs": rs,
                             "scrambler": rand, "conv": True, "diff": True})
                expect.append(block[:frame_size].hex())
                names.append(f"gr-satellites decodes CCSDS TM with NRZ-M before Conv rand={int(rand)} "
                             f"len={len(c['payload'])}")
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump(jobs, f)
        path = f.name
    try:
        run = subprocess.run([sys.executable, "-c", GR_HELPER, path], capture_output=True, text=True, timeout=600)
    finally:
        os.unlink(path)
    lines = [ln for ln in run.stdout.splitlines() if ln.startswith("{")]
    if not lines:
        check("gr-satellites cross-check ran", False)
        print(run.stdout[-2000:], run.stderr[-2000:])
        return
    out = json.loads(lines[-1])
    if "skip" in out:
        print(f"note: GNU Radio / gr-satellites not available ({out['skip']}), no outside decoder check")
        return
    # Decoded copies must be right; without RS gr-satellites also emits
    # whatever follows a false ASM match, so there one right copy is enough.
    for name, want, got, job in zip(names, expect, out["frames"], jobs):
        if job.get("rs", True):
            ok = len(got) >= 1 and all(g == want for g in got)
        else:
            ok = want in got
        check(name, ok)


def main() -> int:
    with tempfile.TemporaryDirectory() as td:
        exe = Path(td) / "satcore_test"
        build = subprocess.run(
            ["g++", "-std=c++17", "-O1", "-g", "-Wall", "-Wextra", "-Werror",
             "-fsanitize=address,undefined", "-fno-sanitize-recover=undefined", f"-I{APP}", f"-I{COMMON}",
             str(HERE / "test_satcore.cpp"), str(APP / "satcore.cpp"),
             "-o", str(exe)],
            capture_output=True, text=True)
        if build.returncode != 0:
            print(build.stderr)
            return 1
        run = subprocess.run([str(exe)], capture_output=True, text=True)
        print("\n".join(ln for ln in run.stdout.splitlines() if not ln.startswith("PASS")))
        if run.stderr:
            print(run.stderr, end="")
        cpp_ok = run.returncode == 0 and not run.stderr
        cases_run = subprocess.run([str(exe), "cases"], capture_output=True, text=True)
        if cases_run.returncode != 0 or cases_run.stderr:
            print(cases_run.stderr)
            return 1
        cases = parse_cases(cases_run.stdout)

    rnd = next(c for c in cases if c["kind"] == "randomizer")["out"]
    check("randomizer = the x^8+x^7+x^5+x^3+1 sequence",
          rnd == randomizer(len(rnd)) and rnd[:8] == bytes.fromhex("FF480EC09A0D70BC"))

    check("dual basis from the trace matches the CCSDS conversion matrix (8D EF EC 86 FA 99 AF 7B)",
          [TO_DUAL[1 << (7 - i)] for i in range(8)] == [0x8D, 0xEF, 0xEC, 0x86, 0xFA, 0x99, 0xAF, 0x7B])

    frame_cases: list[dict] = []
    for c in cases:
        k = c["kind"]
        if k == "tm":
            errs = check_tm(c)
            check(f"CCSDS TM rs={c['rs']} rand={c['rand']} len={len(c['payload'])}: {errs or 'ok'}", not errs)
        elif k == "rs":
            dual = c["dual"] == "1"
            cw = list(c["out"])
            ok = cw[:len(c["payload"])] == list(c["payload"]) and not any(rs_syndromes(cw, dual))
            check(f"RS(255,223) {'dual' if dual else 'conventional'} k={len(c['payload'])}: 32 syndromes zero", ok)
            bad = list(cw)
            pos = (len(cw) * 7) // 11
            bad[pos] ^= 0x5C
            check(f"RS {'dual' if dual else 'conventional'} k={len(c['payload'])}: one wrong byte found and fixed",
                  any(rs_syndromes(bad, dual)) and rs_fix_one(bad, dual) == cw)
        elif k == "frame":
            errs = check_frame(c)
            what = " ".join(f"{key}={c[key]}" for key in ("f", "c", "pre", "pat", "crc", "wrong", "lsb", "sb", "scr", "scid", "vcid", "cnt"))
            check(f"Data frame {what} len={len(c['payload'])}: {errs or 'ok'}", not errs)
            frame_cases.append(c)

    check("Data frame: every parameter appears in the cases",
          {c["crc"] for c in frame_cases} >= {"0", "1", "2", "3"} and {c["scr"] for c in frame_cases} >= {"0", "1", "2"}
          and {c["sb"] for c in frame_cases} >= {"0", "8", "16", "24", "32"} and "1" in {c["wrong"] for c in frame_cases}
          and {c["lsb"] for c in frame_cases} == {"0", "1"} and {c["pat"] for c in frame_cases} >= {"85", "170", "0", "126"})
    check_conv_tail(cases)
    gr_crosscheck(cases)

    passed = sum(ok for _, ok in results)
    print(f"Python part: {passed}/{len(results)} PASS")
    return 0 if cpp_ok and passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
