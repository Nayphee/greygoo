#!/usr/bin/env python3
"""
greygoo.py - a cruncher for C64 programs and data: LZ77 with an optimal
parse, coded by an adaptive binary range coder (ggcoder.py). It trades
decrunch time for size: on a stock C64 it unpacks several times slower
than the usual crunchers, on an Ultimate 64 at 48 MHz in a blink.

The format (version 5)
----------------------
The output length is known to the decoder (its stub). The stream is one
range-coded bit sequence. The decoder keeps the output so far, the last
offset (1 at the start) and the kinds of the last two tokens (literal L,
match M, repeat R, near N), which select the token contexts.

  every token:
    isM[hist]           0: a literal, 1: a match
    literal: 8 bits through a bit tree; after a match or repeat, while
             its bits agree with the byte at the last offset back, each
             bit also by that byte's bit
    isRep[hist]         0: a new match, 1: a repeat or a near byte
    new match: length L >= 2 as n = L - 1 by the length code 'len';
               offset o >= 1 by the offset code, class min(e_n, 2)
               (e_n: the length's bit length - 1)
    isNear[hist]        0: a repeat, 1: a near byte
    repeat: length L >= 1 by the length code 'rlen'
    near byte: one byte from o back, o = 1..15 as 4 bits through the
               offset slot tree of class 3; o becomes the last offset
    delta match (only in streams packed with delta=True; the decoder must
               have it): the near byte's value 0, then a length and an
               offset exactly as a new match's, then a delta d = 1..255
               as 8 bits through a bit tree: each byte is the byte o back
               plus d (so a copy that overlaps itself makes a ramp). Its
               kind is the near byte's. A stream without one is a
               version 4 stream

  length code (n >= 1): e = n's bit length - 1 in unary (e ones and a
  zero), each bit adaptive by its place; then the mantissa of n.
  offset code (o >= 1): e = o's bit length - 1 through a 4-bit tree by
  class; then the mantissa of o.
  mantissa: the e bits below the top 1, MSB first, each coded inverted,
  as the decoder builds the value: into its complement m (~1, then
  m = 2m + the coded bit). While m's low byte is $f8 or more (the value
  below 8, the first three bits, and again for a few bits of long values)
  a bit is adaptive by (e, m & 7); otherwise at 1/2.

Everything is written from scratch for greygoo: no code from other
crunchers.

usage: python3 greygoo.py in.bin out.gg   (raw: 2-byte length, stream)
       python3 greygoo.py -d in.gg out.bin

Copyright (c) 2026 Nathan Butcher, driven by Claude Opus 5.5. zlib licence: see LICENSE.
"""
import math, sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ggcoder as G

FORMAT = 5              # the stream format's version (4 with delta matches; a stream without one is 4)
NREP = 1                # repeat offsets kept (the format: 1)
MAXLEN = 65535
KINDS = {'L': 0, 'M': 1, 'R': 2, 'N': 3}
NEAR = 15               # a near byte's offsets: 1..NEAR (4 bits, 0 unused)
NEARCLS = 3             # its slot tree's class
SPEED = 0               # the speed level in use: set by crunch, decode and trace for their call


def mant_adaptive(tag, e):
    """the table coder's mantissas: how many of the e bits are adaptive"""
    return 0 if lean() else min(e, 3)


def lean():
    """speed 3: plain literals are raw bytes; a matched literal's bits after
    a mismatch, every mantissa bit and the lower two bits of an offset's
    slot are bypass bits"""
    return SPEED >= 3


def offclass(L, e):
    """a new match's offset class, by its length L (e: n = L - 1's bit
    length - 1): min(e, 2)"""
    return min(e, 2)


