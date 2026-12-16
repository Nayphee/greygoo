#!/usr/bin/env python3
"""Check both sides of every normalised range/probability split on the 6502."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import gg6502
import ggcoder
import ggsfx


def decisions(speed, delta):
    # An empty output runs the real table builders, then returns.
    work, org, dest = 0xa000, 0xc800, 0x4000
    ini = [128, 255, 0, 1, 0, 0, 0, dest >> 8, 0, work >> 8, 255, (dest >> 8)-1]
    src = ggsfx.decoder_src(2, work, 0x2000, org, ini, dest, speed=speed, delta=delta)
    code, lab = gg6502.assemble(src)
    cpu = gg6502.CPU()
    cpu.load(org, code[2:])
    cpu.call(lab['entry'], limit=500000)
    m = cpu.mem
    m[lab['pp']+1] = work >> 8
    cpu.y = 17
    addr = work + cpu.y
    count = 0
    for rh in range(128, 256):
        for p in range(15, 242):
            if speed < 2:
                split = rh * p
                size = (rh << 8) | 0x7f
            else:
                split = ggcoder.SPLIT[(rh-128)//16][p]
                size = rh
            for bit, code_value in enumerate((split-1, split)):
                m[addr] = p
                m[lab['rh']] = rh
                if speed < 2:
                    m[lab['rm']] = size & 255
                    m[lab['ch']] = code_value >> 8
                    m[lab['cm']] = code_value & 255
                else:
                    m[lab['ch']] = code_value
                cpu.x = 191
                cpu.call(lab['decbit'], limit=500)
                r, c = m[lab['rh']], m[lab['ch']]
                if speed < 2:
                    r = (r << 8) | m[lab['rm']]
                    c = (c << 8) | m[lab['cm']]
                actual = cpu.c, r, c, m[addr], cpu.y
                want = (bit, size-split if bit else split, code_value-bit*split,
                        (ggcoder.UP1 if bit else ggcoder.UP0)[p], 17)
                if actual != want or (speed < 2 and cpu.x != 191):
                    raise AssertionError((speed, delta, rh, p, bit, actual, want))
                count += 1
    print('ok speed', speed, 'delta', delta, count, 'decisions')


if __name__ == '__main__':
    for speed in (map(int, sys.argv[1:]) if sys.argv[1:] else range(4)):
        for delta in (False, True):
            decisions(speed, delta)
