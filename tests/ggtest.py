#!/usr/bin/env python3
"""ggtest.py: greygoo's self-test (a few minutes).

  1. gg6502's and the range coder's own tests
  2. Python round trips on generated data
  3. the 6502 unpacker (in gg6502's simulator) unpacking generated
     streams in place at odd addresses, against the originals
  4. ggsfx.py on a generated program for each kind of machine (C64 below
     $a000 and banked, C128, Plus/4, VIC-20 with 8 KB, PET), each run in
     the simulator from its SYS to its start
  5. ggsfx.py on merged files with a BASIC RUN, and --desfx back
  6. the decoder from ggasm.py: a --mem stream and a --level stream fed
     through ggget, in the simulator
  7. delta matches: a table-heavy program packed by ggsfx.py (it must
     choose them) and by greygoo.py --delta for the ggasm.py --delta decoder
  8. the speed levels: ggsfx.py --speed 1, 2 and 3 on a generated program,
     and greygoo.py --speed 2 and 3 streams through ggasm.py's decoders
     (steps 2 and 3 take turns through the levels too)
  9. ggsfx.py --pic: a made-up Koala picture drawn while a generated
     program unpacks, at --speed 0 and at 3 with --pic-wait and
     --pic-clear (ggsfx.py's own check sees it in step with the
     unpacking, all on the screen at the finish, waiting for the space
     bar, and the clear screen at the program's start), --desfx back
     to the program, and a picture on black whose bitmap would pack best
     with a match from the screen matrix the cells go into as it unpacks
     (1.2 refused it)

Copyright (c) 2026 Nathan Butcher, driven by Claude Opus 5.5. zlib licence: see LICENSE.
"""
import os, sys, random, subprocess, tempfile
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
sys.path.insert(0, ROOT)
import greygoo as GG
import ggcoder
import gg6502
import ggsfx
import ggtarget
import ggasm

PY = sys.executable
failures = 0


def report(name, ok, extra=''):
    global failures
    failures += not ok
    print('%-4s %s %s' % ('ok' if ok else 'FAIL', name, extra))


def gen(rng):
    kind = rng.choice(['tiny', 'noise', 'text', 'runs', 'mix'])
    if kind == 'tiny':
        return kind, bytes(rng.randrange(256) for _ in range(rng.randint(1, 8)))
    if kind == 'noise':
        return kind, bytes(rng.randrange(256) for _ in range(rng.randint(1, 1500)))
    if kind == 'text':
        words = [bytes(rng.choice(b'etaoinshrdlu') for _ in range(rng.randint(1, 7))) for _ in range(40)]
        out = bytearray()
        n = rng.randint(50, 5000)
        while len(out) < n:
            out += rng.choice(words) + b' '
        return kind, bytes(out[:n])
    if kind == 'runs':
        out = bytearray()
        n = rng.randint(10, 9000)
        while len(out) < n:
            out += bytes([rng.randrange(256)]) * rng.choice([1, 2, 3, 255, 256, 257, 3000])
        return kind, bytes(out[:n])
    out = bytearray(bytes(rng.randrange(256) for _ in range(rng.randint(1, 40))))
    n = rng.randint(50, 6000)
    while len(out) < n:
        r = rng.random()
        if r < 0.3:
            out += bytes(rng.randrange(256) for _ in range(rng.randint(1, 20)))
        elif r < 0.8:
            a = rng.randrange(len(out))
            for i in range(rng.randint(1, 200)):
                out.append(out[a + i] if a + i < len(out) else 0)
        else:
            out += bytes([rng.randrange(256)]) * rng.randint(2, 400)
    return kind, bytes(out[:n])


def code_like(rng, n):
    body = bytearray()
    while len(body) < n:
        r = rng.random()
        if r < 0.5:
            body += bytes(rng.randrange(256) if i % 3 else rng.choice((0xa9, 0x8d, 0x20, 0x60))
                          for i in range(rng.randint(3, 24)))
        elif len(body) > 64 and r < 0.9:
            a = rng.randrange(len(body) - 32)
            body += body[a:a + rng.randint(4, 32)]
        else:
            body += bytes([rng.randrange(256)]) * rng.randint(1, 60)
    return bytes(body[:n])


