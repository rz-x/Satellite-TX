"""Puts generated tables into proc_satellite_tx.cpp, for the gen_*_table.py scripts."""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
PROC = REPO / "firmware" / "baseband" / "proc_satellite_tx.cpp"


def table(name: str, text: str | None = None) -> re.Match:
    """The definition of the array `name`: group 1 up to the brace, group 2 the values."""
    text = PROC.read_text(encoding="utf-8") if text is None else text
    found = list(re.finditer(rf"(constexpr \w+ {name}(?:\[\d+\])+ = )\{{(.*?)\}};", text, re.S))
    if len(found) != 1:
        raise SystemExit(f"{name}: {len(found)} definitions in {PROC}, expected 1")
    return found[0]


def update(tables: dict[str, tuple[str, str]], constants: dict[str, int] | None = None) -> int:
    """tables: name -> (declaration up to the =, values). With --check nothing is written.
    constants: the sizes the modulator uses; they are written by hand and have to agree."""
    old = text = PROC.read_text(encoding="utf-8")
    for name, value in (constants or {}).items():
        if f"constexpr uint32_t {name} = {value};" not in text:
            raise SystemExit(f"{name} in {PROC} is not {value}")
    for name, (declaration, values) in tables.items():
        m = table(name, text)
        text = f"{text[:m.start()]}{declaration} = {{\n{values}}};{text[m.end():]}"
    # the pinned clang-format: the file has to pass the upstream format check
    text = subprocess.run([str(REPO / "tools" / "clang-format.sh"), "--style=file", f"--assume-filename={PROC}"],
                          input=text, capture_output=True, text=True, check=True, cwd=REPO).stdout
    if "--check" in sys.argv:
        print("tables are up to date" if text == old else f"STALE: {PROC}")
        return 0 if text == old else 1
    PROC.write_text(text, encoding="utf-8")
    print(f"wrote {PROC}")
    return 0
