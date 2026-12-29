"""Transmit side of the Au13xx UART1 used as COM2 by the 9.1.3 guest."""

import unicorn as uc

from usb import write32

UART1 = 0x10101000
TX, IER, IIR = UART1 + 4, UART1 + 8, UART1 + 12
IRQ = 17  # GPIC bank 0
TX_EMPTY = 2
NO_INTERRUPT = 1


class Transmitter:
    """Drain each burst by the next board tick. No serial peer or host port."""

    def __init__(self, cpu):
        self.enabled = False
        self.empty = False
        self.sent = 0
        self.acknowledged = 0
        cpu.hook_add(uc.UC_HOOK_MEM_WRITE | uc.UC_HOOK_MEM_READ, self.access,
                     begin=TX, end=IIR + 3)

    @property
    def pending(self):
        return self.enabled and self.empty

    def access(self, cpu, access, addr, width, value, _):
        if access == uc.UC_MEM_WRITE:
            if addr == TX:
                # Count the byte but discard its contents.
                self.sent += 1
                self.empty = True
            elif addr == IER:
                enabled = bool(value & TX_EMPTY)
                if enabled and not self.enabled:
                    self.empty = True
                self.enabled = enabled
        elif addr == IIR:
            if self.pending:
                self.empty = False
                self.acknowledged += 1
                write32(cpu, IIR, TX_EMPTY)
            else:
                write32(cpu, IIR, NO_INTERRUPT)

    def report(self):
        return {"tx_bytes": self.sent, "tx_interrupts_acknowledged": self.acknowledged,
                "rx_bytes": 0}
