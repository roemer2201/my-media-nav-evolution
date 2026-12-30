"""Small, opt-in 9.1.3 COM2 peer. No hardware connection or stored traffic."""

from functools import reduce
from operator import xor

START = 0xaa
ACK = 0xa6
BOOT_MODES = ("boot", "boot-poll")

# Virtual PC and SHA-256 of 128 bytes at each MicomManager call site.
SITES = {
    0x22eb8: ("boot_status", "3fdcbc5efa8ef3bbfabca51578635ba647527b8bfa5d0274f36dd27a37f6c770"),
    0x246c0: ("com4_return", "c41ddb6f30fa2bf78c5e8e978a345726c70becd344ad970a081c06609be73934"),
    0x24c20: ("appmain_call", "dba81f80ee7daeebc0cc5b27da4c8af074820109d44e351a388a5b3616f88c09"),
    0x24c28: ("appmain_return", "aee14fa90827e84d9a857b2fe550c21dc44e7b064860feaa9c19f9bc1250caef"),
}


def frame(manager, group, command, payload):
    data = bytes((START, manager << 4 | group, command, len(payload))) + payload
    return data + bytes((reduce(xor, data),))


# MicomManager.exe 9.1.3, SendReadCmd at 0x24878. Observe retries only.
IO_STATUS_READ = frame(9, 5, 1, (0x90).to_bytes(4, "little"))


class Micom:
    """Respond to the startup poll and optionally the periodic empty command."""

    def __init__(self, mode):
        if mode not in ("ack", *BOOT_MODES):
            raise ValueError("invalid synthetic MICOM mode")
        self.mode = mode
        self.buffer = bytearray()
        self.polls = 0
        self.replies = 0
        self.status_seen = False
        self.io_status_reads = 0
        self.periodic_polls = 0
        self.periodic_acks = 0

    def send(self, value):
        if not self.buffer and value != START:
            return b""
        self.buffer.append(value)
        if len(self.buffer) < 4 or len(self.buffer) < self.buffer[3] + 5:
            return b""
        data = self.buffer
        self.buffer = bytearray()
        if data == IO_STATUS_READ:
            self.io_status_reads += 1
            return b""
        # SendCommandEx at 0x191e4. The same command is also sent before
        # startup. Wait for the verified status handler, not just TX.
        if self.status_seen and self.replies and data == frame(1, 1, 255, b""):
            self.periodic_polls += 1
            if self.mode == "boot-poll":
                self.periodic_acks += 1
                self.replies += 1
                return bytes((ACK,))
            return b""
        if data != frame(1, 1, 0, b""):
            return b""
        self.polls += 1
        if self.mode == "ack":
            self.replies += 1
            return bytes((ACK,))
        if self.replies:
            return b""
        self.replies += 1
        # Boot status handler reads a little-endian word. All low mode
        # bits clear select the firmware's "Virgin" branch (0x22f40).
        return bytes((ACK,)) + frame(data[1] >> 4, 2, 0, bytes(2))
