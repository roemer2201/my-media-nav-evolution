"""Optional host menu for the verified LG 9.1.3 Nav tile. No guest installation."""
from collections import deque
from pathlib import Path
from weakref import WeakMethod

from build import compile_app
from desktop import has_home
from display import Display, pg
from kernel import RAM
from window import Window

NAV = pg.Rect(298, 265, 204, 131)
BACK = pg.Rect(628, 22, 140, 58)
DOOM = pg.Rect(32, 398, 736, 66)
SAVE = pg.Rect(495, 384, 273, 64)
CARDS = (
    ("Navigation", "Original starten", "#53dbd6"),
    ("Farbjagd", "9 Treffer in Folge", "#ff9474"),
    ("Hardware", "Lab analysieren", "#adabff"),
)
TILES = tuple(pg.Rect(32 + 250 * i, 127, 236, 258) for i in range(3))
INK, MUTED, PANEL, BG = "#f4f8ff", "#adbfd2", "#1a2e44", "#0c1929"


def snapshot(info):
    """Allowlist measured counters. Never include paths, raw bytes or IDs."""
    usb = info.get("usb", {})
    card = info["storage"]
    measured = {
        "emulated": True, "cpu_model": "MIPS32 74Kf", "mapped_ram_mib": RAM >> 20,
        "display": "800 x 480 RGB565", "rtc_ticks": info["rtc_ticks"],
        "touch_samples": info["touch_samples"], "micom_profile": info["micom"]["mode"],
        "com2_tx_bytes": info["com2"]["tx_bytes"], "com2_rx_bytes": info["com2"]["rx_bytes"],
        "com4_tx_bytes": info.get("com4", {}).get("tx_bytes"),
        "com4_rx_bytes": info.get("com4", {}).get("rx_bytes"),
        "mmc_read": card["sectors_read"], "mmc_written": card["sectors_written"],
        "usb_configured": usb.get("configured", False), "usb_read": usb.get("sectors_read", 0),
        "pcm_frames": info.get("guest_audio", {}).get("pcm_frames"),
    }
    if "sectors_written" in usb:
        measured["usb_written"] = usb["sectors_written"]
    return measured