# ------------------------------------------------------------------ the codec
class Codec:
    """one token at a time through a Model: encode when the model's coder is
    an Encoder, decode when it is a Decoder; the state (output, reps,
    history) is kept here, identically for both"""

    def __init__(self, model):
        self.m = model
        self.out = bytearray()
        self.reps = [1, 2, 3][:NREP]
        self.hist = (0, 0)
        self.deltas = 0         # delta matches coded so far

    def _mant(self, tag, e, v=None):
        """the e bits of v below its top 1 (or decoded): see the format"""
        m = self.m
        c_ = 0xfffe
        if SPEED >= 2:
            # the table coder's: the first 3 bits adaptive (none at speed 3),
            # the rest bypass bits, the last 8 of 8 or more as one raw byte
            nad = mant_adaptive(tag, e)
            for k in range(nad):
                c = None if v is None else 1 - ((v >> (e - 1 - k)) & 1)
                c_ = (2 * c_ + m.bit((tag, e, c_ & 7), c)) & 0xffff
            r = e - nad
            for k in range(r - 8 if r >= 8 else r):
                c = None if v is None else 1 - ((v >> (r - 1 - k)) & 1)
                c_ = (2 * c_ + m.direct(c, 1)) & 0xffff
            if r >= 8:
                c_ = (c_ << 8 | m.rawbyte(None if v is None else ~v & 255)) & 0xffff
            return ~c_ & 0xffff
        for k in range(e):
            c = None if v is None else 1 - ((v >> (e - 1 - k)) & 1)
            if (c_ & 255) >= 0xf8 and not (tag == 'om' and lean()):
                c = m.bit((tag, e, c_ & 7), c)
            else:
                c = m.direct(c, 1)
            c_ = (2 * c_ + c) & 0xffff
        return ~c_ & 0xffff

    def _length(self, ctx, n=None):
        m = self.m
        if n is not None:
            e = n.bit_length() - 1
            for i in range(e):
                m.bit((ctx, 'u', i), 1)
            m.bit((ctx, 'u', e), 0)
        else:
            e = 0
            while m.bit((ctx, 'u', e)) == 1:
                e += 1
        self.elen = e
        return self._mant((ctx, 'm'), e, n)

    def _slot(self, cls, v=None):
        """4 bits through the slot tree of a class (speed 3: its lower two
        are bypass bits)"""
        if not lean():
            return self.m.tree(('os', cls), v, 4)
        hi = self.m.tree(('os', cls), None if v is None else v >> 2, 2)
        return hi << 2 | self.m.direct(None if v is None else v & 3, 2)

    def _offset(self, cls, o=None):
        e = self._slot(cls, None if o is None else o.bit_length() - 1)
        return self._mant('om', e, o)

    def _literal(self, c=None):
        m, out = self.m, self.out
        pos = len(out)
        lctx = 0
        node = 1
        matched = self.hist[1] != 0 and pos >= self.reps[0]
        mb = out[pos - self.reps[0]] if matched else 0
        if lean() and not matched:              # (speed 3: a plain literal is a raw byte)
            out.append(m.rawbyte(c))
            self.hist = (self.hist[1], 0)
            return
        for i in range(7, -1, -1):
            b = None if c is None else (c >> i) & 1
            if matched:
                mbit = (mb >> i) & 1
                b = m.bit(('ml', lctx, mbit, node), b)
                matched = b == mbit
            elif lean():
                b = m.direct(b, 1)
            else:
                b = m.bit(('lit', lctx, node), b)
            node = node << 1 | b
        out.append(node & 255)
        self.hist = (self.hist[1], 0)

    def token(self, tok=None):
        """code tok (('L', c), ('M', length, offset), ('R', length, index), ('N', offset),
        ('D', length, offset, delta)),
        or decode one token when tok is None; returns the token"""
        m, out = self.m, self.out
        h = self.hist
        isM = m.bit(('isM', h), None if tok is None else int(tok[0] != 'L'))
        if isM == 0:
            self._literal(None if tok is None else tok[1])
            return ('L', out[-1])
        isRep = m.bit(('isRep', h), None if tok is None else int(tok[0] in 'RND'))
        isNear = 0 if isRep == 0 else m.bit(('isNear', h), None if tok is None else int(tok[0] in 'ND'))
        if isNear:
            o = self._slot(NEARCLS, None if tok is None else (0 if tok[0] == 'D' else tok[1]))
            if o == 0:
                # a delta match: a new match's length and offset, then the delta
                L = self._length('len', None if tok is None else tok[1] - 1) + 1
                o = self._offset(offclass(L, self.elen), None if tok is None else tok[2])
                d = m.tree('dl', None if tok is None else tok[3], 8)
                self.reps = [o] + self.reps[:NREP - 1]
                for _ in range(L):
                    out.append((out[-o] + d) & 255)
                self.hist = (h[1], 3)
                self.deltas += 1
                return ('D', L, o, d)
            self.reps = [o] + self.reps[:NREP - 1]
            out.append(out[-o])
            self.hist = (h[1], 3)
            return ('N', o)
        if isRep == 0:
            L = self._length('len', None if tok is None else tok[1] - 1) + 1
            o = self._offset(offclass(L, self.elen), None if tok is None else tok[2])
            self.reps = [o] + self.reps[:NREP - 1]
            kind = 1
        else:
            if NREP == 1:
                j = 0
            elif tok is None:
                j = 0 if m.bit(('rep0', h)) == 1 else (1 if NREP == 2 or m.bit(('repg', h)) == 1 else 2)
            else:
                j = tok[2]
                m.bit(('rep0', h), int(j == 0))
                if j and NREP > 2:
                    m.bit(('repg', h), int(j == 1))
            L = self._length('rlen', None if tok is None else tok[1])
            o = self.reps[j]
            self.reps = [o] + self.reps[:j] + self.reps[j + 1:]
            kind = 2
        for _ in range(L):
            out.append(out[-o])
        self.hist = (h[1], kind)
        return ('M', L, o) if kind == 1 else ('R', L, j)


