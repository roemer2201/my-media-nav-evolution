# MICOM image identification, 9.1.3

**Result for item 2, 2027-01-01.** The image has a plausible little-endian
vector table. The processor family and exact chip remain unconfirmed.
Analysis stopped at the memory layout. No instructions were disassembled,
no MICOM code was run and no serial handler was examined.

## Input and record checks

The original `upgrade/firmware.hex` matched the SHA-256 in the
[package notes](packages-x01-x02.md#inputs). The 738,614-byte file
contains 16,469 CRLF-terminated [Intel HEX records][hex] followed by
one DOS end-of-file marker outside the records.

| Record type | Count | Interpretation |
|---|---:|---|
| 00 | 16,412 | Data, 262,144 bytes in total |
| 02 | 55 | Segment base changes or restatements |
| 03 | 1 | Start segment metadata |
| 01 | 1 | Last record, end of file |

Every declared length matched. For each record, the sum of the decoded
bytes from the count through the checksum was zero modulo 256. Adding the
16-bit record offset to the current segment base (segment times 16)
gave a single ascending range, `0x00000–0x3FFFF`, with no gaps, overlaps
or wraparound. GNU `objcopy -I ihex -O binary` independently produced
the same 256 KiB byte for byte. The start record alone cannot identify
the target CPU.

## Data distribution

Shannon entropy over the full decoded range was **6.13621 bits/byte**.
For each interval below, count each byte value, divide by the interval
length to obtain its frequency p and sum −p log₂(p) over nonzero frequencies.
The boundaries isolate runs of at least 256 consecutive all-bits-set
bytes. These runs occupy addresses explicitly covered by data records.

| Inclusive addresses | Bytes | Bits/byte |
|---|---:|---:|
| `0x00000–0x01A83` | 6,788 | 7.06600 |
| `0x01A84–0x03FFF` | 9,596 | 0 |
| `0x04000–0x340D1` | 196,818 | 6.90718 |
| `0x340D2–0x37FFF` | 16,174 | 0 |
| `0x38000–0x384B3` | 1,204 | 2.51195 |
| `0x384B4–0x387FF` | 844 | 0 |
| `0x38800–0x38B1F` | 800 | 5.03752 |
| `0x38B20–0x3FFFF` | 29,920 | 0 |

One ASCII sequence at `0x04BCA` had at least three decimal components
separated by dots. Its first three matched the package version.
The version and the structured regions give no indication of whole-image
encryption. Entropy alone cannot establish whether individual regions
are encrypted.

## Evidence and limits

- At `0x00000–0x0007F`, 16 of 64 two-byte slots differ from the fill
  pattern. Read little-endian, they give 16 distinct addresses between
  `0x003C7` and `0x0134F`. All 16 fall between `0x000D8` and the first
  long fill run. Only four do so when read big-endian. The first
  candidate points to the start of a new HEX data block at `0x003C7`.
- The next 64 bytes are uniform. Separate records of four and ten bytes
  begin at `0x000C0` and `0x000C4`. The next block starts at `0x000CE`.
  This organization fits the vector, CALLT and configuration areas in
  the [Renesas 78K0R/Fx3 manual][fx3], chapter 3, figure 3-8. That figure
  alone covers four different parts.
- The [RL78/F13, F14 manual][rl78], chapter 3, figure 3-17, also shows a
  256 KiB variant with these low memory boundaries. Renesas compares
  the two CPU cores and their different instruction sets in
  [table 2-1 of its porting guide][port]. The layout cannot select an
  instruction set uniquely.
- The [LG LAN5200WR1 service manual][lg] identifies IC401 for that model.
  No verified link ties this particular update to that board revision.
  The part listed there cannot establish the target of this file.

Item 3 lacks a confirmed processor target. A board identification tied
to this exact software build would provide independent evidence.

[hex]: https://onlinedocs.microchip.com/oxy/GUID-7D8A7AF1-1129-4D0D-858A-CA1007A87857-en-US-3/GUID-5CA0F9FD-D01F-4E8B-9539-FA9D3FBBC271.html
[fx3]: https://www.renesas.com/en/document/mah/78k0rfx3-users-manual-hardware
[rl78]: https://www.renesas.com/en/document/mah/rl78f13-f14-users-manual-hardware
[port]: https://www.renesas.com/en/document/apn/porting-guide-78k0rfc3-rl78f14-rev200
[lg]: https://manuals.zedt.eu/cars/spring/lan5200wr1servicemanual.pdf
