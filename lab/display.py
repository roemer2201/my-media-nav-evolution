"""Tiny single-window CE test backend. All drawing requests originate in MIPS code."""

import os
import struct
from collections import Counter, deque

os.environ["PYGAME_HIDE_SUPPORT_PROMPT"] = "1"
import pygame as pg

from build import GUI_API
from guest import Guest

SIZE = (800, 480)
WINDOW = 1
STOCK_FONT = 2


def rgb(color):
    return color & 255, (color >> 8) & 255, (color >> 16) & 255


class Display(Guest):
    """Implement just the GDI, input and window contract of the example app."""

    def __init__(self, data):
        super().__init__(data)
        pg.font.init()
        self.frame = pg.Surface(SIZE)
        self.messages = deque()
        self.objects = {STOCK_FONT: pg.font.Font(None, 20)}
        self.current = STOCK_FONT
        self.next_handle = STOCK_FONT + 1
        self.dc = None
        self.dc_users = Counter()
        self.ink = 0
        self.labels = deque(maxlen=512)
        self.debug = deque(maxlen=32)
        self.status = self.invoke(self.entry, 0, 0, 0, 0)

    def tap(self, x, y):
        if not self.waiting or not (0 <= x < SIZE[0] and 0 <= y < SIZE[1]):
            raise ValueError("unexpected touch event")
        self.messages.append((0x202, x, y))
        self.status = self.resume()

    def string(self, addr):
        data = bytearray()
        for i in range(512):
            char = self.cpu.mem_read(addr + 2 * i, 2)
            if char == b"\0\0":
                return data.decode("utf-16le")
            data.extend(char)
        raise ValueError("unterminated or oversized guest string")

    def region(self, addr):
        left, top, right, bottom = struct.unpack("<4i", self.cpu.mem_read(addr, 16))
        if not (0 <= left <= right <= 800 and 0 <= top <= bottom <= 480):
            raise ValueError("drawing outside the test display")
        return pg.Rect(left, top, right - left, bottom - top)

    def allocate_handle(self):
        """Keep retired handles invalid for the lifetime of the test process."""
        key = self.next_handle
        if key > 0xffffffff:
            raise ValueError("guest handle space exhausted")
        self.next_handle += 1
        return key

    def handle(self, value):
        if len(self.objects) >= 64:
            raise ValueError("guest GDI object limit")
        key = self.allocate_handle()
        self.objects[key] = value
        return key

    def require_dc(self, key):
        """Validate the shared display context before any drawing operation."""
        if self.dc is None or key != self.dc:
            raise ValueError(f"expected an acquired display context handle, got {key:#x}")

    def gdi(self, key, kind):
        """Look up a guest handle and name the mistake if it has the wrong type."""
        value = self.objects.get(key)
        if not isinstance(value, kind):
            wanted = "font" if kind is pg.font.Font else "solid brush"
            raise ValueError(f"expected a {wanted} handle, got {key:#x}")
        return value

    def api(self, dll, key):
        if dll != "coredll.dll" or key not in GUI_API:
            return super().api(dll, key)
        name = GUI_API[key]
        a, b, c, _ = (self.arg(i) for i in range(4))
        if name == "GetSystemMetrics" and a in (0, 1):
            return SIZE[a]
        if name == "GetModuleHandleW":
            return 0x10000
        if name == "OutputDebugStringW":
            self.debug.append(self.string(a))
            return 0
        if name == "CreateWindowExW":
            if (self.arg(6), self.arg(7)) != SIZE:
                raise ValueError("only a single 800 x 480 window is supported")
            self.messages.append((15, 0, 0))
            return WINDOW
        if name == "GetMessageW":
            if not self.messages:
                return None
            event, x, y = self.messages.popleft()
            self.cpu.mem_write(a, struct.pack("<7I", WINDOW, event, 0, x | (y << 16), 0, x, y))
            return 1
        if name in ("RegisterClassW", "DestroyWindow", "ValidateRect"):
            return 1
        if name == "GetDC":
            if a not in (0, WINDOW):
                raise ValueError(f"expected a lab window or desktop handle, got {a:#x}")
            if self.dc is None:
                self.dc = self.allocate_handle()
            self.dc_users[a] += 1
            self.labels.clear()
            return self.dc
        if name == "ReleaseDC":
            self.require_dc(b)
            if not self.dc_users[a]:
                raise ValueError(f"ReleaseDC got no acquisition for window {a:#x}")
            self.dc_users[a] -= 1
            if not self.dc_users[a]:
                del self.dc_users[a]
            if not self.dc_users:
                self.dc = None
                self.current = STOCK_FONT
                self.ink = 0
            return 1
        if name in ("FillRect", "SelectObject", "SetTextColor", "SetBkMode", "DrawTextW"):
            self.require_dc(a)
        if name == "SetBkMode":
            return 1
        if name == "CreateSolidBrush":
            return self.handle(rgb(a))
        if name == "FillRect":
            self.frame.fill(self.gdi(c, tuple), self.region(b))
            return 1
        if name == "CreateFontIndirectW":
            height = abs(struct.unpack("<i", self.cpu.mem_read(a, 4))[0])
            if not 1 <= height <= 128:
                raise ValueError("invalid guest font height")
            font = pg.font.Font(None, round(height * 1.33))
            font.set_bold(self.word(a + 16) >= 700)
            return self.handle(font)
        if name == "SelectObject":
            self.gdi(b, pg.font.Font)  # Only fonts affect the supported drawing calls.
            old, self.current = self.current, b
            return old
        if name == "DeleteObject":
            if a not in self.objects:
                raise ValueError(f"DeleteObject got unknown handle {a:#x}")
            if a == STOCK_FONT:
                raise ValueError(f"DeleteObject cannot delete the stock font {a:#x}")
            if a == self.current:
                raise ValueError(f"DeleteObject cannot delete selected font {a:#x}")
            del self.objects[a]
            return 1
        if name == "SetTextColor":
            old, self.ink = self.ink, b
            return old
        if name == "DrawTextW" and c == 0xffffffff and self.arg(4) == 0x25:
            area = self.region(self.arg(3))
            text = self.string(b)
            self.labels.append(text)
            glyphs = self.gdi(self.current, pg.font.Font).render(text, True, rgb(self.ink))
            self.frame.set_clip(area)
            self.frame.blit(glyphs, glyphs.get_rect(center=area.center))
            self.frame.set_clip(None)
            return glyphs.get_height()
        if name in ("memcpy", "memset") and c <= 65536:
            data = bytes(self.cpu.mem_read(b, c)) if name == "memcpy" else bytes([b & 255]) * c
            self.cpu.mem_write(a, data)
            return a
        return super().api(dll, key)


def show(display):
    """Run on the desktop with one mouse release per CE tap."""
    if display.waiting:
        pg.display.init()
        try:
            if pg.display.get_driver() == "offscreen":
                raise ValueError("no desktop display, use smoke or firmware for headless tests")
            screen = pg.display.set_mode(display.frame.get_size())
            pg.display.set_caption("Media Nav Lab  |  MIPS application  |  simulated display")
            while display.waiting:
                screen.blit(display.frame, (0, 0))
                pg.display.flip()
                event = pg.event.wait()
                if event.type == pg.QUIT or (event.type == pg.KEYDOWN and event.key == pg.K_ESCAPE):
                    return
                # SDL captures a pressed mouse, so a release can lie outside the window.
                if (event.type == pg.MOUSEBUTTONUP and event.button == 1
                        and display.frame.get_rect().collidepoint(event.pos)):
                    display.tap(*event.pos)
        finally:
            pg.display.quit()
    if display.status:
        raise ValueError(f"guest returned {display.status}")