class at_speed:
    """with at_speed(n): the coder and model of speed level n"""

    def __init__(self, speed):
        self.speed = speed

    def __enter__(self):
        global SPEED
        self.keep, SPEED = SPEED, self.speed

    def __exit__(self, *a):
        global SPEED
        SPEED = self.keep


def encode(data, tokens, events=None):
    """the stream for tokens; events (a list) gets (position, context, bit)
    for every adaptive decision"""
    enc = G.coders(SPEED)[0]()
    m = G.Model(enc)
    cod = Codec(m)
    if events is not None:
        orig_bit = m.bit
        def recording(ctx, b=None):
            r = orig_bit(ctx, b)
            events.append((len(cod.out), ctx, r))
            return r
        m.bit = recording
    for t in tokens:
        cod.token(t)
    if cod.out != data:
        raise ValueError('the tokens do not rebuild the data')
    return enc.finish()


class Changing(bytearray):
    """an output whose bytes at v0..v1-1 are all changed at the moment its
    b-th byte has been written (volatile = (b, v0, v1))"""

    def __init__(self, volatile):
        bytearray.__init__(self)
        self.volatile = volatile

    def append(self, v):
        bytearray.append(self, v)
        b, v0, v1 = self.volatile
        if len(self) == b:
            for k in range(v0, v1):
                self[k] ^= 0xff


def decode(stream, n, speed=0, volatile=None):
    """the n bytes of stream; with volatile = (b, v0, v1), decoded as
    where something else changes the output's bytes at v0..v1-1 once b
    bytes are out (every one of them is changed, just then): the result
    is the data but for those bytes only if the stream never reads them
    after that"""
    with at_speed(speed):
        dec = G.coders(speed)[1](stream)
        cod = Codec(G.Model(dec))
        if volatile:
            cod.out = Changing(volatile)
        while len(cod.out) < n:
            cod.token()
        return bytes(cod.out[:n])


def has_delta(stream, n, speed=0):
    """whether the stream uses delta matches (and so needs a decoder with them)"""
    with at_speed(speed):
        dec = G.coders(speed)[1](stream)
        cod = Codec(G.Model(dec))
        while len(cod.out) < n:
            cod.token()
        return cod.deltas > 0


def trace(stream, n, speed=0):
    """decode as the 6502 does and measure it for unpacking in place:
    (data, excess, total): each output byte k is written after its token
    is decoded, when the decoder's fetched() stream bytes have been read;
    excess is the largest k - fetched there (the stream must start more than
    that far past the output's start: see ggsfx.py), total the stream
    bytes read in all (the stream is padded with zeros to that)"""
    with at_speed(speed):
        dec = G.coders(speed)[1](stream)
        cod = Codec(G.Model(dec))
        excess = -1 << 30
        while len(cod.out) < n:
            cod.token()
            k = len(cod.out) - 1
            excess = max(excess, k - dec.fetched())
        return bytes(cod.out[:n]), excess, dec.fetched()


