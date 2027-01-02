"""A window's controls without a mouse. They are drawn by the app, and know only clicks: here Tab goes from one to the
next, the arrow keys, space and Return work the chosen one, and a ring around it shows which that is. With the first
click the ring is gone."""

from __future__ import annotations

import tkinter as tk

import customtkinter as ctk

from . import motion
from .controls import Dropdown, SegmentedButton

ROW = 16  # px (logical): controls whose middles are closer than this are in one row


class ByKeyboard:
    """What it reaches: options, lists, sliders, text boxes, and whatever has an invoke()."""

    def __init__(self, win, color: str) -> None:
        self.win, self.at, self._job = win, None, None  # at: the chosen one
        win._keys = self
        self._ring = [tk.Frame(win, bg=color, bd=0, highlightthickness=0) for _ in range(4)]
        self._place: tuple | None = None
        win.bind("<Tab>", lambda e: self._go(1))
        win.bind("<Shift-Tab>", lambda e: self._go(-1))
        for key in ("Return", "space", "Left", "Right", "Up", "Down"):
            win.bind(f"<{key}>", self._key, add="+")
        win.bind("<KeyRelease>", self._released, add="+")
        win.bind("<Button-1>", lambda e: self._leave(), add="+")

    # ---- from one to the next ----

    @staticmethod
    def _inside(w):
        """The part of a control that gets the keys."""
        return next(p for p in (getattr(w, name, None) for name in ("_entry", "_cv", "_canvas")) if p is not None)

    def _usable(self, w) -> bool:
        if not (isinstance(w, (SegmentedButton, Dropdown, ctk.CTkSlider, ctk.CTkEntry)) or hasattr(w, "invoke")):
            return False
        if not w.winfo_viewable() or not getattr(w, "_enabled", True) or getattr(w, "_state", "normal") == "disabled":
            return False
        x, y = w.winfo_rootx() + w.winfo_width() // 2, w.winfo_rooty() + w.winfo_height() // 2
        there = self.win.winfo_containing(x, y)  # the pages lie on top of each other
        if there is None:  # another program's window is in front
            parts = motion.parts_at(self.win, x, y)
            return parts is None or w.winfo_id() in parts
        return f"{there}.".startswith(f"{w}.")

    def _all(self) -> list:
        """In reading order."""
        found, look = [], [self.win]
        while look:
            for w in look.pop().winfo_children():
                if self._usable(w):
                    found.append(w)
                elif not isinstance(w, (tk.Toplevel, tk.Menu)):
                    look.append(w)
        row = ROW * ctk.ScalingTracker.get_widget_scaling(self.win)
        found.sort(key=lambda w: w.winfo_rooty() + w.winfo_height() / 2)
        rows: list[list] = []
        last = float("-inf")
        for w in found:
            middle = w.winfo_rooty() + w.winfo_height() / 2
            if middle - last > row:
                rows.append([])
                last = middle
            rows[-1].append(w)
        return [w for r in rows for w in sorted(r, key=lambda w: w.winfo_rootx())]

    def _focused(self):
        try:
            return self.win.focus_get()
        except KeyError:  # one of Tk's own windows
            return None

    def _go(self, by: int) -> str:
        found, now = self._all(), f"{self._focused()}."
        if found:
            i = next((i for i, w in enumerate(found) if now.startswith(f"{w}.")), None)
            self.at = found[0 if by > 0 else -1] if i is None else found[(i + by) % len(found)]
            self._inside(self.at).focus_set()
            self._follow()
        return "break"

    # ---- the keys ----

    def _key(self, e):
        w = self.at
        if w is None or isinstance(w, ctk.CTkEntry) or not self._usable(w) or not f"{self._focused()}.".startswith(f"{w}."):
            return None
        press = e.keysym in ("Return", "space")
        by = {"Left": -1, "Up": -1, "Right": 1, "Down": 1}.get(e.keysym, 0)
        if isinstance(w, SegmentedButton):
            values = w.cget("values")
            i = (values.index(w.get()) if w.get() in values else -1) + by
            if by and 0 <= i < len(values):
                w._pick(i)
        elif isinstance(w, Dropdown):
            if press or by:
                w.open()  # from here on the keys are the list's
        elif isinstance(w, ctk.CTkSlider):
            by *= 1 if e.keysym in ("Left", "Right") else -1  # up is more
            low, high = w.cget("from_"), w.cget("to")
            value = max(low, min(high, w.get() + by * (high - low) / 20))
            if by and value != w.get():
                w.set(value)
                w._command(w.get())
        elif press:
            w.invoke()
        return "break"

    def _released(self, e) -> None:
        if isinstance(self.at, ctk.CTkSlider) and e.keysym in ("Left", "Right", "Up", "Down"):
            self.at._canvas.event_generate("<ButtonRelease-1>")  # its value is saved when it is let go

    # ---- the ring ----

    def _follow(self) -> None:
        """Goes with the control when the layout changes, and away with it."""
        if self._job:
            self.win.after_cancel(self._job)
            self._job = None
        w = self.at
        if w is None or not w.winfo_exists() or not self._usable(w) or not f"{self._focused()}.".startswith(f"{w}."):
            self._leave()
            return
        sc = ctk.ScalingTracker.get_widget_scaling(self.win)
        gap, line = round(2 * sc), max(2, round(2 * sc))
        x, y = w.winfo_rootx() - self.win.winfo_rootx() - gap - line, w.winfo_rooty() - self.win.winfo_rooty() - gap - line
        wide, high = w.winfo_width() + 2 * (gap + line), w.winfo_height() + 2 * (gap + line)
        if (x, y, wide, high) != self._place:
            self._place = x, y, wide, high
            for part, (px, py, pw, ph) in zip(self._ring, (
                    (x, y, wide, line), (x, y + high - line, wide, line), (x, y, line, high),
                    (x + wide - line, y, line, high))):
                part.place(x=px, y=py, width=pw, height=ph)
                part.lift()
        self._job = self.win.after(100, self._follow)

    def _leave(self) -> None:
        self.at = self._place = None
        for part in self._ring:
            part.place_forget()
