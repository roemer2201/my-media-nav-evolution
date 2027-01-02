# MICOM replies in the 9.1.3 image

These are static predictions for the [requests seen after boot](lab.md#micom-after-boot-status).
They describe the immediate dispatcher response on channel 0, assuming
the initialized manager tables, a complete accepted request, a normal
handler return and an enabled transmitter. The code query is excluded.
Command numbers and lengths below are decimal. Addresses, packed header
bytes and checksums are hexadecimal.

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

## Read replies, group 5

The request payload is a four-byte little-endian address. All eight
observed reads in scope use the same response layout as the I/O read.
The first two bytes are AA and 1D. The next byte echoes the requested
count N, followed by the returned length L, then L data bytes and the
XOR of all preceding bytes. The count and length have separate sources
even when equal. If the read callback returns zero the dispatcher still
calls the frame builder with L = 0.

| Manager | Address | N | L | Source of reply data | Selected case |
|---:|---|---:|---:|---|---|
| 9 | 0x90 | 1 | 1 | Status S above | 0x251B7 |
| 1 | 0xDF | 1 | 1 | Byte at 0xFE75E | 0x1C2FB |
| 1 | 0xC9 | 1 | 1 | Byte at 0xFE685 | 0x1C381 |
| 1 | 0x08 | 1 | 1 | Delegates to manager 0 at 0x51, bit 4 of 0xFECD6 shifted to bit 0 | 0x1C5B6, 0x1F04B |
| 0 | 0x40 | 1 | 1 | Low two bits of 0xFECD5 | 0x1EFE3 |
| 1 | 0x02 | 4 | 4 | Four consecutive bytes from 0xFE67D | 0x1C204 |
| 1 | 0x04 | 15 | 15 | Fifteen consecutive bytes from 0xFE66E | 0x1C308 |
| 1 | 0x00 | 16 | 16 | Fixed-size version field at offset 0x04BCA via the flash mirror | 0x1C1C1 |

The two one-byte manager 1 reads at 0xDF and 0xC9 have the same header.
Only their addresses distinguish the requests. The address identifies
a manager-specific operation, so a four-byte read at 0x02 and a
fifteen-byte read at 0x04 do not overlap in the source buffer.
The version copy uses all 16 bytes regardless of the visible text length.

## Commands, group 1

At `0x1A177–0x1A19E` the dispatcher calls manager slot `+0x0C` with
the command and a payload pointer. The low return byte in C controls
the reply. Subtracting two and skipping on no borrow calls `0x19F33`
only for 0 or 1. This helper submits **one byte A6**, without a frame
or checksum. Each case below reaches a return of 1 after the selected
work completes. This includes the periodic poll as a control.

| Manager | Commands | Request data bytes in the same order | Selected cases in the same order | Common return |
|---:|---|---|---|---|
| 1 | 1, 12, 255 | 1, 0, 0 | 0x1B5AD, 0x1B96F, 0x1B8A5 | 0x1BA76 |
| 3 | 50, 33 | 4, 0 | 0x12BB0, 0x12CBC | 0x12D4B |
| 5 | 19, 32, 33 | 1, 1, 1 | 0x21CCD, 0x21D02, 0x21D0F | 0x21F81 |
| 5 | 34, 35, 36 | 1, 1, 1 | 0x21D1C, 0x21D35, 0x21D4E | 0x21F81 |
| 5 | 65, 64, 18, 0 | 0, 2, 1, 2 | 0x21DE2, 0x21D75, 0x21C83, 0x21B54 | 0x21F81 |
| 7 | 2 | 1 | 0x233A4 | 0x233BF |

For example, manager 5 command 19 skips its operation when 0xFED58
is zero and still returns 1. Manager 3 command 50 takes different
internal paths depending on a comparison and both converge on the same
return. An ACK therefore cannot confirm a particular side effect.

## Writes, group 6

At `0x1A20B–0x1A23C` the dispatcher passes the four-byte address,
the data pointer advanced by four, and the count to slot `+0x10`.
On return it calls the same A6 helper without testing C. There is no
readback in this immediate reply.

| Manager | Address | Data bytes | Selected case | Observed operation in the handler |
|---:|---|---:|---|---|
| 9 | 0x40 | 1 | 0x24E34 | Updates bits 5–7 at 0xFE6AD |
| 1 | 0x01 | 2 | 0x1BB5F | Copies a word to 0xFEBA6 |
| 3 | 0x00 | 1 | 0x12F59 | Updates bit 0 at 0xFD9AE |
| 3 | 0x01 | 1 | 0x12F69 | Updates bit 1 at 0xFD9AE |
| 3 | 0x08 | 1 | 0x12DE4 | Uses the nonzero flag for bits 2 and 4 at 0xFD9AE |
| 4 | 0x80 | 1 | 0x183BC | Copies a byte to 0xFEB46 |

These cases describe direct replies only. A timeout, later notification,
separate side effect or physical change cannot be inferred from the ACK.

## Evidence and scope

The private [package input](packages-x01-x02.md#inputs) matches the
documented SHA-256. GNU objcopy decoded the Intel HEX into 262,144 bytes.
Addresses below are image offsets unless explicitly identified as RAM.
This analysis uses the [78K0R instruction manual][isa] and a compatible
RL78 decoding hypothesis. The exact part number remains unresolved, as in
[#39](https://github.com/roemer2201/my-media-nav-evolution/pull/39).

**Why this channel is plausible.** The vectors at `0x0060` and `0x0062`
lead to `0x00F5A` and `0x00ED8`. The former sends subsequent bytes through
`0xFFF44`. The latter reads `0xFFF46` and calls `0x198D9` with channel 0
at `0x00F02`. These match the transmit and receive vectors and serial
data registers in the [78K0R/Fx3 hardware manual][fx3], chapter 3.
The [Renesas porting guide][port] assigns those vectors to different
functions on RL78/F14. This evidence favors the Fx3 mapping over F14.

1. Startup at `0x003F6–0x00409` copies `[0x0905C,0x09B3E)` to RAM
   starting at `0xFE758`. The manager pointer table at `0xFE786` thus
   starts at image offset `0x0908A`. Manager 9 uses the word at
   `0x0909C`, pointing to RAM `0xFEE06`. Its read slot at offset
   `+0x14` maps to image offset `0x0971E` and selects `0x24EC1`.
2. The receive path resets a partial frame on a nonzero error argument
   or a counter delta of at least 101 at `0x198E5–0x19939`. Channel 0
   recognizes AA at `0x19975`, collects the three header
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

## Cross-checks

The [rl78dec decoder][dec] and the [GNU opcode decoder][gnu] agreed on
instruction sizes and mnemonics (including normalized skip conditions)
for 2,553 instructions in the selected regions. Both use the same ISA
hypothesis. Three private CE transmit captures each contained all 30
request variants in the tables, including three matching 0x90 requests.
The checks covered request XOR, selectors and lengths. These captures
only establish what the CE side sent.

For the 0x90 case, combining the decoded shifts and masks for all
1,024 combinations of the first source byte and two additional input
bits agreed with the bit table and the derived XOR, giving 128 distinct
possible bytes. This arithmetic check makes no claim that every
combination occurs in hardware. No physical exchange was captured.
No code query was investigated and the peer is unchanged.

[isa]: https://www.renesas.com/en/document/mas/78k0r-microcontrollers-users-manual-instructions
[fx3]: https://www.renesas.com/en/document/mah/78k0rfx3-users-manual-hardware
[port]: https://www.renesas.com/en/document/apn/porting-guide-78k0rfc3-rl78f14-rev200
[dec]: https://github.com/zecoxao/rl78dec/tree/fe970477601047e9976601f0ee47def2bcdae005
[gnu]: https://github.com/RTEMS/sourceware-mirror-binutils-gdb/blob/7f3a7500879051f5955514af8d38952642440200/opcodes/rl78-decode.c
