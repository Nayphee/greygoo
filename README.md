# greygoo 1.3

A cruncher for Commodore 8-bit programs that trades unpacking time for
size. By Nathan Butcher, driven by Claude Opus 5.5.

Grey goo is a hypothetical global catastrophic scenario involving molecular
nanotechnology in which out-of-control self-replicating machines consume all
biomass (and perhaps also everything else) on Earth while building many more
of themselves, a scenario that has been called ecophagy. A perfect name for
an AI slopped cruncher that packs everything so hard that it destroys your
patience while waiting for the decrunch.

TLDR: It's really just a freak-show curiosity. It beats everything in the
crunched size department (yay!) and everything in the time to decrunch
department (boo!). It's really only useful if storage space is at an extreme
premium, you have a very fast Turbo (SuperCPU, Ultimate 64) or you don't mind
waiting and putting some tea on.

MEGA65 support was not built because I didn't have the ROM available to
drive the emulator for Claude to use.

Version 1.3 packs more tightly and unpacks faster on the nine C64 games
in our test set. It keeps the 1.2.1 stream formats and working RAM
requirements. Use the same speed level and delta option when building
a decoder. Levels 0 and 1 still accept each other's streams.

It packs for the C64, C128, Plus/4, C16, VIC-20 (unexpanded and with every
common expansion) and PET 4032. Programs can sit anywhere in memory, under
the ROMs and the I/O area too, and several files can be merged into one.
It can also produce streams and a decoder for your own programs.

greygoo is written from scratch in Python and 6502 assembly, with no code
from other crunchers. It needs Python 3 and nothing else: it carries its
own 6502 assembler and simulator.

## When to use it

- **Size comes first:** more on a disk side or a tape, a program into a
  cartridge ROM, a smaller download, a size-limited competition entry.
- **On a fast machine:** an Ultimate 64 at 48-64 MHz, or a MEGA65 or a
  turbo card. There the time hardly matters.
- **Not when a stock machine's waiting time matters.** Use Exomizer
  there: a 51 KB game unpacks in 5.0 s with it, 68 s with greygoo
  (25 s with `--speed 2`, 16 s with `--speed 3`).

## Quick start

    python3 ggsfx.py game.prg game-gg.prg
    python3 ggsfx.py -t c128 game.prg game-gg.prg
    python3 ggsfx.py -o demo-gg.prg main.prg music.bin@0x1000 gfx.prg,0x6000 --start 0x0810

`ggsfx.py` packs a program into a self-extracting one. It then runs the
result in its simulator, from the `SYS` to the program's start, and
compares the unpacked memory with the program. Finally it reports how long
unpacking takes at the machine's normal clock.

