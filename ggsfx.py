#!/usr/bin/env python3
"""
ggsfx.py - a self-extracting greygoo program, for the C64 and the other
Commodore 8-bits:

    python3 ggsfx.py game.prg game-gg.prg
    python3 ggsfx.py -t c128 game.prg -o game-gg.prg
    python3 ggsfx.py -o out.prg main.prg music.bin@0x1000 gfx.prg,0x6000 --start 0x0810

The packed file loads where the machine's BASIC programs start, as one
BASIC line, 10 SYS<the stub>, whose end-of-program 0 is the operand of
the stub's first instruction. The program (one file, or several merged:
file.prg, file.prg,ADDR to move a .prg, file.bin@ADDR for raw data; the
gaps between them are filled with zeros) may sit anywhere in the machine's
RAM, under its ROMs and I/O too.

While it unpacks, the stream sits in place (just far enough above the
program's start, as greygoo.trace measures, that the output never
catches up with unread input), and the decoder and its work area (6
pages; 10 with --speed 1, 16 with --speed 2 or 3; one more with delta
matches) go wherever there is room: above or below the
program, under the ROMs, the work area even under the I/O. The layout
chosen needs the least banking (ggtarget.py: on the C64 none, BASIC out,
the KERNAL out too, all RAM; on the C128 the same through the MMU; on the
Plus/4 the ROMs in or out; nothing on the VIC-20 or PET), and keeps the
interrupts on when it can; next it avoids the screen (borrowed, it is
blanked meanwhile). When nothing fits, the program is folded: its top or
bottom rides inside the program's own runs of one byte, and a mover at the
bottom of the stack page puts it back at the end.

The stub moves the stream, the decoder (and the mover) to their places in
an order that never overwrites what is still to be moved. The decoder
unpacks the program with a border effect on every page (the C64's greys
by default, and the Ultimate 64's turbo; the C128 runs at 2 MHz and the
Plus/4 at 1.77 MHz with the screen blanked), then puts back what it
changed, sets the memory configuration for the program (--mem), the
interrupts as they were (--sei: off) and starts the program: its SYS
(--start sys, the default), the SYS with the BASIC line trimmed from the
image (systrim), a BASIC RUN with its pointers set (basic[,START[,END
[,HIGH]]]), the first file's load address (bin) or an address.

Checked here, unless --no-check: the whole file runs in the simulator
(gg6502, counting real cycles, its memory banked as the target's is) from
its SYS to the program's start, and the program must be in memory byte for
byte, the border, turbo and screen registers, the memory configuration,
the interrupt flag and the stack as they should be; code never runs
outside RAM. The time is for the machine at its normal clock.

--desfx unpacks a self-extracting file instead (one of ours or another
cruncher's) by running it in the simulator.

Needs beside it: greygoo.py, ggcoder.py, gg6502.py, ggtarget.py,
ggdec.asm (and ggdec-fast.asm for --speed 1, ggdec-tab.asm for --speed 2
and 3).

Copyright (c) 2026 Nathan Butcher, driven by Claude Opus 5.5. zlib licence: see LICENSE.
"""
import os, sys, argparse, re, itertools
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import greygoo as GG
import gg6502
import ggtarget

ZP = 0x55               # (the C64's; each target has its own)


def find_decoder(name):
    return next((p for p in (os.path.join(HERE, name), os.path.join(HERE, '..', 'src', name))
                 if os.path.exists(p)), None)


DECODERS = ('ggdec.asm', 'ggdec-fast.asm', 'ggdec-tab.asm', 'ggdec-tab.asm')
SPEEDS = (0, 1, 2, 3)   # --speed: 0 the smallest file; 1 the multiply by quarter squares (the same stream);
                        # 2 the table coder; 3 with plain literals raw and the least compressible bits as bypass bits


def decoder_path(speed=0):
    if os.environ.get('GG_DEC'):                # (experiments: another decoder in src/)
        return os.path.join(HERE, '..', 'src', os.environ['GG_DEC'])
    return find_decoder(DECODERS[speed])


def work_size(speed=0, delta=False):
    """the decoder's work area in bytes: 6 pages of probabilities (7 with
    delta matches), 4 more for speed 1's quarter squares, 10 more for
    the table coder's tables"""
    return (0x700 if delta else 0x600) + (0, 0x400, 0xa00, 0xa00)[speed]


def zp_vars(speed=0, delta=False):
    """the decoder's zero page variables after its start table"""
    return (11, 13, 9, 9)[speed] + bool(delta)


def variant(src, delta, lean=False, pic=False):
    """the decoder's source with or without delta matches, and (the table
    decoder) for speed 3 or 2: lines marked {delta} / {nodelta} and
    {lean} / {full} kept or dropped; lines marked {pic} are for a decoder
    that runs twice (a picture, then the program)"""
    drop = {'{nodelta}' if delta else '{delta}', '{full}' if lean else '{lean}'} | (set() if pic else {'{pic}'})
    out = []
    for line in src.split('\n'):
        tags = [t for t in ('{delta}', '{nodelta}', '{lean}', '{full}', '{pic}') if t in line]
        if any(t in drop for t in tags):
            continue
        for t in tags:
            line = line.replace(' ' + t, '').replace(t, '').rstrip()
        out.append(line)
    return '\n'.join(out)


# (in greygoo's own project: each assembled source and its labels, VICE style, in build/)
BUILD = os.path.join(HERE, '..', 'build')
BUILD = BUILD if os.path.isdir(BUILD) and os.path.exists(os.path.join(HERE, '..', 'src', 'ggdec.asm')) else None


def assemble_src(src, name='ggtest'):
    """assemble with gg6502: (the .prg bytes, its symbols)"""
    try:
        prg, syms = gg6502.assemble(src)
    except gg6502.AsmError as e:
        sys.exit('ggsfx: %s (%s)' % (e, name))
    if BUILD:
        open(os.path.join(BUILD, name + '.asm'), 'w').write(src)
        with open(os.path.join(BUILD, name + '.lbl'), 'w') as f:
            for k, v in sorted(syms.items(), key=lambda kv: kv[1]):
                if '@' not in k:
                    f.write('al C:%04x .%s\n' % (v & 0xffff, k))
    return prg, syms


def decoder_src(zp, work, stream_at, code_at, ini, end, head='', speed=0, delta=False, pic=False):
    """the decoder's source for one layout: equates, an entry that unpacks
    and returns (or the head given), the decoder, its start table"""
    dec = decoder_path(speed)
    return ('ggzp = $%02x\nggilen = %d\nggwork = $%04x\nggstream = $%04x\nggend = $%04x\n*=$%04x\n' % (
                zp, len(ini), work, stream_at, end, code_at)
            + (head or 'entry   ldy #0\n        jsr ggdec\ngghook\nggdone  rts\n')
            + variant(open(dec).read(), delta, speed >= 3, pic)
            + '\nggini   byte %s\n' % ','.join(v if isinstance(v, str) else '$%02x' % v for v in ini))


def layout(stream, n, out, extra=0, speed=0):
    """for unpacking n bytes in place at out: (the stream bytes to place
    (from the third, zero padded as far as the 6502 reads), their address,
    the start table)"""
    data, excess, total = GG.trace(stream, n, speed)
    body = stream + bytes(max(0, total - len(stream)))
    place = out + excess + 3 + extra
    ini = [GG.G.START >> 16, (GG.G.START >> 8) & 255, body[0], body[1], 0, 0, out & 255, out >> 8, 0, '>ggwork',
           (out - 1) & 255, (out - 1) >> 8]
    return body[2:], place, ini


# ------------------------------------------------------------------ inputs
def number(v):
    v = v.strip()
    if v.startswith('$'):
        return int(v[1:], 16)
    return int(v, 0)


def load_input(spec):
    """file (a .prg), file,ADDR[,OFFSET[,LENGTH]] (a .prg moved to ADDR) or
    file@ADDR[,OFFSET[,LENGTH]] (raw data at ADDR; the offset and length
    pick part of the file): (load address, bytes)"""
    if os.path.exists(spec):
        d = open(spec, 'rb').read()
        if len(d) < 3:
            sys.exit('ggsfx: %s is too short for a .prg' % spec)
        return d[0] | d[1] << 8, d[2:]
    raw = False
    c, at = spec.rfind(','), spec.rfind('@')
    if at > c or (at >= 0 and ',' not in spec[:at] and not os.path.exists(spec[:spec.find(',')] if ',' in spec else '')):
        name, rest, raw = spec[:at], spec[at + 1:], True
    else:
        k = spec.find(',')
        while k >= 0 and not os.path.exists(spec[:k]):
            k = spec.find(',', k + 1)
        if k < 0:
            sys.exit('ggsfx: no such file: %s' % spec)
        name, rest = spec[:k], spec[k + 1:]
    parts = [p for p in rest.split(',')]
    d = open(name, 'rb').read()
    if not raw:
        d = d[2:]
    addr = number(parts[0]) if parts and parts[0] else None
    off = number(parts[1]) if len(parts) > 1 and parts[1] else 0
    ln = number(parts[2]) if len(parts) > 2 and parts[2] else len(d) - off
    if addr is None:
        sys.exit('ggsfx: no address in %s' % spec)
    return addr, d[off:off + ln]


def merge(pieces):
    """the files, loaded in order (later ones over earlier): (start, image
    bytes, the gaps filled with zeros)"""
    lo = min(a for a, d in pieces)
    hi = max(a + len(d) for a, d in pieces)
    if hi > 0x10000:
        sys.exit('ggsfx: a file runs past $ffff')
    img = bytearray(hi - lo)
    got = bytearray(hi - lo)
    for a, d in pieces:
        img[a - lo:a - lo + len(d)] = d
        got[a - lo:a - lo + len(d)] = b'\x01' * len(d)
    gaps, s = [], None
    for i in range(hi - lo + 1):
        g = i < hi - lo and not got[i]
        if g and s is None:
            s = i
        elif not g and s is not None:
            gaps.append((lo + s, lo + i))
            s = None
    return lo, bytes(img), gaps


