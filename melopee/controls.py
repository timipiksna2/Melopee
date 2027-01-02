"""The controls that move (the option row with its gliding highlight, the dropdown, the on/off switch) and
boxes with clean round corners.

Each is drawn as one picture per step, so movement is not tied to whole pixels, edges are smooth,
and it costs the same however much of it changes. The text is drawn by Windows (motion.TextPen), so
it matches the labels around it.
"""

from __future__ import annotations

import math
import time
import tkinter as tk
from contextlib import contextmanager
from functools import lru_cache

import customtkinter as ctk
from PIL import Image, ImageDraw, ImageTk

from . import motion

SS = 4  # shapes are drawn this many times larger, then scaled down: smooth edges


def mix(a: str, b: str, t: float) -> str:
    """The colour a share t of the way from a to b."""
    return "#" + "".join(f"{round(int(a[j:j + 2], 16) * (1 - t) + int(b[j:j + 2], 16) * t):02X}" for j in (1, 3, 5))


def text_on(col: str) -> str:
    """Black or white, whichever contrasts more with col (WCAG relative luminance)."""
    r, g, b = ((v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4)
               for v in (int(col[j:j + 2], 16) / 255 for j in (1, 3, 5)))
    return "#000000" if 0.2126 * r + 0.7152 * g + 0.0722 * b > 0.179 else "#FFFFFF"


@lru_cache(maxsize=32)
def _pen(family: str, px: int, bold: bool) -> motion.TextPen:
    return motion.TextPen(family, px, bold)


def _box_mask(size: tuple[int, int], x0: float, x1: float, inset: int, r: float, level: int = 255,
              by: float = 0.0) -> Image.Image:
    """A white rounded box from x0 to x1 (fractions of a pixel count) on black; `by` px less high at each side."""
    mask = Image.new("L", size, 0)
    left, right, h = math.floor(x0), math.ceil(x1), size[1] - 2 * inset
    if right <= left or h <= 0:
        return mask
    big = Image.new("L", ((right - left) * SS, h * SS), 0)
    ImageDraw.Draw(big).rounded_rectangle([round((x0 - left) * SS), round(by * SS), round((x1 - left) * SS) - 1,
                                           h * SS - 1 - round(by * SS)], radius=r * SS, fill=level)
    mask.paste(big.resize((right - left, h), Image.BOX), (left, inset))
    return mask


_moving_allowed = True


@contextmanager
def still():
    """Controls changed in here jump to their new state: a picture is about to be taken of them."""
    global _moving_allowed
    before, _moving_allowed = _moving_allowed, False
    try:
        yield
    finally:
        _moving_allowed = before


@lru_cache(maxsize=256)
def box_image(w: int, h: int, radius: float, fill: str, line: float, border: str, back: str) -> Image.Image:
    """A rounded box w x h with a border `line` wide, on `back`."""
    img = Image.new("RGB", (w * SS, h * SS), back)
    d = ImageDraw.Draw(img)
    r, b = min(radius, w / 2, h / 2) * SS, round(line * SS)
    d.rounded_rectangle([0, 0, w * SS - 1, h * SS - 1], radius=r, fill=border if b else fill)
    if b:
        d.rounded_rectangle([b, b, w * SS - 1 - b, h * SS - 1 - b], radius=max(0, r - b), fill=fill)
    return img.resize((w, h), Image.BOX)


