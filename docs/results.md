# Greygoo 1.3 measurements and checks

16 December 2026

## Complete C64 self-extractors

Nine released games, each packed at four speeds with the default eight
passes, automatic delta selection, border effect and turbo controls.
The comparison uses the project's archived 14 November 2026 benchmark
files and cycle logs. It includes the load address, stub, decoder and
stream. Each of the 36 new files was smaller and used fewer cycles.

| Speed | Prior bytes | 1.3 bytes | Saved | Prior cycles | 1.3 cycles | Fewer cycles |
|---|---:|---:|---:|---:|---:|---:|
| 0 | 165,201 | 164,449 | 752 (0.46%) | 491,240,092 | 484,513,213 | 1.37% |
| 1 | 166,194 | 165,289 | 905 (0.54%) | 328,292,206 | 322,026,912 | 1.91% |
| 2 | 167,016 | 165,823 | 1,193 (0.71%) | 181,567,884 | 171,777,776 | 5.39% |
| 3 | 172,721 | 171,590 | 1,131 (0.65%) | 112,826,837 | 108,646,267 | 3.71% |

Each cell below gives bytes and simulated seconds at 985,248 Hz from
SYS to the program's entry point. The simulator checks RAM and banking.
Timings exclude disk loading, VIC-II bus contention and turbo acceleration.

| Game | Speed 0 | Speed 1 | Speed 2 | Speed 3 |
|---|---:|---:|---:|---:|
| Asteroids | 15,846 (47.1 s) | 15,947 (31.4 s) | 15,995 (16.8 s) | 16,560 (10.4 s) |
| Asteroids Deluxe | 22,274 (65.7 s) | 22,375 (43.4 s) | 22,429 (23.1 s) | 23,188 (14.2 s) |
| Battle Royale | 23,861 (68.4 s) | 23,962 (45.7 s) | 24,019 (24.1 s) | 24,544 (15.2 s) |
| Claw Machine Simulator | 13,857 (39.7 s) | 13,935 (26.3 s) | 14,001 (14.1 s) | 14,323 (9.0 s) |
| International Table Soccer | 11,718 (34.7 s) | 11,796 (23.4 s) | 11,863 (12.5 s) | 12,190 (8.0 s) |
| Monaco GP | 21,488 (66.9 s) | 21,589 (44.3 s) | 21,649 (23.7 s) | 22,677 (15.2 s) |
| Pro Monaco GP | 22,099 (68.5 s) | 22,200 (45.5 s) | 22,255 (24.2 s) | 23,315 (15.5 s) |
| Re-encounter | 18,613 (57.4 s) | 18,714 (38.1 s) | 18,761 (20.3 s) | 19,440 (13.3 s) |
| Shuttle Invader | 14,693 (43.4 s) | 14,771 (28.8 s) | 14,851 (15.5 s) | 15,353 (9.5 s) |

## Trade-offs

The two extra search passes cost packing time and memory. Use
`--passes 6` for the earlier search. The raw stream competes against
the first six passes, so the new searches cannot increase its unpadded
length. The final executable can still grow on other data. In particular,
the speed 0 decoder costs 19 additional bytes for its shift shortcut
and end check. Data dominated by long copies may see less benefit
from sharing the delta copy loop.

Decoder bytes below include the 12-byte start table and exclude the
self-extractor and its hooks. The work area is unchanged.

| Speed | Without delta | With delta | Work pages without / with delta |
|---|---:|---:|---:|
| 0 | 485 | 525 | 6 / 7 |
| 1 | 563 | 603 | 10 / 11 |
| 2 | 606 | 645 | 16 / 17 |
| 3 | 571 | 610 | 16 / 17 |

## Verification

- Each game was reconstructed and compared byte for byte in the banked
  simulator. The separate `--desfx` extraction check also compared the
  two-byte PRG load address and payload with the originals.
- An independent assembler and 6502 simulator checked Claw Machine
  Simulator at each speed with delta enabled and disabled.
- 768 generated streams crossed between 1.2.1 and 1.3, half in each
  direction, with both Python and 6502 decoding. Match the speed and
  delta options. Regenerate library decoders to get the end-address and
  repeated-call fixes.
- 464,896 decision checks covered both sides of the split for each
  normalised range high byte, probability 15 through 241, speed and
  delta setting. These checks start with an already normalised range.
- 256 calls tested reuse of a loaded decoder with memory and callback
  input, page hooks and output boundaries. Additional cases exercised
  offsets above 32 KB, overlapping copies, transitions out of delta
  matches and unsafe input placement.
- 104 feature checks covered multiple inputs, BASIC, custom assembly,
  picture progress, waiting, clearing and extraction. At the default
  eight passes, the changing-screen picture test also packed, ran and
  extracted correctly at all four speeds.
- Of 48 target cases, 43 packed and passed, and five had insufficient
  RAM. Of 60 edge cases, 56 matched the test expectations, including
  deliberate refusals. Four additional full-memory cases had insufficient
  RAM. These nine failures in the development test scripts match the
  archived results. No invalid executable was emitted for them.

## Limits

The unexpanded VIC-20 test program needs speed 0. The VIC-20 with 3 KB
extra and the two full-memory C64 tests require speed 0 or 1. Fit
depends on the specific program and the available space for folding.
Use the default simulator check for every build. The 6502 library assumes
valid input, matching options and a safe memory layout. There is no
in-stream corruption check. No physical Commodore or VICE run was made
for this release.