def basic_end(data, load):
    """the end of a BASIC program at load: the address after its final
    link (00 00), or None"""
    a = load
    for _ in range(1000):
        i = a - load
        if i + 1 >= len(data):
            return None
        link = data[i] | data[i + 1] << 8
        if link == 0:
            return a + 2
        if link <= a:
            return None
        a = link
    return None


def sys_address(data, load, basic_start=0x0801):
    """the SYS address of a BASIC program's first line, or None"""
    if load != basic_start or len(data) < 7:
        return None
    line = data[4:data.index(0, 4)] if 0 in data[4:] else b''
    m = re.match(rb'\x9e\s*\(?\s*(\d+)', line)
    return int(m.group(1)) if m else None


def petscii(text):
    return bytes(ord(c.upper()) if ' ' <= c <= 'z' else ord('?') for c in text)


# ------------------------------------------------------------------ planning
MINRUN = 16             # the shortest run a fold stores into


def overlap(a, b):
    return a[0] < b[1] and b[0] < a[1]


def free_spans(busy, lo, hi=0x10000):
    """[lo, hi) less the busy ranges, as ranges"""
    spans = [(lo, hi)]
    for b0, b1 in busy:
        out = []
        for a0, a1 in spans:
            if b1 <= a0 or b0 >= a1:
                out.append((a0, a1))
                continue
            if a0 < b0:
                out.append((a0, b0))
            if b1 < a1:
                out.append((b1, a1))
        spans = out
    return spans


def intersect(spans, others):
    out = []
    for a0, a1 in spans:
        for b0, b1 in others:
            lo, hi = max(a0, b0), min(a1, b1)
            if lo < hi:
                out.append((lo, hi))
    return out


def plan(t, o, p_min, L, dsize, stub_end, extra=(), ws=0x600, reserved=()):
    """where everything goes while the decoder unpacks into o = (lo, hi) on
    target t: the stream (p_min or above, L bytes), the decoder (dsize
    bytes; where the stub runs never) and its work area (ws bytes from an
    even page); extra: more ranges that must be RAM. The mode that needs
    no interrupts off wins, then no borrowed screen, the least banking, the
    decoder right after the stream. None if nothing fits"""
    stub = (t.basic_start - 1, stub_end)
    p = p_min
    if overlap((p, p + L), stub):
        p = max(p, stub_end)
    if p + L > 0x10000:
        return None
    S = (p, p + L)
    ram = t.ram_anywhere()
    spans = intersect(free_spans([o, S, t.system] + list(reserved), t.low), ram)
    cands = set()
    for a0, a1 in spans:
        for x0, x1 in free_spans([stub], a0, a1):
            if x1 - x0 >= dsize:
                cands.update((x0, x1 - dsize))
    fixed = (o, S) + tuple(extra)
    modes = [m for m in t.modes if all(t.all_ram(m.cfg, r) for r in fixed)]
    if not modes:
        return None
    best = None
    for d in sorted(cands):
        D = (d, d + dsize)
        dmodes = [m for m in modes if t.all_ram(m.cfg, D) and (m.io_cfg is None or t.all_ram(m.io_cfg, D))]
        if not dmodes:
            continue
        for a0, a1 in spans:
            w = (a0 + 0x1ff) & ~0x1ff
            while w + ws <= a1:
                W = (w, w + ws)
                if not overlap(W, D):
                    m = next((m for m in dmodes if t.all_ram(m.cfg, W)), None)
                    if m is not None:
                        blank = (overlap(D, t.screen) or overlap(W, t.screen)
                                 or (overlap(S, t.screen) and not overlap(o, t.screen)))
                        cost = (m.sei, blank, m.level, d != S[1])
                        if best is None or cost < best[0]:
                            best = (cost, dict(o=o, S=S, D=D, W=W, mode=m, blank=blank))
                w += 0x200
    return best[1] if best else None


def runs(data, base, lo, hi):
    """the runs of one byte value, MINRUN long or more, in [lo, hi) of data
    (which starts at base): (address, length, value), longest first"""
    out = []
    i, end = lo - base, hi - base
    while i < end:
        j = i
        while j < end and data[j] == data[i]:
            j += 1
        if j - i >= MINRUN:
            out.append((base + i, j - i, data[i]))
        i = j
    return sorted(out, key=lambda r: -r[1])


def fold_pieces(data, base, o, T, maxpieces):
    """the folded range T stored into runs inside o: [(run address, its
    home, length, run value)], or None if the runs are too few"""
    pieces, t = [], T[0]
    for a, ln, v in runs(data, base, *o):
        if t >= T[1] or len(pieces) == maxpieces:
            break
        m = min(ln, T[1] - t)
        pieces.append((a, t, m, v))
        t += m
    return pieces if t >= T[1] else None


# ------------------------------------------------------------------ code
STUB = """
; greygoo self-extractor: 10 SYS{sys}, then the stub
*=${basic:04x}
        byte {line}
*=${code:04x}
ggstub  ldy #0                  ; (its 0 ends the BASIC program)
{body}        jmp ggdec               ; (y = 0)
blk
"""
MOVE_DOWN = """ggmv{k}   ldy #{y}                 ; {what}: {n} bytes from the top
        ldx #{chunks}
@l      dey
        lda {src},y
        sta {dst},y
        tya
        bne @l
        dec @l+3
        dec @l+6
        dex
        bne @l
"""
MOVE_UP = """ggmv{k}   ldy #{y}                 ; {what}: {n} bytes from the bottom
        ldx #{chunks}
@l      lda {src},y
        sta {dst},y
        iny
        bne @l
        inc @l+2
        inc @l+5
        dex
        bne @l
"""


def move_src(k, what, src, dst, n):
    """exact copy of n bytes: from the top when the destination is above
    (or apart), else from the bottom"""
    P, R = n >> 8, n & 255
    chunks = P + (R > 0)
    if dst < src < dst + n:
        return MOVE_UP.format(k=k, what=what, n=n, y=(256 - R) & 255, chunks=chunks,
                              src=src + R - 256 if R else src, dst=dst + R - 256 if R else dst)
    off = 256 * P if R else 256 * (P - 1)
    return MOVE_DOWN.format(k=k, what=what, n=n, y=R, chunks=chunks, src=src + off, dst=dst + off)


