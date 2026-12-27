"""Host controls for the startup log and live A/B test alongside the guest window."""

from blue import players
from display import Display, pg

DARK, PANEL, TEXT, DIM, MINT = "#101b23", "#1d303b", "#e9f3f5", "#9bb4c1", "#64e1c4"


class Bench:
    """The host strip below the guest switches between independent test contexts."""

    def __init__(self, app, kernel, blue):
        self.demo = Display(app)
        self.kernel = kernel
        self.players = players(blue)
        self.page = 0
        self.frame = pg.Surface((800, 544))
        self.fonts = {size: pg.font.Font(None, size) for size in (23, 26, 34)}
        self.draw()

    @property
    def waiting(self):
        return self.demo.waiting

    @property
    def status(self):
        return self.demo.status

    def tap(self, x, y):
        if y >= 480:
            self.page = min(2, x * 3 // 800)
        elif self.page == 2:
            self.demo.tap(x, y)
        elif self.page == 1 and 380 <= y < 448:
            for player in self.players.values():
                if 30 <= x < 264 and len(player.queue) < 25:
                    player.submit(20484)
                elif 282 <= x < 516 and player.queue:
                    player.complete()
                elif 534 <= x < 768:
                    while player.queue:
                        player.complete()
        self.draw()

    def text(self, x, y, message, size=23, color=TEXT, center=False):
        glyphs = self.fonts[size].render(message, True, color)
        self.frame.blit(glyphs, (x - glyphs.get_width() // 2 if center else x, y))

    def draw(self):
        self.frame.fill(DARK)
        if self.page == 0:
            self.text(30, 24, "Windows CE 6.0   /   Early boot", 34)
            self.text(30, 65, f"NK.bin   9.1.3     {self.kernel['records']} records     "
                      f"{self.kernel['named_exports']} named COREDLL exports", 23, DIM)
            self.frame.fill("#0b161b", (30, 102, 740, 284))
            lines = [line for line in self.kernel["uart"].splitlines() if line]
            for i, line in enumerate(lines[-13:]):
                self.text(46, 111 + 20 * i, line, 23, DIM)
            self.text(30, 407, self.kernel["stop"], 26, MINT)
            self.text(30, 438, "Trace stopped at the OEM milestone. The Windows CE desktop is not running.", 23, DIM)
        elif self.page == 1:
            self.text(30, 24, "Blue.exe   /   A2DP startup", 34)
            self.text(30, 65, "Send 20,484 bytes of PCM per tap. Audio and completion events are simulated.", 23, DIM)
            for i, (threshold, player) in enumerate(self.players.items()):
                y = 116 + 128 * i
                count = len(player.queue)
                self.text(30, y, "Original" if i == 0 else "BT5", 26)
                self.text(166, y, f"{count} / 25 pending", 23, DIM)
                # Read the state bit set by WinPlay and cleared by its callback.
                playing = player.playing
                self.text(612, y, "RUNNING" if playing else "PAUSED", 26, MINT if playing else DIM)
                for slot in range(25):
                    self.frame.fill(MINT if slot < count else PANEL, (30 + slot * 30, y + 34, 24, 32))
                self.frame.fill(TEXT, (30 + (threshold - 1) * 30, y + 71, 24, 3))
                last = next((f"{name} at {n}" for name, n in reversed(player.events)
                             if name != "waveOutWrite"), "Waiting for first restart")
                self.text(30, y + 84, f"Threshold {threshold}     /     {last}", 23, DIM)
            for i, label in enumerate(("Add buffer", "Complete one", "Drain queue")):
                self.frame.fill(PANEL, (30 + i * 252, 380, 234, 68))
                self.text(147 + i * 252, 403, label, 26, MINT, center=True)
        else:
            self.frame.blit(self.demo.frame, (0, 0))

        for i, label in enumerate(("NK.bin trace", "Blue.exe A/B", "C application")):
            x = i * 800 // 3
            selected = i == self.page
            self.frame.fill(MINT if selected else PANEL, (x, 480, 265, 64))
            self.text(x + 133, 503, label, 26, DARK if selected else TEXT, center=True)
