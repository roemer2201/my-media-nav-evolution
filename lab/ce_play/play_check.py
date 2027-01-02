# SPDX-License-Identifier: GPL-2.0-only
"""Play the linked MIPS program without firmware. COREDLL calls are substitutes.

This checks the game, the touch controls and the cleanup on the emulated CPU.
It says nothing about the CE window manager, the LG software or the speed.
"""
import re
import struct

import unicorn.mips_const as reg

from display import Display, WINDOW
from guest import RETURN, RW, RX

CODE, CELL, HEAP, ZONE = 0x7300000, 0x7310000, 0x7400000, 0x8000000
DOWN, UP = 0x201, 0x202
BUTTONS = {name: (x, 40 + 80 * i) for x, names in (
    (40, "forward left right back step_left step_right"), (760, "exit start weapon use fire run"))
    for i, name in enumerate(names.split())}
WEAPONS, AMMO, HEALTH = 9, 4, 100
COMPLETED, DEAD = 6, 1  # gameaction_t, playerstate_t
SYMBOLS = ("players", "gameepisode", "gamemap", "gameaction")


def text(data, arg):
    """The few printf conversions used by the engine."""
    def one(match):
        flags, width, precision, kind = match.groups()
        if kind == "%":
            return "%"
        width = arg() if width == "*" else int(width or 0)
        precision = arg() if precision == "*" else int(precision) if precision else None
        value = arg()
        if kind == "s":
            return value(precision).rjust(width)
        value = value.number
        if kind == "c":
            return chr(value & 255)
        value = value - (1 << 32) if kind in "di" and value >> 31 else value
        digits = ("%x" if kind in "xX" else "%d") % value
        return digits.zfill(precision or (width if "0" in flags else 0)).rjust(width)
    return re.sub(r"%([-0+ ]*)(\d*|\*)(?:\.(\d*|\*))?l?([a-zA-Z%])", one, data)