# a picture drawn while the program unpacks (C64): a Koala picture is
# unpacked first, by the same decoder, to $d400-$ff3f: its screen matrix
# and colours to a staging place under the I/O, then a screen matrix of
# the background colour alone at $dc00 (so nothing shows), then the
# bitmap at $e000, its stream in place above it. When the bitmap starts,
# the page hook switches the display on; from then on, through the rest
# of the picture and all of the program, it brings in character cells
# (matrix and colour RAM) on each output page: as many as keep the 1000
# in step with the bytes unpacked. So the picture fills in from the top
# left as the unpacking goes, a progress bar, its last cell with the
# program's last byte, and the packed data in the cells below never
# shows. After the picture the decoder is set for the program and runs
# again; after the program the finish can wait for the space bar.
PIC = (0xd400, 0x10000)
PIC_END = 0xff40
# The cells go into the matrix at $dc00 while the picture's own stream is
# still unpacking (from the bitmap's start on), so that stream must not
# read there from then on: no match of the bitmap's (or of the leave's)
# from the matrix of the background colour, however well its bytes would
# do. As greygoo.crunch's volatile: (bytes out when the changes start,
# the changing bytes' start, their end).
PIC_CHANGES = (0xe000 - PIC[0], 0xdc00 - PIC[0], 0xdc00 - PIC[0] + 1000)
PICTURE = """
; the picture is unpacked: the decoder set for the program (its start
; table, stream and end patched from ggpval) and run again
ggnext  ldx #5                  ; (the display's registers as they were: into
ggnx0   lda ggsave,x            ; the picture's leave, which is unpacked now)
        sta ggsv,x
        dex
        bpl ggnx0
        ldx #ggpn-1
ggnx1   lda ggplo,x
        sta ggnx2+1
        lda ggphi,x
        sta ggnx2+2
        lda ggpval,x
ggnx2   sta $ffff
        dex
        bpl ggnx1
        lda #<ggpend            ; the decoder's end: the picture's, then the finish
        sta ggdone+1
        lda #>ggpend
        sta ggdone+2
        ldy #0
        jmp ggdec
; ggpic: the picture's part of the page hook (all RAM here; y and c kept)
ggpic   php
        tya
        pha
ggpst   lda #0                  ; drawing yet?
        bne ggpr
        lda ggout+1             ; not until the bitmap starts
        cmp #$e0
        bne ggpx
        inc ggpst+1
        inc $01                 ; the I/O in
        jsr ggvb                ; out of sight, the display off: all of the
        lda $d011               ; next frames the picture's background colour
        and #$7f                ; (the display's registers as they are kept
        sta ggsave              ; for the leave)
        and #$6f
        sta $d011
        lda $d020
        sta ggsave+4
        lda #${bg:02x}
        sta $d020
        lda $d016
        sta ggsave+1
        lda $d018
        sta ggsave+2
        lda $dd00
        sta ggsave+3
        and #$fc                ; the VIC's bank 3
        sta $dd00
        lda $d021
        sta ggsave+5
        lda #${bg:02x}                ; the colour RAM: the background colour, as
        sta $d021               ; the screen matrix at $dc00 is (nothing shows)
        ldx #0
ggpf    sta $d800,x
        sta $d900,x
        sta $da00,x
        sta $db00,x
        inx
        bne ggpf
        lda #$78                ; the matrix at $dc00, the bitmap at $e000
        sta $d018
        lda #$18                ; multicolour
        sta $d016
        jsr ggvb                ; out of sight again, the display on: bitmap
ggpon   lda #$3b                ; mode, and the picture's border
        sta $d011
        lda #${border:02x}
        sta $d020
        dec $01
        bne ggpx                ; (always)
ggpr    lda #0                  ; a page more: {cells} character cells of the
        clc                     ; picture (in 256ths)
        adc #{steplo}
        sta ggpr+1
        lda #{stephi}
        adc #0
        tay
        jsr ggcell
ggpx    pla
        tay
        plp
        rts
; ggcell: the next y character cells of the picture in (0: 256): a byte of
; the screen matrix, and one of the colours from the RAM under the colour
; RAM into it. After the 1000th it does nothing more.
ggcell
ggcx    ldx #0
ggc1    lda $d400,x
ggc2    sta $dc00,x
ggc3    lda $d800,x
        inc $01                 ; (the I/O in)
ggc4    sta $d800,x
        dec $01
        inx
        bne ggc5
        inc ggc1+2
        inc ggc2+2
        inc ggc3+2
        inc ggc4+2
ggc5    cpx #$e8                ; the 1000th?
        bne ggc6
        lda ggc1+2
        cmp #$d7
        bne ggc6
        lda #$60                ; (an rts here)
        sta ggcell
        rts
ggc6    dey
        bne ggc1
        stx ggcx+1
        rts
ggsave  byte 0,0,0,0,0,0        ; $d011, $d016, $d018, $dd00, $d020, $d021
ggsv = ${sv:04x}
ggleave = ${leave:04x}
; ggvb: wait for raster line 13, out of sight on a PAL and an NTSC machine
; alike: what is written to the display's registers in the lines after it
; shows whole from the next frame, never part of the way down one
ggvb    lda $d012
        cmp #13
        bne ggvb
        bit $d011
        bmi ggvb
        rts
; the program is unpacked: what is left of the picture in, and the finish
ggpend  ldy #0
        jsr ggcell
        lda ggcell
        cmp #$60
        bne ggpend
        jmp ggfin
"""
# the picture's leave: the code that runs once when all is unpacked (the
# wait for the space bar, the display back). It is unpacked with the
# picture, above its bitmap, so it takes no room beside the decoder; the
# finish calls it with the I/O in.
PIC_LEAVE = """*=${at:04x}
ggsv    byte 0,0,0,0,0,0        ; $d011, $d016, $d018, $dd00, $d020, $d021 as they were
ggleave
{wait}        jsr gglvb               ; out of sight, the display off: all of the
        lda $d011               ; next frames the colour the screen will have
        and #$6f
        sta $d011
{blank}        sta $d020
        lda $0286               ; the colour RAM: the text's colour
        ldx #0
ggsf    sta $d800,x
        sta $d900,x
        sta $da00,x
        sta $db00,x
        inx
        bne ggsf
{clear}        lda ggsv+1              ; the display as it was
        sta $d016
        lda ggsv+2
        sta $d018
        lda ggsv+3
        sta $dd00
{bg}        jsr gglvb               ; out of sight again, the display on
        lda ggsv
        sta $d011
{border}        sta $d020
        rts
gglvb   lda $d012               ; (wait for raster line 13, as ggvb)
        cmp #13
        bne gglvb
        bit $d011
        bmi gglvb
        rts
"""
PIC_WAIT = """        lda #$7f                ; the picture is complete: wait for the space
        sta $dc00               ; bar (or a fire button, either port)
ggk1    lda $dc01
        and $dc00
        and #$10
        bne ggk1
ggk2    ldx #3                  ; and for its release: up at three frames
ggk3    jsr gglvb               ; running (a frame on: line 13, then past it)
ggk4    lda $d012
        cmp #13
        beq ggk4
        lda $dc01
        and $dc00
        and #$10
        beq ggk2
        dex
        bne ggk3
"""
PIC_HOME = """        lda #0                  ; and the cursor home
        sta $d3
        sta $d6
        sta $d1
        sta $f3
        lda #$04
        sta $d2
        lda #$d8
        sta $f4
"""


def load_picture(path, border=None, wait=False, clear=False):
    """a Koala picture: 8000 bytes of bitmap, 1000 of screen matrix, 1000 of
    colours and the background colour, after a load address or without"""
    d = open(path, 'rb').read()
    if len(d) == 10003:
        d = d[2:]
    if len(d) != 10001:
        sys.exit('ggsfx: %s is not a Koala picture (10003 bytes: a load address, the bitmap, the screen matrix, '
                 'the colours, the background colour)' % path)
    bg = d[10000] & 15
    return dict(bitmap=d[:8000], matrix=d[8000:9000], colour=bytes(c & 15 for c in d[9000:10000]), bg=bg,
                border=bg if border is None else border & 15, wait=wait, clear=clear, name=os.path.basename(path))


def picture_image(pic):
    """what the decoder unpacks to $d400-$ff3f: the screen matrix, the
    colours, a screen matrix of the background colour, the bitmap"""
    hide = pic['bg'] << 4 | pic['bg']
    img = (pic['matrix'] + pic['matrix'][-1:] * 24 + pic['colour'] + pic['colour'][-1:] * 24
           + bytes([hide]) * 1024 + pic['bitmap'])
    assert len(img) == PIC_END - PIC[0]
    return img


TAIL = """
; the decoder's page hook and finish (they run where the stub moved them;
; the finish last, nearest the decoder's branch to it)
gghook
{ioin}{hook}{ioout}        rts
{greys}{far}ggdone
{ioin}{restore}{exit}{basicptr}{fin}"""
MOVER_SRC = """
; the fold's mover: each folded piece home from the run it rode in, and
; the run filled again
*=${at:04x}
ggmover {enter}        ldy #0
@e      ldx #0
@c      lda ggmvtab,y           ; from, to, -length, the run's value
        sta ${zp:02x},x
        iny
        inx
        cpx #7
        bne @c
        sty ${zp6:02x}
        ldy #0
@m      lda (${zp:02x}),y
        sta (${zp2:02x}),y
        lda ${zp6m:02x}
        sta (${zp:02x}),y
        inc ${zp:02x}
        bne @a
        inc ${zp1:02x}
@a      inc ${zp2:02x}
        bne @b
        inc ${zp3:02x}
@b      inc ${zp4:02x}
        bne @m
        inc ${zp5:02x}
        bne @m
        ldy ${zp6:02x}
        cpy #{tlen}
        bne @e
{fin}ggmvtab byte {tab}
"""