# ------------------------------------------------------------------ prices
class Prices:
    """static bit prices from counts of an earlier encode (or neutral
    guesses): price(ctx, b) = -log2 of the smoothed probability; with
    prior (the whole file's counts) and weight a, local counts are mixed
    with it: p = (n0 + a * p_prior) / (n + a)"""

    def __init__(self, counts=None, prior=None, a=0.0):
        self.c = counts or {}
        self.prior = prior
        self.a = a
        self.cache = {}

    def bit(self, ctx, b):
        key = (ctx, b)
        v = self.cache.get(key)
        if v is None:
            if self.prior is None:
                n0, n1 = self.c.get(ctx, (0, 0))
                p = (n0 + 0.4) / (n0 + n1 + 0.8)
            else:
                g0, g1 = self.prior.get(ctx, (0, 0))
                pg = (g0 + 0.4) / (g0 + g1 + 0.8)
                n0, n1 = self.c.get(ctx, (0, 0))
                p = (n0 + self.a * pg) / (n0 + n1 + self.a)
            v = -math.log2(p if b == 0 else 1 - p)
            self.cache[key] = v
        return v

    def mant(self, tag, e, v):
        key = ('Mn', tag, e, v)
        r = self.cache.get(key)
        if r is None:
            r, c_ = 0.0, 0xfffe
            for k in range(e):
                c = 1 - ((v >> (e - 1 - k)) & 1)
                if SPEED >= 2:
                    r += self.bit((tag, e, c_ & 7), c) if k < mant_adaptive(tag, e) else 1
                elif (c_ & 255) >= 0xf8 and not (tag == 'om' and lean()):
                    r += self.bit((tag, e, c_ & 7), c)
                else:
                    r += 1
                c_ = (2 * c_ + c) & 0xffff
            self.cache[key] = r
        return r

    def length(self, ctx, n):
        key = ('L', ctx, n)
        v = self.cache.get(key)
        if v is None:
            e = n.bit_length() - 1
            v = sum(self.bit((ctx, 'u', i), 1) for i in range(e)) + self.bit((ctx, 'u', e), 0)
            v += self.mant((ctx, 'm'), e, n)
            self.cache[key] = v
        return v

    def offset(self, cls, o):
        key = ('O', cls, o)
        v = self.cache.get(key)
        if v is None:
            e = o.bit_length() - 1
            v = 0.0
            node = 1
            for i in range(3, -1, -1):
                b = (e >> i) & 1
                v += self.bit((('os', cls), node), b) if i >= 2 or not lean() else 1
                node = node << 1 | b
            v += self.mant('om', e, o)
            self.cache[key] = v
        return v

    def dtree(self, d):
        key = ('DT', d)
        v = self.cache.get(key)
        if v is None:
            v, node = 0.0, 1
            for i in range(7, -1, -1):
                b = (d >> i) & 1
                v += self.bit(('dl', node), b)
                node = node << 1 | b
            self.cache[key] = v
        return v

    def near(self, o):
        key = ('N', o)
        v = self.cache.get(key)
        if v is None:
            v, node = 0.0, 1
            for i in range(3, -1, -1):
                b = (o >> i) & 1
                v += self.bit((('os', NEARCLS), node), b) if i >= 2 or not lean() else 1
                node = node << 1 | b
            self.cache[key] = v
        return v

    def literal(self, prev, c, mb):
        """mb: the match byte, or None for a plain literal"""
        lctx = 0
        key = ('C', lctx, c, mb)
        v = self.cache.get(key)
        if v is None:
            v, node, matched = 0.0, 1, mb is not None
            for i in range(7, -1, -1):
                b = (c >> i) & 1
                if matched:
                    mbit = (mb >> i) & 1
                    v += self.bit(('ml', lctx, mbit, node), b)
                    matched = b == mbit
                elif lean():
                    v += 1
                else:
                    v += self.bit(('lit', lctx, node), b)
                node = node << 1 | b
            self.cache[key] = v
        return v


# ------------------------------------------------------------------ matches
def find_matches(data, chain_limit=256):
    """for each position, the matches worth having: (length, offset) with
    length rising as offset rises (the nearest offset for each length);
    lengths >= 2"""
    n = len(data)
    head = {}
    prev = [-1] * n
    res = [None] * n
    for i in range(n):
        cands = []
        if i + 1 < n:
            key = data[i] << 8 | data[i + 1]
            j = head.get(key, -1)
            best = 1
            steps = 0
            maxl = min(MAXLEN, n - i)
            while j >= 0 and steps < chain_limit:
                # extend: the first best+1 bytes must agree to beat best
                if data[j + best] == data[i + best] if best < maxl else False:
                    l = 2
                    # fast compare in chunks
                    while l < maxl:
                        k = min(64, maxl - l)
                        if data[j + l:j + l + k] == data[i + l:i + l + k]:
                            l += k
                        else:
                            while data[j + l] == data[i + l]:
                                l += 1
                            break
                    if l > best:
                        best = l
                        cands.append((l, i - j))
                        if l >= maxl:
                            break
                j = prev[j]
                steps += 1
            prev[i] = head.get(key, -1)
            head[key] = i
        res[i] = cands
    return res


def rep_length(data, i, r, maxl):
    if r > i:
        return 0
    l = 0
    while l < maxl:
        k = min(64, maxl - l)
        if data[i + l:i + l + k] == data[i - r + l:i - r + l + k]:
            l += k
        else:
            while data[i + l] == data[i - r + l]:
                l += 1
            break
    return l