class Box(ctk.CTkFrame):
    """A frame whose round corners are drawn here: customtkinter builds them from letters of a font, which
    sit up to a pixel off and leave small bumps on the right side. The corners are pictures and the sides
    lines, so changing its size stays cheap."""

    def _update_dimensions_event(self, event):
        """To the pixel. customtkinter leaves out changes of less than one of its units: at a scaling of 125 %
        a line of the inside then stayed visible below the border."""
        w, h = (self._reverse_widget_scaling(float(v)) for v in (event.width, event.height))  # it cuts whole numbers
        if (w, h) != (self._current_width, self._current_height):
            self._current_width, self._current_height = w, h
            self._draw(no_color_updates=True)

    def _draw(self, no_color_updates=False):
        c = self._canvas
        if not c.winfo_exists():
            return
        fill, border, back = (self._apply_appearance_mode(v) for v in (self._fg_color, self._border_color, self._bg_color))
        w, h = (round(self._apply_widget_scaling(v)) for v in (self._current_width, self._current_height))
        line = max(1, round(self._apply_widget_scaling(self._border_width))) if self._border_width else 0
        r = min(self._apply_widget_scaling(self._corner_radius), w / 2, h / 2)
        if fill == "transparent" or w < 4 or h < 4:
            return super()._draw(no_color_updates)
        look = (r, line, fill, border, back)
        n = min(math.ceil(r) + 1, w // 2, h // 2)
        if getattr(self, "_look", None) != (look, n):
            self._look = look, n
            c.delete("all")
            c.configure(bg=fill)
            whole = box_image(2 * n + 2, 2 * n + 2, r, fill, line, border, back)
            self._parts = [ImageTk.PhotoImage(whole.crop((x, y, x + n, y + n)))
                           for x, y in ((0, 0), (n + 2, 0), (0, n + 2), (n + 2, n + 2))]
            for k, (img, anchor) in enumerate(zip(self._parts, ("nw", "ne", "sw", "se"))):
                c.create_image(0, 0, image=img, anchor=anchor, tags=f"corner{k}")
            for k in range(4 if line else 0):
                c.create_rectangle(0, 0, 0, 0, fill=border, width=0, tags=f"side{k}")
        for k, (x, y) in enumerate(((0, 0), (w, 0), (0, h), (w, h))):
            c.coords(f"corner{k}", x, y)
        if line:
            for k, xy in enumerate(((n, 0, w - n, line), (n, h - line, w - n, h), (0, n, line, h - n),
                                    (w - line, n, w, h - n))):
                c.coords(f"side{k}", *xy)


class RoundButton(ctk.CTkButton):
    """A coloured button (light key, colour dot) with clean round corners, for the same reason as Box."""

    def _draw(self, no_color_updates=False):
        super()._draw(no_color_updates)
        c = self._canvas
        w, h = (round(self._apply_widget_scaling(v)) for v in (self._current_width, self._current_height))
        if not c.winfo_exists() or w < 4 or h < 4:
            return
        img = box_image(w, h, self._apply_widget_scaling(self._corner_radius), self._apply_appearance_mode(self._fg_color),
                        self._apply_widget_scaling(self._border_width), self._apply_appearance_mode(self._border_color),
                        self._apply_appearance_mode(self._bg_color))
        if getattr(self, "_shown", None) is img and c.find_withtag("face"):
            c.tag_raise("face")
            return
        self._shown, self._face = img, ImageTk.PhotoImage(img)
        c.delete("face")
        c.create_image(0, 0, anchor="nw", image=self._face, tags="face")


class _Moving(ctk.CTkFrame):
    """A canvas showing one picture, and a clock that redraws it while something moves."""

    _running = False

    def _back(self) -> str:
        """The colour behind the control; customtkinter also has pairs, for light and dark."""
        rgb = self.winfo_rgb(self._apply_appearance_mode(self._bg_color))  # also names, such as gray14
        return "#%02x%02x%02x" % tuple(v >> 8 for v in rgb)

    def _make_canvas(self, **kw) -> tk.Canvas:
        self._cv = tk.Canvas(self, highlightthickness=0, bd=0, bg=self._back(), cursor="hand2", **kw)
        self._photo = self._item = self._job = self._clock = None
        return self._cv

    def _px(self, n: float) -> int:
        return round(n * self._get_widget_scaling())

    def _show(self, img: Image.Image) -> None:
        if self._photo is None or (self._photo.width(), self._photo.height()) != img.size:
            self._photo = ImageTk.PhotoImage(img)
            self._cv.delete("all")
            self._item = self._cv.create_image(0, 0, anchor="nw", image=self._photo)
        else:
            self._photo.paste(img)

    def _can_move(self) -> bool:
        return _moving_allowed and bool(self._cv.winfo_viewable()) and motion.animations_on()

    def _go(self) -> None:
        if not self._running:
            self._running, self._clock = True, None
            motion.fine_timer(True)
            self._job = self.after(1, self._tick)

    def _halt(self) -> None:
        if self._running:
            self._running = False
            motion.fine_timer(False)
            if self._job is not None:
                self.after_cancel(self._job)
                self._job = None

    def _tick(self) -> None:
        self._job = None
        now = time.perf_counter()
        dt = 0.0 if self._clock is None else min(0.05, now - self._clock)
        self._clock = now
        more = False
        try:
            more = self._advance(dt) or dt == 0.0
            self._draw_now()
            self._cv.update_idletasks()  # draw now: Tk would wait for a pause between the steps
        finally:
            if not more:
                self._halt()
            elif self._running:  # a new layout can have ended it meanwhile
                self._job = self.after(4, self._tick)

    def _advance(self, dt: float) -> bool:
        raise NotImplementedError

    def _draw_now(self) -> None:
        raise NotImplementedError

    def destroy(self) -> None:
        self._halt()
        super().destroy()


class SegmentedButton(_Moving):
    """A row of options with one highlighted. The highlight flows to the option picked: its front edge
    leads and the back follows, and the labels are bold exactly where it is. With the mouse button held it
    follows the pointer, and each option it reaches is picked on the way.
    Used like CTkSegmentedButton (set, get, configure(values=...), command)."""

    INSET, PAD = 3, 9       # px around the highlight; px left and right of a label
    FRONT, BACK = 24.0, 17.0  # springs of the two edges
    HELD = 38.0             # both, while it follows the pointer
    MORPH = 15.0            # options coming and going

    def __init__(self, master, values, command=None, height=30, font=None, corner_radius=8, fg_color=None,
                 selected_color=None, unselected_hover_color=None, text_color="#FFFFFF", **_same_as_ctk) -> None:
        super().__init__(master, height=height, fg_color="transparent", corner_radius=0)
        self._values, self._cmd, self._sfont, self._radius = list(values), command, font, corner_radius
        self._track, self._thumb, self._hover_col, self._ink = fg_color, selected_color, unselected_hover_color, text_color
        self._value, self._hover = "", None
        self._edges: list[tuple[int, int]] = []
        self._at: list[list[float]] = []  # left and right edge of the highlight: [position, speed]
        self._to: tuple[int, int] | None = None
        self._glow: list[float] = []      # per option: how far its hover colour is faded in (0..1)
        self._pressed_at: int | None = None  # x where the mouse button went down
        self._held = False                # ... and has moved since: the highlight follows it
        self._squeeze = [0.0, 0.0]        # a little smaller while held: [0..1, speed]
        self._morph: list[float] | None = None  # options come or go: [0..1, speed]
        self._moves: list[tuple] = []     # ... and for each: (label, edges before, edges after)
        self._make_canvas().place(x=0, y=0, relwidth=1, relheight=1)
        self._cv.bind("<Configure>", lambda e: self._layout())
        self._cv.bind("<Button-1>", self._press)
        self._cv.bind("<B1-Motion>", self._drag)
        self._cv.bind("<ButtonRelease-1>", self._release)
        self._cv.bind("<Motion>", lambda e: self._set_hover(self._index_at(e.x)))
        self._cv.bind("<Leave>", lambda e: self._set_hover(None))
        self._measure()

    # ---- same calls as CTkSegmentedButton ----
    def get(self) -> str:
        return self._value

    def set(self, value: str) -> None:
        if value == self._value:
            return
        self._value = value
        if self._at and value in self._values and self._can_move():
            if not self._held:
                self._to = self._edges[self._values.index(value)]
            self._go()
        else:
            self._layout()

    def configure(self, require_redraw=False, **kw):
        if "values" in kw:
            self._values = list(kw.pop("values"))
            self._measure()
            self._layout()
        if kw or require_redraw:
            super().configure(require_redraw=require_redraw, **kw)

    def cget(self, name: str):
        return self._values if name == "values" else super().cget(name)

    def change_values(self, values) -> None:
        """Other options, for all to see: those that go shrink away, new ones grow, the rest glide over."""
        before, edges, at = self._values, self._edges, [e[0] for e in self._at]
        few, many = sorted((before, list(values)), key=len)
        moving = self._can_move() and (bool(at) and self._value in few or not self._value) and [v for v in many if v in few] == few
        self.configure(values=values)
        if not moving or before == self._values or not self._edges:
            return

        def places(options, spots) -> list[tuple[float, float]]:
            """Where each of the many is; one that isn't there has no width, between its neighbours."""
            out, x = [], spots[0][0]
            for v in many:
                a, b = spots[options.index(v)] if v in options else (x, x)
                out.append((a, b))
                x = b
            return out

        self._moves = list(zip(many, places(before, edges), places(self._values, self._edges)))
        self._morph, self._morph_of = [0.0, 0.0], (self._value, at)
        self._at = [[p, 0.0] for p in at]
        self._draw_now()
        self._go()

    # ---- layout ----
    def _set_scaling(self, *args, **kw) -> None:  # the window moved to a screen with another scale
        super()._set_scaling(*args, **kw)
        self._measure()
        self._layout()

    def _measure(self) -> None:
        family, size = self._apply_font_scaling(self._sfont)[:2]
        self._pens = _pen(family, abs(size), False), _pen(family, abs(size), True)
        self._text_w = [max(p.width(v) for p in self._pens) for v in self._values]
        need = sum(self._text_w) + 2 * self._px(self.PAD) * len(self._values) + 2 * self._px(self.INSET)
        super().configure(width=math.ceil(need / self._get_widget_scaling()))

    def _layout(self) -> None:
        """Prepares the three pictures it is made of, and shows it with the highlight at rest."""
        w, h = self._cv.winfo_width(), self._cv.winfo_height()
        if w < 20 or h < 10:
            return
        self._halt()
        self._morph = None
        inset = self._px(self.INSET)
        spare = (w - 2 * inset - sum(self._text_w)) / len(self._values)
        self._edges, x = [], float(inset)
        for tw in self._text_w:
            self._edges.append((round(x), round(x + tw + spare)))
            x += tw + spare
        labels = [(v, a, b) for v, (a, b) in zip(self._values, self._edges)]
        plain, bold = self._pens
        track = Image.new("RGB", (w, h), self._back())
        track.paste(self._track, (0, 0, w, h), _box_mask((w, h), 0, w, 0, self._px(self._radius)))
        self._base = plain.write(track, labels, self._ink)
        self._lit = plain.write(Image.new("RGB", (w, h), self._hover_col), labels, self._ink)
        self._top = bold.write(Image.new("RGB", (w, h), self._thumb), labels, text_on(self._thumb))
        self._to = self._edges[self._values.index(self._value)] if self._value in self._values else None
        self._at = [[float(p), 0.0] for p in self._to] if self._to else []
        self._glow = [1.0 if self._lights_up(i) else 0.0 for i in range(len(self._values))]
        self._draw_now()

    # ---- movement ----
    def _lights_up(self, i: int) -> bool:
        return i == self._hover and self._values[i] != self._value

    def _advance(self, dt: float) -> bool:
        more = False
        if self._morph:
            self._morph[:] = motion.spring(*self._morph, 1.0, self.MORPH, dt)
            more = self._morph[0] < 0.998
            if not more:
                self._morph = None
        if self._morph and self._to and self._value == self._morph_of[0] and not self._held:
            for edge, a, b in zip(self._at, self._morph_of[1], self._to):  # with its label
                edge[:] = a + (b - a) * self._morph[0], 0.0
        elif self._to:
            right = self._to[0] >= self._at[0][0]
            speeds = (self.HELD,) * 2 if self._held else (self.BACK, self.FRONT) if right else (self.FRONT, self.BACK)
            for edge, to, speed in zip(self._at, self._to, speeds):
                edge[:] = motion.spring(edge[0], edge[1], to, speed, dt)
                if abs(edge[0] - to) < 0.2 and abs(edge[1]) < 4:
                    edge[:] = float(to), 0.0
                else:
                    more = True
        to = float(self._pressed_at is not None)
        self._squeeze[:] = motion.spring(*self._squeeze, to, 26.0, dt)
        if abs(self._squeeze[0] - to) < 0.02 and abs(self._squeeze[1]) < 0.3:
            self._squeeze[:] = to, 0.0
        else:
            more = True
        for i, g in enumerate(self._glow):
            to = 1.0 if self._lights_up(i) else 0.0
            g += (to - g) * (1 - math.exp(-22 * dt))
            self._glow[i] = to if abs(to - g) < 0.02 else g
            more = more or self._glow[i] != to
        return more

    def _draw_now(self) -> None:
        inset = self._px(self.INSET)
        r = max(2, self._px(self._radius) - inset * 0.6)
        img, top = self._base.copy(), self._top
        if self._morph:
            img, top = self._between(self._morph[0])
        for (a, b), g in zip(self._edges, self._glow):
            if g > 0 and not self._morph:
                img.paste(self._lit, (0, 0), _box_mask(img.size, a, b, inset, r, round(255 * g)))
        if self._at:
            by = self._squeeze[0] * self._get_widget_scaling()
            img.paste(top, (0, 0), _box_mask(img.size, self._at[0][0] + by, self._at[1][0] - by, inset, r, by=by))
        self._show(img)

    def _between(self, t: float) -> tuple[Image.Image, Image.Image]:
        """The row without its highlight, and the highlight's labels, a share t of the way to the new options."""
        w, h = self._cv.winfo_width(), self._cv.winfo_height()
        plain, bold = self._pens
        stay, fading = [], []
        for label, (a0, b0), (a1, b1) in self._moves:
            mid = (a0 + b0 + (a1 + b1 - a0 - b0) * t) / 2
            spot = (label, mid - w, mid + w)
            if a0 == b0 or a1 == b1:
                fading.append(spot)
                share = t if a0 == b0 else 1 - t
            else:
                stay.append(spot)
        img = Image.new("RGB", (w, h), self._back())
        img.paste(self._track, (0, 0, w, h), _box_mask((w, h), 0, w, 0, self._px(self._radius)))
        if fading and share > 0.4:  # gone before the others get close
            img = plain.write(img, fading, mix(self._track, self._ink, (share - 0.4) / 0.6))
        return (plain.write(img, stay, self._ink),
                bold.write(Image.new("RGB", (w, h), self._thumb), stay, text_on(self._thumb)))

    # ---- mouse ----
    def _index_at(self, x: int) -> int | None:
        return next((i for i, (a, b) in enumerate(self._edges) if a <= x < b), None)

    def _set_hover(self, i: int | None) -> None:
        if i != self._hover:
            self._hover = i
            if self._can_move():
                self._go()
            elif self._edges:
                self._layout()

    def _pick(self, i: int | None) -> None:
        if i is not None and self._values[i] != self._value:
            self.set(self._values[i])
            if self._cmd:
                self._cmd(self._value)

    def _press(self, e) -> None:
        self._pressed_at = e.x
        self._pick(self._index_at(e.x))
        if self._can_move():
            self._go()

    def _drag(self, e) -> None:
        if self._pressed_at is None or not self._edges:
            return
        if not self._held and abs(e.x - self._pressed_at) < self._px(4):
            return
        self._held = True
        first, last = self._edges[0], self._edges[-1]
        x = min(max(e.x, (first[0] + first[1]) / 2), (last[0] + last[1]) / 2)  # its middle stays inside
        mids = [(a + b) / 2 for a, b in self._edges]
        i = max(0, min(len(mids) - 2, sum(m <= x for m in mids) - 1)) if len(mids) > 1 else 0
        k = min(i + 1, len(mids) - 1)
        t = (x - mids[i]) / (mids[k] - mids[i]) if k != i else 0.0
        half = sum((b - a) / 2 * share for (a, b), share in ((self._edges[i], 1 - t), (self._edges[k], t)))
        to = x - half, x + half
        self._pick(self._index_at(round(x)))  # can lay the options out anew, or handle the release already
        if not self._held:
            return
        if self._at and self._can_move():
            self._to = to
            self._go()
        self._set_hover(None)

    def _release(self, _e=None) -> None:
        held, self._held, self._pressed_at = self._held, False, None
        if self._value in self._values and self._edges:
            self._to = self._edges[self._values.index(self._value)]
            if self._can_move():
                self._go()
            elif held:
                self._layout()


class Dropdown(_Moving):
    """A field that opens a list. The list is one picture as well: the highlight glides along with the pointer,
    the chosen entry is bold with a tick, and long lists scroll smoothly. Press, move and let go works too.
    Used like CTkOptionMenu (set, get, configure(values=, state=, width=), command)."""

    ROW, EDGE, MOST = 32, 5, 9   # px per entry; px around them; entries shown before it scrolls
    _open: "Dropdown | None" = None  # only one list at a time

    def __init__(self, master, values, command=None, width=240, height=32, font=None, radius=8, colors=None) -> None:
        super().__init__(master, width=width, height=height, fg_color="transparent", corner_radius=0)
        self._values, self._cmd, self._sfont, self._radius, self._col = list(values), command, font, radius, colors
        self._value, self._enabled, self._hover = "", True, False
        self._glow, self._turned = 0.0, [0.0, 0.0]  # hover colour faded in; arrow: 0 = down .. 1 = up
        self._list: _List | None = None
        self._press_at = None
        self._make_canvas().place(x=0, y=0, relwidth=1, relheight=1)
        self._cv.configure(takefocus=0)
        for event, fn in (("<Configure>", lambda e: self._draw_now()), ("<Enter>", lambda e: self._over(True)),
                          ("<Leave>", lambda e: self._over(False)), ("<Button-1>", self._press),
                          ("<B1-Motion>", self._drag), ("<ButtonRelease-1>", self._release),
                          ("<Key>", self._key), ("<MouseWheel>", self._wheel)):
            self._cv.bind(event, fn)
        self._watch()

    def _watch(self) -> None:
        """The list closes when anything else is clicked, the window moves or another program gets the focus."""
        top = self.winfo_toplevel()
        if getattr(top, "_dropdowns_watched", False):
            return
        top._dropdowns_watched = True

        def elsewhere(e) -> None:
            d = Dropdown._open
            if d is not None and e.widget is not d._cv:
                d.close()

        def moved(e) -> None:
            d = Dropdown._open
            if d is not None and e.widget is top and d._list.home != (top.winfo_rootx(), top.winfo_rooty()):
                d.close(now=True)

        def left(_e) -> None:
            d = Dropdown._open
            if d is not None:
                top.after(60, lambda: d.close() if top.focus_displayof() is None else None)

        top.bind("<Button-1>", elsewhere, add="+")
        top.bind("<MouseWheel>", elsewhere, add="+")
        top.bind("<Configure>", moved, add="+")
        top.bind("<Unmap>", lambda e: Dropdown._open.close(now=True) if Dropdown._open and e.widget is top else None, add="+")
        top.bind("<FocusOut>", left, add="+")

    # ---- same calls as CTkOptionMenu ----
    def get(self) -> str:
        return self._value

    def set(self, value: str) -> None:
        if value != self._value:
            self._value = value
            self._draw_now()

    def configure(self, require_redraw=False, **kw):
        if "values" in kw:
            self._values = list(kw.pop("values"))
            self.close(now=True)
        if "state" in kw:
            on = kw.pop("state") != "disabled"
            if on != self._enabled:
                self._enabled = on
                self._cv.configure(cursor="hand2" if on else "")
                self.close(now=True)
                self._draw_now()
        if kw or require_redraw:
            super().configure(require_redraw=require_redraw, **kw)

    def cget(self, name: str):
        return self._values if name == "values" else super().cget(name)

    # ---- the field ----
    def _pens(self) -> tuple[motion.TextPen, motion.TextPen]:
        family, size = self._apply_font_scaling(self._sfont)[:2]
        return _pen(family, abs(size), False), _pen(family, abs(size), True)

    def _set_scaling(self, *args, **kw) -> None:
        super()._set_scaling(*args, **kw)
        self.close(now=True)
        self._draw_now()

    def _over(self, on: bool) -> None:
        self._hover = on
        if self._can_move():
            self._go()
        else:
            self._draw_now()

    def _advance(self, dt: float) -> bool:
        to = float(self._enabled and (self._hover or self._list is not None))
        g = self._glow + (to - self._glow) * (1 - math.exp(-22 * dt))
        self._glow = to if abs(to - g) < 0.02 else g
        up = float(self._list is not None)
        self._turned[:] = motion.spring(*self._turned, up, 24.0, dt)
        if abs(self._turned[0] - up) < 0.01 and abs(self._turned[1]) < 0.2:
            self._turned[:] = up, 0.0
        return self._glow != to or self._turned[0] != up

    def _draw_now(self) -> None:
        w, h = self._cv.winfo_width(), self._cv.winfo_height()
        if w < 20 or h < 10:
            return
        if not self._running:
            self._glow = float(self._enabled and (self._hover or self._list is not None))
            self._turned = [float(self._list is not None), 0.0]
        c = self._col
        fill = mix(c["field"], c["field_hover"], round(self._glow, 2))
        img = box_image(w, h, self._px(self._radius), fill, 0, fill, self._back())
        ink = c["text"] if self._enabled else c["disabled"]
        img = self._pens()[0].write(img, [(self._value, self._px(11), w - self._px(28))], ink, centred=False)
        _arrow(img, w - self._px(17), h / 2, self._px(9), round(1 - 2 * self._turned[0], 2),
               mix(fill, ink, 0.75))
        self._show(img)

    # ---- mouse and keys ----
    def _press(self, e) -> None:
        if not self._enabled or not self._values:
            return
        if self._list is not None:
            self.close()
            return
        self._press_at = e.x_root, e.y_root
        self.open()

    def _drag(self, e) -> None:
        if self._list is not None and self._press_at is not None:
            self._list.point(e.x_root, e.y_root)

    def _release(self, e) -> None:
        at, self._press_at = self._press_at, None
        if self._list is not None and at and abs(e.x_root - at[0]) + abs(e.y_root - at[1]) > self._px(6):
            i = self._list.index_at(e.x_root, e.y_root)
            if i is not None:
                self.choose(i)

    def _key(self, e):
        if self._list is None:
            return None
        if e.keysym in ("Up", "Down"):
            self._list.move(1 if e.keysym == "Down" else -1)
        elif e.keysym in ("Return", "space") and self._list.on is not None:
            self.choose(self._list.on)
        elif e.keysym == "Escape":
            self.close()
        elif e.char and e.char.isprintable():
            self._list.find(e.char)
        return "break"

    def _wheel(self, e):
        if self._list is None:
            return None
        self._list.wheel(e.delta)
        return "break"

    # ---- the list ----
    def open(self) -> None:
        if Dropdown._open is not None:
            Dropdown._open.close(now=True)
        self._list = _List(self)
        Dropdown._open = self
        self._cv.focus_set()
        self._go()

    def close(self, now: bool = False) -> None:
        lst, self._list, self._press_at = self._list, None, None
        if lst is None:
            return
        if Dropdown._open is self:
            Dropdown._open = None
        lst.leave(now)
        if self._can_move():
            self._go()
        else:
            self._draw_now()

    def choose(self, i: int) -> None:
        value = self._values[i]
        self.close()
        self.set(value)  # also when it is the same one, like other menus
        if self._cmd:
            self._cmd(value)

    def destroy(self) -> None:
        self.close(now=True)
        super().destroy()


class _List:
    """The open list of a Dropdown: a window without a frame, faded in while it settles into place."""

    IN_S, OUT_S = 0.15, 0.10

    def __init__(self, field: Dropdown) -> None:
        self.field, px = field, field._px
        c, values = field._col, field._values
        top = field.winfo_toplevel()
        self.home = top.winfo_rootx(), top.winfo_rooty()
        self.row, self.edge = px(field.ROW), px(field.EDGE)
        shown = min(len(values), field.MOST)
        self.w, self.h = field.winfo_width(), shown * self.row + 2 * self.edge
        self.full = len(values) * self.row + 2 * self.edge
        # above the field when there is no room below
        _l, high, _r, low = motion.work_area(motion.user32.GetAncestor(top.winfo_id(), 2))
        self.x, below = field.winfo_rootx(), field.winfo_rooty() + field.winfo_height() + px(4)
        up = below + self.h > low and field.winfo_rooty() - px(4) - self.h >= high
        self.y, self.shift = (field.winfo_rooty() - px(4) - self.h, px(7)) if up else (below, -px(7))

        # the pictures: as it is, and as under the highlight
        now = values.index(field.get()) if field.get() in values else None
        plain, bold = field._pens()
        self.plain, self.lit = (Image.new("RGB", (self.w, self.full), c[k]) for k in ("drop", "drop_hover"))
        places = [(v, px(11), self.w - px(30), self.edge + i * self.row, self.edge + (i + 1) * self.row)
                  for i, v in enumerate(values)]
        rest = [p for i, p in enumerate(places) if i != now]
        self.plain, self.lit = (plain.write(p, rest, c["text"], centred=False) for p in (self.plain, self.lit))
        if now is not None:
            self.plain, self.lit = (bold.write(p, [places[now]], c["text"], centred=False) for p in (self.plain, self.lit))
            for p in (self.plain, self.lit):
                _tick(p, self.w - px(18), self.edge + (now + 0.5) * self.row, px(11), c["accent"])

        self.on = now                                # entry under the highlight
        self.box = [self._top(now or 0), 0.0]        # its top edge: [position, speed]
        self.glow = float(now is not None)
        most = max(0, self.full - self.h)
        self.to = min(most, max(0, self._top(now or 0) - (self.h - self.row) // 2))  # scrolled so that the chosen one shows
        self.at = [float(self.to), 0.0]
        self.t, self.leaving, self.job, self.clock, self.photo = 0.0, False, None, time.perf_counter(), None

        win = self.win = tk.Toplevel(top, bg=c["drop"])
        win.withdraw()
        win.overrideredirect(True)
        win.attributes("-topmost", True, "-alpha", 0.0)
        self.cv = tk.Canvas(win, width=self.w, height=self.h, highlightthickness=0, bd=0, bg=c["drop"], cursor="hand2")
        self.cv.pack()
        self.cv.bind("<Motion>", lambda e: self.point(e.x_root, e.y_root))
        self.cv.bind("<B1-Motion>", lambda e: self.point(e.x_root, e.y_root))
        self.cv.bind("<Leave>", lambda e: self.point(-1, -1))
        self.cv.bind("<ButtonRelease-1>", self._clicked)
        self.cv.bind("<MouseWheel>", lambda e: self.wheel(e.delta))
        self.cv.bind("<Key>", field._key)
        motion.fine_timer(True)
        win.geometry(f"{self.w}x{self.h}+{self.x}+{self.y + self.shift}")
        win.deiconify()  # still transparent
        win.update_idletasks()
        # only now: Tk makes a new Windows window when it is shown
        self.outline = None if motion.soft_corners(win, c["outline"]) else c["outline"]
        motion.never_active(win)
        win.lift()
        self.tick()

    def _top(self, i: int) -> float:
        return float(self.edge + i * self.row)

    # ---- pointer and keys ----
    def index_at(self, x_root: int, y_root: int) -> int | None:
        x, y = x_root - self.x, y_root - self.y
        if not (0 <= x < self.w and self.edge <= y < self.h - self.edge):
            return None
        return min(len(self.field._values) - 1, int((y - self.edge + self.at[0]) // self.row))

    def point(self, x_root: int, y_root: int) -> None:
        i = self.index_at(x_root, y_root)
        if i != self.on:
            if self.on is None and i is not None and self.glow < 0.05:
                self.box[:] = self._top(i), 0.0  # appears there instead of coming from far away
            self.on = i
            self.go()

    def move(self, by: int) -> None:
        n = len(self.field._values)
        self.on = (0 if by > 0 else n - 1) if self.on is None else max(0, min(n - 1, self.on + by))
        self._reveal()

    def find(self, letter: str) -> None:
        names = [v.lower() for v in self.field._values]
        start = (self.on if self.on is not None else -1) + 1
        order = list(range(start, len(names))) + list(range(start))
        hit = next((i for i in order if names[i].startswith(letter.lower())), None)
        if hit is not None:
            self.on = hit
            self._reveal()

    def _reveal(self) -> None:
        y = self._top(self.on)
        self.to = max(y + self.row + self.edge - self.h, min(self.to, y - self.edge))
        self.go()

    def wheel(self, delta: int) -> str:
        self.to = max(0.0, min(float(self.full - self.h), self.to - delta / 120 * self.row * 2))
        self.go()
        return "break"

    def _clicked(self, e) -> None:
        i = self.index_at(e.x_root, e.y_root)
        if i is not None and not self.leaving:
            self.field.choose(i)

    # ---- movement ----
    def go(self) -> None:
        if self.job is None and self.win is not None:
            self.clock = time.perf_counter()
            motion.fine_timer(True)
            self.job = self.win.after(1, self.tick)

    def leave(self, now: bool) -> None:
        self.leaving = True
        if now or not motion.animations_on():
            self.end()
        else:
            self.go()

    def end(self) -> None:
        win, self.win = self.win, None
        if win is not None:
            if self.job is not None:
                win.after_cancel(self.job)
                motion.fine_timer(False)
                self.job = None
            win.destroy()

    def tick(self) -> None:
        if self.win is None:
            return
        now = time.perf_counter()
        dt, self.clock = min(0.05, now - self.clock), now
        if not motion.animations_on():
            dt = 10.0
        opening = self.t < 1 and not self.leaving
        if opening:
            self.t = min(1.0, self.t + dt / self.IN_S)
        elif self.leaving:
            self.t -= dt / self.OUT_S
            if self.t <= 0:
                win, self.win, self.job = self.win, None, None
                motion.fine_timer(False)
                win.destroy()
                return
        more = self.t < 1 or self.leaving
        if self.on is not None:
            self.box[:] = motion.spring(*self.box, self._top(self.on), 30.0, dt)
            if abs(self.box[0] - self._top(self.on)) < 0.3 and abs(self.box[1]) < 5:
                self.box[:] = self._top(self.on), 0.0
            more = more or self.box[0] != self._top(self.on)
        to = float(self.on is not None)
        g = self.glow + (to - self.glow) * (1 - math.exp(-20 * dt))
        self.glow = to if abs(g - to) < 0.02 else g
        self.at[:] = motion.spring(*self.at, self.to, 20.0, dt)
        if abs(self.at[0] - self.to) < 0.4 and abs(self.at[1]) < 5:
            self.at[:] = float(self.to), 0.0
        more = more or self.glow != to or self.at[0] != self.to
        self.draw()
        ease = 1 - (1 - max(0.0, self.t)) ** 3
        self.win.attributes("-alpha", ease)
        if opening:
            self.win.geometry(f"+{self.x}+{self.y + round(self.shift * (1 - ease))}")
        self.cv.update_idletasks()
        if self.win is None:  # closed while it was drawn
            return
        if more:
            self.job = self.win.after(4, self.tick)
        else:
            self.job = None
            motion.fine_timer(False)

    def draw(self) -> None:
        y, px = round(self.at[0]), self.field._px
        img = self.plain.crop((0, y, self.w, y + self.h))
        if self.glow > 0:
            size = self.w - 2 * self.edge, self.row
            top = self.box[0] - self.at[0]
            whole = math.floor(top)
            mask = Image.new("L", img.size, 0)
            mask.paste(_soft_box(size[0], size[1], px(6), round(top - whole, 2), round(255 * self.glow)), (self.edge, whole))
            img.paste(self.lit.crop((0, y, self.w, y + self.h)), (0, 0), mask)
        if self.full > self.h:  # where in the list this is
            bar = max(px(24), round((self.h - 2 * self.edge) * self.h / self.full))
            at = self.edge + (self.h - 2 * self.edge - bar) * self.at[0] / (self.full - self.h)
            wide = px(3)
            mark = box_image(wide, bar, wide / 2, "#6A6A6A", 0, "#6A6A6A", self.field._col["drop"])
            img.paste(mark, (self.w - wide - px(2), round(at)))
        if self.outline:
            ImageDraw.Draw(img).rectangle([0, 0, self.w - 1, self.h - 1], outline=self.outline)
        if self.photo is None:
            self.photo = ImageTk.PhotoImage(img)
            self.cv.create_image(0, 0, anchor="nw", image=self.photo)
        else:
            self.photo.paste(img)


@lru_cache(maxsize=512)
def _soft_box(w: int, h: int, r: float, off: float, level: int) -> Image.Image:
    """A rounded box moved down by a part of a pixel, as a mask of h + 1 rows."""
    big = Image.new("L", (w * SS, (h + 1) * SS), 0)
    y = round(off * SS)
    ImageDraw.Draw(big).rounded_rectangle([0, y, w * SS - 1, y + h * SS - 1], radius=r * SS, fill=level)
    return big.resize((w, h + 1), Image.BOX)


def _line(img: Image.Image, points, width: float, color: str) -> None:
    """A smooth line with round ends."""
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    x0, y0 = math.floor(min(xs) - width), math.floor(min(ys) - width)
    w, h = math.ceil(max(xs) + width) - x0, math.ceil(max(ys) + width) - y0
    s = 8
    mask = Image.new("L", (w * s, h * s), 0)
    d = ImageDraw.Draw(mask)
    pts = [((x - x0) * s, (y - y0) * s) for x, y in points]
    d.line(pts, fill=255, width=round(width * s), joint="curve")
    r = width * s / 2
    for x, y in (pts[0], pts[-1]):
        d.ellipse([x - r, y - r, x + r, y + r], fill=255)
    img.paste(color, (x0, y0, x0 + w, y0 + h), mask.resize((w, h), Image.BOX))


def _arrow(img: Image.Image, x: float, y: float, size: float, way: float, color: str) -> None:
    """way 1: points down, -1: up, and anything between while it turns."""
    dy = size * 0.25 * way
    _line(img, [(x - size / 2, y - dy), (x, y + dy), (x + size / 2, y - dy)], max(1.2, size * 0.16), color)


def _tick(img: Image.Image, x: float, y: float, size: float, color: str) -> None:
    _line(img, [(x - size * 0.45, y + size * 0.02), (x - size * 0.12, y + size * 0.34), (x + size * 0.45, y - size * 0.34)],
          max(1.4, size * 0.17), color)


class Switch(_Moving):
    """An on/off switch whose knob glides across while the colour fades in; it widens a little while
    pressed. Used like CTkSwitch (select, deselect, get, configure(state=..., command=...))."""

    SPEED = 26.0

    def __init__(self, master, text="", command=None, font=None, text_color="#FFFFFF", progress_color="#FFFFFF",
                 fg_color="#444444", button_color="#FFFFFF", switch_width=38, switch_height=20, **_same_as_ctk) -> None:
        super().__init__(master, width=switch_width, height=switch_height, fg_color="transparent", corner_radius=0)
        self._cmd, self._on_col, self._off_col, self._knob = command, progress_color, fg_color, button_color
        self._sw, self._sh = switch_width, switch_height
        self._on, self._enabled = False, True
        self._pos, self._press = [0.0, 0.0], [0.0, 0.0]  # [value, speed]: 0 = off .. 1 = on; pressed
        self._held = False
        self._make_canvas().grid(row=0, column=0, padx=(0, 7 if text else 12), pady=2)
        self._label = None
        if text:
            self._label = ctk.CTkLabel(self, text=text, font=font, text_color=text_color, height=switch_height)
            self._label.grid(row=0, column=1, sticky="w")
        for w in (self._cv, self._label):
            if w is not None:
                w.bind("<Button-1>", lambda e: self._hold(True))
                w.bind("<ButtonRelease-1>", self._release)
        self._size()

    # ---- same calls as CTkSwitch ----
    def get(self) -> int:
        return int(self._on)

    def select(self) -> None:
        self._turn(True)

    def deselect(self) -> None:
        self._turn(False)

    def toggle(self) -> None:
        if self._enabled:
            self._turn(not self._on)
            if self._cmd:
                self._cmd()

    invoke = toggle

    def configure(self, require_redraw=False, **kw):
        if "command" in kw:
            self._cmd = kw.pop("command")
        if "state" in kw:
            on = kw.pop("state") != "disabled"
            if on != self._enabled:
                self._enabled = on
                self._cv.configure(cursor="hand2" if on else "")
                self._draw_now()
        if kw or require_redraw:
            super().configure(require_redraw=require_redraw, **kw)

    # ---- drawing ----
    def _set_scaling(self, *args, **kw) -> None:
        super()._set_scaling(*args, **kw)
        self._size()

    def _size(self) -> None:
        self._cv.configure(width=self._px(self._sw), height=self._px(self._sh))
        self._draw_now()

    def _turn(self, on: bool) -> None:
        if on == self._on:
            return
        self._on = on
        if self._can_move():
            self._go()
        else:
            self._pos = [float(on), 0.0]
            self._draw_now()

    def _hold(self, on: bool) -> None:
        self._held = on and self._enabled
        if self._can_move():
            self._go()

    def _release(self, e) -> None:
        inside = 0 <= e.x < e.widget.winfo_width() and 0 <= e.y < e.widget.winfo_height()
        held = self._held
        self._hold(False)
        if held and inside:
            self.toggle()

    def _advance(self, dt: float) -> bool:
        more = False
        for part, to in ((self._pos, float(self._on)), (self._press, float(self._held))):
            part[:] = motion.spring(part[0], part[1], to, self.SPEED, dt)
            if abs(part[0] - to) < 0.004 and abs(part[1]) < 0.1:
                part[:] = to, 0.0
            else:
                more = True
        return more

    def _draw_now(self) -> None:
        self._show(_switch_image(self._px(self._sw), self._px(self._sh), round(self._pos[0], 3),
                                 round(self._press[0], 2), self._enabled, self._back(), self._off_col, self._on_col,
                                 self._knob))


@lru_cache(maxsize=256)
def _switch_image(w: int, h: int, pos: float, press: float, enabled: bool, back: str, off: str, on: str,
                  knob: str) -> Image.Image:
    t = max(0.0, min(1.0, pos))
    track = mix(off, on, t)
    if not enabled:
        track, knob = mix(track, back, 0.45), mix(knob, back, 0.55)
    W, H = w * SS, h * SS
    img = Image.new("RGB", (W, H), back)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([0, 0, W - 1, H - 1], radius=H / 2, fill=track)
    gap = H * 0.1
    size = H - 2 * gap
    wide = size * (1 + 0.22 * press)
    x = gap + (W - 2 * gap - wide) * t
    d.rounded_rectangle([x - SS / 2, gap + SS / 2, x + wide + SS / 2, gap + size + SS], radius=size / 2,
                        fill=mix(track, "#000000", 0.22))  # a soft shadow under the knob
    d.rounded_rectangle([x, gap, x + wide, gap + size], radius=size / 2, fill=knob)
    return img.resize((w, h), Image.BOX)
