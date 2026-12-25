#!/usr/bin/env python3
"""Layout check for the Satellite TX screens, for when nobody can look at them.

Reads the widget rectangles of the main screen and the Data frame screen
from ui_satellite_tx.hpp (sizes as Mayhem's widgets compute them) and the
label table from ui_satellite_tx.cpp, and fails if two of them overlap or
one leaves the 240 x 304 area under the title bar. Also checks that the
texts fit their fields and lines, and a few rules in the source: red Data
frame settings are never saved, a framing change restores the standard
frame, a red profile does not survive a restart.

Run: python3 tools/test_ui_layout.py (exit 1 on any failure).
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

APP = Path(__file__).resolve().parent.parent / "firmware" / "application" / "external" / "satellite_tx"
WIDTH, HEIGHT = 240, 304  # 320 minus the 16 px title bar
FONT_W = 8


def num(expr: str) -> int:
    if not re.fullmatch(r"[\d\s*+\-]+", expr):
        raise ValueError(f"not a plain number: {expr!r}")
    return int(eval(expr))  # digits and + - * only, checked above


def first_group(text: str, start: int) -> tuple[str, int]:
    """Text inside the brace group that opens at text[start]."""
    depth = 0
    for i in range(start, len(text)):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return text[start + 1:i], i + 1
    raise ValueError("unbalanced braces")


def rects(header: str, labels: str = "") -> list[tuple[str, int, int, int, int]]:
    out = []
    for col, y, text in re.findall(r"\{(\d+), (\d+), \"([^\"]*)\"\}", labels):
        out.append((f"label '{text}'", int(col) * FONT_W, int(y), FONT_W * len(text), 16))

    kinds = "OptionsField|NumberField|Text|Button|Checkbox|FrequencyField|ProgressBar|FrameRows"
    for m in re.finditer(rf"\n    ({kinds}) (\w+)\{{", header):
        kind, name = m.group(1), m.group(2)
        body, _ = first_group(header, m.end() - 1)
        inner, rest_at = first_group(body, 0)
        nums = [p.strip() for p in inner.split(",")]
        rest = body[rest_at:].lstrip(", ")
        if kind in ("Text", "Button", "ProgressBar", "FrameRows"):
            x, y, w, h = (num(v) for v in nums)
        else:
            x, y = num(nums[0]), num(nums[1])
            if kind == "FrequencyField":
                w, h = 10 * FONT_W, 16
            elif kind == "Checkbox":
                length = num(rest.split(",")[0])
                small = rest.rstrip().endswith("true")
                w, h = FONT_W * length + (16 if small else 24), (16 if small else 24)
            else:
                w, h = FONT_W * num(rest.split(",")[0]), 16
        out.append((name, x, y, w, h))
    return out


def mayhem_next(rs: list, start: str, key: str) -> str | None:
    """FocusManager::update() in firmware/common/ui_focus.cpp: the focusable
    widget with the lowest distance score in that direction."""
    sx, sy, sw, sh = next(r[1:] for r in rs if r[0] == start)
    best = None
    for name, x, y, w, h in rs:
        if name == start:
            continue
        gap = {"R": x - (sx + sw), "L": sx - (x + w), "D": y - (sy + sh), "U": sy - (y + h)}[key]
        if gap < 0:
            continue
        if key in "RL":
            score = (abs((y + h // 2) - (sy + sh // 2)) + 1) ** 2 * (gap + 1)
        else:
            score = (abs((x + w // 2) - (sx + sw // 2)) + 1) * (gap + 1) ** 2
        if best is None or score < best[0]:
            best = (score, name)
    return best[1] if best else None


def app_key(order: list, rs: dict, focus: str, key: str, hidden: set) -> str | None:
    """SatelliteTxView::on_key(): walk the children in add_children() order.
    None means the key goes on to Mayhem's own search."""
    vertical, step = key in "UD", -1 if key in "UL" else 1
    here = rs[focus]
    pick = None
    i = order.index(focus) + step
    while 0 <= i < len(order):
        w = order[i]
        i += step
        if w in hidden or w not in rs:
            continue
        if not vertical:
            return w
        if rs[w][1] == here[1]:
            continue
        if pick and rs[w][1] != rs[pick][1]:
            break
        if not pick or abs(rs[w][0] - here[0]) < abs(rs[pick][0] - here[0]):
            pick = w
    if pick:
        return pick
    return None if step < 0 else focus


