"""The documents and lists say what the code does."""
import ast
import re
import sys
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT if (ROOT / "firmware").exists() else ROOT.parent  # the public edition has everything in one folder
PUBLIC = ROOT if BASE == ROOT else ROOT / "tools" / "public"
PACKAGE = ROOT / "melopee"
PROTOCOL = (BASE / "PROTOCOL.md").read_text("utf-8")
FIRMWARE = (BASE / "firmware" / "Pepinot" / "Pepinot.ino").read_text("utf-8")


def test_protocol_has_every_command():
    assert [c for c in re.findall(r"^ *case '(.)':", FIRMWARE, re.M) if f"`'{c}'`" not in PROTOCOL] == []


def test_protocol_has_every_byte_of_the_report():
    described = set()
    for cell, text in re.findall(r"^\| ([\d–, ]+) \| (.*) \|$", PROTOCOL.split("## Keyboard → host")[1], re.M):
        for part in cell.split(",") if not text.startswith("Unused") else ():
            first, _, last = part.strip().partition("–")
            described |= set(range(int(first), int(last or first) + 1))
    assert described == set(range(6)) | {int(n) for n in re.findall(r"rep\[(\d+)\] *=", FIRMWARE)}


def test_protocol_tables_are_whole():  # a blank line ends a table; the rows after it show as raw text
    lines = PROTOCOL.splitlines()
    assert [line[:30] for above, line, below in zip(lines, lines[1:], lines[2:])
            if line.startswith("|") and not above.startswith("|") and not re.fullmatch(r"[|\-: ]+", below)] == []


def test_requirements_name_everything_that_is_imported():
    """psutil only came along with another library; without that one the memory and CPU lines would be gone."""
    owners, used = metadata.packages_distributions(), set()
    for file in PACKAGE.glob("*.py"):
        for node in ast.walk(ast.parse(file.read_bytes())):
            if isinstance(node, ast.Import):
                used |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom) and not node.level:
                used.add(node.module.split(".")[0])
    named = {re.split("[<>=]", n)[0].strip().lower() for n in (ROOT / "requirements.txt").read_text("utf-8").splitlines()}
    assert {owners[n][0].lower() for n in used - sys.stdlib_module_names if n in owners} - named == set()


def test_every_library_has_its_exact_version():
    exact = {n.split("==")[0].lower() for n in (ROOT / "constraints.txt").read_text("utf-8").splitlines() if "==" in n}
    needed = {re.split("[<>=]", n)[0].strip().lower() for file in ("requirements.txt", "requirements-dev.txt")
              for n in (ROOT / file).read_text("utf-8").splitlines() if n.strip() and not n.startswith("-")}
    assert needed - exact == set()


def test_everything_in_the_firmware_has_its_licence():
    rows = (PUBLIC / "THIRD_PARTY.md").read_text("utf-8").split("**Firmware**")[1].splitlines()
    projects = [r for r in rows if r.startswith("| ") and not r.startswith("| Project")]
    assert len(projects) >= 7 and all("([text](firmware/licenses/" in r for r in projects)
    for path in re.findall(r"\[text\]\((firmware/.+?)\)", "".join(projects)):
        assert (BASE / path).stat().st_size > 500


def test_the_licence_is_plain_mit():
    """Anything more in the file, and GitHub no longer recognises it. The logos are excepted elsewhere."""
    text = (PUBLIC / "LICENSE").read_text("utf-8")
    assert text.startswith("MIT License") and text.endswith("SOFTWARE.\n") and "logo" not in text
    assert all(name in (PUBLIC / "THIRD_PARTY.md").read_text("utf-8") for name in ("logo.png", "lockup.png", "spotify_logo.png"))


def test_removing_the_app_does_not_lose_the_keyboards_own_software():
    """The only backup is in the folder that is to be deleted."""
    for name, start in (("README.md", "## Uninstall"), ("ABOUT.md", "To remove everything")):
        text = " ".join((PUBLIC / name).read_text("utf-8").split(start)[1][:900].split())
        assert "restore it first" in text and "Start with Windows" in text


def test_links_and_pictures_in_the_documents_exist():
    for name in ("README.md", "ABOUT.md", "THIRD_PARTY.md", "CHANGELOG.md"):
        text = (PUBLIC / name).read_text("utf-8")
        for target in re.findall(r'(?:\]\(|src="|srcset=")(?!https?:|#)([^)"#]+)', text):
            assert (PUBLIC / target).exists() or (BASE / target).exists(), f"{name}: {target}"