def build(pieces, t='c64', start='sys', verbose=True, turbo=True, flash=True, hold=False, passes=None, mem=None,
          sei=False, speed=0, text='', enter='', exit_='', effect='', max_offset=None, max_length=None,
          basic_end_ptrs=True, delta='auto', pic=None):
    """the packed file for target t and facts about it. pieces: [(load
    address, bytes)], merged in order. start: 'sys' (the first file's SYS
    line), 'systrim' (the same, the BASIC line left out of the image),
    'basic[,START[,END[,HIGH]]]' (RUN the BASIC program, its pointers set),
    'bin' (the first file's load address) or an address. hold: end in a
    loop instead of starting the program (for reading the unpacked memory
    back from real hardware); mem: the memory configuration for the program
    (the target's default; without the KERNAL, interrupts stay off); sei:
    interrupts off for the program anyway; speed: 0 the smallest file, 1 the
    same stream unpacked by a quarter-square multiply (about 1.5 times as
    fast), 2 the table coder (about 2.7 times), 3 the table coder with
    plain literals as raw bytes and the least compressible bits as bypass
    bits (about 4.5 times, some 5% bigger); text: PETSCII after the SYS number; enter, exit_, effect:
    assembly run as the stub starts, before the program starts (with the
    I/O in) and on every output page (with the I/O in; keep y and c);
    basic_end_ptrs: leave BASIC as the program's own LOAD would: its
    scratch zero page clear (7 bytes) and, for a program that loads where
    BASIC programs start, its end-of-program pointers at the program's
    end (16 bytes). Without them a program that returns to BASIC (or uses
    its routines) can meet a wrong first floating-point result, or
    variables created inside it; delta: 'auto' (delta matches when the
    file with them, and the 40 bytes more of decoder, is the smaller),
    'on' or 'off'; pic: a picture (load_picture) drawn on the screen row by
    row as the program unpacks (C64)"""
    if isinstance(t, str):
        t = ggtarget.target(t)
    if mem is None:
        mem = t.default_mem
    first_load, first = pieces[0]
    load, data, gaps = merge(pieces)
    # where the program starts
    basic = None
    entry = None
    st = str(start).lower()
    if st in ('sys', 'systrim'):
        entry = sys_address(first, first_load, t.basic_start)
        if entry is None:
            sys.exit('ggsfx: no SYS line to find the start in (the first file must be a BASIC program at $%04x):'
                     ' give --start' % t.basic_start)
        if st == 'systrim':
            e = basic_end(first, first_load)
            if e is None or load != first_load:
                sys.exit('ggsfx: cannot find the end of the BASIC line to trim')
            data = data[e - load:]
            load = e
    elif st.startswith('basic'):
        parts = st.split(',')[1:]
        txt = number(parts[0]) if len(parts) > 0 and parts[0] else t.basic_start
        var = number(parts[1]) if len(parts) > 1 and parts[1] else load + len(data)
        high = number(parts[2]) if len(parts) > 2 and parts[2] else None
        basic = dict(txt=txt, var=var, high=high)
        entry = t.basic_run['calls'][0]
    elif st == 'bin':
        entry = first_load
    else:
        entry = number(st)
    n = len(data)
    if n == 0:
        sys.exit('ggsfx: nothing to pack')
    set_end = basic_end_ptrs and not basic and t.basic_start in (load, first_load)
    end = load + n
    if load < 0x0200:
        sys.exit('ggsfx: the program loads below $0200 (into the zero page or the stack)')
    if not t.all_ram(t.modes[-1].cfg, (load, end)):
        bad = next(a for a in range(load, end) if t.kinds(t.modes[-1].cfg)[a] != 'ram')
        sys.exit('ggsfx: the program reaches $%04x, which is not RAM on the %s' % (bad, t.name))

    D = [False]         # whether the decoder being built has delta matches (set by the packing below)
    if pic:
        if type(t.machine).__name__ != 'C64':
            sys.exit('ggsfx: a picture works on the C64 only')
        if end > PIC[0]:
            sys.exit('ggsfx: with a picture the program must end below $%04x (it ends at $%04x): the picture '
                     'unpacks to $%04x-$ffff' % (PIC[0], end - 1, PIC[0]))
        if hold:
            sys.exit('ggsfx: --hold and a picture do not go together')
        if pic.get('clear') and overlap((load, end), (t.screen[0], t.screen[0] + 1000)):
            sys.exit('ggsfx: --pic-clear clears the screen at $%04x-$%04x, and the program is in it ($%04x-$%04x): '
                     'leave the option out (what the program has there is what shows)' % (
                         t.screen[0], t.screen[0] + 999, load, end - 1))
    pic_streams = {}

    def pic_step(lay):
        """the picture's character cells a page of output, in 256ths: 1000
        over the bytes unpacked from the bitmap's start to the program's end"""
        return 1000 * 65536 // (8000 + lay['o'][1] - lay['o'][0])

    def pic_leave():
        """the picture's leave, assembled: (its bytes, its labels)"""
        if pic.get('clear'):        # (a clear screen in the picture's colours, not the screen as it was)
            kw = dict(blank='        lda #$%02x\n' % pic['bg'], clear=fill_src(None) + PIC_HOME, bg='',
                      border='        lda #$%02x\n' % pic['border'])
        else:
            kw = dict(blank='        lda ggsv+5\n', clear='', bg='        lda ggsv+5\n        sta $d021\n',
                      border='        lda ggsv+4\n')
        code, syms = gg6502.assemble(PIC_LEAVE.format(at=PIC_END, wait=PIC_WAIT if pic.get('wait') else '', **kw))
        return code[2:], syms

    def pic_parts():
        """the picture's stream for the decoder D[0] says: (the bytes to
        place, their address, the decoder's start table for it, the
        stream's length, the image's)"""
        if D[0] not in pic_streams:
            img = picture_image(pic) + pic_leave()[0]
            st_ = crunch(img, PIC_CHANGES)
            body_, place_, ini_ = layout(st_, len(img), PIC[0], speed=speed)
            if place_ + len(body_) > 0x10000:
                sys.exit('ggsfx: the picture does not pack well enough to unpack in place below $ffff')
            pic_streams[D[0]] = (body_, place_, ini_, len(st_), len(img))
        return pic_streams[D[0]]

    def crunch(img, volatile=None):
        kw = {} if passes is None else {'passes': passes}
        st_ = GG.crunch(img, max_offset=max_offset, max_length=max_length, delta=D[0], speed=speed,
                        volatile=volatile, **kw)
        if GG.decode(st_, len(img), speed) != img:
            sys.exit('ggsfx: the stream does not decode')
        if volatile:
            b, v0, v1 = volatile
            got = GG.decode(st_, len(img), speed, volatile)
            if got[:v0] + got[v1:] != img[:v0] + img[v1:]:
                sys.exit('ggsfx: the stream reads bytes that change as it unpacks')
        return st_

    turbo_on = turbo and t.turbo is not None
    tb = t.turbo if turbo_on else None
    flash_on = flash and t.flash is not None and not pic     # (a picture is the progress shown)

    def regs(lay):
        """the registers saved by the stub and put back by the decoder:
        (name, register, mask kept, a label in the finish)"""
        r = []
        if tb and tb.get('reg') is not None:
            r.append(('turbo', tb['reg'], 0xff, 'ggturb'))
        if flash_on:
            r.append(('flash', t.flash['reg'], 0xff, 'ggbord'))
        if lay['blank'] or (tb and tb.get('blank')):
            r.append(('blank', t.blank['reg'], t.blank['keep'], 'ggscr'))
        return r

    def tramp_bytes(lay, fold):
        """the exit after the decoder, when it must not run from the decoder
        (which may sit under a ROM): store the configuration, (cli,) start"""
        st_asm, st_bytes = t.exit_store(mem)
        b = list(st_bytes) + ([0x58] if lay['cli'] else [])
        if basic:
            for c in t.basic_run['calls']:
                b += [0x20, c & 255, c >> 8]
            j = t.basic_run['jump']
        else:
            j = entry
        return b + [0x4c, j & 255, j >> 8]

    def needs_tramp(lay):
        st_asm, st_bytes = t.exit_store(mem)
        return lay['mode'].level > 0 or (st_bytes and mem != lay['mode'].cfg)

    def basic_ptr_src():
        if not basic:
            if not set_end:
                return ''
            # a BASIC program's image: the pointers as its LOAD would leave them
            e = (load + n) & 0xffff             # (a program to $ffff: LOAD wraps to 0)
            s = ('        lda #$%02x                ; BASIC\'s end of program as a LOAD\n'
                 '        ldx #$%02x                ; leaves it\n' % (e & 255, e >> 8))
            for a in t.load_end:
                s += '        sta $%04x\n        stx $%04x\n' % (a, a + 1)
            return s
        s = ''
        for k in ('txt', 'var', 'high'):
            v = basic[k]
            if v is None:
                continue
            a = t.basic_run[k]
            s += ('        lda #$%02x                ; BASIC %s\n        sta $%04x\n        lda #$%02x\n        sta $%04x\n'
                  % (v & 255, k, a, v >> 8, a + 1))
        return s

    def fill_src(lay):
        """the borrowed screen clean again before it shows"""
        src = ''
        for k, (lo, cnt, val) in enumerate(t.screen_fill):
            offs = list(range(0, cnt - 256, 256)) + [max(0, cnt - 256)]
            src += '        lda %s                ; the borrowed screen clean\n        ldx #%d\n' % (
                val, min(cnt, 256) & 255)
            src += '@f%d     dex\n' % k + ''.join('        sta $%04x,x\n' % (lo + o) for o in offs)
            src += '        bne @f%d\n' % k          # (x = 0 stored too: dex sets z, sta keeps it)
        return src

    def late(lay):
        """the decoder itself in the borrowed screen: the screen is cleaned
        from the stack page (the exit block, or the fold's mover)"""
        return lay['blank'] and overlap(lay['D'], t.screen) and not hold

    def exit_src(lay, at):
        """the exit block in the stack page: (the screen clean,) the
        configuration for the program, (cli,) its start"""
        st_asm, st_bytes = t.exit_store(mem)
        src = '*=$%04x\nggexit\n' % at + (fill_src(lay) if late(lay) else '')
        if st_bytes:
            src += '        lda #$%02x\n' % mem + st_asm
        src += '        cli\n' if lay['cli'] else ''
        if basic:
            src += ''.join('        jsr $%04x\n' % c for c in t.basic_run['calls'])
            src += '        jmp $%04x\n' % t.basic_run['jump']
        else:
            src += '        jmp %d\n' % entry
        return src

    def tail_src(lay, fold, tramp_at, far=False):
        m = lay['mode']
        restore = ''
        if lay['blank'] and not hold and not late(lay):
            restore += fill_src(lay)
        for name, reg, keep, lab in regs(lay):
            restore += '%-8slda #$%02x                ; (the stub: the %s register as it was)\n        sta $%04x\n' % (
                lab, {'turbo': 0xff, 'flash': 0x00, 'blank': 0x1b}[name], name, reg)
        if pic:
            restore = '        jsr ggleave             ; (the picture: its leave)\n' + restore
        ex = ''.join('        %s\n' % l.strip() for l in exit_.split(';') if l.strip()) if exit_ else ''
        # the zero page back to zeros for BASIC (its floating-point rounding
        # byte and overflow digit are assumed clear): the decoder's variables,
        # and its start table too when the trampoline is not in it
        zfrom = 'ggv' if needs_tramp(lay) and tramp_at == zp + 12 and not fold and not hold else 'ggzp'
        if not hold and basic_end_ptrs:
            ex = ('        lda #0                  ; the zero page clear for BASIC\n'
                  '        ldx #ggzlen-(%s-ggzp)\n@z      sta %s-1,x\n        dex\n        bne @z\n' % (zfrom, zfrom)) + ex
        if fold:
            fin = '        jmp ggmover\n'
        elif hold:          # (a loop before the memory configuration goes back, so a memory read sees the RAM)
            fin = m.io_out + 'gghold  jmp gghold\n'
        elif tramp_at is not None and tramp_at != zp + 12:
            fin = '        jmp $%04x               ; the exit block, in the stack page\n' % tramp_at
        elif needs_tramp(lay):
            fin = '        lda #$%02x                ; the configuration for the program, from\n' % mem + \
                  '        jmp $%04x               ; RAM that stays: this may be under a ROM\n' % tramp_at
        else:
            fin = ('        cli\n' if lay['cli'] else '')
            if basic:
                fin += ''.join('        jsr $%04x\n' % c for c in t.basic_run['calls'])
                fin += '        jmp $%04x\n' % t.basic_run['jump']
            else:
                fin += '        jmp %d\n' % entry
        hook = ''
        if flash_on:
            f = t.flash
            hook += '        lda ggout+1             ; the border, a step a page\n        and #3\n        tax\n'
            if f['rmw'] is not None:
                hook += '        lda $%04x\n        and #$%02x\n        ora gggrey,x\n' % (f['reg'], f['rmw'])
            else:
                hook += '        lda gggrey,x\n'
            hook += '        sta $%04x\n' % f['reg']
        if tb and tb.get('per_page'):
            hook += '        lda #$%02x                ; %s\n        sta $%04x\n' % (tb['value'], tb['what'], tb['reg'])
        if effect:
            hook += ''.join('        %s\n' % l.strip() for l in effect.split(';') if l.strip())
        greys = ('gggrey  byte %s\n' % ','.join('$%02x' % c for c in t.flash['colours'])) if flash_on else ''
        if pic:             # (the finish by a jmp, last: after the picture the decoder runs again)
            return ('\ngghook  jsr ggpic\n' + TAIL.format(
                ioin=m.io_in, restore=restore, exit=ex, basicptr=basic_ptr_src(), fin=fin, hook=hook,
                ioout=m.io_out, greys=greys, far='').replace('ggdone\n', 'ggfin\n').replace('gghook\n', '', 1)
                + (PICTURE.replace('        lda $d020\n        sta ggsave+4\n', '').replace(
                    '        lda $d021\n        sta ggsave+5\n', '') if pic.get('clear') else PICTURE)
                .replace('{sv:04x}', '%04x' % PIC_END).replace('{leave:04x}', '%04x' % (PIC_END + 6))
                .replace('{bg:02x}', '%02x' % pic['bg']).replace('{border:02x}', '%02x' % pic['border'])
                .replace('{cells}', '%.2f' % (pic_step(lay) / 256)).replace('{steplo}', '%d' % (pic_step(lay) & 255))
                .replace('{stephi}', '%d' % (pic_step(lay) >> 8)) + 'ggdone  jmp ggnext\n')
        if far:             # (the finish too long for the decoder's branch: reached by a jmp)
            return TAIL.format(ioin=m.io_in, restore=restore, exit=ex, basicptr=basic_ptr_src(), fin=fin, hook=hook,
                               ioout=m.io_out, greys=greys, far='').replace(
                'ggdone\n', 'ggfin\n') + 'ggdone  jmp ggfin\n'
        return TAIL.format(ioin=m.io_in, restore=restore, exit=ex, basicptr=basic_ptr_src(), fin=fin, hook=hook,
                           ioout=m.io_out, greys=greys, far='')

    zp = t.zp
    ZPBUDGET = t.zp_budget  # (the decoder's start table and variables: 23, fewer or more by --speed; the trampoline after)

    def dec_src(lay, ini, fold, tramp_at):
        tramp = []
        if needs_tramp(lay) and not fold and not hold and tramp_at == zp + 12:
            tramp = tramp_bytes(lay, fold)
        if pic:
            # the decoder as the picture needs it, and a table of what differs for the
            # program: found by assembling it twice with every parameter different
            body_, place_, ini_, _, plen = pic_parts() if 'P' in lay else (b'', 0xe000, [0] * 9 + ['>ggwork', 0, 0], 0,
                                                                            PIC_END - PIC[0])
            head = tail_src(lay, fold, tramp_at)

            def one(stream_at, ini__, end_, table):
                return decoder_src(zp, lay['W'][0], stream_at, lay['D'][0], ini__ + tramp, end_, head=head,
                                   speed=speed, delta=D[0], pic=True) + table + (
                                       '\nggmover = $%04x\n' % t.mover[0] if fold else '')
            dummy = '\nggpn = 1\nggplo  byte 0\nggphi  byte 0\nggpval byte 0\n'
            x1 = gg6502.assemble(one(0x2345, [0x10 + i for i in range(9)] + ['>ggwork', 0x1a, 0x1b], 0x1357, dummy))[0]
            x2 = gg6502.assemble(one(0x6789, [0x80 + i for i in range(9)] + ['>ggwork', 0x8a, 0x8b], 0x2468, dummy))[0]
            assert len(x1) == len(x2)
            pos = [i for i in range(2, len(x1)) if x1[i] != x2[i]]
            prog = gg6502.assemble(one(lay['S'][0], ini, lay['o'][1], dummy))[0]
            at = [lay['D'][0] + i - 2 for i in pos]
            table = ('\nggpn = %d\nggplo  byte %s\nggphi  byte %s\nggpval byte %s\n' % (
                len(pos), ','.join('$%02x' % (a & 255) for a in at), ','.join('$%02x' % (a >> 8) for a in at),
                ','.join('$%02x' % prog[i] for i in pos)))
            return one(place_, ini_, PIC[0] + plen, table)
        src = decoder_src(zp, lay['W'][0], lay['S'][0], lay['D'][0], ini + tramp, lay['o'][1],
                          head=tail_src(lay, fold, tramp_at), speed=speed, delta=D[0])
        try:
            gg6502.assemble(src + ('\nggmover = $%04x\n' % t.mover[0] if fold else ''))
        except gg6502.AsmError as e:
            if 'out of range' not in str(e):
                raise
            src = decoder_src(zp, lay['W'][0], lay['S'][0], lay['D'][0], ini + tramp, lay['o'][1],
                              head=tail_src(lay, fold, tramp_at, far=True), speed=speed, delta=D[0])
        return src

    def tramp_where(lay, fold):
        """the trampoline in the zero page with the start table when it fits
        the budget, else its own block at the top of the mover's area"""
        if fold or hold or not (needs_tramp(lay) or late(lay)):
            return None
        tb_ = tramp_bytes(lay, fold)
        if not late(lay) and 12 + len(tb_) + zp_vars(speed, D[0]) <= ZPBUDGET:
            return zp + 12
        size = len(gg6502.assemble(exit_src(lay, t.mover[0]))[0]) - 2
        return t.mover[1] - size

    def mover_src(lay, pieces_):
        tab = []
        for a, tt, m, v in pieces_:
            c = -m & 0xffff
            tab += [a & 255, a >> 8, tt & 255, tt >> 8, c & 255, c >> 8, v]
        if hold:
            fin = 'ggmhold jmp ggmhold\n'
        else:
            st_asm, _ = t.exit_store(mem)
            st_asm = (fill_src(lay) if late(lay) else '') + ('        lda #$%02x\n' % mem + st_asm if st_asm else '')
            fin = st_asm + ('        cli\n' if lay['cli'] else '')
            if basic:
                fin = basic_ptr_src() + fin + ''.join('        jsr $%04x\n' % c for c in t.basic_run['calls'])
                fin += '        jmp $%04x\n' % t.basic_run['jump']
            else:
                fin = basic_ptr_src() + fin + '        jmp %d\n' % entry
        return MOVER_SRC.format(at=t.mover[0], enter=lay['mode'].enter or '', tlen=len(tab), fin=fin,
                                tab=','.join('$%02x' % b for b in tab), zp=zp, zp1=zp + 1, zp2=zp + 2, zp3=zp + 3,
                                zp4=zp + 4, zp5=zp + 5, zp6=zp + 7, zp6m=zp + 6)

    def basic_line(sys_at):
        """10 SYS<sys_at>: its link points at the stub (BASIC V2: the stub's
        ldy #0 ends the program) or at an end marker of two zeros"""
        tx = petscii(text) if text else b''
        digits = str(sys_at).encode()
        nxt = t.basic_start + 4 + 1 + len(digits) + len(tx) + 1
        return bytes([nxt & 255, nxt >> 8, 10, 0, 0x9e]) + digits + tx + b'\x00' + (
            b'' if t.link_trick else b'\x00\x00')

    def stub_src(lay, moves):
        code_at = t.basic_start + len(basic_line(t.basic_start))
        while t.basic_start + len(basic_line(code_at)) != code_at:
            code_at = t.basic_start + len(basic_line(code_at))
        line = basic_line(code_at)
        m = lay['mode']
        body = '        sei\n' if lay['sei'] else ''
        if enter:
            body += ''.join('        %s\n' % l.strip() for l in enter.split(';') if l.strip())
        rr = regs(lay)
        early = m.io_cfg is not None        # (the I/O goes out with the moves: saved first)
        if early:
            for name, reg, keep, lab in rr:
                body += '        lda $%04x               ; the %s register as it is\n' % (reg, name)
                body += ('        and #$%02x\n' % keep if keep != 0xff else '') + '        pha\n'
                if name == 'blank':
                    body += '        and #$%02x                ; the screen off\n        sta $%04x\n' % (t.blank['off'], reg)
                if name == 'turbo' and not tb.get('per_page'):
                    body += '        lda #$%02x                ; %s\n        sta $%04x\n' % (tb['value'], tb['what'], reg)
        body += m.enter
        for k, (what, src, dst, n_) in enumerate(moves):
            body += move_src(k, what, src, dst, n_)
        if early:
            for name, reg, keep, lab in reversed(rr):
                body += '        pla\n        sta %s+1\n' % lab
        else:
            for name, reg, keep, lab in rr:
                body += '        lda $%04x               ; the %s register as it is\n' % (reg, name)
                body += ('        and #$%02x\n' % keep if keep != 0xff else '') + '        sta %s+1\n' % lab
                if name == 'blank':
                    body += '        and #$%02x                ; the screen off\n        sta $%04x\n' % (t.blank['off'], reg)
                if name == 'turbo' and not tb.get('per_page'):
                    body += '        lda #$%02x                ; %s\n        sta $%04x\n' % (tb['value'], tb['what'], reg)
        return STUB.format(sys=code_at, basic=t.basic_start, line=','.join('$%02x' % b for b in line),
                           code=code_at, body=body)

    # sizes for the planning: the largest decoder, mover and stub
    big_mode = t.modes[-1]
    big = dict(o=(0x1000, 0x2000), S=(0x2000, 0x2100), D=(0x2100, 0x2400), W=(0x2400, 0x2a00), mode=big_mode,
               blank=t.blank is not None, sei=True, cli=True)
    dmaxes = {}
    for D[0] in (False, True):
        dm_ = len(assemble_src(dec_src(big, [0] * 12, False, zp + 12), 'ggsfx-dec')[0]) - 2
        dm_ = max(dm_, len(assemble_src(dec_src(big, [0] * 12, True, None) + '\nggmover = $%04x\n' % t.mover[0],
                                        'ggsfx-dec')[0]) - 2)
        dm_ = max(dm_, len(assemble_src(dec_src(big, [0] * 12, False, 0x0180), 'ggsfx-dec')[0]) - 2)
        dmaxes[D[0]] = dm_
    D[0] = False
    mvmax_pieces = 0
    while len(assemble_src(mover_src(big, [(0x1000, 0x2000, 1, 0)] * (mvmax_pieces + 1)),
                           'ggsfx-mover')[0]) - 2 <= t.mover[1] - t.mover[0]:
        mvmax_pieces += 1
    stub_max = len(assemble_src(stub_src(big, [('x', 0x1000, 0x2000, 300)] * 4)
                                + '\nggdec = $ffff\nggturb = $ffff\nggbord = $ffff\nggscr = $ffff\n', 'ggsfx-stub')[0]) - 2
    stub_end = t.basic_start + stub_max

    def finish(lay, stream, fold, pieces_):
        """assemble the decoder (and the mover, the trampoline), order the
        moves, the file"""
        body, place, ini = layout(stream, lay['o'][1] - lay['o'][0], lay['o'][0], speed=speed)
        assert place <= lay['S'][0]
        tramp_at = tramp_where(lay, fold)
        code, lab = assemble_src(dec_src(lay, ini, fold, tramp_at)
                                 + ('\nggmover = $%04x\n' % t.mover[0] if fold else ''), 'ggsfx-dec')
        assert len(code) - 2 <= lay['D'][1] - lay['D'][0]
        blocks = [('the stream', lay['S'][0], body), ('the decoder', lay['D'][0], code[2:])]
        if pic:
            blocks.append(("the picture's stream", lay['P'][0], pic_parts()[0]))
        mlab = {}
        if fold:
            mv, mlab = assemble_src(mover_src(lay, pieces_), 'ggsfx-mover')
            blocks.append(('the mover', t.mover[0], mv[2:]))
        elif tramp_at is not None and tramp_at != zp + 12:
            ex_code, _ = assemble_src(exit_src(lay, tramp_at), 'ggsfx-exit')
            blocks.append(('the exit', tramp_at, ex_code[2:]))
        # in the file by their homes, those that end where the next begins as one
        blocks.sort(key=lambda b: b[1])
        merged = []
        for what, at, b in blocks:
            if merged and merged[-1][1] + len(merged[-1][2]) == at:
                merged[-1] = (merged[-1][0] + ' and ' + what, merged[-1][1], merged[-1][2] + b)
            else:
                merged.append((what, at, b))
        # the stub's size depends on its moves (their count and directions),
        # which depend on where the stub ends: settle it by iterating
        defs = ('\nggdec = $%04x\n' % lab['ggdec']
                + ''.join('%s = $%04x\n' % (k, lab[k]) for k in ('ggturb', 'ggbord', 'ggscr') if k in lab))
        blk = t.basic_start + (len(assemble_src(stub_src(lay, [(w, 0x1000, a, len(b)) for w, a, b in merged]) + defs,
                                                'ggsfx-stub')[0]) - 2)
        for attempt_ in range(6):
            srcs, at = [], blk
            for what, home, b in merged:
                srcs.append(at)
                at += len(b)
            file_end = at
            if file_end > t.load_limit:
                sys.exit('ggsfx: the packed file would reach $%04x: too big to load on the %s' % (t.load_limit, t.name))
            mv = [(w, srcs[i], home, len(b)) for i, (w, home, b) in enumerate(merged) if srcs[i] != home]
            order = None
            for perm in itertools.permutations(mv):
                ok = all(not overlap((m_[2], m_[2] + m_[3]), (t.basic_start, blk)) for m_ in perm)
                for i, a in enumerate(perm):
                    for b in perm[i + 1:]:
                        if overlap((a[2], a[2] + a[3]), (b[1], b[1] + b[3])):
                            ok = False
                if ok:
                    order = list(perm)
                    break
            if order is None:
                return None
            stub, slab = assemble_src(stub_src(lay, order) + defs, 'ggsfx-stub')
            if slab['blk'] == blk:
                break
            blk = slab['blk']
        else:
            return None
        if not t.all_ram(lay['mode'].cfg, (t.basic_start, file_end)):
            return None
        out = stub + b''.join(b for _, _, b in merged)
        return out, dict(stub=len(stub) - 2, decoder=len(code) - 2, stream=len(stream), lab=lab, mlab=mlab,
                         file_end=file_end, sys=slab['ggstub'])

    def attempt(o, img, fold=None, pieces_=None, stream=None):
        """plan and build for the image img unpacked into o"""
        if stream is None:
            stream = crunch(img)
        _, excess, total = GG.trace(stream, len(img), speed)
        L = max(total, len(stream)) - 2
        extra = [(load, end)] if fold else []
        reserved = [t.mover] if fold else []
        if pic:
            if fold:
                return None, stream
            extra, reserved = extra + [PIC], reserved + [PIC]
        lay = plan(t, o, o[0] + excess + 3, L, dmaxes[D[0]], stub_end, extra, work_size(speed, D[0]), reserved)
        if lay is not None and pic:
            body_, place_ = pic_parts()[:2]
            lay['P'] = (place_, place_ + len(body_))
            if lay['blank'] or overlap(lay['S'], PIC):
                lay = None
        if lay is None:
            return None, stream
        lay['sei'] = lay['mode'].sei or overlap(o, t.system) or not t.kernal_after(mem) or sei
        lay['cli'] = lay['sei'] and t.kernal_after(mem) and not sei
        r = finish(lay, stream, fold, pieces_)
        return (None if r is None else (lay, r)), stream

    def pack(stream0=None):
        """the whole packing with the decoder D[0] says: (plan and file,
        the fold, its pieces, the unfolded image's stream), the first None
        if nothing fits"""
        res, stream = attempt((load, end), data, stream=stream0)
        fold, pieces_ = None, None
        if res is None and not pic:
            # fold: free the top or the bottom of the program, its bytes stored
            # in runs inside the rest and put home by the mover at the end
            _, excess, total = GG.trace(stream, n, speed)
            L = max(total, len(stream)) - 2
            tries = []
            for side in ('top', 'bottom'):
                for k in range(256, n - 0x400, 256):
                    o = (load, end - k) if side == 'top' else (load + k, end)
                    T = (end - k, end) if side == 'top' else (load, load + k)
                    pc = fold_pieces(data, load, o, T, mvmax_pieces)
                    if pc is None:
                        break
                    # (the stream ends about k lower when the top goes; where it did
                    # when the bottom goes)
                    guess = plan(t, o, load + excess + 3 - (k if side == 'top' else 0), L + 64, dmaxes[D[0]], stub_end,
                                 [(load, end)], work_size(speed, D[0]), [t.mover])
                    if guess is not None:
                        tries.append(((guess['mode'].sei, guess['mode'].level, k), side, k))
                        break
            for _, side, k in sorted(tries):
                for kk in range(k, k + 0x800, 256):
                    o = (load, end - kk) if side == 'top' else (load + kk, end)
                    T = (end - kk, end) if side == 'top' else (load, load + kk)
                    pc = fold_pieces(data, load, o, T, mvmax_pieces)
                    if pc is None:
                        break
                    img = bytearray(data[o[0] - load:o[1] - load])
                    for a, tt, m, v in pc:
                        img[a - o[0]:a - o[0] + m] = data[tt - load:tt - load + m]
                    res, _ = attempt(o, bytes(img), fold=(side, kk, T), pieces_=pc)
                    if res is not None:
                        fold, pieces_ = (side, kk, T), pc
                        break
                if res is not None:
                    break
        return res, fold, pieces_, stream

    # with delta matches when they pay: packed with them allowed; if the
    # stream uses none it is an ordinary stream for the smaller decoder; if
    # it uses some, the file without them is built too and the smaller kept
    if delta == 'off':
        res, fold, pieces_, _ = pack()
    else:
        D[0] = True
        res, fold, pieces_, st = pack()
        if delta != 'on' and not (GG.has_delta(st, n, speed)):
            D[0] = False
            res, fold, pieces_, _ = pack(None if fold else st)
        elif delta != 'on':
            D[0] = False
            res0, fold0, pieces0, _ = pack()
            if res0 is not None and (res is None or len(res0[1][0]) <= len(res[1][0])):
                res, fold, pieces_ = res0, fold0, pieces0
            else:
                D[0] = True
    if res is None:
        sys.exit(('ggsfx: no room for the decoder and its work area beside the program and the picture ($%04x-$ffff)' % PIC[0]
                  if pic else
                  'ggsfx: no room for the decoder and its work area, even folding the program into its runs')
                 + (' (--speed %d needs %d pages of work area: a lower --speed needs less)' % (
                     speed, work_size(speed, True) >> 8) if speed else ''))
    lay, (out, facts) = res
    in_size = sum(len(d) + 2 for a, d in pieces) + (10003 if pic else 0)
    if len(out) >= in_size:
        sys.exit('ggsfx: the program is too small to gain from packing')
    if hold:
        entry = facts['mlab']['ggmhold'] if fold else facts['lab']['gghold']
    if verbose:
        f = lambda r: '$%04x-$%04x' % (r[0], r[1] - 1)
        print('%s: %d bytes at $%04x (start %s): stream %d, decoder %d, stub %d: %d bytes (%d blocks)' % (
            t.name, n, load, 'BASIC RUN' if basic else '$%04x' % entry, facts['stream'], facts['decoder'],
            facts['stub'], len(out), (len(out) + 253) // 254))
        print('  unpacks with %s%s: stream %s, decoder %s, work %s%s%s' % (
            lay['mode'].what, ', interrupts off' if lay['sei'] else '', f(lay['S']), f(lay['D']), f(lay['W']),
            ', the screen blanked' if lay['blank'] or (tb and tb.get('blank')) else '',
            ', folded: %s (%d bytes) into %d runs' % (f(fold[2]), fold[2][1] - fold[2][0], len(pieces_)) if fold else ''))
        if D[0]:
            print('  with delta matches (the decoder that has them)')
        if pic:
            print('  with the picture %s: unpacked first to $%04x-$%04x (its stream %d bytes at %s), then drawn as '
                  'the rest unpacks, %.1f character cells a page%s' % (
                      pic['name'], PIC[0], PIC[0] + pic_parts()[4] - 1, pic_parts()[3], f(lay['P']), pic_step(lay) / 256,
                      '; complete, it waits for the space bar' if pic.get('wait') else '')
                  + ('; the program starts on a clear screen' if pic.get('clear') else ''))
        if gaps:
            print('  gaps filled with zeros: %s' % ', '.join(f(g) for g in gaps))
    return out, dict(target=t, load=load, n=n, entry=entry, data=data, stream=facts['stream'],
                     decoder=facts['decoder'], stub=facts['stub'], turbo=turbo, flash=flash, hold=hold,
                     mode=lay['mode'], fold=fold, blank=lay['blank'], mem=mem, sei=sei, speed=speed, basic=basic,
                     sys=facts['sys'], cli=lay['cli'], seid=lay['sei'],
                     load_end=end & 0xffff if set_end else None, image=(load, end), delta=D[0],
                     pic=pic, lab=dict(facts['lab'], **pic_leave()[1]) if pic else facts['lab'])


def check(out, info):
    """run the file from its SYS in the simulator, banked as the target is,
    to the program's start: (all as it should be, cycles)"""
    t = info['target']
    s = gg6502.CPU()
    mach = type(t.machine).__new__(type(t.machine))
    mach.__dict__.update(t.machine.__dict__)
    s.banked = mach
    load = out[0] | out[1] << 8
    s.load(load, out[2:])
    mach.reset(s, t.modes[0].cfg)
    for reg, v in t.io_init.items():
        s.io[reg] = v
    s.sp = 0xfd
    s.pc = info['sys']
    lo, hi = info['load'], info['load'] + info['n']
    why = []
    pic = info.get('pic')
    try:
        if pic:
            # the picture first: to the decoder's second start, where it is all on the screen
            before = {0xd016: 0xc8, 0xd018: 0x15, 0xdd00: 0x97, 0xd021: 0xf6}
            for reg, v in before.items():
                s.io[reg] = v
            s.mem[0x0286] = 0x0e
            s.run_c64(info['lab']['ggpf'], limit=4 * 10 ** 9)
            info['pic_on'] = s.cycles
            s.run_c64(info['lab']['ggnext'], limit=4 * 10 ** 9)
            info['pic_cycles'] = s.cycles
            if bytes(s.mem[0xe000:0xe000 + 8000]) != pic['bitmap']:
                why.append("the picture's bitmap is not at $e000")
            # ... at the program's end it has kept step: all but the last page's cells are in
            L = info['lab']
            s.run_c64(L['ggpend'], limit=4 * 10 ** 9)
            cells = 1000 if s.mem[L['ggcell']] == 0x60 else (s.mem[L['ggc1'] + 2] - 0xd4) * 256 + s.mem[L['ggcx'] + 1]
            info['pic_cells'] = cells
            if cells < 1000 - 64:
                why.append('the picture is only %d cells in at the end of the unpacking' % cells)
            # ... and at the finish it is all on the screen
            s.run_c64(L['ggfin'], limit=4 * 10 ** 9)
            if bytes(s.mem[0xe000:0xe000 + 8000]) != pic['bitmap']:
                why.append("the picture's bitmap did not stay at $e000")
            if bytes(s.mem[0xdc00:0xdc00 + 1000]) != pic['matrix']:
                why.append("the picture's screen matrix is not all at $dc00")
            if bytes(c & 15 for c in s.io[0xd800:0xd800 + 1000]) != pic['colour']:
                why.append("the picture's colours are not all in the colour RAM")
            for reg, v, mask in ((0xd011, 0x3b, 0x7f), (0xd016, 0x18, 0xff), (0xd018, 0x78, 0xff), (0xdd00, 0, 3),
                                 (0xd021, pic['bg'], 15), (0xd020, pic['border'], 15)):
                if s.io[reg] & mask != v:
                    why.append('showing the picture, $%04x is $%02x' % (reg, s.io[reg]))
            if pic.get('wait'):
                # the wait: nothing until the space bar is down, then up again
                s.io[0xdc01] = 0xff
                s.run_c64(L['ggk1'], limit=4 * 10 ** 9)
                c0 = s.cycles
                waits = lambda: L['ggleave'] <= s.pc < L['gglvb'] + 11 and s.io[0xd011] & 0x20      # (in the leave, the picture on)
                for _ in range(20000):
                    s.step()
                if not waits():
                    why.append('the picture did not wait for the space bar')
                s.io[0xdc01] = 0xef
                for _ in range(40000):
                    s.step()
                if not waits():
                    why.append('the picture did not wait for the space bar to be let go')
                s.io[0xdc01] = 0xff
                info['pic_waited'] = s.cycles - c0
        s.run_c64(info['entry'], limit=4 * 10 ** 9, after=100)
    except gg6502.SimError as e:
        print('ggsfx: %s' % e)
        return False, s.cycles
    if pic:
        if pic.get('clear'):        # (a clear screen in the picture's colours, the cursor home)
            del before[0xd021]
            for reg, v in ((0xd020, pic['border']), (0xd021, pic['bg'])):
                if s.io[reg] & 15 != v:
                    why.append('after the picture, $%04x is $%02x, not the picture\'s colour' % (reg, s.io[reg]))
            if any(c != 0x20 for c in s.mem[0x0400:0x07e8]):
                why.append('after the picture, the screen is not clear')
            if (s.mem[0xd3], s.mem[0xd6], s.mem[0xd1], s.mem[0xd2], s.mem[0xf3], s.mem[0xf4]) != (0, 0, 0, 4, 0, 0xd8):
                why.append('after the picture, the cursor is not home')
        for reg, v in before.items():
            if s.io[reg] != v:
                why.append('after the picture, $%04x is $%02x, not $%02x' % (reg, s.io[reg], v))
        if any(c != 0x0e for c in s.io[0xd800:0xd800 + 1000]):
            why.append('after the picture, the colour RAM is not the text colour')
    if bytes(s.mem[lo:hi]) != info['data']:
        bad = next(a for a in range(lo, hi) if s.mem[a] != info['data'][a - lo])
        why.append('the memory differs from $%04x' % bad)
    for reg, v in t.io_init.items():
        if s.io[reg] != v and not (t.flash and reg == t.flash['reg'] and s.io[reg] & 15 == v & 15) and not (
                pic and pic.get('clear') and reg == 0xd020):
            why.append('$%04x is $%02x, not $%02x' % (reg, s.io[reg], v))
    if info['blank'] and not info['hold']:
        # a borrowed screen: clean again (where the program does not fill it)
        img = info['image']
        for flo, cnt, val in t.screen_fill:
            if val.startswith('#'):
                v = int(val[2:], 16)
                bad = [a for a in range(flo, flo + cnt) if not img[0] <= a < img[1] and s.mem[a] != v]
                if bad:
                    why.append('the borrowed screen is not clean at $%04x' % bad[0])
    if s.sp != (0xfb if info['basic'] and not info['hold'] else 0xfd):     # (a BASIC RUN: stopped in its first jsr)
        why.append('the stack is off')
    if not info['hold']:
        if mach.cfg(s) != info['mem']:
            why.append('the memory configuration is %s' % mach.state(s))
        if s.i != (bool(info['seid']) and not info['cli']):
            why.append('the interrupt flag is %d' % s.i)
        if info.get('load_end') is not None:
            for a in t.load_end:
                if s.mem[a] | s.mem[a + 1] << 8 != info['load_end']:
                    why.append("BASIC's end-of-program pointer at $%04x is wrong" % a)
        b = info['basic']
        if b:
            for k in ('txt', 'var', 'high'):
                if b[k] is not None:
                    a = t.basic_run[k]
                    if s.mem[a] | s.mem[a + 1] << 8 != b[k]:
                        why.append('the BASIC %s pointer is wrong' % k)
    for w in why:
        print('ggsfx: %s' % w)
    return not why, s.cycles


# ------------------------------------------------------------------ desfx
def desfx(prg, t='c64', limit=4 * 10 ** 9):
    """unpack a self-extracting file by running it in the simulator from
    its SYS: (load address, the unpacked bytes, the start address). The
    program is what code written by the loaded file wrote (and it starts
    where such code is first jumped to; a routine of it called by a jsr is
    the unpacker's own, and runs on): the instruction
    that wrote the most of it, what its neighbours wrote beside that, and
    any in the stack page that wrote 16 bytes or more (a fold's mover;
    Exomizer's decruncher)"""
    if isinstance(t, str):
        t = ggtarget.target(t)
    load = prg[0] | prg[1] << 8
    data = prg[2:]
    entry = sys_address(data, load, t.basic_start)
    if entry is None:
        sys.exit('ggsfx: no SYS line in the file')
    s = gg6502.CPU()
    base = t.machine

    class Watch(type(base)):
        pass
    mach = Watch.__new__(Watch)
    mach.__dict__.update(base.__dict__)
    gen = bytearray(0x10000)
    writer = [0] * 0x10000

    def wrote(cpu, a, _w=type(base).wrote):
        gen[a] = min(gen[cpu.pc] + 1, 3)
        writer[a] = cpu.pc
        _w(mach, cpu, a)
    mach.wrote = wrote
    s.banked = mach
    s.load(load, data)
    mach.reset(s, t.modes[0].cfg)
    for reg, v in t.io_init.items():
        s.io[reg] = v
    s.sp, s.pc = 0xfd, entry
    steps = 0
    # (a file that waits for a key before it starts, as --pic-wait's does: on a C64 or C128 the
    # space bar goes down and up again, every 65536 instructions)
    keys = bool(t.flash) and t.flash['reg'] == 0xd020
    if keys:
        s.io[0xdc01] = 0xff
    inner = None
    while True:
        jsr = s.mem[s.pc] == 0x20
        try:
            s.step()
        except gg6502.SimError as e:
            sys.exit('ggsfx: the file stops in the simulator: %s' % e)
        steps += 1
        if keys and not steps & 0xffff:
            s.io[0xdc01] = 0xef if steps & 0x10000 else 0xff
        pc = s.pc
        k = mach.kind(s, pc)
        if k != 'ram':
            break                                           # (into a ROM: a BASIC RUN, say)
        if inner is not None:
            if s.sp > inner:
                inner = None                                # (back from it)
        elif gen[pc] >= 2 and pc >= 0x0200:
            if not jsr:
                break                                       # (code written by written code: the program)
            inner = s.sp            # (called, not jumped to: a routine the unpacker unpacked for itself, as --pic's leave)
        if s.cycles > limit:
            sys.exit('ggsfx: the file runs too long in the simulator')
    counts = {}
    for a in range(0x0200, 0x10000):
        if gen[a] >= 2:
            counts[writer[a]] = counts.get(writer[a], 0) + 1
    if not counts:
        sys.exit('ggsfx: nothing unpacked')
    main_writer = max(counts, key=counts.get)
    # (and code in the stack page that wrote a fair amount: our fold's mover,
    # Exomizer's decruncher; not a decrunch effect's odd byte)
    writers = {main_writer} | {w for w, c in counts.items() if 0x0100 <= w < 0x0200 and c >= 16}
    prog = [a for a in range(0x0200, 0x10000) if gen[a] >= 2 and writer[a] in writers]
    # (parts a page or more apart: a picture unpacked beside the program. The part with the start)
    parts = [[prog[0], prog[0] + 1]]
    for a in prog[1:]:
        if a - parts[-1][1] >= 256:
            parts.append([a, a + 1])
        else:
            parts[-1][1] = a + 1
    home = [q for q in parts if q[0] <= pc < q[1]]
    lo, hi = home[0] if home else (prog[0], prog[-1] + 1)
    # (a decoder with more than one store: literals by one, copies by another. What the main
    # writer's neighbours wrote right beside its bytes belongs too)
    near = lambda a: gen[a] >= 2 and abs(writer[a] - main_writer) < 256
    while lo > 0x0200 and near(lo - 1):
        lo -= 1
    while hi < 0x10000 and near(hi):
        hi += 1
    return lo, bytes(s.mem[lo:hi]), pc


# ------------------------------------------------------------------ main
def main():
    ap = argparse.ArgumentParser(description='a self-extracting greygoo program',
                                 epilog='inputs: file.prg, file.prg,ADDR[,OFFSET[,LENGTH]] (moved), '
                                        'file.bin@ADDR[,OFFSET[,LENGTH]] (raw); merged in order')
    ap.add_argument('files', nargs='+', help='the inputs, then the output (unless -o)')
    ap.add_argument('-o', dest='out', help='the output file')
    ap.add_argument('-t', '--target', default='c64',
                    help='c64 (default), c128, plus4, c16, vic20, vic20+3k, vic20+8k, vic20+16k, vic20+24k, '
                         'vic20+32k, vic20+35k, pet')
    ap.add_argument('-s', '--start', default=None,
                    help='sys (default), systrim, basic[,START[,END[,HIGH]]], bin, or an address')
    ap.add_argument('--entry', type=number, help='the address to start (as --start ADDR)')
    ap.add_argument('--no-turbo', action='store_true', help="no turbo (C64: the Ultimate's; C128: 2 MHz; "
                                                            "Plus/4, C16: the blanked screen)")
    ap.add_argument('--no-flash', action='store_true', help='no border effect while unpacking')
    ap.add_argument('--hold', action='store_true',
                    help='end in a loop instead of starting the program (to read the memory back)')
    ap.add_argument('--passes', type=int, default=None, help='parse passes (default 8; fewer is quicker, a little bigger)')
    ap.add_argument('--mem', type=number, default=None,
                    help='the memory configuration for the program: $01 on the C64 (default $37), $ff00 on the '
                         'C128 (default 0), 0 or 1 (the ROMs in or out) on the Plus/4 and C16')
    ap.add_argument('--sei', action='store_true', help='start the program with interrupts off')
    ap.add_argument('--speed', type=int, choices=SPEEDS, default=0, metavar='N',
                    help='faster unpacking for a bigger file: 0 (default) the smallest; 1 the same stream, about '
                         '1.5 times as fast, about 100 bytes and 4 pages of work RAM more; 2 about 2.7 times as '
                         'fast, about 200 bytes and 10 pages more; 3 about 4.5 times as fast, some 5%% bigger')
    ap.add_argument('--text', default='', help='text after the SYS number (shown by LIST)')
    ap.add_argument('--enter', default='', help='assembly (lines separated by ;) run first')
    ap.add_argument('--exit', default='', help='assembly run before the program starts (the I/O in)')
    ap.add_argument('--effect', default='', help='assembly run on every output page (the I/O in; keep y and c)')
    ap.add_argument('--max-offset', type=number, default=None, help='the longest match offset')
    ap.add_argument('--max-length', type=number, default=None, help='the longest match')
    ap.add_argument('--no-return', action='store_true',
                    help="the program never returns to BASIC or uses its routines: leave BASIC's pointers and "
                         "scratch zero page as the unpacking left them (23 bytes less)")
    ap.add_argument('--delta', choices=('auto', 'on', 'off'), default='auto',
                    help='delta matches (copies with a constant added: tables, ramps): auto keeps the smaller '
                         'file of with and without (default); they need 40 bytes more of decoder and a page '
                         'more of work RAM')
    ap.add_argument('--pic', metavar='FILE',
                    help='a Koala picture (C64) that fills in on the screen as the program unpacks, a progress bar, '
                         'complete as the unpacking ends (no border flash); the program must end below $d400')
    ap.add_argument('--pic-wait', action='store_true',
                    help='with --pic: the complete picture stays until the space bar (or a fire button) is pressed '
                         'and let go, then the program starts')
    ap.add_argument('--pic-clear', action='store_true',
                    help="with --pic: the program starts on a clear screen in the picture's border and background "
                         "colours, the cursor home, where otherwise the screen comes back as it was (READY. and all)")
    ap.add_argument('--pic-border', type=number, default=None, metavar='N',
                    help="with --pic: the border's colour, 0-15, while the picture shows (default: the picture's "
                         "background colour)")
    ap.add_argument('--desfx', action='store_true', help='unpack a self-extracting file instead')
    ap.add_argument('--no-check', action='store_true')
    a = ap.parse_args()
    if a.passes is not None and a.passes < 1:
        ap.error('--passes must be positive')
    if a.max_offset is not None and a.max_offset < 1:
        ap.error('--max-offset must be positive')
    if a.max_length is not None and a.max_length < 2:
        ap.error('--max-length must be at least 2')
    files = a.files
    out_name = a.out
    if out_name is None:
        if len(files) < 2:
            ap.error('give the output file (or -o)')
        files, out_name = files[:-1], files[-1]
    try:
        t = ggtarget.target(a.target)
    except KeyError as e:
        sys.exit('ggsfx: %s' % e)
    if a.desfx:
        lo, body, pc = desfx(open(files[0], 'rb').read(), t)
        open(out_name, 'wb').write(bytes((lo & 255, lo >> 8)) + body)
        print('unpacked $%04x-$%04x (%d bytes); it starts at $%04x' % (lo, lo + len(body) - 1, len(body), pc))
        return
    start = a.start or ('$%04x' % a.entry if a.entry is not None else 'sys')
    if not a.pic and (a.pic_wait or a.pic_clear or a.pic_border is not None):
        sys.exit('ggsfx: --pic-wait, --pic-clear and --pic-border go with --pic')
    pieces = [load_input(f) for f in files]
    out, info = build(pieces, t, start, turbo=not a.no_turbo, flash=not a.no_flash, hold=a.hold, passes=a.passes,
                      mem=a.mem, sei=a.sei, speed=a.speed, text=a.text, enter=a.enter, exit_=a.exit, effect=a.effect,
                      max_offset=a.max_offset, max_length=a.max_length, basic_end_ptrs=not a.no_return, delta=a.delta,
                      pic=load_picture(a.pic, a.pic_border, a.pic_wait, a.pic_clear) if a.pic else None)
    if not a.no_check:
        ok, cyc = check(out, info)
        if not ok:
            sys.exit('ggsfx: the simulator did not unpack it')
        print('checked: unpacks in the simulator in %d cycles (%.1f s at %.2f MHz%s)%s' % (
            cyc, cyc / t.clock, t.clock / 1e6, ', before any turbo' if t.turbo and not a.no_turbo else '',
            '; the picture starts to draw after %.1f s' % (info['pic_on'] / t.clock) if a.pic else ''))
    open(out_name, 'wb').write(out)


if __name__ == '__main__':
    main()
