"""What Start with Windows runs, unless the app is an .exe: it can't say in which folder to look for the app."""

import runpy
import sys
from pathlib import Path

if __name__ == "__main__":
    package = Path(__file__).resolve().parent
    sys.path[0] = str(package.parent)  # instead of this folder, whose modules have names that others have too
    runpy.run_module(package.name, run_name="__main__")
