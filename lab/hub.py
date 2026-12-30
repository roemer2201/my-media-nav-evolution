"""One USB 2.0 hub with two fixed ports for high-speed storage."""

import struct

DEVICE = bytes.fromhex("12 01 00 02 09 00 01 40 fe ca 14 09 00 01 00 00 00 01")
CONFIG = bytes.fromhex(
    "09 02 19 00 01 01 00 c0 00"  # self-powered
    "09 04 00 00 01 09 00 00 00"
    "07 05 81 03 01 00 0c")       # interrupt IN, one byte
DESCRIPTOR = bytes((9, 0x29, 2, 9, 0, 1, 0, 0, 255))
CONNECTION, ENABLE, RESET, POWER, HIGH_SPEED = 1, 2, 0x10, 0x100, 0x400


class Hub:
    def __init__(self, children):
        if not 1 <= len(children) <= 2:
            raise ValueError("the hub needs one or two sticks")
        self.children = children
        self.descriptors = self.notifications = 0
        self.reset()

    def reset(self):
        self.status = [0, 0]
        self.change = [0, 0]
        self.configured = False
        self.control = b""
        self.addresses = {0: self}
        self.pending = {}
        for child in self.children:
            child.reset()

    def forget(self, child):
        self.pending.pop(child, None)
        self.addresses = {a: d for a, d in self.addresses.items() if d is not child}

    def port(self, number, request, feature):
        if number not in (1, 2):
            raise ValueError("invalid hub port")
        i = number - 1
        child = self.children[i] if i < len(self.children) else None
        if request == 0 and not feature:
            return struct.pack("<HH", self.status[i], self.change[i])
        if request == 3 and feature == 8:  # PORT_POWER
            self.status[i] |= POWER
            if child and not self.status[i] & CONNECTION:
                self.status[i] |= CONNECTION | HIGH_SPEED
                self.change[i] |= CONNECTION
        elif request == 3 and feature == 4 and self.status[i] & CONNECTION:
            if 0 in self.addresses and self.addresses[0] is not child:
                raise ValueError("default USB address busy")
            self.forget(child)
            child.reset()
            self.addresses[0] = child
            self.status[i] |= ENABLE
            self.change[i] |= RESET  # reset completed
        elif request == 1 and 16 <= feature <= 20:
            self.change[i] &= ~(1 << (feature - 16))
        elif request == 1 and feature in (1, 8):
            if child:
                self.forget(child)
                child.reset()
            self.status[i] &= ~ENABLE
            if feature == 8:
                self.status[i] = self.change[i] = 0
        else:
            raise ValueError(f"unsupported hub port request {request}/{feature}")
        return b""

    def setup(self, kind, req, value, index, length):
        if kind == 0x80 and req == 6 and not index and value in (0x100, 0x200):
            result = DEVICE if value == 0x100 else CONFIG
        elif (kind, req, value, index) == (0x80, 0, 0, 0):
            result = bytes((1, 0))
        elif kind == 0 and req == 9 and value in (0, 1) and not index and not length:
            if not value:
                for port in (1, 2):
                    self.port(port, 1, 8)
            self.configured = bool(value)
            result = b""
        elif not self.configured:
            raise ValueError("unconfigured USB hub")
        elif (kind, req, value, index) == (0xa0, 6, 0x2900, 0):
            result = DESCRIPTOR
            self.descriptors += 1
        elif (kind, req, value, index) == (0xa0, 0, 0, 0):
            result = bytes(4)
        elif (kind, req) == (0xa3, 0) or (kind == 0x23 and req in (1, 3) and not length):
            result = self.port(index, req, value)
        else:
            raise ValueError(f"unsupported hub control {kind:#x}/{req}/{value:#x}")
        self.control = result[:length]

    def route(self, address, endpoint, pid, data, size):
        device = self.addresses.get(address)
        if device is None:
            raise ValueError(f"unknown USB address {address}")
        if endpoint == 0:
            if pid == 2:
                if len(data) != 8 or size != 8:
                    raise ValueError("invalid USB setup packet")
                args = struct.unpack("<BBHHH", data)
                kind, request, value, index, length = args
                self.pending.pop(device, None)
                if (kind, request) == (0, 5):
                    if (not 1 <= value <= 127 or value in self.addresses
                            or value in self.pending.values() or index or length):
                        raise ValueError("invalid USB address assignment")
                    self.pending[device] = value
                    device.control = b""
                    return b""
                if device is self:
                    self.setup(*args)
                    return b""
            elif pid == 1 and not size and device in self.pending:
                # The status handshake still uses the old device address.
                new = self.pending[device]
                self.forget(device)
                self.addresses[new] = device
                return b""
            elif pid not in (0, 1) or (pid == 0 and size):
                raise ValueError("unsupported control transfer")
            if device is self:
                result, self.control = self.control[:size], self.control[size:]
                return result
        elif not device.configured:
            raise ValueError("unconfigured USB endpoint")
        if device is not self:
            return device.transfer(endpoint, pid, data, size)
        if endpoint != 1 or pid != 1 or not size:
            raise ValueError("unexpected hub endpoint")
        bitmap = sum(2 << i for i, changes in enumerate(self.change) if changes)
        if not bitmap:
            return None  # NAK, leave the interrupt transfer queued
        self.notifications += 1
        return bytes((bitmap,))

    def report(self):
        addresses = {device: addr for addr, device in self.addresses.items()}
        return {"address": addresses.get(self), "configured": self.configured,
                "descriptors": self.descriptors, "notifications": self.notifications,
                "ports": [dict(child.report(), port=i, address=addresses.get(child))
                          for i, child in enumerate(self.children, 1)]}