def reach(volatile, i, o):
    """the longest token at i with offset o that volatile = (b, v0, v1)
    allows. Once b bytes are out, the bytes at v0..v1-1 may have been
    changed by something else, so nothing may read them from then on:
    not a copy for the byte at b or a later one, nor the byte a literal
    after the token is coded against (the one at the offset from the
    token's end)"""
    b, v0, v1 = volatile
    if max(i, b) - o >= v1:
        return MAXLEN
    return max(b - i, v0 + o - i) - 1


def within(lists, volatile, extra=0):
    """the match lists (their tokens extra bytes longer than their
    lengths) cut to what volatile allows"""
    out = []
    for i, c in enumerate(lists):
        keep, best = [], 1
        for l, o in c:
            l = min(l, reach(volatile, i, o) - extra)
            if l > best:
                keep.append((l, o))
                best = l
        out.append(keep)
    return out


def lengths_to_try(lo, hi):
    """every length up to 32, then a thinning set, and hi itself"""
    L = lo
    while L <= hi:
        yield L
        if L < 32:
            L += 1
        else:
            L += max(1, L >> 3)
    if hi > 32 and (hi - lo) >= 0:
        yield hi


# ------------------------------------------------------------------ the parse
def alternatives(data, matches, max_offset, volatile):
    """Two more offsets per position for the refinement passes. A nearby
    offset in the next slot can have cheaper bits or predict a later repeat.
    Bound the search even on long runs, where every pair is the same."""
    heads, prev = {}, [-1] * len(data)
    result = [[] for _ in data]
    for i, candidates in enumerate(matches):
        if i + 1 == len(data):
            break
        key = data[i] << 8 | data[i + 1]
        j = prev[i] = heads.get(key, -1)
        heads[key] = i
        if not candidates:
            continue
        known = {o for _, o in candidates}
        for _ in range(16):
            if j < 0 or (max_offset is not None and i - j > max_offset):
                break
            off = i - j
            j = prev[j]
            if off in known:
                continue
            limit = min(8, MAXLEN, len(data) - i)
            if volatile:
                limit = min(limit, reach(volatile, i, off))
            length = rep_length(data, i, off, limit)
            if length >= 2:
                result[i].append((length, off))
                if len(result[i]) == 2:
                    break
    return result


