"""Builds the keyboard's firmware, always the same file from the same source:

    python firmware/build.py Pepinot.uf2

Needs arduino-cli with exactly the core and libraries below (README.md has the commands).
"""
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

WANTED = {"rp2040:rp2040": "6.4.0", "U8g2": "2.36.19", "Adafruit NeoPixel": "1.15.6"}  # the core brings TinyUSB itself
FQBN = "rp2040:rp2040:seeed_xiao_rp2040:usbstack=tinyusb"
SKETCH = Path(__file__).resolve().parent / "Pepinot"
CLI = os.environ.get("ARDUINO_CLI", "arduino-cli").split("|")


def ask(*args: str) -> dict:
    return json.loads(subprocess.run([*CLI, *args, "--json"], check=True, capture_output=True, text=True).stdout)


def main() -> None:
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    here = {p["id"]: p.get("installed_version") for p in ask("core", "list").get("platforms") or []}
    here |= {x["library"]["name"]: x["library"]["version"] for x in ask("lib", "list").get("installed_libraries") or []}
    wrong = [f"{n} {v} (here: {here.get(n) or 'none'})" for n, v in WANTED.items() if here.get(n) != v]
    if "Adafruit TinyUSB Library" in here:
        wrong.append("the core's own TinyUSB (uninstall the library Adafruit TinyUSB)")
    if wrong:
        sys.exit("The firmware is built with " + ", ".join(wrong))
    # In a folder with a long path arduino-cli links the files in another order. v0.8.0-alpha was made in one.
    long = "-" * 70 if "--long-path" in sys.argv else ""
    hide = f'"-ffile-prefix-map={Path.home()}=."'  # the compiler puts paths into the file, with your user name
    with tempfile.TemporaryDirectory(prefix="pepinot-" + long, ignore_cleanup_errors=True) as build:
        subprocess.run([*CLI, "compile", "--fqbn", FQBN, "--build-path", build, "--build-property",
                        f"compiler.c.extra_flags={hide}", "--build-property", f"compiler.cpp.extra_flags={hide}",
                        str(SKETCH)], check=True)
        data = next(Path(build).glob("*.uf2")).read_bytes()
    if re.search(rb"[\\/]" + re.escape(Path.home().name.encode()) + rb"[\\/]", data, re.I):
        sys.exit("Your user name is in the file")
    Path(sys.argv[1]).write_bytes(data)
    print(sys.argv[1], hashlib.sha256(data).hexdigest())


if __name__ == "__main__":
    main()
