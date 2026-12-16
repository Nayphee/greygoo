#!/usr/bin/env python3
"""Greygoo 1.3 decoder and refinement regressions. Run with Python 3."""
from pathlib import Path
import random
import sys
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import gg6502
import ggasm
import ggsfx
import greygoo as gg


def check(ok, case):
    if not ok:
        raise AssertionError(case)


def library(speed, delta, mode):
    # Reset the callback pointer on entry. Deliberately clobber carry and
    # let the page hook clobber X and A, as permitted by the interface.
    src = ggasm.source(mode, speed, 2, 0x8000, 0x6000, True, delta)
    src += """
ggpage  inc $70
        lda #23
        tax
        rts
ggget   lda $4000
        inc ggget+1
        bne @next
        inc ggget+2
@next   clc
        rts
driver  lda #0
        ldx #$40
        sta ggget+1
        stx ggget+2
        jmp ggunpack
"""
    code, labels = gg6502.assemble(src)
    cpu = gg6502.CPU()
    cpu.load(0x6000, code[2:])

    def run(data, stream, out):
        end = out + len(data)
        _, _, read = gg.trace(stream, len(data), speed)
        header = out.to_bytes(2, 'little') + (end & 65535).to_bytes(2, 'little')
        cpu.load(0x4000, header + stream.ljust(read, b'\0'))
        cpu.mem[out - 1:end] = b'\xa5' * (1 + len(data))
        if end < 65536:
            cpu.mem[end] = 0x5a
        cpu.mem[0x70] = 0
        cpu.call(labels['driver'], limit=10000000)
        case = (speed, delta, mode, hex(out), len(data))
        check(cpu.mem[out:end] == data, case)
        check(cpu.mem[0x70] == (end >> 8) - (out >> 8), case)
        check(cpu.mem[out - 1] == 0xa5 and (end == 65536 or cpu.mem[end] == 0x5a), case)
        if mode == 'get':
            at = labels['ggget'] + 1
            check(int.from_bytes(cpu.mem[at:at+2], 'little') == 0x4004 + read, case)
    return run


def long_copy(speed):
    # Include a distant reference, overlap, a long repeat and a delta
    # followed immediately by a repeat (which must no longer add dlt).
    seq = [('L', 7), ('R', 33000, 0), ('M', 259, 33001), ('D', 512, 1, 1),
           ('R', 257, 0), ('N', 15), ('L', 0)]
    data = bytes([7]) * 33260 + bytes((8+i) & 255 for i in range(512)) + bytes([7])*258 + b'\0'
    with gg.at_speed(speed):
        stream = gg.encode(data, seq)
    body, place, ini = ggsfx.layout(stream, len(data), 0x02ff, speed=speed)
    src = ggsfx.decoder_src(2, 0xc000, place, 0xe000, ini, 0x02ff + len(data), speed=speed, delta=True)
    code, lab = gg6502.assemble(src)
    cpu = gg6502.CPU()
    cpu.load(place, body)
    cpu.load(0xe000, code[2:])
    cpu.call(lab['entry'], limit=10000000)
    check(cpu.mem[0x02ff:0x02ff+len(data)] == data, ('long copy', speed))


def cli():
    with tempfile.TemporaryDirectory() as tmp:
        src, dst = Path(tmp)/'source', Path(tmp)/'packed'
        src.write_bytes(bytes(range(128)))
        for load, good in [(0x3000, True), (0x3ff0, False), (0xffff, False)]:
            result = subprocess.run([sys.executable, str(ROOT/'greygoo.py'), '-q', '--mem',
                                     '--dest', '0x4000', '--mem-at', str(load), str(src), str(dst)],
                                    capture_output=True)
            check((result.returncode == 0) == good, (load, result.stderr))
            check(dst.exists() == good, load)
            if good:
                dst.unlink()


def main():
    rng = random.Random(130)
    base = bytes(rng.randrange(256) for _ in range(53))
    for speed in range(4):
        long_copy(speed)
        for delta in (False, True):
            run = [library(speed, delta, mode) for mode in ('mem', 'get')]
            for i, n in enumerate((1, 2, 3, 7, 15, 16, 31, 32, 127, 128, 255, 256, 257, 511, 512, 1025)):
                data = (base + bytes((b+5) & 255 for b in base) + base * 3 + bytes(range(256))) * 3
                if i % 3 == 0:
                    data = bytes(rng.randrange(256) for _ in range(n))
                elif i % 3 == 1:
                    data = bytes([i]) * n
                data = data[:n]
                kw = dict(delta=delta, speed=speed, max_length=256, max_offset=128)
                stream = gg.crunch(data, **kw)
                check(len(stream) <= len(gg.crunch(data, passes=6, **kw)), ('size', speed, delta, n))
                check(gg.decode(stream, n, speed) == data, ('python', speed, delta, n))
                for decode in run:
                    decode(data, stream, 65536-n if i % 2 else 0xa0ff)
            print('ok speed', speed, 'delta', delta, 'both input modes, 16 consecutive calls each')
    cli()
    print('ok 256 library calls, 4 long copies, 3 memory placement checks')


if __name__ == '__main__':
    main()