def parse(data, prices, K=4, matches=None, shift=30, dmatches=None, volatile=None, extra=None, near_limit=NEAR):
    """the cheapest token sequence under prices (one Prices, or a list of
    them by position >> shift): a forward shortest path whose states
    carry the reps and the last two kinds (the K cheapest distinct states
    a position); volatile: see reach() (matches and dmatches given must
    be within it already)"""
    n = len(data)
    if matches is None:
        matches = find_matches(data)
    plist = prices if isinstance(prices, list) else [prices] * ((n >> shift) + 1)
    P = plist[0]
    # a state: (cost, hist, reps, back) with back = (prev pos, prev state, token)
    states = [dict() for _ in range(n + 1)]     # key (hist, reps) -> [cost, back]

    def relax(j, cost, hist, reps, back):
        d = states[j]
        key = (hist, reps)
        cur = d.get(key)
        if cur is None or cost < cur[0]:
            d[key] = [cost, back]

    # position 0: the first literal (its isM coded as every token's)
    relax(1, P.bit(('isM', (0, 0)), 0) + P.literal(0, data[0], None), (0, 0), (1, 2, 3)[:NREP], None)
    for i in range(1, n):
        d = states[i]
        if not d:
            continue
        P = plist[i >> shift]
        # keep the K cheapest
        items = sorted(d.items(), key=lambda kv: kv[1][0])[:K]
        states[i] = dict(items)
        maxl = min(MAXLEN, n - i)
        prev = data[i - 1]
        starts = {}
        for (hist, reps), (cost, back) in items:
            here = ((hist, reps), i)
            # literal
            mb = data[i - reps[0]] if hist[1] != 0 and i >= reps[0] else None
            c = cost + P.bit(('isM', hist), 0) + P.literal(prev, data[i], mb)
            relax(i + 1, c, (hist[1], 0), reps, (here, ('L', data[i])))
            # repeats
            base = cost + P.bit(('isM', hist), 1) + P.bit(('isRep', hist), 1)
            for j in range(NREP):
                r = reps[j]
                if r > i:
                    continue
                if j and r in reps[:j]:
                    continue
                lr = rep_length(data, i, r, maxl)
                if volatile:
                    lr = min(lr, reach(volatile, i, r))
                if lr <= 0:
                    continue
                if NREP == 1:
                    sel = 0.0
                elif j == 0:
                    sel = P.bit(('rep0', hist), 1)
                else:
                    sel = P.bit(('rep0', hist), 0) + (P.bit(('repg', hist), 1 if j == 1 else 0) if NREP > 2 else 0.0)
                nreps = (r,) + reps[:j] + reps[j + 1:]
                rbase = base + sel + P.bit(('isNear', hist), 0)
                for L in lengths_to_try(1, lr):
                    relax(i + L, rbase + P.length('rlen', L), (hist[1], 2), nreps,
                          (here, ('R', L, j)))
            # near bytes: every offset that is not the last one (each
            # leaves a different last offset)
            for o in range(1, min(near_limit, i) + 1):
                if data[i - o] == data[i] and o != reps[0] and (not volatile or reach(volatile, i, o) >= 1):
                    relax(i + 1, base + P.bit(('isNear', hist), 1) + P.near(o), (hist[1], 3),
                          (o,) + reps[:NREP - 1], (here, ('N', o)))
            # delta matches (dmatches: matches of the byte differences, one
            # byte longer as bytes): the bytes at the offset plus a constant
            if dmatches is not None and dmatches[i]:
                sd = base + P.bit(('isNear', hist), 1) + P.near(0)
                lo_ = 2
                for (lc, off) in dmatches[i]:
                    if off > i:
                        continue
                    d = (data[i] - data[i - off]) & 255
                    if d == 0:
                        continue
                    top = min(lc + 1, maxl)
                    for L in lengths_to_try(lo_, top):
                        relax(i + L, sd + P.length('len', L - 1) + P.offset(offclass(L, (L - 1).bit_length() - 1), off)
                              + P.dtree(d), (hist[1], 3), (off,) + reps[:NREP - 1], (here, ('D', L, off, d)))
                    lo_ = max(lo_, top + 1)
            # A new match replaces the last offset. Only hist[1] survives
            # into the next state. Keep each distinct start in refinement.
            s = cost + P.bit(('isM', hist), 1) + P.bit(('isRep', hist), 0)
            key = hist[1] if extra is not None else 0
            if key not in starts or s < starts[key][0]:
                starts[key] = (s, hist, reps, here)
        lo = 2
        candidates = matches[i] if extra is None else matches[i] + extra[i]
        for index, (lc, off) in enumerate(candidates):
            # Try shorter lengths too at alternate offsets.
            first = lo if index < len(matches[i]) else 2
            for L in lengths_to_try(first, lc):
                cls = offclass(L, (L - 1).bit_length() - 1)
                for s, hist, reps, here in starts.values():
                    nreps = (off,) + reps[:NREP - 1]
                    relax(i + L, s + P.length('len', L - 1) + P.offset(cls, off), (hist[1], 1), nreps,
                          (here, ('M', L, off)))
            lo = lc + 1
    # the cheapest final state
    final = states[n]
    key = min(final, key=lambda k: final[k][0])
    toks = []
    cur = (key, n)
    while True:
        k, pos = cur
        entry = states[pos][k]
        back = entry[1]
        if back is None:
            toks.append(('L', data[0]))
            break
        prevkey, tok = back
        toks.append(tok)
        cur = prevkey
    toks.reverse()
    return toks, final[key][0]


def counts(events):
    c = {}
    for pos, ctx, b in events:
        e = c.get(ctx)
        if e is None:
            c[ctx] = e = [0, 0]
        e[b] += 1
    return c


def local_prices(n, events, shift, window, a):
    """prices by block of 2^shift positions: the counts of the block and
    window blocks either side, over the whole file's as a prior"""
    nb = (n >> shift) + 1
    glob = counts(events)
    blk = [dict() for _ in range(nb)]
    for pos, ctx, b in events:
        d = blk[min(pos >> shift, nb - 1)]
        e = d.get(ctx)
        if e is None:
            d[ctx] = e = [0, 0]
        e[b] += 1
    out = []
    for j in range(nb):
        loc = {}
        for k in range(max(0, j - window), min(nb, j + window + 1)):
            for ctx, (c0, c1) in blk[k].items():
                e = loc.get(ctx)
                if e is None:
                    loc[ctx] = e = [0, 0]
                e[0] += c0
                e[1] += c1
        out.append(Prices(loc, glob, a))
    return out


SHIFT, WINDOW, PRIOR = 11, 1, 16.0


