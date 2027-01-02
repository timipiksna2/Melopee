"""Make dist\\Melopee\\Melopee.exe, with everything it needs next to it (no Python needed to run it), and its .zip.

    .venv\\Scripts\\python.exe -m pip install -r requirements-dev.txt -c constraints.txt
    .venv\\Scripts\\python.exe tools\\build_exe.py

The same source and the same versions make the same .zip, on any PC.
"""

import os
import re
import shutil
import ssl
import subprocess
import sys
import zipfile
from datetime import datetime, timezone
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if ssl.OPENSSL_VERSION_INFO[:2] < (3, 5):  # it goes into the program, and the login and all updates rely on it
    sys.exit(f"Make the download with Python 3.13.16 or newer. This one is {sys.version.split()[0]} with "
             f"{ssl.OPENSSL_VERSION}, which gets no more security fixes.")
newest, day = re.search(r"^## (\d\S+) — (\d{4}-\d\d-\d\d)$", (ROOT / "CHANGELOG.md").read_text("utf-8"), re.M).groups()
date = datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=timezone.utc)
if os.environ.get("PYTHONHASHSEED") != "0":  # once more, without the clock, chance and this PC's other programs in it:
    windows = os.environ["SystemRoot"]       # PyInstaller takes DLLs from wherever PATH leads
    sys.exit(subprocess.run([sys.executable, *sys.argv], env=os.environ | {
        "PYTHONHASHSEED": "0", "SOURCE_DATE_EPOCH": str(int(date.timestamp())),
        "PATH": rf"{windows}\System32;{windows}"}).returncode)

import PyInstaller.__main__  # noqa: E402
from PyInstaller.archive.readers import CArchiveReader  # noqa: E402
from PyInstaller.utils.win32 import versioninfo as vi  # noqa: E402

sys.path.insert(0, str(ROOT))
from melopee import __version__, brand  # noqa: E402
from melopee.logo import ensure_ico  # noqa: E402

if newest != __version__:
    sys.exit(f"The newest version in CHANGELOG.md is {newest}, but the app is {__version__}")
work, dist = ROOT / "build", ROOT / "dist"
work.mkdir(exist_ok=True)
name = dist / f"{brand.SLUG}-{__version__}-windows.zip"  # installed versions look for this name
name.unlink(missing_ok=True)  # so that none is left if something goes wrong
ico = ensure_ico(work / "icon.ico")
start = work / "start_app.py"
start.write_text("from melopee.__main__ import main\n\nmain()\n", "utf-8")

nums = tuple([int(n) for n in __version__.split("-")[0].split(".")] + [0])
about = {"CompanyName": brand.NAME, "FileDescription": brand.NAME, "FileVersion": __version__, "InternalName": brand.SLUG,
         "LegalCopyright": "MIT licence", "OriginalFilename": brand.SLUG + ".exe", "ProductName": brand.NAME,
         "ProductVersion": __version__}
version = work / "version.txt"
version.write_text(str(vi.VSVersionInfo(
    ffi=vi.FixedFileInfo(filevers=nums, prodvers=nums),
    kids=[vi.StringFileInfo([vi.StringTable("040904B0", [vi.StringStruct(k, v) for k, v in about.items()])]),
          vi.VarFileInfo([vi.VarStruct("Translation", [0x0409, 1200])])])), "utf-8")

PyInstaller.__main__.run([
    str(start), "--name", brand.SLUG, "--noconfirm", "--clean", "--windowed", "--onedir", "--noupx",
    "--icon", str(ico), "--version-file", str(version), "--paths", str(ROOT),
    "--distpath", str(dist), "--workpath", str(work), "--specpath", str(work),
    "--add-data", f"{ROOT / 'melopee' / 'assets'};melopee/assets",
    "--add-data", f"{ROOT / 'CHANGELOG.md'};.", "--add-data", f"{ROOT / 'ABOUT.md'};.",
    "--collect-data", "customtkinter", "--hidden-import", "pystray._win32",
    "--collect-data", "soundcard", "--log-level", "WARN",
    "--exclude-module", "setuptools", "--exclude-module", "_distutils_hack"])  # cffi has them for building only

# licences of everything inside
app = dist / brand.SLUG
to = app / "licenses"
to.mkdir()
shutil.copy2(ROOT / "LICENSE", app / "LICENSE.txt")
shutil.copy2(ROOT / "THIRD_PARTY.md", to / "THIRD_PARTY.md")
shutil.copy2(ROOT / "melopee" / "assets" / "fonts" / "OFL.txt", to / "Lexend.txt")
shutil.copytree(ROOT / "firmware" / "licenses", to / "firmware")
base = Path(sys.base_prefix)
for text, places in {"Python.txt": [base / "LICENSE.txt"],
                     "Tcl-Tk.txt": sorted(base.glob("tcl/tk*/license.terms"))}.items():
    if places and places[0].exists():
        shutil.copy2(places[0], to / text)
    else:
        sys.exit(f"No licence text found for {text}")
archive = CArchiveReader(str(app / f"{brand.SLUG}.exe"))
modules = archive.open_embedded_archive(next(n for n in archive.toc if n.startswith("PYZ"))).toc
inside = {n.split(".")[0] for n in [*modules, *(p.name for p in (app / "_internal").iterdir())]}
owners = metadata.packages_distributions()
for package in sorted({d for n in inside for d in owners.get(n, [])} | {"pyinstaller"}):  # whose starter is in the .exe
    d = metadata.distribution(package)
    texts = [Path(d.locate_file(f)) for f in d.files or []
             if re.search(r"(licen[cs]e|copying|notice)", f.name, re.I) and f.suffix.lower() not in (".py", ".pyc")]
    texts = [t for t in texts if t.is_file()]
    if not texts:
        sys.exit(f"No licence text found for {package}, which is in the program")
    (to / f"{d.metadata['Name']}.txt").write_text(
        "\n\n".join(f"--- {t.name} ---\n{t.read_text('utf-8', 'replace')}" for t in texts), "utf-8")
shutil.copy2(ROOT / "melopee" / "assets" / "pepinot.uf2", app / f"{brand.FIRMWARE}.uf2")

exe = app / f"{brand.SLUG}.exe"
if subprocess.run([exe, "--self-test"], cwd=work, timeout=180).returncode:
    sys.exit(f"{exe} doesn't work:\n" + (work / "self-test.txt").read_text("utf-8"))

with zipfile.ZipFile(name, "w") as z:
    for file in sorted(p for p in app.rglob("*") if p.is_file()):
        entry = zipfile.ZipInfo(file.relative_to(dist).as_posix(), date.timetuple()[:6])
        z.writestr(entry, file.read_bytes(), zipfile.ZIP_DEFLATED, 9)
print("Made", exe, "and", name)