class NavWindow(Window):
    def __init__(self, disk, *, doom=None):
        self.doom = doom
        self.doom_error = False
        self.game_data = compile_app(Path(__file__).parent / "apps" / "Farbjagd.c")
        self.down = self.saved = None
        super().__init__(disk)

    def bind_report(self, report):
        self.board_report = WeakMethod(report)

    def events(self, pixels, buttons):
        pending = deque(pg.event.get())
        while pending:
            event = pending.popleft()
            if event.type in (pg.MOUSEBUTTONDOWN, pg.MOUSEBUTTONUP) and event.button == 1:
                if event.type == pg.MOUSEBUTTONDOWN:
                    if (not self.standby and not self.pressed and not buttons and pixels
                            and NAV.collidepoint(event.pos) and has_home(pixels)):
                        self.down = event.pos
                        continue
                elif self.down is not None:
                    start, self.down = self.down, None
                    if (not self.standby and pixels and has_home(pixels)
                            and NAV.collidepoint(event.pos) and not buttons):
                        choice = self.menu(pending)
                        if choice == "quit" or any(e.type == pg.QUIT for e in pending):
                            yield pg.event.Event(pg.QUIT)
                            return
                        if choice == "nav":
                            buttons.extend(((7, *start), (13, *event.pos)))
                        self.previous = None
                        self.draw_controls()
                        return
                    continue
            yield event

    def menu(self, pending):
        # Stay inside refresh while the guest is paused. No menu event goes
        # through the touch driver. Do not mix the host game into CE memory.
        game = info = down = None
        self.paint()
        while True:
            e = pending.popleft() if pending else pg.event.wait()
            if e.type == pg.QUIT:
                return "quit"
            if e.type == pg.KEYDOWN and e.key == pg.K_ESCAPE:
                if not game and not info:
                    return "back"
                game = info = down = None
                self.paint()
            if e.type not in (pg.MOUSEBUTTONDOWN, pg.MOUSEBUTTONUP) or e.button != 1:
                continue
            if e.type == pg.MOUSEBUTTONDOWN:
                down = e.pos
                continue
            start, down = down, None
            if start is None:
                continue

            def hit(rect):
                return rect.collidepoint(start) and rect.collidepoint(e.pos)

            if game:
                if hit(pg.Rect(0, 0, 800, 480)):
                    game.tap(*e.pos)
                    if not game.waiting:
                        game = None
            elif hit(BACK):
                if not info:
                    return "back"
                info = None
            elif info:
                if hit(SAVE):
                    self.saved = info
            elif self.doom and hit(DOOM):
                from doom_launcher import play
                if any(event.type == pg.QUIT for event in pending):
                    return "quit"
                if pg.mixer.get_init():
                    pg.mixer.pause()
                    pg.mixer.music.pause()
                try:
                    result = play(self.doom, pg)
                finally:
                    if pg.mixer.get_init():
                        pg.mixer.unpause()
                        pg.mixer.music.unpause()
                if result == "quit":
                    return "quit"
                self.doom_error = result == "error"
            elif hit(TILES[0]):
                return "nav"
            elif hit(TILES[1]):
                game = Display(self.game_data)
            elif hit(TILES[2]):
                report = self.board_report()
                if report is None:
                    raise ValueError("no board attached to the Nav menu")
                info = snapshot(report())
            self.paint(game, info)

    def paint(self, game=None, info=None):
        screen = self.screen
        screen.fill(BG)
        self.label("LAB   /   Windows CE pausiert", (400, 518), 21, MUTED)
        if game:
            screen.blit(game.frame, (0, 0))
            pg.display.flip()
            return
        pg.draw.rect(screen, PANEL, BACK, border_radius=13)
        self.label("Zur\u00fcck", BACK.center, 26, INK)
        heading = "Hardware im Emulator" if info else "Navigation und Apps"
        screen.blit(self.fonts[34].render(heading, True, INK), (34, 39))
        if info:
            frames = info["pcm_frames"]
            rows = (
                ("CPU-Modell", info["cpu_model"]), ("RAM zugeordnet", f"{info['mapped_ram_mib']} MiB"),
                ("Display", info["display"]), ("RTC-Ticks", info["rtc_ticks"]),
                ("Touch-Samples", info["touch_samples"]), ("MICOM simuliert", info["micom_profile"]),
                ("COM2 TX / RX", f"{info['com2_tx_bytes']} / {info['com2_rx_bytes']} B"),
                ("MMC lesen / schreiben", f"{info['mmc_read']} / {info['mmc_written']}"),
                ("USB gelesen", info["usb_read"] if info["usb_configured"] else "nicht aktiv"),
                ("PCM-Frames", "aus" if frames is None else frames),
            )
            for i, (name, value) in enumerate(rows):
                x, y = 32 + 375 * (i // 5), 104 + 51 * (i % 5)
                pg.draw.line(screen, PANEL, (x, y + 37), (x + 360, y + 37))
                screen.blit(self.fonts[21].render(name, True, MUTED), (x, y))
                text = self.fonts[21].render(str(value), True, INK)
                screen.blit(text, text.get_rect(topright=(x + 355, y)))
            self.label("MMC und USB in Sektoren", (154, 410), 21, MUTED)
            pg.draw.rect(screen, CARDS[2][2], SAVE, border_radius=14)
            self.label("Im Bericht" if info is self.saved else "In Bericht aufnehmen", SAVE.center, 26, BG)
        else:
            for i, (box, (name, hint, color)) in enumerate(zip(TILES, CARDS)):
                pg.draw.rect(screen, PANEL, box, border_radius=20)
                x, y = box.centerx, 215
                if i == 0:
                    pg.draw.polygon(screen, color, [(x, y-43), (x+37, y+34), (x, y+17), (x-37, y+34)])
                elif i == 1:
                    for j in range(9):
                        square = (x - 37 + 26 * (j % 3), y - 37 + 26 * (j // 3), 22, 22)
                        pg.draw.rect(screen, color if j == 4 else MUTED, square, border_radius=5)
                else:
                    pg.draw.rect(screen, color, (x-34, y-34, 68, 68), 5, border_radius=9)
                    pg.draw.rect(screen, color, (x-15, y-15, 30, 30), border_radius=4)
                    for j in (-18, 0, 18):
                        for side in (-1, 1):
                            pg.draw.line(screen, color, (x+side*34, y+j), (x+side*45, y+j), 4)
                            pg.draw.line(screen, color, (x+j, y+side*34), (x+j, y+side*45), 4)
                self.label(name, (x, 302), 34, INK)
                self.label(hint, (x, 340), 21, color)
            if self.doom:
                pg.draw.rect(screen, PANEL, DOOM, border_radius=14)
                title = "DOOM   /   Fehler beim Start - erneut versuchen" if self.doom_error else "DOOM   /   Auf dem PC starten"
                self.label(title, DOOM.center, 26, "#ffb474")
            else:
                self.label("Nur in dieser Sitzung", (400, 431), 21, MUTED)
        pg.display.flip()