| option | |
|---|---|
| `-t TARGET` | `c64` (default), `c128`, `plus4`, `c16`, `vic20`, `vic20+3k`, `vic20+8k`, `vic20+16k`, `vic20+24k`, `vic20+32k`, `vic20+35k`, `pet` (see `docs/targets.md`) |
| inputs | `file.prg`; `file.prg,ADDR[,OFFSET[,LENGTH]]` moves a .prg; `file.bin@ADDR[,OFFSET[,LENGTH]]` loads raw data. Several are merged in order; gaps are filled with zeros |
| `-o FILE` | the output (or give it last) |
| `--start` | `sys` (default: the first file's `SYS` line), `systrim` (the same, with the BASIC line left out), `basic[,START[,END[,HIGH]]]` (set BASIC's pointers and RUN), `bin` (the first file's load address), or an address |
| `--mem VALUE` | the memory configuration for the program: `$01` on the C64 (default `$37`), `$ff00` on the C128 (default `$00`), 0 or 1 on the Plus/4 and C16 |
| `--sei` | start the program with interrupts off |
| `--speed N` | faster unpacking for a slightly bigger file: 0 (default) the smallest, 1 about 1.5 times as fast, 2 about 2.7 times, 3 about 4.3 times (see Results) |
| `--no-flash` | no border effect while unpacking |
| `--no-turbo` | no turbo (C64: the Ultimate's register; C128: 2 MHz; Plus/4, C16: the blanked screen) |
| `--no-return` | the program never returns to BASIC or calls its routines: about 25 bytes less (see `docs/targets.md`) |
| `--text TEXT` | text after the `SYS` number, shown by `LIST` |
| `--enter`, `--exit`, `--effect` | your own assembly (lines separated by `;`): run first, run before the program starts, run on every output page |
| `--max-offset N`, `--max-length N` | limits on matches |
| `--pic FILE` | a Koala picture (C64) that fills in on the screen as the program unpacks, as a progress bar (see *A picture while it unpacks*) |
| `--pic-wait` | with `--pic`: the complete picture stays until the space bar or a fire button is pressed, then the program starts |
| `--pic-clear` | with `--pic`: the program starts on a clear screen in the picture's colours, not on the screen as it was (`READY.`, `RUN`) |
| `--pic-border N` | with `--pic`: the border's colour (0-15) while the picture shows; default the picture's background colour |
| `--delta auto\|on\|off` | delta matches (see How it works). `auto` (default) packs both ways and keeps the smaller file; `off` halves the packing time |
| `--hold` | end in a loop instead of starting the program, before the memory configuration goes back: for reading the unpacked memory back from real hardware |
| `--desfx` | unpack a self-extracting file instead (ours or another cruncher's), by running it in the simulator |
| `--passes N` | parse passes (default 8). Use 6 to skip the two new searches |
| `--no-check` | skip the simulator run |

For your own programs:

    python3 greygoo.py --mem level1.prg level1.gg     # a .prg that loads where it unpacks in place
    python3 greygoo.py --level level1.prg level1.lvl  # the same bytes, for a loader to feed
    python3 ggasm.py -o ggunpack.asm                  # the decoder: jsr ggunpack
    python3 greygoo.py data.bin data.gg               # a raw stream (2-byte length first)
    python3 greygoo.py -d data.gg data.bin            # and back

`docs/decoder.md` has the details. Packing time depends on the input. To reduce it, try
`--passes 6` or `--delta off`. Keep the default simulator check enabled
for files you distribute.

## Results

See [the 1.3 measurements](docs/results.md) for complete C64 file sizes
and cycle counts at all four speeds. These timings use the built-in
simulator. Earlier releases were also tried on real hardware and in
VICE. Version 1.3 was tested in software only.

## What a packed program does to the machine

- It loads where the machine's BASIC programs start, as `10 SYS<n>`
  followed by a short stub. The stub moves the packed data and the
  unpacker into place and jumps to the unpacker. The unpacker rebuilds
  the program in place from its load address upwards.
- **Memory:** the unpacker (about 550-600 bytes by default, more with `--speed`) and
  a 1.5-1.75 KB work area (up to 4.25 KB with `--speed`) go wherever
  there is room, above or below the program. They can sit under
  the ROMs, and the work area even under the I/O. The screen is used as a
  last resort, blanked meanwhile and cleaned afterwards. If no room is
  left, part of the program is folded into its own runs of one byte and
  put back at the end.
- **Banking:** the least the layout needs. On the C64, that means
  nothing, BASIC out (the KERNAL stays, so interrupts and RESTORE work),
  the KERNAL out too, or all RAM, with interrupts off for the last two.
  The C128 does the same through its MMU, and the Plus/4 switches its
  ROMs in or out.
- **Zero page:** 23-30 bytes of BASIC's floating-point scratch (`$55-$72`
  on the C64), cleared again at the end.
- **Border:** steps through the greys (C64, C128, Plus/4), one step for
  each 256 bytes unpacked; the original colour comes back at the end.
- **Turbo:** on the C64 `$d031` is written with `$0f` (the Ultimate's top
  speed) on every page, and its original value comes back at the end.
  Elsewhere it is an unused VIC register. The C128 runs at 2 MHz, and the
  Plus/4 blanks its screen to run at 1.77 MHz.
- **At the end:** the memory configuration for the program, the
  interrupts as they were, the stack as `SYS` left it, BASIC's pointers
  as the program's own LOAD would leave them, then the program starts.

## A picture while it unpacks

    python3 ggsfx.py --pic title.kla game.prg game-gg.prg

On the C64, `--pic` takes a Koala picture (10,003 bytes: multicolour
bitmap, screen matrix, colours, background) and uses it as the progress
bar: it fills in on the screen from the top left, a few character cells
at a time, in step with the bytes unpacked. Half of the picture is there
when half of the unpacking is done, and its last cell comes in with the
program's last byte. The border does not flash; it takes the picture's
background colour (or `--pic-border N`).

    python3 ggsfx.py --pic title.kla --pic-wait game.prg game-gg.prg

With `--pic-wait` the complete picture then stays on the screen until the
space bar (or the fire button of a joystick in either port) is pressed
and let go again; then the program starts. Without it the program starts
at once.

When the program starts, the screen is as it was before the picture:
`READY.`, `RUN` and all, until the program draws its own. With
`--pic-clear` it is a clear screen instead, with the border and the
background left in the picture's colours and the cursor home, so a
program that takes a moment to show its first screen follows the picture
with a flat colour. (Not for a program that is itself in the screen
memory, `$0400-$07e7`: `ggsfx.py` says so.)

The changes to the picture and back are made out of sight, with one or
two frames of a flat colour between: no frame shows half of each.

- The picture is packed too, and unpacked first by the same unpacker, to
  the top of memory (`$d400-$ffff`): its colours and screen matrix out of
  sight, then the bitmap under a screen matrix of the background colour.
  The display changes to the picture when the bitmap starts (after one or
  two seconds at `--speed 0`; until then the screen is as it was), and
  the cells come in from then on, through the rest of the picture's own
  unpacking and all of the program's.
- It costs the packed picture (3 to 6 KB for most) and about 440 bytes of
  code, and the time to unpack 11 KB more: about 10 s at `--speed 0`, 2 to
  3 s at `--speed 3`. The code for the wait, the clear screen and the way
  back to text mode is packed with the picture and unpacked above its
  bitmap, so those options take no room beside the unpacker.
- The program must end below `$d400`, and leave room below that for the
  unpacker and its work area: in practice it must end by about `$c900`
  (`$bf00` at `--speed 2` and `3`). `ggsfx.py` says so if it does not fit.
- All of the memory is banked in as RAM for the whole unpacking, with the
  interrupts off.
- When the program starts, the screen is in text mode again, with the
  display's registers, the border and the background as they were (with
  `--pic-clear`: the border and the background the picture's) and the
  colour RAM in the text's colour. The picture's data is left in the RAM
  from `$dc00` up.

In an earlier release, *Claw Machine Simulator* with its own loading picture took 17,251 bytes
instead of 13,941 (17,292 with `--pic-wait --pic-clear`), and 51 s
instead of 41 s. Measured every five seconds,
the part of the picture on the screen stayed within five hundredths of
the part of the time gone.

## Limits

- 13-15 times slower than Exomizer on a stock machine (down to 2.9-3.5
  times with `--speed 3`).
- `--speed 2` and `3` need 4.25 KB of work area: a program that fills the
  memory, or an unexpanded or 3 KB VIC-20, has to use a lower level
  (`ggsfx.py` says so).
- On an unexpanded VIC-20 only small programs fit (about 1.5 KB), because
  the unpacker needs about 2 KB of its own.
- The MEGA65 / C65, Atari, Apple II, BBC Micro and Oric are not supported
  yet: there was nothing here to test them on.
- In the layouts that bank out the KERNAL, pressing RESTORE while it
  unpacks crashes it.
- A program loaded over the KERNAL's vectors (`$0314`) needs `--sei`.
  Without it the first interrupt goes through whatever the program put
  there, just as with a normal LOAD.

## How it works

**The model.** An LZ77 parse is coded bit by bit by an adaptive binary
range coder, whose probabilities are 8 bits, each moving a sixteenth of
the way towards every bit it sees. A token is one of five kinds:
- a literal
- a new match
- a repeat of the last offset
- a near byte: one byte copied from 1-15 back, an idea from Subsizer's
  one-byte matches
- a delta match: a match whose every byte has the same constant added,
  an idea from pucrunch's delta LZ77. It catches tables that repeat a
  step higher (sprite positions, sines, screen-row addresses) and
  counting runs. Its decoder costs 40 bytes and a page of work area, so
  `ggsfx.py` uses it only where the file comes out smaller

The kinds of the last two tokens pick the contexts. A literal is an 8-bit
tree. After a match it is predicted by the byte at the last offset, until
the first bit that differs (LZMA's "matched literal" idea, implemented
anew). Lengths and offsets are Elias-gamma-like codes whose first bits are
adaptive. `docs/format.md` has every detail.

**The parse** keeps up to eight candidate states at each position. Each
records the previous two token kinds and the most recent offset.
The first six passes use initial prices, then whole-file statistics,
then statistics from neighbouring 2 KB blocks. Pass seven uses 1 KB
blocks and gives local observations more weight. Both new passes try
up to two extra offsets for short matches and retain the cheapest
new-match path for each previous token kind. Pass eight also replays
the coder's probability updates and blends their block averages with
local prices. The smallest encoded stream from any pass wins.

**The unpacker** is 485 bytes of 6502 including its start table (525
with delta matches), and
follows the Python coder to the bit. A few techniques keep it small:
- The multiply has no loop counter: a marker bit above the multiplier
  ends the loop. (`--speed 1` swaps in quarter-square tables: the same
  product in well under half the time.)
- It normalises at the start of each decision, so the bit comes back in
  the carry.
- It builds lengths and offsets as complements (the stream codes their
  bits inverted), so a copy counts up to zero and an offset adds.
- On BASIC V2 machines the BASIC line's end-of-program zero doubles as the
  operand of the stub's first instruction.

**Without the multiply (`--speed 2` and `3`).** Most of the unpacking
time is the multiply that splits the coder's range for every bit, and the
arithmetic that updates the bit's probability. The table coder keeps the
range in 8 bits instead of 24 and looks the split up in a table, by the
range's top bits (8 bands) and the probability; the update is a lookup
too. A narrower range costs nothing measurable and the bands about
0.15%. What is not compressed does not go through the coder at all: such
bits come straight out of a bit buffer, and whole bytes (at `--speed 3` a
plain literal, at both the low byte of a long offset) are simply the
stream's next byte. The encoder arranges the stream's bytes in the order
the unpacker will ask for them. Copies run over one index register. The
tables (2.5 KB) are built at the start, in about a tenth of a second.

`--speed 3` was chosen by counting how many bits each kind of decision
really saves. A plain literal's bits and the lower bits of lengths and
offsets save between 1% and 13% of themselves, against about 30% for the
bits of a literal that follows a match, so they are the ones left
uncompressed.

**In place.** `greygoo.trace` decodes the stream exactly as the 6502 will
and measures how far output writing can run ahead of input reading. The
packed data is placed just far enough above the program's start (3 bytes
spare) that the output never overwrites input not yet read.

## Checks

Run these from the unzipped directory with Python 3.

    python3 tests/ggtest.py
    python3 tests/regression.py
    python3 tests/decisions.py

The first tests the packer, self-extractors and decoder. The second
checks repeated calls, page hooks, output ending at `$ffff`, long
offsets and limits on memory placement. The third checks both sides of
each arithmetic split for every normalised high byte and probability
from 15 through 241, with delta support enabled and disabled. See
[the release test report](docs/results.md) for coverage and limitations.

## Files

| file | |
|---|---|
| `ggsfx.py` | builds and checks self-extracting programs |
| `ggtarget.py` | the machines: memory maps, banking, BASIC, effects |
| `greygoo.py` | the cruncher: the model, the parse, raw, `--mem` and `--level` streams |
| `ggasm.py` | writes the decoder for your own programs |
| `ggcoder.py` | the range coder, exactly as the 6502 does it |
| `gg6502.py` | the 6502 assembler and cycle-counting simulator |
| `ggdec.asm`, `ggdec-fast.asm`, `ggdec-tab.asm` | the unpacker's 6502 source: `--speed 0`, `1`, and `2` and `3` |
| `docs/format.md` | the stream format |
| `docs/decoder.md` | using the decoder in your own program |
| `docs/targets.md` | the machines |
| `tests/` | self-test, regression cases and arithmetic checks |

## Changes

**1.3** (2026-12-16)

- Two additional search passes improve compression. Use `--passes 6`
  for the original search. The range encoder now finds its shortest
  final bit prefix directly.
- Speed 0 uses a shift for a probability of one half. Speed 1 reuses
  the probability already in zero page. Levels 2 and 3 look up the
  split page and share a single copy loop for ordinary and delta copies.
- All levels recognise an output ending at `$ffff`. The speed 1 library
  routine restores its table builder for the next call. Regenerate
  your decoder with `ggasm.py` to get these fixes.
- The packer checks memory placement for `--mem` and honours short
  `--max-offset` limits for near bytes. Round-trip checks remain active
  with Python optimisation enabled.

**1.2.1** (2026-11-30)
- Fixed: `--pic` refused some pictures at its own check ("the picture's
  bitmap is not at $e000"), whatever the `--speed`. The picture's packed
  data could copy bytes from the screen matrix at `$dc00` after the
  first cells had gone into it. Now it never reads there once the bitmap
  has started. On the pictures tried this cost one byte at most.
- Files that 1.2 wrote and checked are sound, and need no repacking.
  Only a file made with both `--pic` and `--no-check` could have the
  fault: pack it again.

**1.2** (2026-11-27)
- `--pic`: a Koala picture as the progress bar (C64). It fills in on the
  screen in step with the unpacking and is complete as the unpacking
  ends. `--pic-wait` then waits for the space bar; `--pic-clear` starts
  the program on a clear screen; `--pic-border` sets the border's colour.
- `--desfx` presses the space bar for a file that waits for it, and lets
  a routine the unpacker unpacked for itself run.

**1.1** (2026-11-14)
- `--speed 0` to `3` in `ggsfx.py`, `greygoo.py` and `ggasm.py`: faster
  unpacking for a slightly bigger file. It replaces `--fast`, which is
  now `--speed 1`. Levels 2 and 3 use a new multiply-free unpacker
  (`ggdec-tab.asm`) and their own stream layout (`docs/format.md`).
- `--desfx` also unpacks files whose unpacker writes the program from
  more than one place.
- The built-in assembler now always reports a branch out of range or an
  undefined label.

**1.0**: the first version.

## Licence

zlib licence (see `LICENSE`): use it for anything, commercially too. Don't
claim you wrote the original, and mark changed versions as changed.
Packed files carry no conditions at all, and neither does the unpacker
inside them or the decoder in your own programs.