def adaptive_prices(n, events, shift):
    """Replay the previous parse's exact probability updates. Blend the
    mean pre-decision probability in each block with the local estimate
    so that alternative decisions still have reasonable prices."""
    prices = local_prices(n, events, shift, 1, 4.0)
    state = {}
    totals = [{} for _ in prices]
    for pos, ctx, bit in events:
        p = state.get(ctx, 128)
        state[ctx] = (G.UP1 if bit else G.UP0)[p]
        block = totals[pos >> shift]
        total, count = block.get(ctx, (0, 0))
        block[ctx] = total + p, count + 1
    for price, block in zip(prices, totals):
        for ctx, (total, count) in block.items():
            p = (total / (256 * count) + 2 ** -price.bit(ctx, 0)) / 2
            price.cache[ctx, 0] = -math.log2(p)
            price.cache[ctx, 1] = -math.log2(1 - p)
    return prices


def crunch(data, passes=int(os.environ.get('GG_PASSES', '8')), K=int(os.environ.get('GG_K', '8')), verbose=False,
           max_offset=None, max_length=None, delta=False, speed=0, volatile=None):
    """parse and encode, pricing each parse by the statistics of the last
    encode: the first by neutral guesses, the second by the whole file's
    counts, then local counts. Passes 7+ refine the search in 1 KB
    blocks, using replayed probabilities from pass 8 onwards. The
    smallest stream wins; max_offset, max_length: limits on new matches
    (and on repeats' lengths); delta: allow delta matches (the decoder
    must have them: has_delta says whether the stream came to use any);
    speed: the level the stream is for (0 and 1: the same stream; 2: the
    table coder; 3: with offsets' mantissas and plain literals as bypass
    bits); volatile = (b, v0, v1): for data unpacked where something else
    changes the output's bytes at v0..v1-1 once b bytes are out: the
    stream never reads those bytes after that (see reach())"""
    if max_offset is not None and max_offset < 1:
        raise ValueError('max_offset must be positive')
    if max_length is not None and max_length < 2:
        raise ValueError('max_length must be at least 2')
    if not data or passes < 1 or K < 1:
        raise ValueError('need nonempty input and positive passes and K')
    global MAXLEN
    keep = MAXLEN
    if max_length is not None:
        MAXLEN = max(2, min(MAXLEN, max_length))
    try:
        with at_speed(speed):
            return _crunch(data, passes, K, verbose, max_offset, delta, volatile)
    finally:
        MAXLEN = keep


def _crunch(data, passes, K, verbose, max_offset, delta=False, volatile=None):
    matches = find_matches(data)
    if max_offset is not None:
        matches = [[(l, o) for l, o in c if o <= max_offset] for c in matches]
    if volatile:
        matches = within(matches, volatile)
    dmatches = None
    if delta and len(data) > 3:
        # data[i..i+L] = data[i-o..] + d  <=>  the differences match from i for L
        diff = bytes((data[i + 1] - data[i]) & 255 for i in range(len(data) - 1))
        dm = find_matches(diff)
        if max_offset is not None:
            dm = [[(l, o) for l, o in c if o <= max_offset] for c in dm]
        if volatile:
            dm = within(dm, volatile, 1)
        dmatches = dm + [[]] * (len(data) + 1 - len(dm))
    prices, shift = Prices(), 30
    near_limit = NEAR if max_offset is None else min(NEAR, max_offset)
    best = best_events = extra = None
    for p in range(passes):
        if p == 6:
            shift = 10
            prices = local_prices(len(data), best_events, shift, 1, 4.0)
            extra = alternatives(data, matches, max_offset, volatile)
        elif p >= 7:
            prices = adaptive_prices(len(data), events, shift)
        toks, est = parse(data, prices, K, matches, shift, dmatches, volatile, extra, near_limit)
        events = []
        stream = encode(data, toks, events)
        if verbose:
            print('  pass %d: %d tokens, estimate %.0f bytes, coded %d bytes' % (p + 1, len(toks), est / 8, len(stream)))
        if best is None or len(stream) < len(best):
            best, best_events = stream, events
        if p + 1 >= passes or p >= 5:
            continue
        if p == 0:
            prices = Prices(counts(events))
        else:
            prices, shift = local_prices(len(data), events, SHIFT, WINDOW, PRIOR), SHIFT
    return best


