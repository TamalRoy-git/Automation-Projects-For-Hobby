"""
interface.py  -  NEO//NEWS: cyberpunk dashboard built with Tkinter

Run:   python interface.py          (needs secondary.py in the same folder)
Setup: pip install requests python-dotenv pillow
       .env file ->  NEWS_API_KEY=your_key_here

Panels
  * NEWS FEED   - WORLD / TECH / SCIENCE / SPORTS / HEALTH tabs, thumbnails, click to open
  * ATMOSPHERE  - current weather + 5-day forecast (type a city, press Enter)
  * DAILY MOTIVATION - quote of the day with a stylised portrait of the person
  * SYSTEM LOG  - what the dashboard is doing (API calls, errors, cache hits)
  * Header      - glitch title, clock, status LEDs, NewsAPI quota meter
  * Footer      - scrolling headline ticker

Optional fonts: put Orbitron / Rajdhani / Share Tech Mono (.ttf) files in a "fonts"
folder next to this file (loaded automatically on Windows) or install them system-wide.
"""

from __future__ import annotations

import math
import os
import queue
import random
import time
import tkinter as tk
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from tkinter import font as tkfont

from PIL import Image, ImageChops, ImageDraw, ImageOps, ImageTk

import news_main as backend

# --------------------------------------------------------------------------- #
#  Theme
# --------------------------------------------------------------------------- #
BG = "#04050d"
PANEL = "#0a0f1e"
PANEL_HEAD = "#0e1530"
CARD = "#0c1224"
CARD_HOVER = "#13204a"
EDGE = "#1a2a4a"

CYAN = "#00f0ff"
MAGENTA = "#ff2a6d"
YELLOW = "#fcee0a"
GREEN = "#05ffa1"
PURPLE = "#9d6bff"
RED = "#ff4040"

TEXT = "#d7f4ff"
DIM = "#6f8ba3"
DIM2 = "#9fb6c9"

TITLE = "NEO//NEWS"


def _rgb(color: str) -> tuple:
    color = color.lstrip("#")
    return tuple(int(color[i:i + 2], 16) for i in (0, 2, 4))


def blend(a: str, b: str, t: float) -> str:
    """Mix colour a into b. t=0 -> a, t=1 -> b."""
    t = max(0.0, min(1.0, t))
    return "#%02x%02x%02x" % tuple(int(x + (y - x) * t) for x, y in zip(_rgb(a), _rgb(b)))


FONT = {"display": "Helvetica", "mono": "Courier", "ui": "Helvetica"}


def _pick(candidates, fallback):
    available = set(tkfont.families())
    return next((c for c in candidates if c in available), fallback)


def init_fonts() -> None:
    FONT["display"] = _pick(["Orbitron", "Rajdhani", "Bank Gothic", "Eurostile", "Segoe UI Semibold",
                             "Helvetica Neue", "DejaVu Sans", "Arial"], "Helvetica")
    FONT["mono"] = _pick(["Share Tech Mono", "JetBrains Mono", "Consolas", "Menlo", "DejaVu Sans Mono",
                          "Courier New"], "Courier")
    FONT["ui"] = _pick(["Rajdhani", "Segoe UI", "Helvetica Neue", "Ubuntu", "DejaVu Sans", "Arial"], "Helvetica")


def f(kind: str, size: int, bold: bool = False, italic: bool = False):
    style = " ".join(s for s, on in (("bold", bold), ("italic", italic)) if on)
    return (FONT[kind], size, style) if style else (FONT[kind], size)


def load_private_fonts() -> None:
    """Windows only: load .ttf/.otf files from ./fonts for this process."""
    folder = Path(__file__).resolve().parent / "fonts"
    if os.name != "nt" or not folder.is_dir():
        return
    import ctypes
    for path in list(folder.glob("*.ttf")) + list(folder.glob("*.otf")):
        try:
            ctypes.windll.gdi32.AddFontResourceExW(str(path), 0x10, 0)  # FR_PRIVATE
        except Exception:
            pass


def shorten(text: str, limit: int) -> str:
    text = " ".join((text or "").split())
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0].rstrip(",.;:") + "…"


