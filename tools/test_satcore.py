#!/usr/bin/env python3
"""Host test runner for satcore: builds test_satcore.cpp with the system
g++ (no ARM toolchain needed) and runs it. Exit 0 = all pass.
"""
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
APP = HERE.parent / "firmware" / "application" / "external" / "satellite_tx"


def main() -> int:
    with tempfile.TemporaryDirectory() as td:
        exe = Path(td) / "satcore_test"
        build = subprocess.run(
            ["g++", "-std=c++17", "-O1", "-Wall", "-Wextra", "-Werror",
             "-fsanitize=address,undefined", f"-I{APP}",
             str(HERE / "test_satcore.cpp"), str(APP / "satcore.cpp"),
             "-o", str(exe)],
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