class Game(Display):
    """Serve one process. The script returns the next window message or None."""

    def __init__(self, app, wad, symbols, script, *, fail=None, polls=2000):
        self.wad, self.symbols, self.script, self.fail, self.polls = wad, symbols, script, fail, polls
        self.clock, self.position, self.heap = 1000, 0, HEAP + 16
        self.files = self.zones = self.windows = self.blits = self.reads = 0
        self.proc = self.captured = self.exit_code = self.bitmap = None
        self.ready = False
        super().__init__(app)

    def resume(self, entry=None):
        if not self.ready:
            self.ready = True
            self.cpu.mem_map(CODE, 4096, RX)
            # Tail call through CELL, then a plain return for "no message".
            self.cpu.mem_write(CODE, struct.pack("<6I", 0x3c190000 | (CELL >> 16), 0x8f390000, 0x03200008, 0,
                                                 0x03e00008, 0))
            for base, size in ((CELL, 4096), (HEAP, 1 << 20)):
                self.cpu.mem_map(base, size, RW)
            for address, (_, key) in self.calls.items():
                if key in (859, 709, 265):  # these enter the window procedure
                    self.cpu.mem_write(address, struct.pack("<II", 0x08000000 | CODE >> 2, 0))
        self.waiting = False
        pc = entry or self.cpu.reg_read(reg.UC_MIPS_REG_PC)
        self.cpu.emu_start(pc, RETURN, timeout=90_000_000)
        if not self.waiting and self.cpu.reg_read(reg.UC_MIPS_REG_PC) != RETURN:
            raise ValueError("game exceeded the time limit")
        return self.cpu.reg_read(reg.UC_MIPS_REG_V0)

    def send(self, *message):
        """Let the guest run its window procedure as the body of this call."""
        for register, value in zip(range(reg.UC_MIPS_REG_A0, reg.UC_MIPS_REG_A0 + 4), message):
            self.cpu.reg_write(register, value)
        self.put(CELL, self.proc if message else CODE + 16)
        return 0

    def cstring(self, address, limit=4096):
        data = bytearray()
        while len(data) < limit and (value := self.cpu.mem_read(address + len(data), 1)[0]):
            data.append(value)
        return bytes(data)

    def allocate(self, size):
        address, self.heap = self.heap, self.heap + (size + 31 & ~15)
        if self.heap > HEAP + (1 << 20):
            raise ValueError("unexpected CRT heap use")
        self.put(address - 4, size)
        return address

    def format(self, template, values):
        class Value:
            def __init__(self, number, read):
                self.number, self.read = number, read

            def __call__(self, limit):
                return self.read(self.number, 4096 if limit is None else limit).decode("latin-1")
        return text(self.cstring(template).decode("latin-1"),
                    lambda: Value(next(values), self.cstring)).encode("latin-1")

    def api(self, dll, key):
        a, b, c, d = (self.arg(i) for i in range(4))
        cpu = self.cpu
        # Window manager
        if key == 95:
            self.proc = self.word(a + 4)
            return int(self.fail != "class")
        if key == 246:
            if self.fail == "window":
                return 0
            self.windows += 1
            return super().api(dll, key)
        if key == 262 and self.fail == "dc":
            return 0
        if key == 264:
            return 0
        if key == 864:  # PeekMessageW, one script step per empty queue
            message = self.messages.popleft() if self.messages else None
            if not message:
                self.polls -= 1
                if self.polls < 0:
                    raise ValueError("script did not end the game")
                message = self.script(self)
            if message:
                kind, x, y = message
                cpu.mem_write(a, struct.pack("<7I", WINDOW, kind, 0, x | y << 16, 0, x, y))
            return int(bool(message))
        if key == 859:
            return self.send(*struct.unpack("<4I", cpu.mem_read(a, 16)))
        if key == 708:
            self.captured = a
            return 0
        if key == 709:
            window, self.captured = self.captured, None
            return self.send(*((window, 0x215, 0, 0) if window else ()))
        if key == 265:
            self.windows -= 1
            return self.send(a, 2, 0, 0)
        if key == 1667:
            args = [self.arg(i) for i in range(1, 13)]
            header = struct.unpack("<13I", cpu.mem_read(args[9], 52))
            if (args[:8] != [80, 0, 640, 480, 0, 0, 320, 200] or args[10:] != [0, 0xcc0020]
                    or header != (40, 320, 200, 0x100001, 3, 128000, 0, 0, 0, 0, 0xf800, 0x7e0, 0x1f)):
                raise ValueError("unexpected StretchDIBits parameters")
            self.blits += 1
            self.bitmap = bytes(cpu.mem_read(args[8], 128000))
            return 0 if self.fail == "blit" else 200
        # Process, memory, time and files
        if key == 6:
            self.exit_code = a
            return None
        if key == 524:
            if self.fail == "zone":
                return 0
            cpu.mem_map(ZONE, b, RW)
            self.zones += 1
            return ZONE
        if key == 525 and (a, b, c) == (ZONE, 0, 0x8000):
            self.zones -= 1
            return 1
        if key == 535:
            return self.clock
        if key == 496:
            self.clock += a
            return 0
        if key == 168 and self.string(a) == r"\MD\PLAY.WAD" and b == 0x80000000 and self.arg(4) == 3:
            if self.fail == "missing":
                return 0xffffffff
            self.files += 1
            return 44
        if key == 173 and a == 44 and d in (0, 2):
            self.position = b if d == 0 else len(self.wad) - int(self.fail == "length")
            return self.position
        if key == 170 and a == 44:
            self.reads += 1
            data = self.wad[self.position:self.position + c]
            data = data[:-1] if self.fail == "read" and self.reads > 2 else data
            cpu.mem_write(b, data)
            self.put(d, len(data))
            self.position += len(data)
            return 1
        if key == 553 and a == 44:
            self.files -= 1
            return 1
        # C runtime
        if key in (1044, 1046):
            if c:
                cpu.mem_write(a, bytes(cpu.mem_read(b, c)))
            return a
        if key == 1047:
            if c:
                cpu.mem_write(a, bytes([b & 255]) * c)
            return a
        if key == 1346:
            return self.allocate(a * b)
        if key == 1041:
            return self.allocate(a)
        if key == 1054:
            address = self.allocate(b)
            if a:
                cpu.mem_write(address, bytes(cpu.mem_read(a, min(self.word(a - 4), b))))
            return address
        if key == 1018:
            return 0
        if key == 988:
            return abs(a - (1 << 32) if a >> 31 else a)
        if key == 993:
            number = re.match(rb"\s*-?\d+", self.cstring(a))
            return int(number[0]) if number else 0
        if key in (1090, 1091):
            return ord(chr(a & 255).lower() if key == 1090 else chr(a & 255).upper())
        if key == 1064:
            index = self.cstring(a).find(bytes([b & 255]))
            return a + index if index >= 0 else 0
        if key in (1043, 1065, 1070, 1410, 1411):
            limit = 4096 if key in (1065, 1410) else c
            read = (lambda p: bytes(cpu.mem_read(p, c))) if key == 1043 else (lambda p: self.cstring(p, limit))
            left, right = read(a), read(b)
            if key in (1410, 1411):
                left, right = left.lower(), right.lower()
            return (left > right) - (left < right)
        if key in (1066, 1071):
            cpu.mem_write(a, self.cstring(b) + b"\0" if key == 1066 else self.cstring(b, c).ljust(c, b"\0"))
            return a
        if key == 1068:
            return len(self.cstring(a))
        if key in (719, 729, 1147):
            size, template = (1 << 16, b) if key == 719 else (b, c)
            values = ((self.word(d + 4 * i) for i in range(40)) if key == 1147
                      else (self.arg(i) for i in range(2 if key == 719 else 3, 40)))
            data = self.format(template, values)
            cpu.mem_write(a, (data + b"\0")[:size])
            return len(data) if len(data) < size else 0xffffffff
        return super().api(dll, key)

    def value(self, name):
        return self.word(self.symbols[name])

    def player(self):
        """Find weapons, health and ammunition from the known start of a game."""
        base = self.symbols["players"]
        words = struct.unpack("<100I", self.cpu.mem_read(base, 400))
        owned = (1, 1) + (0,) * (WEAPONS - 2)
        at = [i for i in range(100 - WEAPONS) if words[i:i + WEAPONS] == owned and words[i + WEAPONS] == 50]
        health = [i for i in range(20) if words[i:i + 2] == (HEALTH, HEALTH) or words[i:i + 2] == (HEALTH, 0)]
        if len(at) != 1 or not health or words[at[0] - 2] != 1:
            raise ValueError("unexpected player state at the start")
        return base, base + 4 * (at[0] - 2), base + 4 * at[0], base + 4 * (at[0] + WEAPONS)