def main():
    import argparse
    num = lambda v: int(v[1:], 16) if v.startswith('$') else int(v, 0)
    ap = argparse.ArgumentParser(
        description='greygoo: pack or unpack a raw stream (2-byte length, then the stream, zero padded as far as '
                    'the 6502 decoder reads), or a stream for your own code: --mem (a .prg that loads where it '
                    'unpacks in place) or --level (the same bytes for a loader to feed); see ggasm.py')
    ap.add_argument('-d', action='store_true', help='unpack (a raw stream; with the --speed it was packed for)')
    ap.add_argument('inp', help='the input: raw bytes, or a .prg with --mem/--level (its load address the '
                                'destination unless --dest)')
    ap.add_argument('out')
    ap.add_argument('--passes', type=int, default=None, help='parse passes (default 8; fewer is quicker)')
    ap.add_argument('--mem', action='store_true', help='a .prg: the destination, the end, the stream, loading '
                                                       'where it unpacks in place (or at --mem-at)')
    ap.add_argument('--mem-at', type=num, default=None, help="the .prg's load address instead of in place")
    ap.add_argument('--level', action='store_true', help='the same bytes without a load address')
    ap.add_argument('--dest', type=num, default=None, help='where it unpacks (default: a .prg\'s load address)')
    ap.add_argument('--delta', action='store_true',
                    help='allow delta matches (copies with a constant added: tables, ramps); the decoder '
                         'must have them (ggasm.py --delta) if the stream comes to use any')
    ap.add_argument('--speed', type=int, choices=(0, 1, 2, 3), default=0, metavar='N',
                    help='the speed level the stream is for (as ggsfx.py --speed): 0 and 1 the same stream; '
                         '2 and 3 for the table decoder (ggasm.py --speed 2 or 3, the same level)')
    ap.add_argument('--max-offset', type=num, default=None, help='the longest match offset')
    ap.add_argument('--max-length', type=num, default=None, help='the longest match')
    ap.add_argument('-q', action='store_true', help='quiet')
    a = ap.parse_args()
    if a.passes is not None and a.passes < 1:
        ap.error('--passes must be positive')
    if a.max_offset is not None and a.max_offset < 1:
        ap.error('--max-offset must be positive')
    if a.max_length is not None and a.max_length < 2:
        ap.error('--max-length must be at least 2')
    if a.d:
        raw = open(a.inp, 'rb').read()
        n = raw[0] | raw[1] << 8
        open(a.out, 'wb').write(decode(raw[2:], n, a.speed))
        return
    data = open(a.inp, 'rb').read()
    dest = a.dest
    if (a.mem or a.level) and dest is None:
        if len(data) < 3:
            sys.exit('greygoo: give --dest for raw input')
        dest, data = data[0] | data[1] << 8, data[2:]
    if not 1 <= len(data) <= 65535:
        sys.exit('greygoo: the input must be 1 to 65535 bytes')
    kw = {} if a.passes is None else {'passes': a.passes}
    stream = crunch(data, verbose=not a.q, max_offset=a.max_offset, max_length=a.max_length, delta=a.delta, speed=a.speed, **kw)
    if a.delta and not a.q:
        print('delta matches: %s' % ('used: unpack with a decoder that has them (ggasm.py --delta)'
                                     if has_delta(stream, len(data), a.speed) else 'none used: any decoder unpacks it'))
    back, excess, total = trace(stream, len(data), a.speed)
    if back != data:
        sys.exit('greygoo: round trip failed')
    padded = stream + bytes(max(0, total - len(stream)))
    if a.mem or a.level:
        end = dest + len(data)
        if dest < 0 or end > 0x10000:
            sys.exit('greygoo: the destination runs past $ffff')
        body = bytes((dest & 255, dest >> 8, end & 255, (end >> 8) & 255)) + padded
        place = dest + excess + 3 - 6           # (the stream from its third byte at dest + excess + 3)
        load = a.mem_at if a.mem_at is not None else place
        if a.mem:
            if load < 0 or load + len(body) > 0x10000:
                sys.exit('greygoo: the packed file does not fit at this address, use --mem-at or --level')
            if load < place and load + len(body) > dest:
                sys.exit('greygoo: the output could overwrite unread input, use another --mem-at or --level')
            open(a.out, 'wb').write(bytes((load & 255, load >> 8)) + body)
        else:
            open(a.out, 'wb').write(body)
        if not a.q:
            print('%s: %d -> %d bytes at $%04x-$%04x%s' % (
                a.inp, len(data), len(body), dest, end - 1,
                '; loads at $%04x%s' % (load, ' (in place)' if load == place else '') if a.mem else
                ' (for a loader: --level)'))
        return
    open(a.out, 'wb').write(bytes((len(data) & 255, len(data) >> 8)) + padded)
    if not a.q:
        print('%s: %d -> %d bytes (+2 for the length); to unpack in place, the stream from its '
              'third byte must start %d bytes or more past the output\'s start' % (
                  a.inp, len(data), len(padded), excess + 3))


if __name__ == '__main__':
    main()
