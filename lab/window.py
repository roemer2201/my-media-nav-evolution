"""CE scanout, mouse input and independent PC audio controls."""

import io
import struct
import time

from display import SIZE, pg
from media import SECTOR

DARK, KEY, TEXT, ACCENT = "#111921", "#27333f", "#e7edf3", "#68e7c2"
# Keep the entire 800 x 480 guest area at (0, 0), independent of the bezel.
KEYS = {
    "power": (12, 56, ""), "down": (84, 48, "-"), "up": (138, 48, "+"),
    "mute": (192, 74, "MUTE"), "prev": (554, 72, "PREV"),
    "next": (632, 76, "PLAY"), "stop": (714, 74, "STOP"),
}


def surface(pixels):
    # The pinned LCD profile is little-endian RGB565 with no line padding.
    frame = pg.Surface(SIZE, depth=16, masks=(0xf800, 0x07e0, 0x001f, 0))
    frame.get_buffer().write(pixels)
    return frame


class MonitorRate:
    """Resample the two CE stereo S16LE rates to 48 kHz across DMA boundaries."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.previous = None
        self.phase = 147

    def convert(self, rate, data):
        if rate not in (44100, 48000) or len(data) % 4:
            raise ValueError("expected 44.1 or 48 kHz stereo PCM16")
        if rate == 48000:
            self.reset()
            return data
        # Each input interval spans 160 units. Output samples are 147
        # units apart. Extend the first sample backwards for one interval.
        out = bytearray()
        phase = self.phase
        for left, right in struct.iter_unpack("<hh", data):
            a, b = self.previous or (left, right)
            while phase <= 160:
                out.extend(struct.pack("<hh", a + ((left - a) * phase + 80) // 160,
                                       b + ((right - b) * phase + 80) // 160))
                phase += 147
            phase -= 160
            self.previous = left, right
        self.phase = phase
        return bytes(out)


class Window:
    """Front-panel actions affect the host monitor, never the physical MICOM."""

    def __init__(self, disk):
        pg.display.init()
        if pg.display.get_driver() == "offscreen":
            pg.display.quit()
            raise ValueError("no display, use MEDIANAV_LAB_OUTPUT for a headless capture")
        pg.font.init()
        self.screen = pg.display.set_mode((800, 558))
        pg.display.set_caption("Media Nav Evolution 9.1.3 | Windows CE")
        self.fonts = {size: pg.font.Font(None, size) for size in (18, 21, 26, 34, 84)}
        self.disk = disk
        self.speaker = None
        self.resampler = MonitorRate()
        self.audio_drops = 0
        self.pressed = self.standby = self.muted = False
        self.previous = self.clock = None
        self.tracks = None
        self.index = -1
        self.volume = 50
        self.message = "USB ready" if disk else "No USB image"
        self.splash()
        self.draw_controls()

    def enable_audio(self):
        """Reserve a channel for guest PCM. Keep host MP3 preview out of this run."""
        pg.mixer.init(frequency=48000, size=-16, channels=2, buffer=512, allowedchanges=0)
        if pg.mixer.get_init() != (48000, -16, 2):
            raise ValueError("guest audio requires stereo 48 kHz signed 16-bit SDL output")
        self.speaker = pg.mixer.Channel(0)
        self.speaker.set_volume(self.volume / 100)
        self.message = "CE audio ready"
        self.draw_controls()

    def pcm(self, rate, data):
        """Pace a fast guest against SDL, with a bound for a stalled device."""
        if self.standby:
            self.audio_drops += 1
            return
        deadline = time.monotonic() + 0.1
        while self.speaker.get_queue() is not None:
            if time.monotonic() >= deadline:
                self.audio_drops += 1
                self.resampler.reset()
                return
            time.sleep(0.001)
        sound = pg.mixer.Sound(buffer=self.resampler.convert(rate, data))
        self.speaker.queue(sound)
        label = f"CE PCM {rate} Hz"
        if self.message != label:
            self.message = label
            self.draw_controls()

    def splash(self):
        self.screen.fill(DARK, (0, 0, *SIZE))
        self.label("Starting Windows CE 6.0 ...", (400, 240), 26)

    def label(self, message, center, size=21, color=TEXT):
        text = self.fonts[size].render(message, True, color)
        self.screen.blit(text, text.get_rect(center=center))

    def draw_controls(self):
        """Draw the host controls outside the guest display."""
        self.screen.fill(DARK, (0, 480, 800, 78))
        for key, (x, width, title) in KEYS.items():
            active = not self.standby and (key == "power" or key == "mute" and self.muted)
            color = ACCENT if active else TEXT
            if (self.standby and key != "power") or ((not self.disk or self.speaker) and x >= 554):
                color = "#7d8992"
            pg.draw.rect(self.screen, KEY, (x, 495, width, 48), border_radius=8)
            mid = x + width // 2, 519
            if key == "power":
                pg.draw.circle(self.screen, color, mid, 12, 3)
                pg.draw.rect(self.screen, KEY, (35, 505, 11, 12))
                pg.draw.line(self.screen, color, (40, 504), (40, 518), 3)
            else:
                if key == "next" and self.index >= 0:
                    title = "NEXT"
                self.label(title, mid, 34 if len(title) == 1 else 21, color)
        level = 0 if self.muted else self.volume
        source = "CE" if self.speaker else "PC"
        self.label(f"{source} AUDIO    /    VOL {level}%", (409, 507), 18, ACCENT)
        self.screen.set_clip((278, 518, 264, 28))
        self.label(self.message.rsplit("/", 1)[-1], (409, 531))
        self.screen.set_clip(None)
        pg.display.flip()

    def play(self, step):
        """Preview a user track via SDL, leaving the guest USB file handle alone."""
        from pyfatfs.PyFatFS import PyFatFS
        with PyFatFS(self.disk.stream.name, offset=self.disk.partition * SECTOR, read_only=True) as fat:
            if self.tracks is None:
                self.tracks = sorted(p for p in fat.walk.files() if p.lower().endswith(".mp3"))
            if not self.tracks:
                self.message = "No MP3 files on USB"
                return
            index = (self.index + step) % len(self.tracks) if self.index >= 0 else (0 if step > 0 else -1)
            # Select the file first, so a broken one cannot block the buttons.
            self.index = index % len(self.tracks)
            track = self.tracks[self.index]
            with fat.openbin(track) as stream:
                # Decode from an independent buffer after closing the FAT volume.
                if fat.getsize(track) > 128 * 1024 * 1024:
                    raise ValueError("MP3 exceeds 128 MiB")
                data = stream.read()
        if not pg.mixer.get_init():
            pg.mixer.init()
        pg.mixer.music.load(io.BytesIO(data), "mp3")
        pg.mixer.music.set_volume(0 if self.muted else self.volume / 100)
        pg.mixer.music.play()
        self.message = track

    def control(self, key):
        """Suspend the display and PC playback without resetting CE."""
        if key == "power":
            self.standby = not self.standby
            self.clock = None
            self.previous = b""  # redraw the guest or start screen on wake
            if self.speaker:
                if self.standby:
                    self.speaker.stop()
                    self.resampler.reset()
            elif pg.mixer.get_init():
                if self.standby:
                    pg.mixer.music.pause()
                else:
                    pg.mixer.music.unpause()
        elif self.standby:
            return
        elif key in ("up", "down", "mute"):
            if key == "mute":
                self.muted = not self.muted
            else:
                self.volume = max(0, min(100, self.volume + (5 if key == "up" else -5)))
                self.muted = False
            if self.speaker:
                self.speaker.set_volume(0 if self.muted else self.volume / 100)
            elif pg.mixer.get_init():
                pg.mixer.music.set_volume(0 if self.muted else self.volume / 100)
        elif self.speaker:
            return
        elif self.disk and key in ("prev", "next"):
            from fs.errors import FSError
            from pyfatfs._exceptions import PyFATException
            try:
                self.play(1 if key == "next" else -1)
            except (FSError, PyFATException, OSError, ValueError, pg.error) as error:
                # Reading a bad file can fail before SDL replaces the old song.
                if pg.mixer.get_init():
                    pg.mixer.music.stop()
                self.message = str(error)
        elif key == "stop" and self.disk:
            if pg.mixer.get_init():
                pg.mixer.music.stop()
            self.message = "Stopped"
            self.index = -1
        self.draw_controls()

    def events(self, pixels, buttons):
        return pg.event.get()

    def __call__(self, pixels, buttons):
        """Forward LCD clicks as calibrated down/up samples and reserve the strip for the host."""
        shortcuts = {pg.K_F5: "next", pg.K_F6: "stop", pg.K_m: "mute",
                     pg.K_MINUS: "down", pg.K_PLUS: "up", pg.K_F8: "power",
                     pg.K_KP_MINUS: "down", pg.K_KP_PLUS: "up"}
        for event in self.events(pixels, buttons):
            if event.type == pg.QUIT or event.type == pg.KEYDOWN and event.key == pg.K_ESCAPE:
                return False
            if event.type == pg.KEYDOWN:
                # On some keyboards '+' requires Shift and the key code is '='.
                if getattr(event, "unicode", "") == "+":
                    self.control("up")
                elif event.key in shortcuts:
                    self.control(shortcuts[event.key])
            elif event.type in (pg.MOUSEBUTTONDOWN, pg.MOUSEBUTTONUP) and event.button == 1:
                x, y = event.pos
                if event.type == pg.MOUSEBUTTONDOWN:
                    if 495 <= y < 543:
                        for key, (left, width, _) in KEYS.items():
                            if left <= x < left + width:
                                self.control(key)
                                break
                    elif pixels and not self.standby and 0 <= x < 800 and 0 <= y < 480:
                        buttons.append((7, x, y))
                        self.pressed = True
                elif self.pressed:
                    buttons.append((13, max(0, min(799, x)), max(0, min(479, y))))
                    self.pressed = False
        if self.standby:
            clock = time.strftime("%H:%M")
            if clock != self.clock:
                self.screen.fill(DARK, (0, 0, *SIZE))
                self.label(clock, (400, 240), 84)
                self.clock = clock
                pg.display.flip()
        elif pixels != self.previous:
            if pixels:
                self.screen.blit(surface(pixels), (0, 0))
            else:
                self.splash()
            self.previous = pixels
            pg.display.flip()
        return True

    def close(self):
        if pg.mixer.get_init():
            pg.mixer.music.unload()
            pg.mixer.quit()
        pg.display.quit()
