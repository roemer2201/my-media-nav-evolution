# MICOM replies in the 9.1.3 image

## I/O status at address 0x90

The [CE request](lab.md#manager-9-io-status-read) asks manager 9 for one
byte. The static path builds a **manager 1, group 13** reply. A standalone
ACK would leave the read incomplete. The status depends on live inputs.

| Direction | Start | Packed manager/group | Count | Length | Payload | XOR |
|---|---|---|---|---|---|---|
| Request | AA | 95 | 01 | 04 | 90 00 00 00 | AA |
| Reply | AA | 1D | 01 | 01 | S | B7 XOR S |

These are derived protocol fields in hex. The address travels low byte
first. There is no address echo or separate ACK on this dispatcher path.
For example, zero for S gives a checksum of B7. This arithmetic example
does not predict the status at boot.

### How the handler assembles S

The manager 9 read routine at `0x24EC1` checks the high address word
and dispatches the low word by successive subtractions. The zero result
for `0x0090` takes the branch at `0x24FC1` to `0x251B7`. The output is
initialized, then combined with OR operations. The path sets its length
to one at `0x2521F` and returns it in C at `0x25272–0x2527A`.

| Bit in S | Source under the candidate instruction set | CE interpretation |
|---|---|---|
| 0 | 0xFE6AC bit 0 | Unverified |
| 1 | 0xFE6AC bit 1 OR bit 7 | Illumination flag |
| 2 | 0xFE6AC bit 2 | Ignition flag |
| 3 | 0xFE6AC bit 3 OR inverted 0xFFF07 bit 7 | Unverified |
| 4 | 0xFE6AE bit 6 | Unverified |
| 5 | 0xFE6AC bit 4 | CE stores a boolean |
| 6 | 0xFE6AC bit 6 | Unverified |
| 7 | Clear | No source on this path |

The branch at `0x251B7` selects zero when the input bit is set and one
otherwise. Both OR combinations matter. The routine samples 0xFE6AC
several times, so the table assumes stable inputs over the read.

## Evidence and scope

The private [package input](packages-x01-x02.md#inputs) matches the
documented SHA-256. GNU objcopy decoded the Intel HEX into 262,144 bytes.
Addresses below are image offsets unless explicitly identified as RAM.
This analysis uses the [78K0R instruction manual][isa] and a compatible
RL78 decoding hypothesis. The exact chip remains unresolved, as in
[#39](https://github.com/roemer2201/my-media-nav-evolution/pull/39).

1. Startup at `0x003F6–0x00409` copies `[0x0905C,0x09B3E)` to RAM
   starting at `0xFE758`. The manager pointer table at `0xFE786` thus
   starts at image offset `0x0908A`. Manager 9 uses the word at
   `0x0909C`, pointing to RAM `0xFEE06`. Its read slot at offset
   `+0x14` maps to image offset `0x0971E` and selects `0x24EC1`.
2. Channel 0 recognizes AA at `0x19975`, collects the three header
   fields and payload, and checks their XOR including AA at
   `0x19B83–0x19C13`. A mismatch bypasses the queue advance at
   `0x19C71–0x19C77`. The channel 0 task at `0x1A0F7` dequeues via
   `0x19D9F`. At `0x1A150–0x1A174` it separates the manager and group
   and ignores frames with the response bit set.
3. Group 5 at `0x1A1C5–0x1A1EE` supplies the two address words, an
   output buffer and the requested count to the manager read slot.
   At `0x1A1F2–0x1A203` the caller passes the returned length, buffer,
   original count, group 13 and **constant manager 1**. The frame builder
   at `0x19F4A–0x19FE2` packs those nibbles, copies the returned bytes,
   appends the XOR and submits length plus five on channel 0.
4. The transmitter checks the channel enable byte at `0x12489–0x1248F`.
   A disabled channel exits without sending. For channel 0 the first
   byte goes to `0xFFF44` at `0x12557`. A call to the transmitter alone
   cannot establish delivery.

The [rl78dec decoder][dec] and the [GNU opcode decoder][gnu] agreed on
instruction sizes and mnemonics (including normalized skip conditions)
for 1,165 instructions across the startup copy, parser, dequeue, dispatcher,
frame builder, manager 9 address selection and status path. Both use the
same ISA hypothesis. The independent evidence is the match to the CE
request, checksum, read length and consumer masks. No physical exchange
was captured. No code query was investigated and the peer is unchanged.

[isa]: https://www.renesas.com/en/document/mas/78k0r-microcontrollers-users-manual-instructions
[dec]: https://github.com/zecoxao/rl78dec/tree/fe970477601047e9976601f0ee47def2bcdae005
[gnu]: https://github.com/RTEMS/sourceware-mirror-binutils-gdb/blob/7f3a7500879051f5955514af8d38952642440200/opcodes/rl78-decode.c
