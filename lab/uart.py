"""Au13xx UART1 (COM2) and optional UART3 (COM4) for the 9.1.3 guest."""

from collections import deque

import unicorn as uc

from usb import write32

UART0 = 0x10100000
UART1 = 0x10101000
UART3 = 0x10103000
IRQ3 = 27  # GPIC bank 0
RX, LSR = UART1, UART1 + 0x1c
RX_READY = 4
TX, IER, IIR = UART1 + 4, UART1 + 8, UART1 + 12
IRQ = 17  # GPIC bank 0
TX_EMPTY = 2
NO_INTERRUPT = 1


class Transmitter:
    """Drain each burst by the next board tick. Optional in-process peer, no host port."""

    def __init__(self, cpu, base=UART1):
        self.base = base
        self.enabled = False
        self.empty = False
        self.sent = 0
        self.acknowledged = 0
        self.peer = None
        self.capture = None
        self.rx_enabled = False
        self.rx = deque()
        self.received = 0
        cpu.hook_add(uc.UC_HOOK_MEM_WRITE | uc.UC_HOOK_MEM_READ, self.access,
                     begin=base, end=base + 0x1f)

    @property
    def pending(self):
        return (self.enabled and self.empty) or (self.rx_enabled and bool(self.rx))

    def access(self, cpu, access, addr, width, value, _):
        offset = addr - self.base
        if access == uc.UC_MEM_WRITE:
            if offset == 4:
                self.sent += 1
                self.empty = True
                if self.capture is not None:
                    self.capture.write(bytes((value & 255,)))
                if self.peer:
                    self.rx.extend(self.peer.send(value & 255))
            elif offset == 8:
                self.rx_enabled = bool(value & 1)
                enabled = bool(value & TX_EMPTY)
                if enabled and not self.enabled:
                    self.empty = True
                self.enabled = enabled
        elif offset == 0x1c and self.peer:
            write32(cpu, addr, 0x60 | int(bool(self.rx)))
        elif offset == 0 and self.peer:
            self.received += int(bool(self.rx))
            write32(cpu, addr, self.rx.popleft() if self.rx else 0)
        elif offset == 12:
            if self.rx_enabled and self.rx:
                write32(cpu, addr, RX_READY)
            elif self.enabled and self.empty:
                self.empty = False
                self.acknowledged += 1
                write32(cpu, addr, TX_EMPTY)
            else:
                write32(cpu, addr, NO_INTERRUPT)

    def report(self):
        return {"tx_bytes": self.sent, "tx_interrupts_acknowledged": self.acknowledged,
                "rx_bytes": self.received}
