"""The scripts that build the firmware: with the tested versions only, and with nothing of the builder's PC in it. The
compiler is made up here; GitHub's build uses the real one and compares its file with the one in the app."""

import importlib.util
import json
import shlex
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FIRMWARE = next(p for p in (ROOT / "firmware", ROOT.parent / "firmware") if p.exists())  # the public edition has it here

CLI = """
import json, pathlib, sys
if "--json" in sys.argv:
    print(json.dumps(json.loads(pathlib.Path(sys.argv[0]).with_name(sys.argv[1] + ".json").read_text())))
else:
    folder = sys.argv[sys.argv.index("--build-path") + 1]
    pathlib.Path(folder, "sketch.uf2").write_bytes(pathlib.Path(sys.argv[0]).with_name("made").read_bytes())
    pathlib.Path(sys.argv[0]).with_name("args.json").write_text(json.dumps(sys.argv[1:]))
"""


def load(path: Path):
    spec = importlib.util.spec_from_file_location("script", path)
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    return script


@pytest.fixture
def build(tmp_path, monkeypatch):
    """Runs firmware/build.py on a PC with these versions; the "compiler" makes a file with this in it."""
    def run(*args: str, core="6.4.0", u8g2="2.36.19", more=(), made=b"firmware") -> list[str]:
        (tmp_path / "cli.py").write_text(CLI)
        (tmp_path / "made").write_bytes(made)
        (tmp_path / "core.json").write_text(json.dumps({"platforms": [{"id": "rp2040:rp2040", "installed_version": core}]}))
        (tmp_path / "lib.json").write_text(json.dumps({"installed_libraries": [
            {"library": {"name": n, "version": v}} for n, v in (("U8g2", u8g2), ("Adafruit NeoPixel", "1.15.6"), *more)]}))
        script = load(FIRMWARE / "build.py")
        monkeypatch.setattr(script, "CLI", [sys.executable, str(tmp_path / "cli.py")])
        monkeypatch.setattr(sys, "argv", ["build.py", str(tmp_path / "Pepinot.uf2"), *args])
        script.main()
        assert (tmp_path / "Pepinot.uf2").read_bytes() == made
        return json.loads((tmp_path / "args.json").read_text())

    return run


def test_the_firmware_is_built_without_the_path_of_the_user(build):
    args = build()
    assert sum(f"-ffile-prefix-map={Path.home()}=." in a for a in args) == 2
    assert Path(args[-1]).is_dir() and list(Path(args[-1]).glob("*.ino"))
    assert len(build("--long-path")[4]) >= len(args[4]) + 70


def test_a_user_name_with_a_space(build, tmp_path, monkeypatch):
    """The compiler got half of the path, and the other half as a file."""
    home = tmp_path / "John Doe"
    monkeypatch.setattr(Path, "home", lambda: home)
    flags = [a.partition("=")[2] for a in build() if "prefix-map" in a]
    assert [shlex.split(f, posix=False) for f in flags] == [[f'"-ffile-prefix-map={home}=."']] * 2


@pytest.mark.parametrize("pc, says", [({"core": "6.3.0"}, "rp2040:rp2040 6.4.0 .here: 6.3.0"), ({"u8g2": "2.35"}, "U8g2"),
                                      ({"more": [("Adafruit TinyUSB Library", "3.0")]}, "uninstall")])
def test_other_versions_would_make_another_file(build, tmp_path, pc, says):
    with pytest.raises(SystemExit, match=says):
        build(**pc)
    assert not (tmp_path / "Pepinot.uf2").exists()


def test_a_file_with_the_user_name_is_refused(build, tmp_path):
    with pytest.raises(SystemExit, match="user name"):
        build(made=rb"C:\Users" + b"\\" + Path.home().name.upper().encode() + rb"\Arduino15\dcd.c")
    assert not (tmp_path / "Pepinot.uf2").exists()


def test_the_newest_tools_are_the_ones_with_the_highest_number(tmp_path):
    for version in ("5.9.0", "5.10.0", "6.4.0", "10.0.0"):
        (tmp_path / version).mkdir()
    assert load(FIRMWARE / "backup_helper" / "build.py").newest(tmp_path).name == "10.0.0"