def sys_program(rng, start, end):
    """10 SYS<start+12>: an rts there, then code-like filler to end"""
    code = start + 12
    line = bytes([(start + 10) & 255, (start + 10) >> 8, 10, 0, 0x9e]) + str(code).encode() + bytes([0, 0, 0])
    body = line + b'\x60' + code_like(rng, end - start - len(line) - 1)
    return bytes([start & 255, start >> 8]) + body


def koala(rng, black=False):
    """a made-up Koala picture: bands and blocks, so that it packs. black:
    on a black background, and in its bitmap, once, the colours' last
    byte eight times and sixteen zeros: just what lies where the staged
    colours end and the screen matrix of the background colour starts, so
    the cheapest way to pack them is a match from there, from the cells
    the unpacker has changed by then"""
    bitmap = bytearray()
    for row in range(25):
        for col in range(40):
            v = (0x1b, 0xe4, 0x55, 0xaa, 0x6c if black else 0x00, 0xff)[(row // 3 + col // 5) % 6]
            bitmap += bytes((v if (y + row) & 1 else v ^ 0xff) if col % 7 == 3 else v for y in range(8))
    matrix = bytes(((r // 4 + c // 8) * 17 + 0x21) & 255 for r in range(25) for c in range(40))
    colour = bytes((r + c // 10) & 15 for r in range(25) for c in range(40))
    if black:
        at = (10 * 40 + 20) * 8
        bitmap[at:at + 24] = colour[-1:] * 8 + bytes(16)
    return bytes([0x00, 0x60]) + bytes(bitmap) + matrix + colour + bytes([0 if black else rng.randrange(1, 16)])


def unpack_6502(data, stream, out, speed=0):
    body, place, ini = ggsfx.layout(stream, len(data), out, speed=speed)
    src = ggsfx.decoder_src(0x02, 0xe000, place, 0xf200, ini, out + len(data), speed=speed)
    prg, syms = gg6502.assemble(src)
    c = gg6502.CPU()
    c.load(place, body)
    c.load(prg[0] | prg[1] << 8, prg[2:])
    c.call(syms['entry'])
    return bytes(c.mem[out:out + len(data)]) == data, c.cycles


def sfx(args, files, tmp):
    paths = []
    for i, (spec, data) in enumerate(files):
        p = os.path.join(tmp, 'in%d.bin' % i)
        open(p, 'wb').write(data)
        paths.append(p + spec)
    dst = os.path.join(tmp, 'out.prg')
    r = subprocess.run([PY, os.path.join(ROOT, 'ggsfx.py'), '--passes', '2'] + args + paths + ['-o', dst],
                       capture_output=True, text=True)
    good = r.returncode == 0 and 'checked:' in r.stdout
    return good, dst, (r.stdout.strip().split('\n')[0] if good else (r.stdout + r.stderr).strip())


def main():
    rng = random.Random(2026)
    # 1
    gg6502.selftest()
    ggcoder.selftest()
    # 2
    ok = True
    for i in range(24):
        kind, data = gen(rng)
        speed = (0, 2, 3)[i % 3]
        s = GG.crunch(data, passes=2, speed=speed)
        if GG.decode(s, len(data), speed) != data:
            ok = False
            print('  round trip failed: %s, %d bytes, speed %d' % (kind, len(data), speed))
    report('Python round trips on 24 generated buffers (speeds 0, 2, 3)', ok)
    # 3
    ok = True
    for i in range(8):
        kind, data = gen(rng)
        out = rng.choice([0x0200, 0x02ff, 0x0801, 0x10fe])
        speed = i % 4
        s = GG.crunch(data, passes=2, speed=speed)
        good, cyc = unpack_6502(data, s, out, speed)
        if not good:
            ok = False
            print('  6502 unpack failed: %s, %d bytes at $%04x, speed %d' % (kind, len(data), out, speed))
    report('the 6502 unpackers on 8 generated streams, in place (speeds 0 to 3)', ok)
    with tempfile.TemporaryDirectory() as tmp:
        # 4
        for t, end in (('c64', 0x3000), ('c64', 0xa800), ('c128', 0x6000), ('plus4', 0x9000), ('vic20+8k', 0x3000),
                       ('pet', 0x3000)):
            start = ggtarget.target(t).basic_start
            good, dst, text = sfx(['-t', t], [('', sys_program(rng, start, end))], tmp)
            report('ggsfx.py -t %s on a generated program ($%04x-$%04x)' % (t, start, end), good, text)
        # 5
        lines = [(10, bytes([0x99]) + b'"GREYGOO"'), (20, bytes([0x80]))]
        prog, a = bytearray(), 0x0801
        for no, toks in lines:
            nxt = a + 4 + len(toks) + 1
            prog += bytes([nxt & 255, nxt >> 8, no, 0]) + toks + b'\x00'
            a = nxt
        prog += b'\x00\x00'
        main_prg = bytes([1, 8]) + bytes(prog) + code_like(rng, 3000)
        raw = code_like(rng, 2000)
        good, dst, text = sfx(['--start', 'basic'], [('', main_prg), ('@0x3000', raw)], tmp)
        report('ggsfx.py on two merged files with a BASIC RUN', good, text)
        back = os.path.join(tmp, 'back.prg')
        subprocess.run([PY, os.path.join(ROOT, 'ggsfx.py'), '--desfx', dst, back], capture_output=True)
        img = bytearray(0x3000 + len(raw) - 0x0801)
        img[:len(main_prg) - 2] = main_prg[2:]
        img[0x3000 - 0x0801:] = raw
        got = open(back, 'rb').read() if os.path.exists(back) else b''
        report('ggsfx.py --desfx back to the merged image', got == bytes([1, 8]) + bytes(img))
        # 6
        data = bytes(rng.choice(b'level data ') for _ in range(3000)) + code_like(rng, 2000)
        src = os.path.join(tmp, 'lvl.prg')
        open(src, 'wb').write(bytes([0x00, 0x40]) + data)
        for inp in ('mem', 'get'):
            out = os.path.join(tmp, 'lvl.' + inp)
            subprocess.run([PY, os.path.join(ROOT, 'greygoo.py'), '-q', '--passes', '2',
                            '--mem' if inp == 'mem' else '--level', src, out], check=True)
            f = open(out, 'rb').read()
            lib = ggasm.source(inp, False, zp=0x02, work=0xe000, org=0xc000)
            if inp == 'mem':
                load = f[0] | f[1] << 8
                body = f[2:]
                drv = '*=$f800\ndrv     lda #<$%04x\n        ldx #>$%04x\n        jsr ggunpack\n        rts\n' % (
                    load, load)
            else:
                load, body = 0x9000, f
                drv = ('*=$f800\ndrv     jsr ggunpack\n        rts\nggget   lda $%04x\n        inc ggget+1\n'
                       '        bne @g\n        inc ggget+2\n@g      rts\n' % load)
            code, syms = gg6502.assemble(lib + '\n' + drv)
            c = gg6502.CPU()
            c.load(code[0] | code[1] << 8, code[2:])
            c.load(load, body)
            c.call(syms['drv'], limit=10 ** 9)
            report('the decoder from ggasm.py, input %s' % inp, bytes(c.mem[0x4000:0x4000 + len(data)]) == data)
        # 7
        tab = bytearray(bytes(rng.randrange(256) for _ in range(40)))
        while len(tab) < 6000:
            a, d = rng.randrange(len(tab)), rng.randrange(1, 256)
            tab += bytes((tab[a + i] + d) & 255 if a + i < len(tab) else d for i in range(rng.randint(3, 120)))
            tab += bytes((7 + i * 3) & 255 for i in range(rng.randint(2, 80)))
        tab = bytes(tab[:6000])
        line = bytes([0x0b, 0x08, 10, 0, 0x9e]) + b'2061' + bytes([0, 0, 0])
        good, dst, text = sfx([], [('', bytes([1, 8]) + line + b'\x60' + tab)], tmp)
        r = subprocess.run([PY, os.path.join(ROOT, 'ggsfx.py'), '--passes', '2', os.path.join(tmp, 'in0.bin'),
                            os.path.join(tmp, 'out2.prg')], capture_output=True, text=True)
        report('ggsfx.py chooses delta matches for a table-heavy program',
               good and 'with delta matches' in r.stdout, text)
        src = os.path.join(tmp, 'tab.prg')
        open(src, 'wb').write(bytes([0x00, 0x40]) + tab)
        out = os.path.join(tmp, 'tab.mem')
        subprocess.run([PY, os.path.join(ROOT, 'greygoo.py'), '-q', '--passes', '2', '--mem', '--delta', src, out],
                       check=True)
        f = open(out, 'rb').read()
        load = f[0] | f[1] << 8
        st = f[6:]
        lib = ggasm.source('mem', False, zp=0x02, work=0xe000, org=0xc000, delta=True)
        drv = '*=$f800\ndrv     lda #<$%04x\n        ldx #>$%04x\n        jsr ggunpack\n        rts\n' % (load, load)
        code, syms = gg6502.assemble(lib + '\n' + drv)
        c = gg6502.CPU()
        c.load(code[0] | code[1] << 8, code[2:])
        c.load(load, f[2:])
        c.call(syms['drv'], limit=10 ** 9)
        report('the --delta decoder from ggasm.py on a --delta stream (%d bytes from 6000)' % len(st),
               bytes(c.mem[0x4000:0x4000 + len(tab)]) == tab and GG.has_delta(st, len(tab)))
        # 8
        prog = sys_program(rng, 0x0801, 0x4000)
        for speed in (1, 2, 3):
            good, dst, text = sfx(['--speed', str(speed)], [('', prog)], tmp)
            report('ggsfx.py --speed %d on a generated program' % speed, good, text)
        data = bytes(rng.choice(b'speed levels ') for _ in range(3000)) + code_like(rng, 2000)
        src = os.path.join(tmp, 'spd.prg')
        open(src, 'wb').write(bytes([0x00, 0x40]) + data)
        for speed in (2, 3):
            out = os.path.join(tmp, 'spd.%d' % speed)
            subprocess.run([PY, os.path.join(ROOT, 'greygoo.py'), '-q', '--passes', '2', '--mem', '--speed', str(speed),
                            src, out], check=True)
            f = open(out, 'rb').read()
            load = f[0] | f[1] << 8
            lib = ggasm.source('mem', speed, zp=0x02, work=0xe000, org=0xc000)
            drv = '*=$f800\ndrv     lda #<$%04x\n        ldx #>$%04x\n        jsr ggunpack\n        rts\n' % (load, load)
            code, syms = gg6502.assemble(lib + '\n' + drv)
            c = gg6502.CPU()
            c.load(code[0] | code[1] << 8, code[2:])
            c.load(load, f[2:])
            c.call(syms['drv'], limit=10 ** 9)
            report('the --speed %d decoder from ggasm.py on a --speed %d stream' % (speed, speed),
                   bytes(c.mem[0x4000:0x4000 + len(data)]) == data)
        # 9
        kla = os.path.join(tmp, 'picture.kla')
        open(kla, 'wb').write(koala(rng))
        prog = sys_program(rng, 0x0801, 0x5000)
        for speed in (0, 3):
            more = ['--pic-wait', '--pic-clear'] if speed else []
            good, dst, text = sfx(['--pic', kla, '--speed', str(speed)] + more, [('', prog)], tmp)
            report('ggsfx.py --pic %s--speed %d on a generated program' % ('--pic-wait --pic-clear ' if more else '', speed), good, text)
        back = os.path.join(tmp, 'picback.prg')
        subprocess.run([PY, os.path.join(ROOT, 'ggsfx.py'), '--desfx', dst, back], capture_output=True)
        report('ggsfx.py --desfx on a file with a picture', (open(back, 'rb').read() if os.path.exists(back) else b'') == prog)
        klb = os.path.join(tmp, 'black.kla')
        open(klb, 'wb').write(koala(rng, black=True))
        img = ggsfx.picture_image(ggsfx.load_picture(klb))
        b, v0, v1 = ggsfx.PIC_CHANGES
        reads = []
        for vol in (None, ggsfx.PIC_CHANGES):       # (decoded as where the cells change: without the rule it must go wrong)
            got = GG.decode(GG.crunch(img, passes=2, volatile=vol), len(img), 0, ggsfx.PIC_CHANGES)
            reads.append(got[:v0] + got[v1:] != img[:v0] + img[v1:])
        report("the picture's stream keeps off the bytes that change as it unpacks (and would not without the rule)",
               reads == [True, False])
        good, dst, text = sfx(['--pic', klb], [('', prog)], tmp)
        report('ggsfx.py --pic with that picture', good, text)
    print('all passed' if not failures else '%d failed' % failures)
    sys.exit(1 if failures else 0)


if __name__ == '__main__':
    main()