# --------------------------------------------------------------------------- #
#  Image effects (Pillow)
# --------------------------------------------------------------------------- #
def _scanlines(img: Image.Image, alpha: int = 80, step: int = 3) -> Image.Image:
    img = img.convert("RGBA")
    overlay = Image.new("RGBA", img.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    for y in range(0, img.height, step):
        draw.line([(0, y), (img.width, y)], fill=(0, 0, 0, alpha))
    return Image.alpha_composite(img, overlay).convert("RGB")


def make_noise(size: tuple) -> Image.Image:
    noise = ImageOps.autocontrast(Image.effect_noise(size, 38).convert("L"))
    img = ImageOps.colorize(noise, black="#03060f", white="#0d5a78")
    img = _scanlines(img, 110, 2)
    ImageDraw.Draw(img).rectangle([0, 0, size[0] - 1, size[1] - 1], outline="#0f6f86")
    return img


def stylize_thumb(path, size: tuple):
    try:
        with Image.open(path) as im:
            im.draft("RGB", (size[0] * 2, size[1] * 2))
            img = ImageOps.fit(im.convert("RGB"), size, Image.LANCZOS, centering=(0.5, 0.35))
    except Exception:
        return None
    img = Image.blend(img, Image.new("RGB", size, "#00d8ff"), 0.10)
    img = _scanlines(img, 55, 3)
    ImageDraw.Draw(img).rectangle([0, 0, size[0] - 1, size[1] - 1], outline="#0f6f86")
    return img


def _glitch(img: Image.Image) -> Image.Image:
    out = img.copy()
    r, g, b = out.split()
    out = Image.merge("RGB", (ImageChops.offset(r, 4, 0), g, ImageChops.offset(b, -4, 0)))
    for _ in range(random.randint(2, 4)):
        y = random.randint(0, max(1, out.height - 14))
        band_h = random.randint(4, 14)
        band = out.crop((0, y, out.width, y + band_h))
        out.paste(ImageChops.offset(band, random.choice((-14, -9, 9, 14)), 0), (0, y))
    return out


def make_portrait_frames(path, size: tuple) -> list:
    """Duotone + scanlines + RGB split. Returns [clean, glitch, glitch]."""
    with Image.open(path) as im:
        img = ImageOps.fit(im.convert("RGB"), size, Image.LANCZOS, centering=(0.5, 0.25))
    gray = ImageOps.autocontrast(ImageOps.grayscale(img), cutoff=1)
    tinted = ImageOps.colorize(gray, black="#04060f", mid="#0a4f7a", white="#bff8ff")
    base = _scanlines(tinted, 95, 3)
    ImageDraw.Draw(base).rectangle([0, 0, size[0] - 1, size[1] - 1], outline="#00d8ff")
    return [base, _glitch(base), _glitch(base)]


# --------------------------------------------------------------------------- #
#  Weather icons drawn with canvas primitives
# --------------------------------------------------------------------------- #
def draw_icon(c: tk.Canvas, kind: str, cx: float, cy: float, s: float, tag: str, night: bool = False) -> None:
    lw = max(1, int(s / 24))

    def sun(x, y, r):
        c.create_oval(x - r * 1.6, y - r * 1.6, x + r * 1.6, y + r * 1.6,
                      fill=blend(YELLOW, PANEL, .88), outline="", tags=tag)
        c.create_oval(x - r, y - r, x + r, y + r, fill=YELLOW, outline="", tags=tag)
        for k in range(8):
            a = k * math.pi / 4
            c.create_line(x + math.cos(a) * r * 1.35, y + math.sin(a) * r * 1.35,
                          x + math.cos(a) * r * 1.8, y + math.sin(a) * r * 1.8,
                          fill=YELLOW, width=lw, capstyle="round", tags=tag)

    def moon(x, y, r):
        c.create_oval(x - r * 1.5, y - r * 1.5, x + r * 1.5, y + r * 1.5,
                      fill=blend(CYAN, PANEL, .9), outline="", tags=tag)
        c.create_oval(x - r, y - r, x + r, y + r, fill="#d7ecff", outline="", tags=tag)
        c.create_oval(x - r * .45, y - r * 1.15, x + r * 1.35, y + r * .75, fill=PANEL, outline="", tags=tag)

    def cloud(x, y, r, col):
        for g, fill in ((r * .09, blend(col, PANEL, .82)), (0, col)):
            c.create_oval(x - .72 * r - g, y - .12 * r - g, x - .12 * r + g, y + .48 * r + g, fill=fill, outline="", tags=tag)
            c.create_oval(x - .38 * r - g, y - .50 * r - g, x + .34 * r + g, y + .22 * r + g, fill=fill, outline="", tags=tag)
            c.create_oval(x + .10 * r - g, y - .22 * r - g, x + .72 * r + g, y + .48 * r + g, fill=fill, outline="", tags=tag)
            c.create_rectangle(x - .45 * r - g, y + .10 * r - g, x + .45 * r + g, y + .48 * r + g, fill=fill, outline="", tags=tag)

    light, dim = "#aee2ff", "#4f7a96"
    if kind == "clear":
        (moon if night else sun)(cx, cy, s * .24)
    elif kind == "partly":
        (moon if night else sun)(cx - s * .17, cy - s * .15, s * .17)
        cloud(cx + s * .06, cy + s * .08, s * .6, light)
    elif kind == "cloud":
        cloud(cx - s * .14, cy - s * .12, s * .45, dim)
        cloud(cx + s * .04, cy + s * .06, s * .6, light)
    elif kind in ("rain", "snow", "storm"):
        cloud(cx, cy - s * .14, s * .56, light if kind != "storm" else "#8fa6c4")
        if kind == "rain":
            for i in (-1, 0, 1):
                x = cx + i * s * .22
                c.create_line(x + s * .05, cy + s * .2, x - s * .03, cy + s * .42, fill=CYAN, width=lw + 1,
                              capstyle="round", tags=tag)
        elif kind == "snow":
            for i, dy in ((-1, 0), (0, .08), (1, 0)):
                x, y, r = cx + i * s * .22, cy + s * (.27 + dy), s * .045
                c.create_oval(x - r, y - r, x + r, y + r, fill="#ffffff", outline="", tags=tag)
        else:
            c.create_polygon(cx + .03 * s, cy + .12 * s, cx - .10 * s, cy + .34 * s, cx, cy + .34 * s,
                             cx - .06 * s, cy + .52 * s, cx + .13 * s, cy + .25 * s, cx + .03 * s, cy + .25 * s,
                             fill=YELLOW, outline="", tags=tag)
    elif kind == "fog":
        for i, (dx, w) in enumerate(((0, .6), (.06, .5), (-.04, .6), (.05, .42))):
            y = cy - s * .24 + i * s * .17
            c.create_line(cx - s * w / 2 + dx * s, y, cx + s * w / 2 + dx * s, y, fill=DIM2, width=lw + 1,
                          capstyle="round", tags=tag)


# --------------------------------------------------------------------------- #
#  Reusable widgets
# --------------------------------------------------------------------------- #
class NeonButton(tk.Label):
    def __init__(self, master, text, command, color=CYAN, base_bg=PANEL_HEAD):
        super().__init__(master, text=text, fg=color, bg=base_bg, font=f("mono", 9, True), padx=9, pady=3,
                         cursor="hand2", highlightthickness=1, highlightbackground=blend(color, BG, .55))
        self.command, self.color, self.base_bg = command, color, base_bg
        self.bind("<Enter>", lambda e: self.config(bg=blend(color, BG, .78), fg="#ffffff", highlightbackground=color))
        self.bind("<Leave>", lambda e: self.config(bg=base_bg, fg=color, highlightbackground=blend(color, BG, .55)))
        self.bind("<Button-1>", self._click)

    def _click(self, _e):
        self.config(bg=self.color, fg=BG)
        self.after(110, lambda: self.config(bg=blend(self.color, BG, .78), fg="#ffffff"))
        self.command()


class NeonScrollbar(tk.Canvas):
    """Thin glowing scrollbar (native scrollbars ignore colours on Windows)."""

    def __init__(self, master, command):
        super().__init__(master, width=8, bg=PANEL, highlightthickness=0, bd=0, cursor="hand2")
        self.command, self.first, self.last, self._grab = command, 0.0, 1.0, 0
        self.bind("<Configure>", lambda e: self._draw())
        self.bind("<Button-1>", self._press)
        self.bind("<B1-Motion>", self._drag)

    def set(self, first, last):
        self.first, self.last = float(first), float(last)
        self._draw()

    def _draw(self):
        self.delete("all")
        h, w = self.winfo_height(), self.winfo_width()
        self.create_line(w // 2, 0, w // 2, h, fill=blend(CYAN, PANEL, .85))
        if self.last - self.first < 0.999:
            self.create_rectangle(1, self.first * h, w - 1, max(self.first * h + 18, self.last * h),
                                  fill=blend(CYAN, PANEL, .25), outline=CYAN)

    def _press(self, e):
        h = max(1, self.winfo_height())
        top = self.first * h
        if top <= e.y <= self.last * h:
            self._grab = e.y - top
        else:
            self._grab = (self.last - self.first) * h / 2
            self.command("moveto", (e.y - self._grab) / h)

    def _drag(self, e):
        self.command("moveto", (e.y - self._grab) / max(1, self.winfo_height()))


class HudPanel(tk.Frame):
    """Panel with glowing border, corner brackets and a scan-lined title strip."""
    TITLE_H = 36
    PAD = 10

    def __init__(self, master, title, accent=CYAN, accent2=MAGENTA):
        super().__init__(master, bg=BG, bd=0, highlightthickness=0)
        self.title_text, self.accent, self.accent2, self._pulse = title, accent, accent2, 0.5
        self.canvas = tk.Canvas(self, bg=BG, highlightthickness=0, bd=0)
        self.canvas.place(x=0, y=0, relwidth=1, relheight=1)
        self.body = tk.Frame(self, bg=PANEL)
        self.body.place(x=self.PAD, y=self.TITLE_H + 6, relwidth=1, width=-2 * self.PAD,
                        relheight=1, height=-(self.TITLE_H + 6 + self.PAD))
        self.controls = tk.Frame(self, bg=PANEL_HEAD)           # buttons living in the title strip
        self.controls.place(relx=1.0, x=-12, y=6, anchor="ne")
        self.canvas.bind("<Configure>", self._draw)

    def _draw(self, _e=None):
        c, a, b = self.canvas, self.accent, self.accent2
        w, h = c.winfo_width(), c.winfo_height()
        if w < 60 or h < 60:
            return
        c.delete("all")
        c.create_rectangle(0, 0, w, h, fill=PANEL, outline="")
        c.create_rectangle(2, 2, w - 2, self.TITLE_H, fill=PANEL_HEAD, outline="")
        for y in range(4, self.TITLE_H, 3):
            c.create_line(2, y, w - 2, y, fill=blend(PANEL_HEAD, BG, .4))
        for i in range(4):                                       # glow rings (restyled by pulse())
            c.create_rectangle(i, i, w - 1 - i, h - 1 - i, outline=a, tags="ring")
        c.create_line(2, self.TITLE_H, w - 2, self.TITLE_H, fill=blend(a, PANEL, .5))
        c.create_line(2, self.TITLE_H, 130, self.TITLE_H, fill=a, width=2)
        mid = self.TITLE_H // 2
        c.create_polygon(14, mid - 6, 22, mid, 14, mid + 6, fill=b, outline="")
        c.create_text(32, mid + 1, text=self.title_text, anchor="w", fill=a, font=f("display", 11, True))
        length = 22
        for x, y, dx, dy, col in ((0, 0, 1, 1, a), (w - 1, 0, -1, 1, b), (0, h - 1, 1, -1, b), (w - 1, h - 1, -1, -1, a)):
            c.create_line(x, y + dy * length, x, y, x + dx * length, y, fill=col, width=3)
        c.create_rectangle(w // 2 - 28, h - 3, w // 2 + 28, h - 1, fill=a, outline="")
        self._apply_pulse()

    def pulse(self, level: float):
        self._pulse = level
        self._apply_pulse()

    def _apply_pulse(self):
        rings = self.canvas.find_withtag("ring")
        base = (0.80, 0.34 - 0.30 * self._pulse, 0.62, 0.84)
        for item, t in zip(rings, base):
            self.canvas.itemconfig(item, outline=blend(self.accent, PANEL, t))

    def tick(self, frame: int):
        pass


# --------------------------------------------------------------------------- #
#  Header, ticker, boot overlay
# --------------------------------------------------------------------------- #
class Header(tk.Canvas):
    H = 64
    LEDS = ("NEWS", "WX", "QUOTE")

    def __init__(self, master):
        super().__init__(master, bg=BG, height=self.H, highlightthickness=0, bd=0)
        self.states = {n: "load" for n in self.LEDS}
        self.quota = (0, backend.DAILY_LIMIT)
        self.glitch, self.items, self._clock, self.quota_w = 0, {}, "", 198
        self.bind("<Configure>", lambda e: self.redraw())

    def redraw(self):
        w, h = self.winfo_width(), self.H
        if w < 200:
            return
        self.delete("all")
        self.items = {}
        for y in range(0, h, 3):
            self.create_line(0, y, w, y, fill=blend(BG, "#0b1a33", .6))
        big = f("display", 24, True)
        self.items["t_mag"] = self.create_text(26, 26, text=TITLE, anchor="w", fill=MAGENTA, font=big)
        self.items["t_cyan"] = self.create_text(22, 26, text=TITLE, anchor="w", fill=CYAN, font=big)
        self.items["t_main"] = self.create_text(24, 26, text=TITLE, anchor="w", fill="#eafcff", font=big)
        self.create_text(25, 51, text="GLOBAL NEWS UPLINK", anchor="w", fill=DIM, font=f("mono", 8, True))

        x0 = max(340, int(w * 0.34))
        for i, name in enumerate(self.LEDS):
            x = x0 + i * 92
            self.items["led_" + name] = self.create_oval(x - 5, 21, x + 5, 31, fill=GREEN, outline="")
            self.create_text(x + 12, 26, text=name, anchor="w", fill=DIM2, font=f("mono", 9, True))
        qx = x0 + len(self.LEDS) * 92 + 24
        self.items["quota_txt"] = self.create_text(qx, 26, text="", anchor="w", fill=DIM2, font=f("mono", 9, True))
        self.create_rectangle(qx, 39, qx + self.quota_w + 2, 49, outline=blend(CYAN, BG, .5))
        self.items["quota_bar"] = self.create_rectangle(qx + 1, 40, qx + 1, 48, fill=GREEN, outline="")
        self.items["quota_x"] = qx

        self.items["clock"] = self.create_text(w - 24, 25, text="", anchor="e", fill=CYAN, font=f("display", 20, True))
        self.items["date"] = self.create_text(w - 24, 50, text="", anchor="e", fill=DIM, font=f("mono", 9, True))
        self.create_line(0, h - 2, w, h - 2, fill=blend(CYAN, BG, .55))
        self.create_line(0, h - 2, 230, h - 2, fill=CYAN, width=2)
        self.create_polygon(w - 320, h - 2, w - 308, h - 8, w - 170, h - 8, w - 158, h - 2,
                            fill=blend(MAGENTA, BG, .25), outline="")
        self._clock = ""
        self._apply_quota()

    def set_led(self, name: str, state: str):
        self.states[name] = state

    def set_quota(self, used: int, limit: int):
        self.quota = (used, limit)
        self._apply_quota()

    def _apply_quota(self):
        if "quota_bar" not in self.items:
            return
        used, limit = self.quota
        frac = min(1.0, used / max(1, limit))
        qx = self.items["quota_x"]
        col = GREEN if frac < .6 else YELLOW if frac < .85 else MAGENTA
        self.coords(self.items["quota_bar"], qx + 1, 40, qx + 1 + frac * self.quota_w, 48)
        self.itemconfig(self.items["quota_bar"], fill=col)
        self.itemconfig(self.items["quota_txt"], text=f"NEWSAPI QUOTA {used}/{limit}")

    @staticmethod
    def _scramble(text: str) -> str:
        chars = list(text)
        for _ in range(random.randint(1, 2)):
            chars[random.randrange(len(chars))] = random.choice("#%$@&X01/\\")
        return "".join(chars)

    def tick(self, frame: int):
        if "clock" not in self.items:
            return
        now = datetime.now()
        stamp = now.strftime("%H:%M:%S")
        if stamp != self._clock:
            self._clock = stamp
            self.itemconfig(self.items["clock"], text=stamp)
            self.itemconfig(self.items["date"], text=now.strftime("%a %d %b %Y").upper())
        pulse = 0.5 + 0.5 * math.sin(frame * 0.25)
        for name, state in self.states.items():
            col = {"ok": GREEN, "warn": YELLOW, "err": RED}.get(state) or blend(YELLOW, BG, .7 - .55 * pulse)
            self.itemconfig(self.items["led_" + name], fill=col)
        it = self.items
        if self.glitch > 0:
            self.glitch -= 1
            dx = random.choice((-7, -5, -3, 3, 5, 7))
            self.coords(it["t_mag"], 24 + dx, 26)
            self.coords(it["t_cyan"], 24 - dx, 26 + random.choice((-1, 0, 1)))
            self.itemconfig(it["t_main"], text=self._scramble(TITLE) if random.random() < .45 else TITLE)
        else:
            self.coords(it["t_mag"], 26, 26)
            self.coords(it["t_cyan"], 22, 26)
            self.itemconfig(it["t_main"], text=TITLE)
            if random.random() < 0.012:
                self.glitch = random.randint(4, 9)


class Ticker(tk.Canvas):
    H = 32
    LABEL_W = 132

    def __init__(self, master):
        super().__init__(master, bg=BG, height=self.H, highlightthickness=0, bd=0)
        self.base = "ESTABLISHING UPLINK TO GLOBAL NEWS GRID   ◆   "
        self.x, self.tw, self.text_id = 170.0, 1, None
        self.bind("<Configure>", lambda e: self._draw())

    def set_headlines(self, headlines):
        if headlines:
            self.base = "   ◆   ".join(" ".join(h.split()) for h in headlines) + "   ◆   "
            self._draw()

    def _draw(self):
        w, h = self.winfo_width(), self.H
        if w < 200:
            return
        self.delete("all")
        self.create_rectangle(0, 0, w, h, fill="#060914", outline="")
        self.create_line(0, 0, w, 0, fill=blend(MAGENTA, BG, .45))
        probe = self.create_text(0, 0, text=self.base, font=f("ui", 11), anchor="w")
        box = self.bbox(probe)
        self.delete(probe)
        self.tw = max(1, box[2] - box[0]) if box else 1
        self.text_id = self.create_text(self.x, h // 2, text=self.base * (int(w / self.tw) + 3), anchor="w",
                                        fill=DIM2, font=f("ui", 11))
        self.create_polygon(0, 1, self.LABEL_W, 1, self.LABEL_W - 14, h, 0, h, fill=MAGENTA, outline="", tags="lbl")
        self.create_text(14, h // 2 + 1, text="HEADLINES", anchor="w", fill=BG, font=f("display", 10, True), tags="lbl")

    def tick(self):
        if self.text_id is None:
            return
        self.x -= 2.2
        if self.x <= -self.tw:
            self.x += self.tw
        self.coords(self.text_id, self.x, self.H // 2)


class BootOverlay(tk.Canvas):
    LINES = [
        ("NEO//NEWS OS  v2.077  secure boot", CYAN),
        ("[ OK ] neural uplink established", GREEN),
        ("[ OK ] global news grid", GREEN),
        ("[ OK ] atmospheric sensors", GREEN),
        ("[ OK ] motivation module", GREEN),
        ("[WARN] reality filter disabled", YELLOW),
        ("ACCESS GRANTED. Welcome back, operator.", MAGENTA),
    ]

    def __init__(self, master, on_done):
        super().__init__(master, bg="#02030a", highlightthickness=0, bd=0)
        self.place(x=0, y=0, relwidth=1, relheight=1)
        tk.Misc.lift(self)          # Canvas.lift() would raise canvas items, not the widget
        self.on_done, self.line, self.char, self.done, self.y0 = on_done, 0, 0, False, 0
        self.rows = []
        self.bind("<Button-1>", lambda e: self.finish())
        self.bind("<Key>", lambda e: self.finish())
        self.focus_set()
        self.after(300, self._type)

    def _type(self):
        if self.done:
            return
        if not self.y0:
            h = self.winfo_height()
            self.y0 = max(150, h // 2 - 100)
            big = f("display", 40, True)
            for dx, col in ((3, MAGENTA), (-3, CYAN), (0, "#eafcff")):
                self.create_text(60 + dx, self.y0 - 80, text=TITLE, anchor="w", fill=col, font=big)
            self.create_text(62, self.y0 - 40, text="GLOBAL NEWS UPLINK  //  INITIALISING", anchor="w",
                             fill=DIM, font=f("mono", 9, True))
            self.create_text(60, h - 40, text="click or press any key to skip", anchor="w", fill=DIM,
                             font=f("mono", 9))
        if self.line >= len(self.LINES):
            self.after(450, self.finish)
            return
        text, color = self.LINES[self.line]
        if self.char == 0:
            y = self.y0 + self.line * 28
            self.rows.append(self.create_text(60, y, text="", anchor="w", fill=color, font=f("mono", 12, True)))
        self.char = min(len(text), self.char + 2)
        self.itemconfig(self.rows[-1], text="> " + text[:self.char] + ("█" if self.char < len(text) else ""))
        total = sum(len(t) for t, _ in self.LINES)
        done_chars = sum(len(t) for t, _ in self.LINES[:self.line]) + self.char
        self.delete("bar")
        by = self.y0 + len(self.LINES) * 28 + 20
        self.create_rectangle(60, by, 60 + 360, by + 12, outline=CYAN, tags="bar")
        self.create_rectangle(62, by + 2, 62 + 356 * done_chars / total, by + 10, fill=CYAN, outline="", tags="bar")
        if self.char >= len(text):
            self.line, self.char = self.line + 1, 0
            self.after(70, self._type)
        else:
            self.after(10, self._type)

    def finish(self):
        if self.done:
            return
        self.done = True
        self._glitch_out(5)

    def _glitch_out(self, n):
        self.delete("all")
        if n <= 0:
            self.destroy()
            self.on_done()
            return
        w, h = max(1, self.winfo_width()), max(1, self.winfo_height())
        for _ in range(14):
            y = random.randint(0, h)
            self.create_rectangle(0, y, w, y + random.randint(4, 40),
                                  fill=random.choice((CYAN, MAGENTA, "#02030a", "#0a1a33")), outline="")
        self.after(55, lambda: self._glitch_out(n - 1))


# --------------------------------------------------------------------------- #
#  News
# --------------------------------------------------------------------------- #
class NewsCard(tk.Frame):
    THUMB = (128, 82)

    def __init__(self, master, article, index, accent, placeholder, on_open):
        super().__init__(master, bg=CARD, bd=0, highlightthickness=1, highlightbackground=EDGE,
                         highlightcolor=EDGE, cursor="hand2")
        self.accent, self.url, self.on_open = accent, article["url"], on_open
        self.bar = tk.Frame(self, bg=accent, width=4)
        self.bar.pack(side="left", fill="y")
        self.thumb = tk.Label(self, image=placeholder, bg=CARD, bd=0)
        self.thumb.image = placeholder
        self.thumb.pack(side="right", padx=(8, 12), pady=10, anchor="n")
        mid = tk.Frame(self, bg=CARD)
        mid.pack(side="left", fill="both", expand=True, padx=(12, 4), pady=8)
        ago = backend.time_ago(article.get("published_at"))
        meta = f"{index:02d}  {article['source'].upper()}" + (f"   {ago}" if ago else "")
        self.meta = tk.Label(mid, text=meta, fg=accent, bg=CARD, font=f("mono", 9, True), anchor="w")
        self.title = tk.Label(mid, text=article["title"], fg=TEXT, bg=CARD, font=f("ui", 13, True),
                              anchor="w", justify="left", wraplength=420)
        self.desc = tk.Label(mid, text=shorten(article.get("description"), 170), fg=DIM2, bg=CARD,
                             font=f("ui", 10), anchor="w", justify="left", wraplength=420)
        self.cta = tk.Label(mid, text="OPEN STORY  >", fg=blend(accent, CARD, .4), bg=CARD,
                            font=f("mono", 8, True), anchor="w")
        for w in (self.meta, self.title, self.desc, self.cta):
            w.pack(fill="x", anchor="w", pady=(0, 3))
        if not article.get("description"):
            self.desc.pack_forget()
        self.mid = mid
        for w in (self, mid, self.meta, self.title, self.desc, self.cta, self.thumb):
            w.bind("<Enter>", lambda e: self._hover(True), add="+")
            w.bind("<Leave>", lambda e: self.after(20, self._check_leave), add="+")
            w.bind("<Button-1>", lambda e: self.on_open(self.url), add="+")

    def set_wrap(self, px: int):
        self.title.config(wraplength=px)
        self.desc.config(wraplength=px)

    def set_image(self, photo):
        self.thumb.config(image=photo)
        self.thumb.image = photo

    def _check_leave(self):
        try:
            under = self.winfo_containing(*self.winfo_pointerxy())
        except (KeyError, tk.TclError):
            return
        path, mine = str(under) if under is not None else "", str(self)
        if path != mine and not path.startswith(mine + "."):
            self._hover(False)

    def _hover(self, on: bool):
        bg = CARD_HOVER if on else CARD
        for w in (self, self.mid, self.meta, self.title, self.desc, self.cta, self.thumb):
            w.config(bg=bg)
        self.bar.config(bg=MAGENTA if on else self.accent)
        self.config(highlightbackground=self.accent if on else EDGE, highlightcolor=self.accent)
        self.title.config(fg="#ffffff" if on else TEXT)
        self.cta.config(fg=self.accent if on else blend(self.accent, CARD, .4))


class NewsPanel(HudPanel):
    ACCENTS = {"WORLD": CYAN, "TECH": PURPLE, "SCIENCE": GREEN, "SPORTS": YELLOW, "HEALTH": MAGENTA}
    SPINNER = ("[#    ]", "[##   ]", "[###  ]", "[ ### ]", "[  ###]", "[   ##]", "[    #]", "[   ##]")

    def __init__(self, master, app):
        super().__init__(master, "NEWS FEED", accent=CYAN, accent2=MAGENTA)
        self.app, self.current, self.generation, self.cards, self.loading = app, "WORLD", 0, [], False
        NeonButton(self.controls, "REFRESH", app.refresh_news, color=CYAN).pack()

        tabbar = tk.Frame(self.body, bg=PANEL)
        tabbar.pack(fill="x", padx=6, pady=(6, 2))
        self.tab_labels = {}
        for name in backend.NEWS_TABS:
            lbl = tk.Label(tabbar, text=name, font=f("mono", 10, True), padx=12, pady=4, cursor="hand2")
            lbl.pack(side="left", padx=(0, 4))
            lbl.bind("<Button-1>", lambda e, n=name: self.select(n))
            lbl.bind("<Enter>", lambda e, n=name: self._tab_hover(n, True))
            lbl.bind("<Leave>", lambda e, n=name: self._tab_hover(n, False))
            self.tab_labels[name] = lbl
        self._style_tabs()

        self.info = tk.Label(self.body, text="", fg=DIM, bg=PANEL, font=f("mono", 9), anchor="w")
        self.info.pack(fill="x", padx=10, pady=(2, 4))

        area = tk.Frame(self.body, bg=PANEL)
        area.pack(fill="both", expand=True)
        self.list_canvas = tk.Canvas(area, bg=PANEL, highlightthickness=0, bd=0, yscrollincrement=24)
        self.scroll = NeonScrollbar(area, self.list_canvas.yview)
        self.scroll.pack(side="right", fill="y", padx=(0, 2), pady=2)
        self.list_canvas.pack(side="left", fill="both", expand=True)
        self.list_canvas.configure(yscrollcommand=self.scroll.set)
        self.inner = tk.Frame(self.list_canvas, bg=PANEL)
        self.window = self.list_canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.inner.bind("<Configure>", lambda e: self.list_canvas.configure(scrollregion=self.list_canvas.bbox("all")))
        self.list_canvas.bind("<Configure>", self._relayout)
        self.msg = tk.Label(self.list_canvas, text="", fg=YELLOW, bg=PANEL, font=f("mono", 11, True), justify="center")

    # tabs ------------------------------------------------------------------
    def _style_tabs(self):
        for name, lbl in self.tab_labels.items():
            acc = self.ACCENTS[name]
            if name == self.current:
                lbl.config(bg=acc, fg=BG)
            else:
                lbl.config(bg=PANEL_HEAD, fg=blend(acc, PANEL, .2))

    def _tab_hover(self, name, on):
        if name != self.current:
            self.tab_labels[name].config(fg=self.ACCENTS[name] if on else blend(self.ACCENTS[name], PANEL, .2))

    def select(self, name):
        if name == self.current and self.cards:
            return
        self.current = name
        self._style_tabs()
        self.app.load_news(name)

    # states ----------------------------------------------------------------
    def show_loading(self, tab):
        self.loading = True
        self._clear_cards()
        self.msg.config(fg=YELLOW, text=f"DECRYPTING {tab} FEED\n{self.SPINNER[0]}")
        self.msg.place(relx=.5, rely=.35, anchor="center")
        self.info.config(text=f"{tab} FEED  //  CONNECTING…")

    def show_message(self, text, color=MAGENTA):
        self.loading = False
        self._clear_cards()
        self.msg.config(fg=color, text=text, wraplength=max(240, self.list_canvas.winfo_width() - 80))
        self.msg.place(relx=.5, rely=.35, anchor="center")

    def _clear_cards(self):
        for card in self.cards:
            card.destroy()
        self.cards = []
        self.list_canvas.yview_moveto(0)

    def render(self, tab, result):
        if tab != self.current:
            return
        self.loading = False
        if not result.articles:
            self.info.config(text=f"{tab} FEED  //  NO DATA")
            self.show_message((result.error or "No stories were returned.") + "\n\nCheck the SYSTEM LOG below.")
            return
        self.msg.place_forget()
        self._clear_cards()
        self.generation += 1
        accent = self.ACCENTS[tab]
        for i, article in enumerate(result.articles, 1):
            card = NewsCard(self.inner, article, i, accent, self.app.thumb_placeholder, self.app.open_url)
            card.pack(fill="x", padx=(2, 8), pady=(0, 8))
            self.cards.append(card)
        self._relayout()
        label = {"live": "LIVE", "cache": "CACHED", "stale": "STALE CACHE"}.get(result.source, result.source.upper())
        stamp = datetime.fromtimestamp(result.fetched_at).strftime("%H:%M")
        self.info.config(text=f"{tab} FEED  //  {len(result.articles)} STORIES  //  {label}  //  SYNC {stamp}")
        self.app.load_thumbnails(self.generation, [a.get("image") for a in result.articles])

    def set_thumb(self, generation, index, pil_image):
        if generation == self.generation and index < len(self.cards):
            self.cards[index].set_image(ImageTk.PhotoImage(pil_image))

    def _relayout(self, _e=None):
        width = self.list_canvas.winfo_width()
        if width < 50:
            return
        self.list_canvas.itemconfig(self.window, width=width)
        wrap = max(220, width - 4 - 4 - NewsCard.THUMB[0] - 70)
        for card in self.cards:
            card.set_wrap(wrap)

    def tick(self, frame):
        if self.loading and frame % 3 == 0:
            text = self.msg.cget("text").split("\n")[0]
            self.msg.config(text=f"{text}\n{self.SPINNER[(frame // 3) % len(self.SPINNER)]}")


# --------------------------------------------------------------------------- #
#  Weather
# --------------------------------------------------------------------------- #
class WeatherPanel(HudPanel):
    def __init__(self, master, app, city):
        super().__init__(master, "ATMOSPHERE", accent=YELLOW, accent2=CYAN)
        self.app, self.data, self.message, self.frame_no = app, None, "ACQUIRING ATMOSPHERIC DATA", 0
        self.entry = tk.Entry(self.controls, width=14, bg=PANEL_HEAD, fg=CYAN, insertbackground=CYAN, relief="flat",
                              font=f("mono", 10), highlightthickness=1, highlightbackground=EDGE, highlightcolor=CYAN)
        self.entry.insert(0, city)
        self.entry.bind("<Return>", lambda e: self._submit())
        self.entry.pack(side="left", padx=(0, 6), ipady=2)
        NeonButton(self.controls, "SET", self._submit, color=YELLOW).pack(side="left")
        self.cv = tk.Canvas(self.body, bg=PANEL, highlightthickness=0, bd=0)
        self.cv.pack(fill="both", expand=True)
        self.cv.bind("<Configure>", lambda e: self.redraw())

    def _submit(self):
        city = self.entry.get().strip()
        if city:
            self.app.load_weather(city)
            self.cv.focus_set()

    def show(self, data):
        self.data, self.message = data, ""
        self.entry.delete(0, "end")
        self.entry.insert(0, data["city"])
        self.redraw()

    def show_error(self, message):
        if self.data is None:
            self.message = message
            self.redraw()

    def redraw(self):
        c = self.cv
        w, h = c.winfo_width(), c.winfo_height()
        if w < 120:
            return
        c.delete("all")
        d = self.data
        if d is None:
            self.spin_id = c.create_text(w // 2, h // 2, text=self.message, fill=YELLOW if "ACQUIRING" in self.message else MAGENTA,
                                         font=f("mono", 11, True), width=w - 40, justify="center")
            return
        u = d["unit"]
        c.create_text(12, 10, text=f"{d['city']}, {d['country']}".upper(), anchor="w", fill=MAGENTA, font=f("mono", 10, True))
        ns, ew = ("N" if d["lat"] >= 0 else "S"), ("E" if d["lon"] >= 0 else "W")
        c.create_text(w - 10, 10, text=f"{abs(d['lat']):.2f}°{ns}  {abs(d['lon']):.2f}°{ew}", anchor="e", fill=DIM, font=f("mono", 8))
        draw_icon(c, d["icon"], 58, 66, 74, "icon", night=not d["is_day"])
        c.create_text(112 + 2, 60 + 2, text=f"{d['temp']}°", anchor="w", fill=blend(CYAN, PANEL, .7), font=f("display", 36, True), tags="glow")
        c.create_text(112, 60, text=f"{d['temp']}°", anchor="w", fill=CYAN, font=f("display", 36, True))
        c.create_text(114, 92, text=d["label"].upper(), anchor="w", fill=TEXT, font=f("mono", 10, True))

        rows = [("FEELS", f"{d['feels']}°"), ("HUMID", f"{d['humidity']}%"), ("WIND", f"{d['wind']} {d['wind_unit']}"),
                ("PRESS", f"{d['pressure']} hPa"), ("RISE", d["sunrise"]), ("SET", d["sunset"])]
        two_cols = w >= 470
        x0 = max(250, int(w * .52))
        col_w = (w - x0 - 8) // 2 if two_cols else w - x0
        for i, (label, value) in enumerate(rows if two_cols else rows[:3]):
            col, row = (i // 3, i % 3) if two_cols else (0, i)
            x, y = x0 + col * col_w, 34 + row * 21
            c.create_text(x, y, text=label, anchor="w", fill=DIM, font=f("mono", 8, True))
            c.create_text(x + 46, y, text=value, anchor="w", fill=TEXT, font=f("mono", 9, True))

        c.create_line(8, 106, w - 8, 106, fill=blend(YELLOW, PANEL, .6))
        days = d["daily"]
        cw = (w - 16) / max(1, len(days))
        for i, day in enumerate(days):
            cx = 8 + cw * (i + .5)
            c.create_text(cx, 117, text=day["day"], fill=YELLOW if i == 0 else CYAN, font=f("mono", 9, True))
            draw_icon(c, day["icon"], cx, 139, 30, "mini")
            c.create_text(cx, 162, text=f"{day['hi']}°/{day['lo']}°", fill=TEXT, font=f("mono", 9, True))
            if i < len(days) - 1:
                c.create_line(8 + cw * (i + 1), 112, 8 + cw * (i + 1), 168, fill=blend(CYAN, PANEL, .85))

    def tick(self, frame):
        self.frame_no = frame
        if self.data:
            self.cv.itemconfig("glow", fill=blend(CYAN, PANEL, .85 - .3 * (0.5 + 0.5 * math.sin(frame * .08))))


# --------------------------------------------------------------------------- #
#  Quote + portrait
# --------------------------------------------------------------------------- #
class QuotePanel(HudPanel):
    PORTRAIT = (112, 140)

    def __init__(self, master, app):
        super().__init__(master, "DAILY MOTIVATION", accent=MAGENTA, accent2=CYAN)
        self.app, self.quote, self.photos, self.cur = app, None, [], 0
        self.typed, self.full, self.text_id, self.flicker, self.status = 0, "", None, 0, "loading"
        NeonButton(self.controls, "NEXT", app.next_quote, color=CYAN).pack()
        self.cv = tk.Canvas(self.body, bg=PANEL, highlightthickness=0, bd=0)
        self.cv.pack(fill="both", expand=True)
        self.cv.bind("<Configure>", lambda e: self.layout())

    def show(self, quote):
        self.quote, self.full, self.typed = quote, quote["text"], 0
        self.photos, self.cur, self.status = [], 0, "loading"
        self.layout()

    def set_portrait(self, frames):
        if frames:
            self.photos = [ImageTk.PhotoImage(img) for img in frames]
            self.status = "ok"
        else:
            self.status = "nosignal"
        self.layout()

    def layout(self):
        c = self.cv
        w, h = c.winfo_width(), c.winfo_height()
        if w < 200 or not self.quote:
            return
        c.delete("all")
        pw, ph = self.PORTRAIT
        px, py = 14, 12
        image = self.photos[0] if self.photos else self.app.noise_portrait
        self.img_id = c.create_image(px, py, anchor="nw", image=image)
        if not self.photos:
            c.create_text(px + pw // 2, py + ph // 2, fill=YELLOW if self.status == "loading" else MAGENTA,
                          text="LOADING…" if self.status == "loading" else "NO SIGNAL", font=f("mono", 10, True))
        for x, y, dx, dy, col in ((px - 5, py - 5, 1, 1, MAGENTA), (px + pw + 5, py - 5, -1, 1, CYAN),
                                  (px - 5, py + ph + 5, 1, -1, CYAN), (px + pw + 5, py + ph + 5, -1, -1, MAGENTA)):
            c.create_line(x, y + dy * 12, x, y, x + dx * 12, y, fill=col, width=2)
        c.create_text(px, py + ph + 14, text="IMAGE: WIKIPEDIA", anchor="w", fill=DIM, font=f("mono", 7))

        tx = px + pw + 24
        tw = max(120, w - tx - 14)
        c.create_text(tx - 2, py - 8, text="“", anchor="nw", fill=MAGENTA, font=f("display", 34, True))
        size = 13 if len(self.full) <= 100 else 12
        qfont = f("ui", size, italic=True)
        probe = c.create_text(tx, py + 26, anchor="nw", width=tw, font=qfont, text=self.full)
        text_bottom = c.bbox(probe)[3]                      # measure the finished quote, then remove the probe
        c.delete(probe)
        self.text_id = c.create_text(tx, py + 26, anchor="nw", width=tw, fill=TEXT, font=qfont,
                                     text=self.full[:self.typed])
        q = self.quote
        ay = min(h - 38, text_bottom + 52)
        c.create_text(tx + 1, ay + 1, text=f"— {q['author']}".upper(), anchor="sw", fill=blend(MAGENTA, PANEL, .6),
                      font=f("display", 11, True), width=tw)
        c.create_text(tx, ay, text=f"— {q['author']}".upper(), anchor="sw", fill=MAGENTA,
                      font=f("display", 11, True), width=tw)
        c.create_text(tx, ay + 24, text=q["role"], anchor="sw", fill=DIM, font=f("mono", 8), width=tw)

    def tick(self, frame):
        if self.text_id is not None and self.typed < len(self.full):
            self.typed = min(len(self.full), self.typed + 2)
            cursor = "█" if self.typed < len(self.full) else ""
            self.cv.itemconfig(self.text_id, text=self.full[:self.typed] + cursor)
        if len(self.photos) == 3:                              # occasional portrait glitch
            if self.flicker > 0:
                self.flicker -= 1
                self.cv.itemconfig(self.img_id, image=self.photos[random.choice((1, 2))])
                if self.flicker == 0:
                    self.cv.itemconfig(self.img_id, image=self.photos[0])
            elif random.random() < 0.012:
                self.flicker = random.randint(2, 4)


# --------------------------------------------------------------------------- #
#  System log
# --------------------------------------------------------------------------- #
class LogPanel(HudPanel):
    COLORS = {"info": CYAN, "ok": GREEN, "warn": YELLOW, "err": RED}

    def __init__(self, master):
        super().__init__(master, "SYSTEM LOG", accent=GREEN, accent2=CYAN)
        self.prompt = tk.Label(self.body, text="root@neo:~$ ", anchor="w", fg=GREEN, bg="#03060d", font=f("mono", 9, True))
        self.prompt.pack(side="bottom", fill="x")
        self.text = tk.Text(self.body, bg="#03060d", fg=GREEN, font=f("mono", 9), relief="flat", bd=0,
                            highlightthickness=0, wrap="word", state="disabled", padx=8, pady=4, cursor="arrow", height=1)
        self.text.pack(fill="both", expand=True)
        self.text.tag_config("ts", foreground=DIM)
        for name, color in self.COLORS.items():
            self.text.tag_config(name, foreground=color)

    def write(self, message: str, level: str = "info"):
        self.text.config(state="normal")
        self.text.insert("end", datetime.now().strftime("%H:%M:%S ") + "", "ts")
        self.text.insert("end", message + "\n", level)
        lines = int(self.text.index("end-1c").split(".")[0])
        if lines > 150:
            self.text.delete("1.0", f"{lines - 150}.0")
        self.text.see("end")
        self.text.config(state="disabled")

    def tick(self, frame):
        if frame % 12 == 0:
            self.prompt.config(text="root@neo:~$ " + ("█" if (frame // 12) % 2 == 0 else " "))


# --------------------------------------------------------------------------- #
#  Application
# --------------------------------------------------------------------------- #
class App(tk.Tk):
    def __init__(self):
        super().__init__()
        init_fonts()
        self.title("NEO//NEWS  -  Global Intelligence Dashboard")
        self.configure(bg=BG)
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        w, h = min(1380, sw - 60), min(840, sh - 90)
        self.geometry(f"{w}x{h}+{max(0, (sw - w) // 2)}+{max(0, (sh - h) // 3)}")
        self.minsize(1080, 660)

        self.settings = backend.load_settings()
        self.q: queue.Queue = queue.Queue()
        self.pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="neo-api")
        self.thumb_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="neo-img")
        self.portrait_cache, self.frame_no, self.quote_offset, self.last_refresh = {}, 0, 0, 0.0
        self.thumb_placeholder = ImageTk.PhotoImage(make_noise(NewsCard.THUMB))
        self.noise_portrait = ImageTk.PhotoImage(make_noise(QuotePanel.PORTRAIT))

        self.bg = tk.Canvas(self, bg=BG, highlightthickness=0)
        self.bg.place(x=0, y=0, relwidth=1, relheight=1)
        self.bg.bind("<Configure>", self._draw_background)
        self.header, self.ticker = Header(self), Ticker(self)
        self.news = NewsPanel(self, self)
        self.weather = WeatherPanel(self, self, self.settings["city"])
        self.quote = QuotePanel(self, self)
        self.logp = LogPanel(self)
        self.panels = [self.news, self.weather, self.quote, self.logp]

        self.bind("<Configure>", self._layout)
        self.bind_all("<MouseWheel>", self._wheel)
        self.bind_all("<Button-4>", self._wheel)
        self.bind_all("<Button-5>", self._wheel)
        self.protocol("WM_DELETE_WINDOW", self._close)

        self.update_idletasks()
        self._layout()
        self.boot = BootOverlay(self, lambda: self.log("Boot sequence complete.", "ok"))
        self.after(50, self._start)
        self.after(60, self._poll)
        self.after(40, self._tick)

    # layout ------------------------------------------------------------------
    def _draw_background(self, _e=None):
        w, h = self.bg.winfo_width(), self.bg.winfo_height()
        self.bg.delete("all")
        for x in range(0, w, 40):
            self.bg.create_line(x, 0, x, h, fill=blend(BG, CYAN, .05))
        for y in range(0, h, 40):
            self.bg.create_line(0, y, w, y, fill=blend(BG, CYAN, .05))

    def _layout(self, e=None):
        if e is not None and e.widget is not self:
            return
        W, H = self.winfo_width(), self.winfo_height()
        if W < 400:
            return
        m, gap = 14, 12
        self.header.place(x=0, y=0, width=W, height=Header.H)
        self.ticker.place(x=0, y=H - Ticker.H, width=W, height=Ticker.H)
        top, bottom = Header.H + 10, H - Ticker.H - 10
        avail_h, avail_w = bottom - top, W - 2 * m
        left_w = int(avail_w * 0.58) - gap // 2
        right_x = m + left_w + gap
        right_w = W - m - right_x
        weather_h = 226
        log_h = max(90, min(150, int(avail_h * .20)))
        quote_h = avail_h - weather_h - log_h - 2 * gap
        if quote_h < 205:
            log_h = max(64, log_h - (205 - quote_h))
            quote_h = avail_h - weather_h - log_h - 2 * gap
        self.news.place(x=m, y=top, width=left_w, height=avail_h)
        self.weather.place(x=right_x, y=top, width=right_w, height=weather_h)
        self.quote.place(x=right_x, y=top + weather_h + gap, width=right_w, height=quote_h)
        self.logp.place(x=right_x, y=top + weather_h + quote_h + 2 * gap, width=right_w, height=log_h)

    def _wheel(self, e):
        try:
            widget = self.winfo_containing(e.x_root, e.y_root)
        except (KeyError, tk.TclError):
            return
        while widget is not None and widget is not self.news.list_canvas:
            widget = getattr(widget, "master", None)
        if widget is None:
            return
        step = -1 if getattr(e, "num", 0) == 4 or (e.num != 5 and e.delta > 0) else 1
        self.news.list_canvas.yview_scroll(step * 3, "units")

    # background work -----------------------------------------------------------
    def _submit(self, tag, ctx, fn, *args):
        def job():
            try:
                self.q.put((tag, ctx, "ok", fn(*args)))
            except Exception as exc:  # reported in the log, never crashes the UI
                self.q.put((tag, ctx, "err", exc))
        self.pool.submit(job)

    def _start(self):
        self.log("NEO//NEWS online. Starting subsystems…", "info")
        self.header.set_quota(*backend.get_usage())
        backend.prune_cache("thumbs")
        self.load_news("WORLD")
        self.load_weather(self.settings["city"])
        self.load_quote()
        self.after(int(self.settings["news_ttl_minutes"]) * 60_000, self._auto_refresh)

    def _auto_refresh(self):
        self.log("Auto-refresh cycle.", "info")
        self.load_news(self.news.current)
        self.load_weather(self.settings["city"])
        self.after(int(self.settings["news_ttl_minutes"]) * 60_000, self._auto_refresh)

    def log(self, message, level="info"):
        self.logp.write(message, level)

    def load_news(self, tab, force=False):
        self.header.set_led("NEWS", "load")
        self.news.show_loading(tab)
        self.log(f"Requesting {tab} feed…" + (" (forced)" if force else ""), "info")
        self._submit("news", tab, backend.get_news, tab, force)

    def refresh_news(self):
        now = time.monotonic()
        if self.last_refresh and now - self.last_refresh < 15:
            self.log("Refresh cooldown: wait a few seconds (saves your API quota).", "warn")
            return
        self.last_refresh = now
        self.load_news(self.news.current, force=True)

    def load_weather(self, city):
        self.header.set_led("WX", "load")
        self.log(f"Scanning atmosphere for {city}…", "info")
        self._submit("weather", city, backend.get_weather, city)

    def load_quote(self):
        quote = backend.get_daily_quote(self.quote_offset)
        self.quote.show(quote)
        self.header.set_led("QUOTE", "load")
        self._submit("portrait", quote["wiki"], self._build_portrait, quote["wiki"])

    def next_quote(self):
        self.quote_offset += 1
        self.load_quote()

    def _build_portrait(self, wiki):
        if wiki in self.portrait_cache:
            return self.portrait_cache[wiki]
        path = backend.fetch_portrait(wiki)
        frames = make_portrait_frames(path, QuotePanel.PORTRAIT) if path else None
        if frames:
            self.portrait_cache[wiki] = frames
        return frames

    def load_thumbnails(self, generation, urls):
        for index, url in enumerate(urls):
            if url:
                self.thumb_pool.submit(self._thumb_job, generation, index, url)

    def _thumb_job(self, generation, index, url):
        if generation != self.news.generation:
            return
        try:
            path = backend.download_image(url)
            image = stylize_thumb(path, NewsCard.THUMB) if path else None
        except Exception:
            image = None
        if image is not None:
            self.q.put(("thumb", (generation, index), "ok", image))

    def open_url(self, url):
        self.log("Opening story in browser.", "info")
        webbrowser.open(url)

    def _poll(self):
        try:
            while True:
                self._handle(*self.q.get_nowait())
        except queue.Empty:
            pass
        self.after(60, self._poll)

    def _handle(self, tag, ctx, status, value):
        if tag == "thumb":
            self.news.set_thumb(ctx[0], ctx[1], value)
        elif tag == "news":
            if status == "err":
                self.header.set_led("NEWS", "err")
                self.log(f"{ctx} feed failed: {value}", "err")
                self.news.show_message(f"Feed failed: {value}")
                return
            self.header.set_quota(*backend.get_usage())
            led = {"live": "ok", "cache": "ok", "stale": "warn"}.get(value.source, "err")
            self.header.set_led("NEWS", led)
            self.log(f"{ctx}: {len(value.articles)} stories [{value.source.upper()}]",
                     "ok" if led == "ok" else "warn")
            if value.error:
                self.log(value.error, "warn" if value.articles else "err")
            self.news.render(ctx, value)
            if ctx == self.news.current and value.articles:
                self.ticker.set_headlines([a["title"] for a in value.articles[:12]])
        elif tag == "weather":
            if status == "err":
                self.log(f"Weather: {value}", "err")
                self.header.set_led("WX", "err" if self.weather.data is None else "warn")
                self.weather.show_error(str(value))
                if self.weather.data:
                    self.weather.entry.delete(0, "end")
                    self.weather.entry.insert(0, self.weather.data["city"])
                return
            self.weather.show(value)
            self.header.set_led("WX", "ok")
            self.log(f"Atmosphere {value['city']}: {value['temp']}{value['unit']}, {value['label']}", "ok")
            if ctx.strip().lower() != self.settings["city"].strip().lower():
                self.settings["city"] = ctx.strip()
                backend.save_settings(self.settings)
        elif tag == "portrait":
            if ctx != (self.quote.quote or {}).get("wiki"):
                return                                         # user already moved to another quote
            frames = None if status == "err" else value
            self.quote.set_portrait(frames)
            self.header.set_led("QUOTE", "ok" if frames else "warn")
            self.log("Portrait synced." if frames else "Portrait unavailable (offline?). Quote still shown.",
                     "ok" if frames else "warn")

    # animation loop -------------------------------------------------------------
    def _tick(self):
        self.frame_no += 1
        n = self.frame_no
        if n % 2 == 0:
            level = 0.5 + 0.5 * math.sin(n * 0.06)
            for panel in self.panels:
                panel.pulse(level)
        self.header.tick(n)
        self.ticker.tick()
        for panel in self.panels:
            panel.tick(n)
        self.after(40, self._tick)

    def _close(self):
        self.pool.shutdown(wait=False, cancel_futures=True)
        self.thumb_pool.shutdown(wait=False, cancel_futures=True)
        self.destroy()


def main():
    load_private_fonts()
    App().mainloop()


if __name__ == "__main__":
    main()