def play(app, wad, symbols, steps, **options):
    """Steps are a wait in tics, a tap, a hold or a check on the running game."""
    queue = []
    for action, value in steps:
        if action == "tap":
            queue += [(DOWN, *BUTTONS[value]), (UP, *BUTTONS[value]), None]
        elif action == "hold":
            queue += [(DOWN, *BUTTONS[value[0]])] + [None] * value[1] + [(UP, *BUTTONS[value[0]])]
        elif action == "wait":
            queue += [None] * value
        else:
            queue.append(value)

    def script(game):
        while queue and callable(queue[0]):
            queue.pop(0)(game)
        return queue.pop(0) if queue else None
    return Game(app, wad, symbols, script, polls=len(queue) + 20, **options)


def require(condition, message):
    if not condition:
        raise ValueError("play check: " + message)


def clean(game):
    return not (game.files or game.zones or game.windows or game.captured)


def self_test(app, wad, symbols):
    commercial = b"MAP01\0\0\0" in wad
    state, notes = {}, {}

    def note(name, read):
        return "do", lambda game: notes.__setitem__(name, read(game))

    def begin(game):
        state["player"] = game.player()
        notes["ammo"] = game.word(state["player"][3])

    def position(game):
        actor = game.word(game.symbols["players"])
        return bytes(game.cpu.mem_read(actor + 12, 8))  # x and y follow the thinker

    def where(game):
        return game.value("gameepisode"), game.value("gamemap")

    picture = lambda game: game.bitmap
    game = play(app, wad, symbols, [
        ("wait", 2), note("title", picture), ("tap", "start"), ("wait", 20), ("do", begin),
        note("from", position), note("start", picture), ("hold", ("forward", 12)),
        note("to", position), note("walked", picture), ("hold", ("left", 8)), note("turned", picture),
        ("hold", ("fire", 30)), note("shots", lambda g: g.word(state["player"][3])), ("tap", "exit")])
    require(game.status == 0 and game.exit_code is None and clean(game), "exit left resources behind")
    require(game.debug[-1] == "CE play: exit" and list(game.debug).count("CE play: moved") == 1, "messages")
    require(notes["from"] != notes["to"], "the player did not move")
    require(len({notes[k] for k in ("title", "start", "walked", "turned")}) == 4, "the picture did not change")
    require(notes["shots"] < notes["ammo"] == 50, "no shot was fired")

    # Every owned weapon must come up, whatever the engine does with shared keys.
    # The chainsaw hides the fist. Shareware has no plasma rifle or BFG.
    expected = set(range(1, WEAPONS)) - (set() if commercial else {8})
    if not commercial and b"E3M1\0\0\0\0" not in wad:
        expected -= {5, 6}

    def arm(game):
        begin(game)
        _, _, owned, ammo = state["player"]
        for i in expected | {0}:
            game.put(owned + 4 * i, 1)
        for i in range(AMMO):
            game.put(ammo + 4 * i, 40)
        state["seen"] = []

    steps = [("wait", 2), ("tap", "start"), ("wait", 20), ("do", arm)]
    for _ in range(WEAPONS):
        steps += [("tap", "weapon"), ("wait", 45),
                  ("do", lambda game: state["seen"].append(game.word(state["player"][1])))]
    play(app, wad, symbols, steps + [("tap", "exit")])
    require(set(state["seen"]) == expected, f"weapon cycle {state['seen']}")

    # The exit switch and death only set these values. Nothing else reacts to them.
    last = 30 if commercial else 8
    steps = [("wait", 2), ("tap", "start"), ("wait", 4)]
    maps = []
    for _ in range(last + 1):
        steps += [("do", lambda game: maps.append(where(game))),
                  ("do", lambda game: game.put(game.symbols["gameaction"], COMPLETED)), ("wait", 4)]
    steps += [("do", lambda game: game.put(game.symbols["players"] + 4, DEAD)),
              note("died", where), ("tap", "use"), ("wait", 3), ("tap", "use"), ("wait", 4),
              note("again", lambda g: (where(g), g.word(g.symbols["players"] + 4))), ("tap", "exit")]
    game = play(app, wad, symbols, steps)
    require(maps[:last] == [(1, i) for i in range(1, last + 1)], f"level order {maps}")
    follow = (1, 1) if commercial or b"E2M1\0\0\0\0" not in wad else (2, 1)
    require(maps[last] == follow, f"continued with {maps[last]}")
    require(notes["again"] == (notes["died"], 0), f"respawn {notes['died']} -> {notes['again']}")
    require(clean(game), "exit after the last map")

    for fail, message in (("missing", "missing PLAY.WAD"), ("length", "wrong IWAD length"),
                          ("read", "IWAD read failed"), ("zone", "no zone"), ("class", "register failed"),
                          ("window", "window failed"), ("dc", "no DC"), ("blit", "blit failed")):
        game = play(app, wad, symbols, [("wait", 5)], fail=fail)
        require(game.exit_code == 1 and game.debug[-1] == message and clean(game), f"error exit for {fail}")
    print(f"MIPS game check passed without firmware: {last + 1} level changes, "
          f"{len(expected)} weapons, respawn, exit and eight error cases")


def symbols_of(elf):
    table = {s.name: s["st_value"] for s in elf.get_section_by_name(".symtab").iter_symbols()}
    return {name: table[name] for name in SYMBOLS}
