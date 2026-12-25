#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""pemu golden model: assembler + cycle-level ISS. Single source of truth for docs/isa.md.

Usage:  python3 tools/pemu.py            # run self-check
        python3 tools/pemu.py prog.pasm  # assemble, print hex words
"""
import itertools
import re
import sys
from collections import Counter

NPINS, IMEM, PAGE, M32 = 24, 64, 32, 0xFFFFFFFF  # jmp reaches its 32-word page

JMP_COND = ["", "!x", "x--", "!y", "y--", "x!=y", "pin", "tmo"]
WAIT_SRC = ["pin", "gpio", "irq", "fab"]
IN_SRC = ["pins", "x", "y", "null", "fab", "crc", "isr", "osr"]
OUT_DST = ["pins", "x", "y", "null", "pindirs", "pc", "isr"]
MOV_DST = ["pins", "x", "y", "t", "crc", "pc", "isr", "osr"]
MOV_SRC = ["pins", "x", "y", "null", "crc", "status", "isr", "osr"]
SET_DST = ["pins", "x", "y", "pindirs"]


def mask(n):
    return (1 << n) - 1 if n < 32 else M32


def bitrev(v, n=32):
    return int(f"{v:0{n}b}"[::-1], 2)


# ---------------------------------------------------------------- assembler

def assemble(src, defines=None):
    """Return (words, meta). meta: side_set, wrap_bottom, wrap_top."""
    lines, labels, meta = [], {}, {"side_set": 0, "wrap_bottom": 0, "wrap_top": None}
    defs = {}
    for raw in src.splitlines():
        line = re.split(r";|//", raw)[0].strip().lower()
        if not line:
            continue
        if line.startswith(".define"):  # .define NAME value  (overridable by `defines`)
            _, k, v = line.split()
            defs.setdefault(k, v)
            continue
        for k, v in {**defs, **{k.lower(): str(v) for k, v in (defines or {}).items()}}.items():
            line = re.sub(rf"\b{k}\b", v, line)
        if line.startswith(".side_set"):
            meta["side_set"] = int(line.split()[1])
        elif line == ".wrap_target":
            meta["wrap_bottom"] = len(lines)
        elif line == ".wrap":
            meta["wrap_top"] = len(lines) - 1
        elif line.endswith(":"):
            labels[line[:-1]] = len(lines)
        else:
            lines.append(line)
    if meta["wrap_top"] is None:
        meta["wrap_top"] = len(lines) - 1
    assert len(lines) <= IMEM, f"program has {len(lines)} > {IMEM} instructions"
    return [_encode(l, labels, meta["side_set"], i) for i, l in enumerate(lines)], meta


def _num(tok, labels):
    return labels[tok] if tok in labels else int(tok, 0)


def _encode(line, labels, nside, here=0):
    delay, side = 0, 0
    if m := re.search(r"\[(\w+)\]", line):
        delay = int(m.group(1), 0)
        line = line[: m.start()] + line[m.end():]
    if m := re.search(r"\bside\s+(\w+)", line):
        side = int(m.group(1), 0)
        line = line[: m.start()] + line[m.end():]
    assert delay < (1 << (5 - nside)), f"delay too big: {line}"
    assert side < (1 << nside) or nside == 0, f"side too big: {line}"
    op, _, rest = line.strip().partition(" ")
    a = [t.strip() for t in rest.replace(",", " ").split()]

    if op == "jmp":
        cond, tgt = a[0] if len(a) == 2 else "", _num(a[-1], labels)
        assert tgt // PAGE == here // PAGE, f"jmp crosses a {PAGE}-word page (use mov pc): {line}"
        code, arg = 0, JMP_COND.index(cond) << 5 | tgt % PAGE
    elif op == "wait":  # wait pol src idx
        code, arg = 1, int(a[0]) << 7 | WAIT_SRC.index(a[1]) << 5 | int(a[2], 0)
    elif op == "in":
        code, arg = 2, IN_SRC.index(a[0]) << 5 | (int(a[1], 0) & 31)
    elif op == "out":
        code, arg = 3, OUT_DST.index(a[0]) << 5 | (int(a[1], 0) & 31)
    elif op in ("push", "pull"):
        cond = ("iffull" if op == "push" else "ifempty") in a
        code, arg = 4, (op == "pull") << 7 | cond << 6 | ("noblock" not in a) << 5
    elif op == "mov":
        s, mop = a[1], 0
        if s[0] in "~!":
            s, mop = s[1:], 1
        elif s.startswith("::"):
            s, mop = s[2:], 2
        code, arg = 5, MOV_DST.index(a[0]) << 5 | mop << 3 | MOV_SRC.index(s)
    elif op == "irq":  # irq [set|wait|clear] n
        kind = a[0] if len(a) == 2 else "set"
        code, arg = 6, (kind == "clear") << 6 | (kind == "wait") << 5 | int(a[-1], 0)
    elif op == "set":
        code, arg = 7, SET_DST.index(a[0]) << 5 | int(a[1], 0)
    elif op == "nop":
        code, arg = 5, MOV_DST.index("y") << 5 | MOV_SRC.index("y")
    else:
        raise ValueError(f"unknown op: {line}")
    dside = (side << (5 - nside) | delay) if nside else delay
    return code << 13 | dside << 8 | arg


# ---------------------------------------------------------------- host register map
# Shared by the cocotb tests and the board host code. See docs/isa.md "Host interface".

REG_CTRL, REG_STATUS, REG_IRQ, REG_PAD_OUT, REG_PAD_OE, REG_PAD_IN, REG_ID = 0, 1, 2, 3, 4, 5, 7
REG_FAB, REG_FAB_CELL = 6, 0x30        # cell outputs; cell c config at 0x30 + 2*c (+1 = LUT)
REG_TXF, REG_RXF = 0x08, 0x0C          # + sm
REG_SM, REG_SM_IMEM = 0x10, 6          # SM config at 0x10 + 8*sm + k (k = 0..5), IMEM at k = 6
ID = 0x50454D55
CRC_TAP = {"off": 0, "out": 1, "in": 2}
STUFF = {"off": 0, "ones": 1, "any": 2}


def pack_cfg(meta, **cfg):
    """SM config -> the six 32-bit config words (k = 0..5). Same defaults as the ISS."""
    c = dict(clkdiv=1, out_base=0, out_count=1, set_base=0, set_count=1, side_base=0,
             side_pindirs=False, in_base=0, jmp_pin=0, in_shift_right=True,
             out_shift_right=True, autopush=False, autopull=False, push_thresh=32,
             pull_thresh=32, crc_width=1, crc_poly=0, crc_init=0, crc_reflect=False,
             crc_tap="off", stuff_mode="off", stuff_n=0, stuff_pad=0)
    c.update(meta, **cfg)
    tap = CRC_TAP.get(c["crc_tap"], c["crc_tap"])
    stuff = STUFF.get(c["stuff_mode"], c["stuff_mode"])
    return [
        c["clkdiv"],
        c["out_base"] | c["out_count"] << 5 | c["set_base"] << 10 | c["set_count"] << 15
        | c["side_base"] << 18 | c["side_set"] << 23 | int(c["side_pindirs"]) << 25 | c["in_base"] << 26,
        c["jmp_pin"] | c["wrap_bottom"] << 5 | c["wrap_top"] << 11 | int(c["in_shift_right"]) << 17
        | int(c["out_shift_right"]) << 18 | int(c["autopush"]) << 19 | int(c["autopull"]) << 20
        | (c["push_thresh"] & 63) << 21,
        c["crc_width"] | int(c["crc_reflect"]) << 6 | tap << 7 | stuff << 9 | c["stuff_n"] << 11
        | (c["pull_thresh"] & 63) << 15 | c["stuff_pad"] << 21,
        c["crc_poly"],
        c["crc_init"],
    ]


def sm_writes(sm, src, defines=None, **cfg):
    """Host register writes [(addr, data)] that load a program and config into SM `sm` (stopped)."""
    words, meta = assemble(src, defines)
    return [(REG_SM + 8 * sm + REG_SM_IMEM, a << 16 | w) for a, w in enumerate(words)] \
        + [(REG_SM + 8 * sm + k, v) for k, v in enumerate(pack_cfg(meta, **cfg))]


def fabric_writes(src):
    """Host register writes that load a fabric (LUT word before the routing word)."""
    return [w for cell, w0, lut in fabric(src)
            for w in ((REG_FAB_CELL + 2 * cell + 1, lut), (REG_FAB_CELL + 2 * cell, w0))]


USB_PID = dict(OUT=0xE1, IN=0x69, SETUP=0x2D, DATA0=0xC3, DATA1=0x4B, ACK=0xD2, NAK=0x5A)
USB_DEVICE_TX = dict(TSRC="irq", TIDX=0, PULLMODE="noblock", TURN=28)  # usb_ls_tx.pasm defines
USB_DEVICE_RX = dict(SKIP=22)                                          # usb_ls_rx.pasm defines


def usb_token(addr, endp):
    """The 16 bits after a token's PID, LSB first: address, endpoint, CRC5 (sent MSb first)."""
    v, r = addr | endp << 7, 0x1F
    for i in range(11):
        r = (r << 1) & 0x1F ^ (0x05 if (r >> 4) ^ (v >> i & 1) else 0)
    return v | bitrev(~r & 0x1F, 5) << 11