def body_of(source: str, signature: str) -> str:
    at = source.index(signature)
    return first_group(source, source.index("{", at + len(signature) - 1))[0]


def main() -> int:
    header = (APP / "ui_satellite_tx.hpp").read_text()
    source = (APP / "ui_satellite_tx.cpp").read_text()
    satcore = (APP / "satcore.cpp").read_text()
    fails = 0
    total = 0

    def check(name: str, ok: bool) -> None:
        nonlocal fails, total
        total += 1
        if not ok:
            fails += 1
            print(f"FAIL {name}")

    main_part = header[header.index("class SatelliteTxView : public View"):]
    frame_part = header[header.index("class DataFrameView"):header.index("class SatelliteTxView : public View")]
    labels = re.search(r"static const Label labels\[\] = \{(.*?)\n    \};", source, re.S).group(1)
    screens = {"main": rects(main_part, labels), "Data frame": rects(frame_part)}
    check("found the widgets (at least 30 rectangles on the main screen)", len(screens["main"]) >= 30)
    check("Data frame: the parameter list and the Defaults button", len(screens["Data frame"]) == 2)
    for screen, rs in screens.items():
        for name, x, y, w, h in rs:
            check(f"{screen}: {name} inside {WIDTH} x {HEIGHT} ({x},{y} {w}x{h})",
                  x >= 0 and y >= 0 and x + w <= WIDTH and y + h <= HEIGHT)
        for i, (a, ax, ay, aw, ah) in enumerate(rs):
            for b, bx, by, bw, bh in rs[i + 1:]:
                overlap = ax < bx + bw and bx < ax + aw and ay < by + bh and by < ay + ah
                check(f"{screen}: {a} and {b} do not overlap", not overlap)

    rs = screens["main"]
    widths = {name: w // FONT_W for name, _, _, w, _ in rs}
    # a label and the field after it keep one character apart ("ShapeRRC 0.35")
    for name, x, y, w, h in rs:
        if not (name.startswith("label") or name.endswith("_label")):
            continue
        after = [bx for b, bx, by, bw, bh in rs if by == y and bx >= x + w and b != name]
        if after:
            check(f"main: {name} has a space before the next field", min(after) - (x + w) >= FONT_W)

    def strings(array: str, text: str = source) -> list[str]:
        m = re.search(rf"{array}\[[^\]]*\] = \{{(.*?)\}};", text, re.S)
        return re.findall(r"\"([^\"]*)\"", m.group(1))

    for array, field in (("framing_names", "options_framing"), ("coding_names", "options_coding"),
                         ("shape_names", "options_shape")):
        for s in strings(array):
            check(f"'{s}' fits {field}", len(s) <= widths[field])
    # Bitrate = symbol rate x 1 to 4 bits per symbol
    rates = re.search(r"data_rates\[\] = \{(.*?)\};", source, re.S).group(1)
    for r in re.findall(r"\d+", rates):
        top = int(r) * (1 if int(r) > 100000 else 4)  # above 100 kBd only FSK
        check(f"bitrate {top} fits options_rate", len(str(top)) <= widths["options_rate"])
    # 200 kBd, 60 s, 400 kHz, 20 repeats
    check("worst summary line fits", len("200000 Bd 60000ms bw 999k x20") <= widths["text_summary"])
    lines = (re.findall(r"text_status\.set\(\"([^\"]*)\"", source) + re.findall(r"status\(\"([^\"]*)\"\)", source)
             + re.findall(r"note = \"([^\"]*)\"", source) + strings("reasons"))
    # "%" takes a number: 5 digits for milliseconds (60 s cap), 4 for the rest
    lines += [s.replace("%", "99999" if "ms" in s else "9999") for s in re.findall(r"fmt\(\"([^\"]*)\"", source)]
    for s in lines:
        check(f"status '{s}' fits a line", len(s) <= 30)
    for s in re.findall(r"text_hint\.set\(\"([^\"]*)\"", source):
        check(f"hint '{s}' fits a line", len(s) <= 30)
    for s in strings("level_words"):
        check(f"'4096/4096 b {s}' fits a line", len("4096/4096 b " + s) <= 30)
    for s in strings("profiles", satcore) + ["Manual"]:
        check(f"'Frame: {s}' fits button_frame", len("Frame: " + s) <= widths["button_frame"])
    for s in strings("outcome_words"):
        check(f"'{s}' fits a line", len(s) <= 30)

    # Data frame rows: the longest label and the longest value share a line
    values = (strings("error_names") + strings("crc_names") + strings("scrambler_names") + strings("line_names")
              + strings("profiles", satcore) + ["Manual", "Inverted", "Normal", "MSB first", "LSB first", "DEADBEEF",
                                                 "128 flags", "128 B", "N0CALL-15", "1023", "-50.0 kHz", "-2000 Hz/s",
                                                 "off"])
    row_labels = strings("row_labels")
    longest = max(map(len, row_labels)) + 1 + max(map(len, values))
    check(f"Data frame: longest label + longest value = {longest} characters fit 30", longest <= 30)
    rows = re.search(r"enum class Row : uint8_t \{(.*?)COUNT", header, re.S).group(1)
    row_count = len(re.findall(r"\w+,", rows))
    check("one label per Data frame row", len(row_labels) == row_count)
    # CCSDS rows and AX.25 callsign rows never show together; past the lines
    # the list has to scroll
    most = row_count - 2
    visible = int(re.search(r"visible_rows = (\d+);", header).group(1))
    fr = next(r for r in screens["Data frame"] if r[0] == "rows")
    check(f"Data frame: {visible} lines and two summary lines fit the list ({fr[4]} px)", visible * 16 + 2 * 16 + 2 <= fr[4])
    paint = body_of(source, "void FrameRows::paint(Painter& painter)")
    check(f"Data frame: {most} rows on {visible} lines scroll with the selection",
          most <= visible or ("top_ + visible_rows" in paint and "selected_ < top_" in paint))

    # Arrow keys: every field of the main screen can be reached. Mayhem's
    # own search alone skips some (a full-width button scores better than
    # a narrow field beside it), so the app moves the focus by a grid.
    focusable = [r for r in rs if re.search(rf"\n    (OptionsField|NumberField|Button|Checkbox|FrequencyField) {r[0]}\{{", main_part)]
    names = [r[0] for r in focusable]
    f, seen = names[0], [names[0]]
    while (f := mayhem_next(focusable, f, "D")) is not None:
        seen.append(f)
    print(f"  Down from the top with Mayhem's search alone skips: {', '.join(n for n in names if n not in seen)}")
    on_key = body_of(source, "bool SatelliteTxView::on_key(const KeyEvent key)")
    check("the arrows walk the children and skip hidden and unfocusable ones",
          "children()" in on_key and "w->hidden() || !w->focusable()" in on_key)
    ctor_src = source[source.index("SatelliteTxView::SatelliteTxView(NavigationView& nav)"):]
    order = re.findall(r"&(\w+)", re.search(r"add_children\(\{(.*?)\}\);", ctor_src, re.S).group(1))
    where = {r[0]: (r[1], r[2]) for r in focusable}
    reading = sorted(names, key=lambda c: (where[c][1], where[c][0]))
    check("the focusable widgets are added in reading order", [c for c in order if c in where] == reading)
    # deviation is hidden for the PSK family and CW, shown for FSK, AFSK and PM
    for hidden in (set(), {"field_deviation"}):
        shown = [c for c in reading if c not in hidden]
        what = "with deviation" if not hidden else "without deviation"
        f, right = shown[0], [shown[0]]
        while (n := app_key(order, where, f, "R", hidden)) not in (None, f):
            f = n
            right.append(f)
        check(f"{what}: Right from the top visits every field once, in reading order", right == shown)
        f, left = shown[-1], [shown[-1]]
        while (n := app_key(order, where, f, "L", hidden)) is not None:
            f = n
            left.append(f)
        check(f"{what}: Left from TX visits every field back to Region", left == shown[::-1])
        lines = sorted({where[c][1] for c in shown})
        for c in shown:
            for key in "UD":
                n = app_key(order, where, c, key, hidden)
                row = lines.index(where[c][1]) + (1 if key == "D" else -1)
                if n is None:
                    check(f"{what}: only the top row hands Up on to Mayhem (to the back button)", row < 0)
                elif n == c:
                    check(f"{what}: only the bottom row stays on Down", row >= len(lines))
                else:
                    near = min((abs(where[x][0] - where[c][0]), where[x][0]) for x in shown if where[x][1] == lines[row])
                    check(f"{what}: {key} from {c} goes to the nearest field of the next row ({n})",
                          where[n][1] == lines[row] and abs(where[n][0] - where[c][0]) == near[0])
            check(f"{what}: Left from {c} hands on to Mayhem only on Region",
                  (app_key(order, where, c, "L", hidden) is None) == (c == shown[0]))
    enc = body_of(source, "bool SatelliteTxView::on_encoder(const EncoderEvent delta)")
    check("the encoder on the Frame button steps the profile (as on the Data frame screen)",
          "button_frame.has_focus()" in enc and "row_step(Row::Profile, delta)" in enc and "tx_active" in enc)
    check("the Frame button shows the profile", '"Frame: " + row_value(Row::Profile)' in source)
    check("no profile on Morse and Carrier", "framed() || is_prbs(" in enc and '"Data frame: n/a"' in source)

    # Modulation table and presets: the count matches, each preset points at
    # its own modulation, and a rate in its name is the bit rate.
    # an empty name keeps the number of a removed modulation (4FSK)
    mods = re.findall(r'\{"([^"]*)", Mod::(\w+),', source[source.index("modulation_table[modulation_count] = {"):])
    count = int(re.search(r"modulation_count = (\d+);", header).group(1))
    table = source[source.index("modulation_table[modulation_count] = {"):source.index("};", source.index("modulation_table[modulation_count] = {"))]
    mods = mods[:table.count('{"')]
    check(f"modulation table has modulation_count = {count} entries", table.count('{"') == count)
    check("pi/4-DQPSK, 32APSK, 4FSK and PCM/PSK/PM are gone",
          "pi/4" not in table and "32APSK" not in table and "4FSK" not in table and '"PCM/PSK/PM"' not in table)
    check("PCM/PSK/PM keeps its slot (saved index 11)", [m for m, _ in mods][11] == "" and [m for m, _ in mods][10] == "PCM/PM")
    preset_part = source[source.index("presets[preset_count] = {"):source.index("};", source.index("presets[preset_count] = {"))]
    check("the 3 removed presets are gone",
          all(p not in preset_part for p in ("8PSK 28k8 raw", "16APSK 38k4 raw", "AX.25 BPSK 1200", "PCM/PSK/PM")))
    check(f"preset_count = {preset_part.count('{"')} presets",
          int(re.search(r"preset_count = (\d+);", header).group(1)) == preset_part.count('{"'))
    check("no subcarrier left in the app", "subcarrier" not in source and "subcarrier" not in header)
    check("the removed slot is not offered", "if (modulation_table[i].name[0]) add(" in source)
    bps = {"FSK": 1, "AFSK": 1, "BPSK": 1, "QPSK": 2, "OQPSK": 2, "PSK8": 3, "APSK16": 4, "QAM16": 4, "PM": 1, "CW": 1}
    alias = {"FSK": ("GMSK", "GFSK", "FSK"), "CW": ("CW", "Carrier")}
    for name, index, rate in re.findall(r'\{"([^"]+)", (\d+), (\d+), ', source[source.index("presets[preset_count] = {"):]):
        label, mod = mods[int(index)]
        words = alias.get(mod, (label,))
        check(f"preset '{name}' uses {label}", any(w in name for w in words))
        for whole, tenth in re.findall(r"(?<![\w.\-])(\d+)(?:k(\d))?(?![\w.]| s)", name):
            shown = int(whole) * 1000 + int(tenth) * 100 if tenth else int(whole)
            check(f"preset '{name}': {shown} = {rate} Bd x {bps[mod]} bit", shown == int(rate) * bps[mod])

    # The radio keeps the old region's frequency, gain and amp until it is
    # reconfigured, so a region change must end a running TX first.
    region_handler = re.search(r"options_region\.on_change = .*?\n    \};", source, re.S)
    check("region change during TX calls stop_tx()", bool(region_handler) and "stop_tx()" in region_handler.group(0))

    bindings = body_of(source, "SettingBindings SatelliteTxView::bindings()")
    for red in ("error_setting", "error_bits", "wrong_crc"):
        check(f"red setting {red} is not saved", red not in bindings and f"&{red}" not in header)
    for kept in ("profile_setting", "preamble_setting", "pattern_setting", "crc_setting", "bit_order_setting",
                 "polarity_setting", "sync_setting", "scid_setting", "vcid_setting", "counter_setting", "dst_setting",
                 "src_setting", "scrambler_setting", "doppler_setting", "drift_setting", "bitrate_setting",
                 "rate_setting"):
        check(f"Data frame setting {kept} is saved", f"&SatelliteTxView::{kept}" in bindings)
    keys = re.findall(r"\{\"(\w+)\", &SatelliteTxView::", bindings)
    check("settings keys are unique", len(keys) == len(set(keys)))
    rebuild = body_of(source, "void SatelliteTxView::rebuild()")
    check("a framing change restores the standard frame",
          re.search(r"if \(framing_setting != frame_framing\) \{\s*frame_framing = framing_setting;\s*frame_defaults\(\);", rebuild)
          is not None)
    defaults = body_of(source, "void SatelliteTxView::frame_defaults(bool keep_identity)")
    for field in ("error_setting = 0", "wrong_crc = false", "sync_setting.clear()", "crc_setting", "scid_setting",
                  "vcid_setting", "counter_setting", "dst_setting", "src_setting", "doppler_setting = drift_setting = 0"):
        check(f"frame_defaults() resets {field.split()[0]}", field in defaults)
    dtor = body_of(source, "void SatelliteTxView::clean_for_file()")  # the destructor and save_now() use it
    check("a red profile is dropped before the settings are written",
          "profile_saved" in dtor and "frame_defaults(" in dtor)
    check("a hand-typed red sync word is not written either", "row_level(Row::Sync) == corrupted" in dtor)
    level = body_of(source, "Level SatelliteTxView::row_level(Row row) const")
    sync = level[level.index("case Row::Sync:"):level.index("case Row::Scid:")]
    check("the inverted standard sync word is red", "~sf.sync" in sync and "corrupted" in sync)
    applies = body_of(source, "bool SatelliteTxView::profile_applies(uint32_t index) const")
    check("profiles that change nothing are skipped (sync, CRC, polarity)",
          "profile_wrong_sync" in applies and "profile_wrong_crc" in applies and "profile_invert" in applies)
    check("LEO Doppler is skipped where Doppler is not available", "profile_doppler) && !can_doppler()" in applies)
    rows_fn = body_of(source, "uint8_t SatelliteTxView::frame_rows(Row* rows) const")
    check("the Doppler rows show only where Doppler is available",
          re.search(r"case Row::Doppler:\s*on = can_doppler\(\);", rows_fn) is not None
          and re.search(r"case Row::Drift:\s*case Row::Pass:\s*on = can_doppler\(\) && continuous\(\) == \(r == Row::Pass\);",
                        rows_fn) is not None)
    can = body_of(source, "bool SatelliteTxView::can_doppler() const")
    types = (APP.parent.parent.parent / "common" / "satellite_tx_types.hpp").read_text(encoding="utf-8")
    mask = re.search(r"doppler_mods = (.*?);", types, re.S).group(1)
    check("Doppler on FSK, AFSK and PM only",
          "doppler_mods >>" in can and sorted(re.findall(r"Mod::(\w+)", mask)) == ["AFSK", "FSK", "PM"])
    tx = body_of(source, "void SatelliteTxView::start_tx()")
    check("Doppler goes out only when the link allows it",
          tx.count("l.doppler ?") == 1 and "l.doppler && !cont ?" in tx and "l.doppler && cont ? pass_setting" in tx)
    # continuous TX: CUSTOM only, never saved, capped, and the guard checks the whole pass
    check("continuous needs Repeat 0 and a lab region",
          "return !repeat_setting && lab_region();" in body_of(source, "bool SatelliteTxView::continuous() const"))
    check("Repeat 0 is offered only in a lab region",
          "field_repeat.set_range(!lab_region(), 20);" in body_of(source, "void SatelliteTxView::update_gain_range()"))
    check("continuous is not saved", "if (!repeat_setting) repeat_setting = 1;" in body_of(source, "void SatelliteTxView::clean_for_file()"))
    check("continuous is timed and charged as the 15 min cap",
          "cont ? guard::continuous_cap_ms :" in tx and "guard::check_tx(sw.freq_hz, sw.bw_hz, region, airtime, cont)" in tx)
    check("the pass is swept from -peak to +peak",
          "pass ? -offset : offset, pass ? 2 * offset" in body_of(source, "guard::Sweep SatelliteTxView::sweep("))
    check("continuous: the bar shows the seconds against the 15 min cap",
          "if (tx_continuous) tx_progress.set_value((now - tx_start_ms) / 1000);" in body_of(source, "void SatelliteTxView::check_tx_timeout()")
          and "cont ? ::satellite_tx::max_continuous_s :" in tx)
    check("an early end gives back the time not sent",
          "account_.end(chTimeNow());" in body_of(source, "void SatelliteTxView::stop_tx()"))
    timeout_fn = body_of(source, "void SatelliteTxView::check_tx_timeout()")
    check("no answer from the baseband within a second stops the TX",
          "guard::tx_unanswered(now, tx_start_ms, tx_answered)" in timeout_fn and "TX stopped: baseband refused" in timeout_fn
          and "tx_answered = true;" in body_of(source, "void SatelliteTxView::on_tx_progress(")
          and "tx_answered = false;" in tx)
    # Settings saved at each TX start, cleaned as on exit, live values untouched
    progress_fn = body_of(source, "void SatelliteTxView::on_tx_progress(")
    check("the settings are saved once per TX, when the baseband answers",
          re.search(r"if \(!tx_answered\) \{\s*tx_answered = true;\s*save_now\(\);\s*\}", progress_fn) is not None
          and "save_now" not in tx)
    clean = body_of(source, "void SatelliteTxView::clean_for_file()")
    check("file rules: a red profile goes back to the standard frame, identity kept",
          "!(satcore::profiles[profile_setting].changes & satcore::profile_saved)) frame_defaults(true);" in clean)
    check("file rules: a red sync word is not saved", "if (row_level(Row::Sync) == corrupted) sync_setting.clear();" in clean)
    check("file rules: Repeat 0 is saved as 1", "if (!repeat_setting) repeat_setting = 1;" in clean)
    check("the destructor uses the same rules", "clean_for_file();" in body_of(source, "SatelliteTxView::~SatelliteTxView()"))
    save_fn = body_of(source, "void SatelliteTxView::save_now()")
    kept = set(re.findall(r"\w+", save_fn[save_fn.index("make_tuple("):save_fn.index(");")]))
    restored = set(re.findall(r"\w+", save_fn[save_fn.index("std::tie("):]))
    defaults = body_of(source, "void SatelliteTxView::frame_defaults(bool keep_identity)")
    defaults = re.sub(r"if \(!keep_identity\) \{.*?\}", "", defaults, flags=re.S)  # the identity stays with true
    changed = set(re.findall(r"(\w+) = ", defaults)) | set(re.findall(r"(\w+)\.clear\(\)", defaults))
    changed |= set(re.findall(r"= (\w+_setting) =", defaults)) | {"repeat_setting", "sync_setting"}
    check(f"save_now keeps and puts back every value the rules change ({sorted(changed - kept)} missing)",
          changed <= kept and changed <= restored)
    check("save_now writes through SettingsManager::save, common keys included",
          save_fn.index("clean_for_file();") < save_fn.index("settings_.save();") < save_fn.index("std::tie("))
    shared = (APP.parent.parent / "app_settings.cpp").read_text(encoding="utf-8")
    check("SettingsManager::save() does what the destructor does",
          re.search(r"SettingsManager::~SettingsManager\(\) \{\s*save\(\);\s*\}", shared) is not None
          and re.search(r"void SettingsManager::save\(\) \{\s*copy_from_radio_model\(settings_\);\s*save_settings\(app_name_, bindings_\);",
                        shared) is not None)
    check("continuous: the cap ends it with its own message",
          'status("TX stopped: 15 min cap")' in body_of(source, "void SatelliteTxView::on_tx_progress("))
    check("the guard sweep follows the same rule", body_of(source, "guard::Sweep SatelliteTxView::sweep(").count("l.doppler ?") == 2)
    # profiles are the standard frame plus damage: identity stays, Doppler is 0 unless set
    profile = body_of(source, "void SatelliteTxView::apply_profile(uint32_t index)")
    check("a profile keeps callsigns, SCID, VCID and counter", "frame_defaults(true)" in profile)
    check("Doppler defaults to off", re.search(r"uint32_t doppler_setting\{0\}", header) and
          re.search(r"uint32_t drift_setting\{0\}", header))
    prompt = body_of(source, "void SatelliteTxView::row_select(Row row)")
    check("the keyboard edits a copy, Back keeps the old value", "edit_text = " in prompt and
          "text_prompt(nav_, edit_text" in prompt)
    check("a sync word of half a byte is refused", "if (n & 1) return;" in prompt and prompt.index("if (n & 1) return;") < prompt.index("sync_setting.clear()"))
    flags = body_of(source, "uint8_t SatelliteTxView::flags() const")
    check("polarity is in the flags check_link() sees", "flag::invert" in flags)
    start = body_of(source, "void SatelliteTxView::start_tx()")
    check("start_tx() sends the checked flags unchanged", "flag::invert" not in start and "l.flags," in start)
    check("the TX guard sees the Doppler walk", "sweep(frequency, l)" in start and "sw.freq_hz" in start)
    ctor = source[source.index("SatelliteTxView::SatelliteTxView(NavigationView& nav)"):source.index("SatelliteTxView::~SatelliteTxView()")]
    children = re.findall(r"&\w+", re.search(r"add_children\(\{(.*?)\}\);", ctor, re.S).group(1))
    check(f"each widget is added once ({len(children)})", len(children) == len(set(children)))
    check("an unknown region also drops the gain", re.search(r"if \(!region_found\) \{[^}]*gain_setting = 0;", ctor))
    check_settings = body_of(source, "void SatelliteTxView::check_frame_settings()")
    check("a saved profile is checked when loading", "profile_saved" in check_settings)
    check("line code from the file is range-checked", "&SatelliteTxView::line_setting, 2, 0" in check_settings)
    check("Doppler from the file is range-checked", "doppler_setting = 0" in check_settings
          and "drift_setting = 0" in check_settings)
    frame_code = source[source.index("FrameRows::FrameRows"):]
    check("the Data frame screen never starts a TX", "start_tx" not in frame_code)
    check("shape list: None, Gauss 0.5, Half-cos, RRC 0.35", strings("shape_names") == ["None", "Gauss 0.5", "Half-cos", "RRC 0.35"])
    check("saved Gauss 0.3, RRC 0.2 and RRC 0.5 load as Gauss 0.5 and RRC 0.35",
          "shape_setting = (uint32_t)Shape::GaussBT05" in ctor and "shape_setting = (uint32_t)Shape::RRC035" in ctor)
    check("saved TC, AX100 or 4FSK fall back to the first preset",
          "Framing::RemovedTc" in ctor and "Framing::RemovedAx100" in ctor and "name[0]" in ctor)
    check("fresh install and unknown region fall back to CUSTOM",
          'fallback_region = find_region("CUSTOM")' in source and 'region_name{"CUSTOM"}' in header)

    print(f"{total - fails}/{total} PASS")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
