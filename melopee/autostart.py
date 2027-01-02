"""Start with Windows: an entry in HKCU\\...\\CurrentVersion\\Run (per user, no admin rights).

The app is a package that is not installed into the venv, and a Run entry cannot set a working
folder: start.py finds it. The app starts hidden in the tray.
Task Manager > Startup apps can switch the entry off too; enabling here switches it back on.
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

from . import brand

log = logging.getLogger(__name__)

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
APPROVED_KEY = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"
NAME = brand.SLUG


def command() -> str:
    from . import launcher

    if getattr(sys, "frozen", False):  # the public edition's .exe
        return f'"{sys.executable}" --minimized'
    # pythonw.exe under our own name, so Task Manager shows the app's name
    exe = launcher.ensure() or Path(sys.executable)
    pyw = exe.with_name("pythonw.exe")  # no console window
    if exe.name.lower() == "python.exe" and pyw.exists():
        exe = pyw
    return f'"{exe}" "{Path(__file__).resolve().with_name("start.py")}" --minimized'  # 260 characters at most


def _get(key: str, name: str = NAME) -> object | None:
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
            return winreg.QueryValueEx(k, name)[0]
    except OSError:
        return None


def is_enabled(name: str = NAME) -> bool:
    """On if our Run entry exists and Task Manager hasn't switched it off."""
    if _get(RUN_KEY, name) is None:
        return False
    approved = _get(APPROVED_KEY, name)
    return not (isinstance(approved, bytes) and approved[:1] in (b"\x01", b"\x03"))  # odd first byte = disabled


def enable() -> None:
    import winreg

    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
        winreg.SetValueEx(k, NAME, 0, winreg.REG_SZ, command())
    try:  # undo a "Disabled" from Task Manager
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, APPROVED_KEY, 0, winreg.KEY_SET_VALUE) as k:
            winreg.DeleteValue(k, NAME)
    except OSError:
        pass
    log.info("Start with Windows: on")


def disable(name: str = NAME) -> None:
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            winreg.DeleteValue(k, name)
    except OSError:
        pass
    log.info("Start with Windows: off (%s)", name)


def bring_over() -> None:
    """The entry under the app's old name would start it a second time: replace it."""
    old = brand.OLD_SLUG
    try:
        if old and _get(RUN_KEY, old) is not None:
            if is_enabled(old):
                enable()
            disable(old)
    except Exception:  # noqa: BLE001
        log.exception("Start with Windows: could not replace the old entry")


def refresh() -> None:
    """If it is on but points to an old location (app folder moved, new venv), fix the command."""
    try:
        cur = _get(RUN_KEY)
        if cur is not None and cur != command() and is_enabled():
            enable()
            log.info("Start with Windows: updated the command to this app's location")
    except Exception:  # noqa: BLE001
        log.exception("Start with Windows: refresh failed")