def usb_in_token(addr, endp):
    """What usb_ls_rx.pasm holds after an IN token to (addr, endp): push it to that SM's TX FIFO."""
    return (USB_PID["IN"] | usb_token(addr, endp) << 8) << 8


CAN_TX = dict(set_count=1, in_base=20, jmp_pin=20, in_shift_right=False, out_shift_right=False,
              autopull=True, stuff_mode="any", stuff_n=5, stuff_pad=7, crc_width=15,
              crc_poly=0x4599, crc_init=0, crc_tap="out")  # can_tx.pasm; add out_base/set_base, clkdiv


def can_frame(ident, data=b"", rtr=False):
    """TX FIFO words for can_tx.pasm: a CAN 2.0A data (or remote) frame, bits after SOF."""
    assert ident < 1 << 11 and len(data) <= 8
    v, n = ident << 7 | int(rtr) << 6 | len(data), 18  # ID, RTR, IDE = 0, r0 = 0, DLC
    for b in data:
        v, n = v << 8 | b, n + 8
    v <<= -n % 32
    return [n - 1] + [v >> (32 * k) & 0xFFFFFFFF for k in reversed(range((n + 31) // 32))]


CAN_RX = dict(in_shift_right=False, out_shift_right=True, autopush=True, stuff_mode="any",
              stuff_n=5, crc_width=15, crc_poly=0x4599, crc_init=0, crc_tap="in")  # can_rx.pasm


def can_parse(words):
    """can_rx.pasm's RX words for one frame -> (id, rtr, data, crc_ok); None if words are missing."""
    head = words[0] & 0x3FFFF
    dlc, n = head & 15, 8 * (head & 15) + 15
    if len(words) < 1 + (n + 31) // 32:
        return None
    full, part = words[1:1 + n // 32], words[1 + n // 32]
    bits = "".join(f"{w:032b}" for w in full) + f"{part:032b}"[32 - n % 32:]
    data = bytes(int(bits[8 * k:8 * k + 8], 2) for k in range(dlc))
    r = 0  # CRC15 over SOF (0), header and data, then the received CRC: 0 if right
    for b in f"0{head:018b}" + bits:
        r = (r << 1 ^ (0x4599 if (r >> 14) ^ int(b) else 0)) & 0x7FFF
    return head >> 7, head >> 6 & 1, data, r == 0


ETH_TX = dict(out_base=20, side_base=21, set_base=22, in_shift_right=False, out_shift_right=True, crc_width=32,
              crc_poly=0xEDB88320, crc_init=0xFFFFFFFF, crc_reflect=True, crc_tap="out")  # eth_tx.pasm


def eth_frame(dst, src, ethertype, data=b""):
    """TX FIFO words for eth_tx.pasm: the first 16 bytes of an Ethernet frame (the rest is zeros)."""
    b = bytes(dst) + bytes(src) + ethertype.to_bytes(2, "big") + bytes(data)
    assert len(b) <= 16, "eth_tx.pasm takes 16 bytes from the host"
    b = b.ljust(16, b"\0")
    return [int.from_bytes(b[k:k + 4], "little") for k in range(0, 16, 4)]


# eth4_*.pasm: the four SMs share one frame. GPIO 20 data, 21 GO, 22 driver on, 23 hold.
ETH4_HEAD = dict(out_base=20, set_base=21, set_count=3, in_shift_right=False, autopull=True)
ETH4_PART = dict(out_base=20, in_shift_right=False, autopull=True)
ETH4_TAIL = dict(out_base=20, in_base=20, set_base=22, set_count=2, in_shift_right=False,
                 autopull=True, crc_width=32, crc_poly=0xEDB88320, crc_init=0xFFFFFFFF,
                 crc_reflect=True, crc_tap="in")


def eth_frame64(dst, src, ethertype, data=b""):
    """{SM: TX FIFO words} for eth4_*.pasm: a 64-byte frame from 60 host bytes, zero padded."""
    b = bytes(dst) + bytes(src) + ethertype.to_bytes(2, "big") + bytes(data)
    assert len(b) <= 60, "a 64-byte frame holds 60 bytes before the FCS"
    w = [int.from_bytes(b.ljust(60, b"\0")[k:k + 4], "little") for k in range(0, 60, 4)]
    return {0: w[:4], 1: w[4:9], 2: w[9:14], 3: w[14:]}


# ---------------------------------------------------------------- pin fabric

NCELLS = 16
ROUTES = {None: 0, "out": 1, "oe": 2, "int": 3}
# LUT pins 0-1 choose from FAB_A, pins 2-3 from FAB_B. gpioN = what the SMs/host drive,
# inN = pad inputs, cN = cell outputs.
FAB_A = [f"gpio{i}" for i in (*range(15), *range(20, 24))] + [f"c{i}" for i in range(9)] \
    + [f"strobe{i}" for i in range(4)]
FAB_B = [f"c{i}" for i in range(16)] + [f"in{i}" for i in (*range(8), *range(15, 20))] \
    + [f"gpio{i}" for i in range(20, 23)]


def _pins(sigs, expr):
    """Place up to 4 signals on LUT pins; unused pins select source 0 and are don't-care."""
    for p in itertools.permutations(list(sigs) + [None] * (4 - len(sigs))):
        if all(s is None or s in t for s, t in zip(p, (FAB_A, FAB_A, FAB_B, FAB_B))):
            return p
    raise AssertionError(f"signals cannot share one cell: {expr}  (2 from gpio0-14/20-23/c0-8/strobe*, "
                         "2 from c0-15/in*/gpio20-22); split it or place cells with @")


def fabric(src, defines=None):
    """Compile fabric source to [(cell, word0, word1)]. One line per cell:
         name [@cell] [> out|oe|int] = expression      ; at most 4 distinct signals
    Operators ~ & ^ | ( ); signals gpioN (driven by SMs), inN (pads), strobeN (SM N did in/out pins), cell names, 0, 1.
    The expression is the cell's value one clock later. `name` in its own expression = hold."""
    cells, used = [], {}
    defs = dict(defines or {})
    for raw in src.splitlines():
        line = raw.split(";")[0].strip()
        if not line:
            continue
        if line.startswith(".define"):
            _, k, v = line.split()
            defs.setdefault(k, v)
            continue
        m = re.fullmatch(r"(\w+)\s*(?:@(\d+))?\s*(?:>\s*(out|oe|int))?\s*=\s*(.+)", line)
        assert m, f"fabric syntax: {line}"
        name, at, route, expr = m.groups()
        assert re.fullmatch(r"[\w\s~&^|()]+", expr), f"fabric expression: {expr}"
        assert name not in used and name not in FAB_A + FAB_B, f"name already taken: {name}"
        assert at or not route, f"a routed cell needs a fixed place (@cell): {line}"
        assert not (route == "out" and int(at) == 15), "GPIO 15 is input only"
        used[name] = None if at is None else int(at)
        cells.append((name, route, expr))
    fixed = [c for c in used.values() if c is not None]
    assert len(set(fixed)) == len(fixed) and all(c < NCELLS for c in fixed), "bad or duplicate @cell"
    free = [c for c in range(NCELLS) if c not in fixed]
    assert len(cells) <= NCELLS, f"{len(cells)} cells > {NCELLS}"
    for k, c in used.items():
        if c is None:
            used[k] = free.pop(0)
    out = []
    for name, route, expr in cells:
        for k, v in defs.items():
            expr = re.sub(rf"\b{k}\b", str(v), expr)
        for k, c in used.items():
            expr = re.sub(rf"\b{k}\b", f"c{c}", expr)
        sigs = sorted(set(re.findall(r"[A-Za-z_]\w*", expr)))
        assert all(s in FAB_A + FAB_B for s in sigs), f"unknown signal in: {expr}"
        assert len(sigs) <= 4, f"more than 4 signals in: {expr}"
        pins = _pins(sigs, expr)
        lut = 0
        for i in range(16):
            env = {s: i >> k & 1 for k, s in enumerate(pins) if s}
            lut |= (eval(expr, {"__builtins__": {}}, env) & 1) << i
        sels = [t.index(s) if s else 0 for s, t in zip(pins, (FAB_A, FAB_A, FAB_B, FAB_B))]
        out.append((used[name], ROUTES[route] << 20 | sum(s << 5 * k for k, s in enumerate(sels)), lut))
    return out


class Fabric:
    """Golden model of src/pemu_fab.v."""

    def __init__(self, cells=()):
        self.q, self.cfg = 0, [(0, 0)] * NCELLS
        for c, w0, w1 in cells:
            self.cfg[c] = (w0, w1)

    def step(self, pad_out, pad_in, strobe=0):
        a = pad_out & 0x7FFF | (pad_out >> 20 & 15) << 15 | (self.q & 0x1FF) << 19 | strobe << 28
        b = self.q | pad_in << 16 | (pad_out >> 20 & 7) << 29
        q = 0
        for c, (w0, lut) in enumerate(self.cfg):
            idx = sum(((a if k < 2 else b) >> (w0 >> 5 * k & 31) & 1) << k for k in range(4))
            q |= (lut >> idx & 1) << c
        self.q = q

    def pads(self, pad_out, pad_oe):
        """(gpio_out, gpio_oe) after the routed cells; several cells on one target are ORed."""
        o, e = {}, {}
        for c, (w0, _) in enumerate(self.cfg):
            r, v = w0 >> 20, self.q >> c & 1
            if r == 1 and c != 15:
                o[c] = v
            elif r == 2:
                e[c % 8] = e.get(c % 8, 0) | v
            elif r == 3:
                o[20 + c % 4] = o.get(20 + c % 4, 0) | v
        for p, v in o.items():
            pad_out = pad_out & ~(1 << p) | v << p
        for p, v in e.items():
            pad_oe = pad_oe & ~(1 << p) | v << p
        return pad_out, pad_oe


# ---------------------------------------------------------------- ISS

class SM:
    def __init__(self, chip, words, meta, **cfg):
        self.chip, self.imem = chip, list(words) + [0] * (IMEM - len(words))
        c = dict(clkdiv=1, out_base=0, out_count=1, set_base=0, set_count=1,
                 side_base=0, side_pindirs=False, in_base=0, jmp_pin=0, in_shift_right=True,
                 out_shift_right=True, autopush=False, autopull=False,
                 push_thresh=32, pull_thresh=32, crc_width=0, crc_poly=0,
                 crc_init=0, crc_reflect=False, crc_tap="off",
                 stuff_mode="off", stuff_n=0, stuff_pad=0)
        c.update(meta, **cfg)
        self.c = c
        self.pc = self.x = self.y = self.isr = self.isr_cnt = self.t = 0
        self.osr, self.osr_cnt = 0, 32  # empty: autopull refills on first out
        self.delay, self.div = 0, 0
        self.txf, self.rxf = [], []
        self.waiting = self.t_active = self.tmo = False
        self.crc = c["crc_init"]
        self.run_bit, self.run_len = 0, 0
        self.stb = self.strobe = False  # in/out pins executed; to the fabric, aligned with the pads
        self.pend = []       # pin writes issued this cycle, on the pads one cycle later
        self.ev = Counter()  # coverage events, for tests

    # --- helpers
    def _pins_write(self, base, n, val, oe=False):
        self.pend.append((base, n, val, oe))

    def commit_pins(self):
        self.strobe, self.stb = self.stb, False
        for base, n, val, oe in self.pend:
            self._pins_commit(base, n, val, oe)
        self.pend = []

    def _pins_commit(self, base, n, val, oe):
        for i in range(n):
            p, b = (base + i) % NPINS, val >> i & 1
            if oe:
                self.chip.oe = self.chip.oe & ~(1 << p) | b << p
            else:
                self.chip.out = self.chip.out & ~(1 << p) | b << p

    def _pins_read(self, base, n):
        v, base = self.chip.snap, base % NPINS
        v = (v >> base | v << (NPINS - base)) & mask(NPINS)
        return v & mask(n)

    def _crc_bit(self, b):
        w, p = self.c["crc_width"], self.c["crc_poly"]
        if self.c["crc_reflect"]:
            fb = (self.crc ^ b) & 1
            self.crc >>= 1
            if fb:
                self.crc ^= p  # reflected mode: host supplies the poly bit-reversed
        else:
            fb = (self.crc >> (w - 1) ^ b) & 1
            self.crc = self.crc << 1 & mask(w)
            if fb:
                self.crc ^= p

    def _stuff_due(self):
        m = self.c["stuff_mode"]
        return m != "off" and self.run_len >= self.c["stuff_n"] and (m == "any" or self.run_bit == 1)

    def _run_track(self, b):
        self.run_len = min(15, self.run_len + 1) if b == self.run_bit else 1
        self.run_bit = b

    def _advance(self):
        self.pc = self.c["wrap_bottom"] if self.pc == self.c["wrap_top"] else (self.pc + 1) % IMEM

    def _shift_in(self, data, n):
        data &= mask(n)
        if self.c["in_shift_right"]:
            self.isr = data if n == 32 else (self.isr >> n | data << (32 - n)) & M32
        else:
            self.isr = data if n == 32 else (self.isr << n | data) & M32
        self.isr_cnt = min(32, self.isr_cnt + n)

    def _shift_out(self, n):
        if self.c["out_shift_right"]:
            data = self.osr & mask(n)
            self.osr = 0 if n == 32 else self.osr >> n
        else:
            data = self.osr >> (32 - n) & mask(n)
            self.osr = 0 if n == 32 else self.osr << n & M32
        self.osr_cnt = min(32, self.osr_cnt + n)
        return data

    def _read_src(self, s):
        return {"pins": lambda: self._pins_read(self.c["in_base"], 32), "x": lambda: self.x,
                "y": lambda: self.y, "null": lambda: 0, "fab": lambda: self.chip.fab_snap, "crc": lambda: self.crc,
                "status": lambda: self.isr_cnt << 8 | len(self.rxf) << 4 | len(self.txf) << 1 | self._stuff_due(),
                "isr": lambda: self.isr, "osr": lambda: self.osr}[s]()

    # --- one system clock
    def tick(self):
        self.div += 1
        if self.div < self.c["clkdiv"]:
            return
        self.div = 0
        if self.delay:
            self.delay -= 1
            return
        w = self.imem[self.pc]
        op, ds, arg = w >> 13, w >> 8 & 31, w & 0xFF
        ns = self.c["side_set"]
        delay = ds & mask(5 - ns) if ns else ds
        if ns:
            self._pins_write(self.c["side_base"], ns, ds >> (5 - ns), oe=self.c["side_pindirs"])
        done = getattr(self, f"_op{op}")(arg)
        self.ev[f"op{op}_{'stall' if done is False else 'exec'}"] += 1  # False = stall, None = advance, int = jump target
        if done is False:
            return
        if done is True:  # re-execute same instruction (stuff bit) after delay
            self.delay = delay + self.c["stuff_pad"] & 31
            return
        if done is None:
            self._advance()
        else:
            self.pc = done
        self.delay = delay

    def _op0(self, a):  # jmp
        cond, addr = JMP_COND[a >> 5], self.pc & ~(PAGE - 1) | a & 31
        take = {"": True, "!x": self.x == 0, "!y": self.y == 0, "x!=y": self.x != self.y,
                "x--": self.x != 0, "y--": self.y != 0, "tmo": self.tmo,
                "pin": self._pins_read(self.c["jmp_pin"], 1) == 1}[cond]
        if cond == "x--":
            self.x = (self.x - 1) & M32
        if cond == "y--":
            self.y = (self.y - 1) & M32
        if cond == "tmo":
            self.tmo = False
        return addr if take else None

    def _op1(self, a):  # wait
        pol, src, idx = a >> 7, WAIT_SRC[a >> 5 & 3], a & 31
        if not self.waiting:
            self.waiting, self.t_active = True, self.t != 0
        if src == "pin":
            met = self._pins_read(self.c["in_base"] + idx, 1) == pol
        elif src == "gpio":
            met = self.chip.snap >> idx & 1 == pol
        elif src == "irq":
            met = self.chip.irq_snap >> (idx & 7) & 1 == pol
            if met and pol:
                self.chip.irq_clr |= 1 << (idx & 7)
        else:
            met = self.chip.fab_snap >> (idx & 15) & 1 == pol
        if not met and self.t_active:
            self.t -= 1
            if self.t == 0:
                met, self.tmo = True, True
                self.ev["wait_timeout"] += 1
        if met:
            self.waiting = False
            return None
        return False

    def _op2(self, a):  # in
        src, n = IN_SRC[a >> 5], (a & 31) or 32
        autopush = self.c["autopush"] and self.isr_cnt + n >= self.c["push_thresh"]
        if autopush and len(self.rxf) >= 4:
            return False  # PIO semantics: stall rather than lose data
        data = self._read_src(src)
        self.stb |= src == "pins"
        if src == "pins" and n == 1:
            if self._stuff_due():  # destuff: drop this bit
                self._run_track(data & 1)
                self.ev["destuff"] += 1
                return None
            self._run_track(data & 1)
            if self.c["crc_tap"] == "in":
                self._crc_bit(data & 1)
                self.ev["crc_in"] += 1
        self._shift_in(data, n)
        if autopush:
            self.ev["autopush"] += 1
            self.rxf.append(self.isr)
            self.isr = self.isr_cnt = 0
        return None

    def _op3(self, a):  # out
        dst, n = OUT_DST[a >> 5], (a & 31) or 32
        if dst == "pins" and n == 1 and self._stuff_due():
            b = 1 - self.run_bit
            self.stb = True
            self._pins_write(self.c["out_base"], 1, b)
            self._run_track(b)
            self.ev["stuff"] += 1
            return True
        if self.c["autopull"] and self.osr_cnt >= self.c["pull_thresh"]:
            if not self.txf:
                return False
            self.osr, self.osr_cnt = self.txf.pop(0), 0
            self.ev["autopull"] += 1
        data = self._shift_out(n)
        if dst == "pins":
            self.stb = True
            self._pins_write(self.c["out_base"], min(n, self.c["out_count"]), data)
            if n == 1:
                self._run_track(data)
                if self.c["crc_tap"] == "out":
                    self._crc_bit(data)
                    self.ev["crc_out"] += 1
        elif dst == "pindirs":
            self._pins_write(self.c["out_base"], min(n, self.c["out_count"]), data, oe=True)
        elif dst in ("x", "y"):
            setattr(self, dst, data)
        elif dst == "isr":
            self.isr, self.isr_cnt = data, n
        elif dst == "pc":
            return data % IMEM
        return None

    def _op4(self, a):  # push / pull
        pull, cond, block = a >> 7 & 1, a >> 6 & 1, a >> 5 & 1
        if pull:
            if cond and self.osr_cnt < self.c["pull_thresh"]:
                return None
            if self.txf:
                self.osr = self.txf.pop(0)
            elif block:
                return False
            else:
                self.osr = self.x
            self.osr_cnt = 0
        else:
            if cond and self.isr_cnt < self.c["push_thresh"]:
                return None
            if len(self.rxf) >= 4:
                if block:
                    return False
            else:
                self.rxf.append(self.isr)
            self.isr = self.isr_cnt = 0
        return None

    def _op5(self, a):  # mov
        dst, mop, src = MOV_DST[a >> 5], a >> 3 & 3, MOV_SRC[a & 7]
        v = self._read_src(src)
        v = (~v & M32) if mop == 1 else bitrev(v) if mop == 2 else v
        if dst == "pins":
            self._pins_write(self.c["out_base"], self.c["out_count"], v)
        elif dst in ("x", "y"):
            setattr(self, dst, v)
        elif dst == "t":
            self.t = v & 0xFFFF
        elif dst == "pc":
            return v % IMEM
        elif dst == "isr":
            self.isr, self.isr_cnt = v, 0
        elif dst == "osr":
            self.osr, self.osr_cnt = v, 0
        elif dst == "crc":
            self.crc = v & mask(self.c["crc_width"])
        return None

    def _op6(self, a):  # irq
        clear, wait, idx = a >> 6 & 1, a >> 5 & 1, a & 7
        if clear:
            self.chip.irq_clr |= 1 << idx
            return None
        if not self.waiting:
            self.chip.irq_set |= 1 << idx
            if wait:
                self.waiting = True
                return False
            return None
        if self.chip.irq_snap >> idx & 1:
            return False
        self.waiting = False
        return None

    def _op7(self, a):  # set
        dst, v = SET_DST[a >> 5], a & 31
        if dst == "pins":
            self._pins_write(self.c["set_base"], self.c["set_count"], v)
        elif dst == "pindirs":
            self._pins_write(self.c["set_base"], self.c["set_count"], v, oe=True)
        else:
            setattr(self, dst, v)
        return None


class Chip:
    def __init__(self):
        self.out = self.oe = self.irq = self.ext = self.fab = 0
        self.snap = self.irq_snap = self.irq_set = self.irq_clr = 0
        self.sms = []

    def read(self):
        """Pad values as SMs see them: driven pins read back, others from outside."""
        return (self.out & self.oe | self.ext & ~self.oe) & mask(NPINS)

    def load(self, src, defines=None, **cfg):
        words, meta = assemble(src, defines)
        sm = SM(self, words, meta, **cfg)
        self.sms.append(sm)
        return sm

    def step(self, n=1):
        for _ in range(n):
            # SMs see pins/IRQs as registered at the start of the cycle (like RTL flops).
            # Pin writes: later SMs win. IRQ: clear then set, so set wins.
            self.snap, self.irq_snap, self.irq_set, self.irq_clr = self.read(), self.irq, 0, 0
            self.fab_snap = self.fab
            for sm in self.sms:
                sm.commit_pins()  # last cycle's writes
                sm.tick()
            self.irq = self.irq & ~self.irq_clr | self.irq_set


# ---------------------------------------------------------------- self-check

UART_TX = """  ; 8N1, 8 SM cycles per bit; set_base = out_base = TX pin
    pull
    set x, 7
    set pins, 0 [7]     ; start bit
bitloop:
    out pins, 1
    jmp x-- bitloop [6]
    set pins, 1 [7]     ; stop bit
"""

SERIAL_OUT = """  ; one instruction per bit, autopull: what stuffing/CRC protocols use
.wrap_target
    out pins, 1 [7]
.wrap
"""


def _trace(chip, sm, pin, cycles):
    t = []
    for _ in range(cycles):
        chip.step()
        t.append(chip.read() >> pin & 1)
    return t


def demo():
    # UART TX: 8 cycles/bit on pin 0
    chip = Chip()
    sm = chip.load(UART_TX)
    chip.oe = chip.out = 1
    sm.txf += [0xA5, 0x3C]
    tr = _trace(chip, sm, 0, 8 * 25)
    got, i = [], 0
    while len(got) < 2:
        i = tr.index(0, i)  # start bit
        bits = [tr[i + 4 + 8 * k] for k in range(1, 10)]
        assert bits[8] == 1, "stop bit"
        got.append(sum(b << k for k, b in enumerate(bits[:8])))
        i += 8 * 10
    assert got == [0xA5, 0x3C], got

    # CRC-16/USB over "123456789" via the out-pin tap: check value 0xB4C8
    chip = Chip()
    sm = chip.load(SERIAL_OUT, autopull=True, pull_thresh=8, crc_width=16,
                   crc_poly=bitrev(0x8005, 16), crc_init=0xFFFF, crc_reflect=True, crc_tap="out")
    sm.txf += list(b"123456789")
    chip.step(9 * 8 * 8 + 16)
    assert sm.crc ^ 0xFFFF == 0xB4C8, hex(sm.crc ^ 0xFFFF)

    # USB-style bit stuffing: after six 1s a 0 is inserted, and destuffed on RX
    chip = Chip()
    tx = chip.load(SERIAL_OUT, autopull=True, pull_thresh=8, stuff_mode="ones", stuff_n=6)
    tx.txf += [0xFF, 0xFF]
    chip.oe = 1
    tr = _trace(chip, tx, 0, 8 * 18)[1::8]  # pads lag the instruction by one cycle
    assert tr[:7] == [1] * 6 + [0], tr
    assert tr[7:14] == [1] * 6 + [0], tr
    chip = Chip()
    rx = chip.load("in pins, 1 [7]", stuff_mode="ones", stuff_n=6, autopush=True, push_thresh=16)
    for b in tr[:18]:
        chip.ext = b
        chip.step(8)
    assert rx.rxf[0] >> 16 == 0xFFFF, hex(rx.rxf[0])
    # fabric: toggle flop with hold, and a routed XOR
    f = Fabric(fabric("tog = tog ^ in3\nx @1 > int = gpio0 ^ tog"))
    seen = []
    for i in range(6):
        f.step(pad_out=1, pad_in=(i in (1, 3)) << 3)
        seen.append((f.q & 1, f.pads(0, 0)[0] >> 21 & 1))
    assert seen == [(0, 1), (1, 1), (1, 0), (0, 0), (0, 1), (0, 1)], seen
    # USB token CRC5, against the spec's examples
    assert usb_token(0, 0) == 0x1000 and usb_token(0x15, 0xE) >> 11 == bitrev(0x17, 5)
    print("pemu self-check: OK")


if __name__ == "__main__":
    if len(sys.argv) > 1:
        words, _ = assemble(open(sys.argv[1]).read())
        print("\n".join(f"{w:04x}" for w in words))
    else:
        demo()
