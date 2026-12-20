# SPDX-License-Identifier: Apache-2.0
"""Firmware tests: fw/*.pasm on the pemu_sm RTL against protocol peers.

The peers are written from the protocol specs, not from the ISS, so they check the
firmware + RTL against the outside world. System clock is 60 MHz (the demo board's).
"""
import os
import sys

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
import pemu  # noqa: E402


def dump_trace(name, **data):
    """With TRACE_DIR set, save a trace for tools/figures.py (docs/fig/)."""
    d = os.environ.get("TRACE_DIR")
    if d:
        import json
        os.makedirs(d, exist_ok=True)
        json.dump(data, open(os.path.join(d, name + ".json"), "w"))

DEFAULTS = dict(
    clkdiv=1, out_base=0, out_count=1, set_base=0, set_count=1, side_base=0, side_set=0,
    side_pindirs=0, in_base=0, jmp_pin=0, in_shift_right=1, out_shift_right=1, autopush=0,
    autopull=0, push_thresh=32, pull_thresh=32, wrap_bottom=0, wrap_top=63, crc_width=1,
    crc_poly=0, crc_init=0, crc_reflect=0, crc_tap=0, stuff_mode=0, stuff_n=0, stuff_pad=0,
    out_init=0, oe_init=0,
)


async def load(dut, prog, defines=None, **cfg):
    words, meta = pemu.assemble(open(os.path.join(HERE, "..", "fw", prog)).read(), defines)
    for k, v in {**DEFAULTS, **meta, **cfg}.items():
        getattr(dut, k).value = v
    dut.rst_n.value = 0
    dut.ext.value = 0xFFFFFF
    dut.tx_push.value = dut.rx_pop.value = 0
    for a, w in enumerate(words):
        dut.imem_we.value, dut.imem_addr.value, dut.imem_wdata.value = 1, a, w
        await FallingEdge(dut.clk)
    dut.imem_we.value = 0
    await FallingEdge(dut.clk)
    dut.rst_n.value = 1


class Host:
    """The RP2350 side: feeds the TX FIFO, drains the RX FIFO."""

    def __init__(self, dut, words=()):
        self.dut, self.txq, self.rx = dut, list(words), []

    def step(self):
        d = self.dut
        d.tx_push.value = d.rx_pop.value = 0
        if self.txq and int(d.tx_level.value) < 4:
            d.tx_data.value, d.tx_push.value = self.txq.pop(0), 1
        if int(d.rx_level.value):
            self.rx.append(int(d.rx_data.value))
            d.rx_pop.value = 1


async def run(dut, host, peers, done, max_cycles):
    """Each cycle: peers see the pads (wired-AND with pull-ups), then drive ext."""
    for _ in range(max_cycles):
        await FallingEdge(dut.clk)
        bus, ext = int(dut.pin_in.value), 0xFFFFFF
        for p in peers:
            for pin, v in p.step(bus).items():
                if not v:
                    ext &= ~(1 << pin)
        dut.ext.value = ext
        host.step()
        if done():
            return
    raise AssertionError(f"timeout: host rx={[hex(w) for w in host.rx]} irq={dut.irq.value} pc={dut.sm.pc.value}"
                         + "".join(f" {type(p).__name__}={getattr(p, 'log', '')}" for p in peers))


async def start(dut):
    cocotb.start_soon(Clock(dut.clk, 16.666, unit="ns").start())
    await ClockCycles(dut.clk, 2)
    await FallingEdge(dut.clk)


# ------------------------------------------------------------------ UART

BIT = 60e6 / 115200  # sys cycles per bit at 115200 baud
DIV = 65             # 8 SM cycles/bit -> 115384 baud, 0.16% fast


class UartMonitor:
    """Decodes 8N1 on one pin, sampling mid-bit on nominal 115200 timing."""

    def __init__(self, pin):
        self.pin, self.n, self.t0, self.bytes, self.errors = pin, 0, None, [], 0

    def step(self, bus):
        v = bus >> self.pin & 1
        if self.t0 is None and v == 0:
            self.t0, self.bits = self.n, []
        elif self.t0 is not None:
            k = len(self.bits)
            if self.n >= self.t0 + BIT * (k + 0.5):
                self.bits.append(v)
                if k == 9:
                    if self.bits[0] != 0 or self.bits[9] != 1:
                        self.errors += 1
                    self.bytes.append(sum(b << i for i, b in enumerate(self.bits[1:9])))
                    self.t0 = None
        self.n += 1
        return {}


class UartDriver:
    """Sends frames at nominal 115200; stop_bit=0 makes a framing error."""

    def __init__(self, pin, frames):
        self.pin, self.n, self.levels = pin, 0, []
        for byte, stop in frames:
            # 2 idle bits, start, 8 data bits LSB first, stop
            self.levels += [1, 1, 0] + [byte >> i & 1 for i in range(8)] + [stop]

    def step(self, bus):
        i = int(self.n / BIT)
        self.n += 1
        return {self.pin: self.levels[i] if i < len(self.levels) else 1}


@cocotb.test()
async def test_uart_tx(dut):
    await start(dut)
    await load(dut, "uart_tx.pasm", clkdiv=DIV, out_init=1, oe_init=1)
    msg = b"Hi pemu!"
    host, mon = Host(dut, msg), UartMonitor(0)
    await run(dut, host, [mon], lambda: len(mon.bytes) == len(msg), 12 * 10 * 600)
    assert bytes(mon.bytes) == msg and mon.errors == 0, (mon.bytes, mon.errors)


@cocotb.test()
async def test_uart_rx(dut):
    await start(dut)
    await load(dut, "uart_rx.pasm", clkdiv=DIV, in_base=1, jmp_pin=1)
    frames = [(0x55, 1), (0xA3, 1), (0x7E, 0), (0x00, 1), (0xFF, 1)]  # third: framing error
    host, drv = Host(dut), UartDriver(1, frames)
    await run(dut, host, [drv], lambda: len(host.rx) == 4 and drv.n > len(drv.levels) * BIT,
              len(frames) * 12 * 600 + 2000)
    assert [w >> 24 for w in host.rx] == [0x55, 0xA3, 0x00, 0xFF], [hex(w) for w in host.rx]
    assert int(dut.irq.value) >> 4 & 1, "framing error should raise IRQ 4"


# ------------------------------------------------------------------ SPI

SCK, MOSI, MISO, CS = 2, 3, 4, 5


class SpiTarget:
    """SPI target for any mode: echoes reply bytes, records what it receives."""

    def __init__(self, cpol, cpha, reply):
        self.cpol, self.cpha, self.reply, self.ri = cpol, cpha, list(reply), 0
        self.rx, self.psck, self.pcs, self.miso = [], cpol, 1, 1

    def _present(self):
        if self.bit < 0:
            self.ri, self.bit = self.ri + 1, 7
        cur = self.reply[self.ri] if self.ri < len(self.reply) else 0xFF
        self.miso = cur >> self.bit & 1
        self.bit -= 1

    def step(self, bus):
        sck, cs, mosi = bus >> SCK & 1, bus >> CS & 1, bus >> MOSI & 1
        if self.pcs and not cs:
            self.sh, self.n, self.bit = 0, 0, 7
            if not self.cpha:
                self._present()
        elif not cs and sck != self.psck:
            leading = sck != self.cpol
            if leading == (self.cpha == 0):  # sample edge
                self.sh, self.n = (self.sh << 1 | mosi) & 0xFF, self.n + 1
                if self.n == 8:
                    self.rx.append(self.sh)
                    self.n = 0
            else:
                self._present()
        self.psck, self.pcs = sck, cs
        return {MISO: self.miso}


@cocotb.test()
async def test_spi_all_modes(dut):
    await start(dut)
    out = [0x9F, 0x00, 0xA5, 0x3C]
    reply = [0xEF, 0x40, 0x18, 0xC3]
    for mode in range(4):
        cpol, cpha = mode >> 1, mode & 1
        await load(dut, f"spi_cpha{cpha}.pasm", {"IDLE": cpol, "LEAD": 1 - cpol},
                   clkdiv=2, side_set=1, side_base=SCK, out_base=MOSI, in_base=MISO,
                   set_base=CS, out_shift_right=0, in_shift_right=0, autopull=1,
                   pull_thresh=8, autopush=1, push_thresh=8,
                   out_init=1 << CS | cpol << SCK, oe_init=1 << SCK | 1 << MOSI | 1 << CS)
        host = Host(dut, [len(out) - 1] + [b << 24 for b in out])
        tgt = SpiTarget(cpol, cpha, reply)
        await run(dut, host, [tgt], lambda: len(host.rx) == len(out) and int(dut.pin_in.value) >> CS & 1,
                  len(out) * 8 * 8 + 200)
        assert tgt.rx == out, f"mode {mode}: target got {[hex(b) for b in tgt.rx]}"
        assert host.rx == reply, f"mode {mode}: controller got {[hex(b) for b in host.rx]}"


# ------------------------------------------------------------------ I2C

SDA, SCL = 6, 7


class I2cTarget:
    """24Cxx-style target: first written byte sets the pointer, then write/read
    auto-increment. Optionally stretches SCL after every falling edge."""

    def __init__(self, addr, stretch=0):
        self.addr, self.stretch, self.mem, self.ptr = addr, stretch, bytearray(256), 0
        self.state, self.prev, self.sda_out, self.hold, self.log = "idle", (1, 1), 1, 0, []

    def step(self, bus):
        sda, scl = bus >> SDA & 1, bus >> SCL & 1
        psda, pscl = self.prev
        self.prev = (sda, scl)
        if pscl and scl and psda and not sda:
            self.state, self.clk, self.sh, self.sda_out = "addr", 0, 0, 1
            self.log.append("S")
        elif pscl and scl and not psda and sda:
            self.state, self.sda_out = "idle", 1
            self.log.append("P")
        elif not pscl and scl and self.state != "idle":  # rising edge: sample
            self.clk += 1
            if self.clk <= 8 and self.state in ("addr", "write"):
                self.sh = (self.sh << 1 | sda) & 0xFF
            if self.clk == 9 and self.state == "read":
                self.master_ack = sda == 0
        elif pscl and not scl and self.state != "idle":  # falling edge: drive
            self.hold = self.stretch
            self._falling()
        out = {SDA: self.sda_out}
        if self.hold:
            self.hold -= 1
            out[SCL] = 0
        return out

    def _falling(self):
        st, c = self.state, self.clk
        if st in ("addr", "write") and c == 8:
            if st == "addr":
                self.match = self.sh >> 1 == self.addr
                self.sda_out = 0 if self.match else 1
                if self.match:
                    self.log.append(f"A{self.sh:02x}")
            else:
                if self.first:
                    self.ptr, self.first = self.sh, False
                else:
                    self.mem[self.ptr], self.ptr = self.sh, (self.ptr + 1) & 0xFF
                self.sda_out = 0
        elif st in ("addr", "write") and c == 9:
            self.clk, self.sda_out = 0, 1
            if st == "addr":
                if not self.match:
                    self.state = "idle"
                elif self.sh & 1:
                    self.state, self.cur = "read", self.mem[self.ptr]
                    self.sda_out = self.cur >> 7 & 1
                else:
                    self.state, self.first = "write", True
        elif st == "read":
            if 1 <= c <= 7:
                self.sda_out = self.cur >> (7 - c) & 1
            elif c == 8:
                self.sda_out = 1  # release for the controller's ACK
            elif c == 9:
                self.ptr, self.clk = (self.ptr + 1) & 0xFF, 0
                if self.master_ack:
                    self.cur = self.mem[self.ptr]
                    self.sda_out = self.cur >> 7 & 1
                else:
                    self.state = "idle"


def i2c_word(data, start=0, stop=0, ack=1):
    return start << 31 | stop << 30 | data << 22 | ack << 21


async def i2c_run(dut, words, tgt, q, div):
    await load(dut, "i2c.pasm", {"Q": q}, clkdiv=div, set_base=SDA, out_base=SDA,
               in_base=SDA, side_base=SCL, side_set=1, side_pindirs=1,
               out_shift_right=0, in_shift_right=0)
    host, stops = Host(dut, words), tgt.log.count("P")
    await run(dut, host, [tgt], lambda: len(host.rx) == len(words) and tgt.log.count("P") > stops,
              len(words) * 10 * (4 * (q + 1) * div + tgt.stretch) + 5000)
    return [(w >> 1 & 0xFF, w & 1) for w in host.rx]


@cocotb.test()
async def test_i2c_100k_write_then_read(dut):
    await start(dut)
    a = 0x50
    tgt = I2cTarget(a)
    # write 0xAB, 0xCD at register 0x10
    rx = await i2c_run(dut, [i2c_word(a << 1, start=1), i2c_word(0x10), i2c_word(0xAB),
                             i2c_word(0xCD, stop=1)], tgt, q=14, div=10)
    assert all(ack == 0 for _, ack in rx), rx
    assert tgt.mem[0x10:0x12] == b"\xab\xcd"
    # set pointer, repeated START, read two bytes (ACK, then NACK), STOP
    rx = await i2c_run(dut, [i2c_word(a << 1, start=1), i2c_word(0x10),
                             i2c_word(a << 1 | 1, start=1), i2c_word(0xFF, ack=0),
                             i2c_word(0xFF, ack=1, stop=1)], tgt, q=14, div=10)
    assert [d for d, _ in rx[3:]] == [0xAB, 0xCD], rx
    assert tgt.log.count("S") == 3 and tgt.log.count("P") == 2, tgt.log


@cocotb.test()
async def test_i2c_400k_clock_stretch_and_nack(dut):
    await start(dut)
    tgt = I2cTarget(0x3C, stretch=300)  # holds SCL low 5 us after every falling edge
    rx = await i2c_run(dut, [i2c_word(0x3C << 1, start=1), i2c_word(0x00), i2c_word(0x5A, stop=1)],
                       tgt, q=12, div=3)
    assert all(ack == 0 for _, ack in rx) and tgt.mem[0] == 0x5A, rx
    # nobody at 0x51: the address byte must come back NACKed
    rx = await i2c_run(dut, [i2c_word(0x51 << 1, start=1, stop=1)], tgt, q=12, div=3)
    assert rx == [(0x51 << 1, 1)], rx


# ------------------------------------------------------------------ JTAG

TCK, TDI, TMS, TDO = 2, 3, 4, 5

# IEEE 1149.1 TAP controller: state -> (next if TMS=0, next if TMS=1)
TAP = {
    "TLR": ("RTI", "TLR"), "RTI": ("RTI", "SDS"),
    "SDS": ("CDR", "SIS"), "CDR": ("SDR", "E1D"), "SDR": ("SDR", "E1D"),
    "E1D": ("PDR", "UDR"), "PDR": ("PDR", "E2D"), "E2D": ("SDR", "UDR"), "UDR": ("RTI", "SDS"),
    "SIS": ("CIR", "TLR"), "CIR": ("SIR", "E1I"), "SIR": ("SIR", "E1I"),
    "E1I": ("PIR", "UIR"), "PIR": ("PIR", "E2I"), "E2I": ("SIR", "UIR"), "UIR": ("RTI", "SDS"),
}


class JtagTarget:
    """One TAP: 4-bit IR, IDCODE (0b0001, selected by reset) and BYPASS (0b1111)."""

    IDCODE = 0x4BA00477

    def __init__(self):
        self.state, self.ir, self.ir_sh, self.dr, self.tdo, self.ptck = "TLR", 1, 0, 0, 1, 0
        self.dr_len, self.states = 1, []

    def step(self, bus):
        tck, tms, tdi = bus >> TCK & 1, bus >> TMS & 1, bus >> TDI & 1
        if tck and not self.ptck:  # rising edge: shift in the current state, then move
            s = self.state
            if s == "SDR":
                self.dr = self.dr >> 1 | tdi << (self.dr_len - 1)
            elif s == "SIR":
                self.ir_sh = self.ir_sh >> 1 | tdi << 3
            self.state = TAP[s][tms]
            self.states.append(self.state)
            n = self.state
            if n == "TLR":
                self.ir = 1
            elif n == "CDR":
                self.dr, self.dr_len = (self.IDCODE, 32) if self.ir == 1 else (0, 1)
            elif n == "CIR":
                self.ir_sh = 0b0001  # IEEE: the two LSBs capture 01
            elif n == "UIR":
                self.ir = self.ir_sh
        elif self.ptck and not tck:  # falling edge: TDO from the register being shifted
            self.tdo = (self.dr & 1) if self.state == "SDR" else (self.ir_sh & 1) if self.state == "SIR" else 1
        self.ptck = tck
        return {TDO: self.tdo}


def jtag_cmd(tms_tdi):
    """[(tms, tdi), ...] (<= 32 cycles) -> host words."""
    words = [len(tms_tdi) - 1]
    for i in range(0, len(tms_tdi), 16):
        words.append(sum((tdi | tms << 1) << 2 * k for k, (tms, tdi) in enumerate(tms_tdi[i:i + 16])))
    return words


def tdo_bits(word, n):
    return word >> (32 - n)


@cocotb.test()
async def test_jtag_idcode_and_bypass(dut):
    await start(dut)
    await load(dut, "jtag.pasm", side_set=1, side_base=TCK, out_base=TDI, out_count=2,
               in_base=TDO, autopull=1, pull_thresh=32,
               oe_init=1 << TCK | 1 << TDI | 1 << TMS)
    tgt = JtagTarget()
    goto_sdr = [(0, 0), (1, 0), (0, 0), (0, 0)]  # TLR/RTI -> RTI -> SDS -> CDR -> SDR
    cmds = [
        [(1, 0)] * 5 + goto_sdr,                          # reset, IDCODE selected, into Shift-DR
        [(0, 0)] * 31 + [(1, 0)],                         # 32 IDCODE bits, last one exits
        [(1, 0), (1, 0), (1, 0), (0, 0), (0, 0)],         # UDR -> SDS -> SIS -> CIR -> SIR
        [(0, 1)] * 3 + [(1, 1)] + [(1, 0), (0, 0)],       # IR <- 1111 (BYPASS), UIR -> RTI
        goto_sdr[1:],                                     # RTI -> SDS -> CDR -> SDR
        [(0, b) for b in (1, 0, 1, 1, 0, 0, 1)] + [(1, 0)],  # 8 bits through the bypass flop
    ]
    host = Host(dut, [w for c in cmds for w in jtag_cmd(c)])
    await run(dut, host, [tgt], lambda: len(host.rx) == len(cmds), 4000)
    assert tdo_bits(host.rx[1], 32) == JtagTarget.IDCODE, hex(host.rx[1])
    assert tgt.ir == 0b1111 and tdo_bits(host.rx[3], 6) & 0xF == 0b0001, (tgt.ir, hex(host.rx[3]))
    # BYPASS: TDO is TDI one TCK late, after the 0 captured in Capture-DR
    sent = [1, 0, 1, 1, 0, 0, 1, 0]
    got = [tdo_bits(host.rx[5], 8) >> i & 1 for i in range(8)]
    assert got == [0] + sent[:7], (got, sent)


# ------------------------------------------------------------------ SWD

SWCLK, SWDIO = 6, 7


def parity(v):
    return bin(v).count("1") & 1


class SwdTarget:
    """ARM SWD debug port (ADIv5), from the spec: samples SWDIO on SWCLK's rising edge and
    changes it on the rising edge. Needs a line reset (>= 50 ones); ignores bad requests."""

    DPIDR = 0x2BA01477

    def __init__(self, clk=SWCLK, dio=SWDIO):
        self.clk, self.dio, self.pclk, self.ones, self.up = clk, dio, 0, 0, False
        self.req, self.plan, self.drive, self.ctrl, self.select = [], [], None, 0, 0
        self.log, self.errors = [], 0

    def step(self, bus):
        clk, b = bus >> self.clk & 1, bus >> self.dio & 1
        if clk and not self.pclk:
            self._rise(b)
        self.pclk = clk
        return {} if self.drive is None else {self.dio: self.drive}

    def _rise(self, b):
        self.ones = self.ones + 1 if b and self.drive is None else 0
        if self.ones >= 50:
            self.up, self.req, self.plan, self.drive = True, [], [], None
            return
        if self.plan:
            act = self.plan.pop(0)
            self.drive = act if act in (0, 1) else None
            if act == "s":
                self.wbits.append(b)
                if len(self.wbits) == 33:
                    self._write(sum(x << i for i, x in enumerate(self.wbits[:32])), self.wbits[32])
            return
        self.drive = None
        if self.req or (b and self.up):
            self.req.append(b)
        if len(self.req) == 8:
            start, ap, rnw, a2, a3, par, stop, park = self.req
            self.req = []
            if par == ap ^ rnw ^ a2 ^ a3 and stop == 0 and park == 1:
                self.addr, self.ap, self.wbits = a2 << 2 | a3 << 3, ap, []
                ack = [1, 0, 0]  # OK
                if rnw:
                    v = self._read()
                    self.log.append(("R", ap, self.addr, v))
                    self.plan = [None] + ack + [v >> i & 1 for i in range(32)] + [parity(v), None]
                else:
                    self.plan = [None] + ack + [None] + ["s"] * 33

    def _read(self):
        if self.ap:
            return 0
        return {0: self.DPIDR, 4: self.ctrl | (self.ctrl & 0x50000000) << 1, 8: 0, 12: 0}[self.addr]

    def _write(self, v, par):
        self.log.append(("W", self.ap, self.addr, v))
        if par != parity(v):
            self.errors += 1
        elif not self.ap and self.addr == 4:
            self.ctrl = v & 0x50000F00
        elif not self.ap and self.addr == 8:
            self.select = v


def swd_drive(bits):
    """bits: LSB-first int list -> host words."""
    w = [(len(bits) - 1) << 1 | 1]
    return w + [sum(b << i for i, b in enumerate(bits[k:k + 32])) for k in range(0, len(bits), 32)]


def swd_read(n):
    return [(n - 1) << 1]


def swd_bits(v, n):
    return [v >> i & 1 for i in range(n)]


def swd_request(ap, rnw, addr):
    a2, a3 = addr >> 2 & 1, addr >> 3 & 1
    return [1, ap, rnw, a2, a3, ap ^ rnw ^ a2 ^ a3, 0, 1]


def swd_xfer(ap, rnw, addr, data=0):
    """Host words for one transaction plus 8 idle cycles, and the number of RX words."""
    w = swd_drive(swd_request(ap, rnw, addr)) + swd_read(4)
    if rnw:
        w += swd_read(32) + swd_read(2)
    else:
        w += swd_read(1) + swd_drive(swd_bits(data, 32) + [parity(data)])
    return w + swd_drive([0] * 8), 3 if rnw else 2


SWD_LINE_RESET = swd_drive([1] * 56 + [0] * 8)


def swd_check(rx, rnw):
    """RX words of one transaction -> data (reads) after checking ACK and parity."""
    assert rx[0] >> 29 == 0b001, f"ACK {rx[0] >> 29:03b}"  # turnaround, then ACK = OK (LSB first)
    if rnw:
        assert rx[2] >> 30 & 1 == parity(rx[1]), "read parity"
        return rx[1]


@cocotb.test()
async def test_swd_dpidr_and_power_up(dut):
    await start(dut)
    await load(dut, "swd.pasm", side_set=1, side_base=SWCLK, out_base=SWDIO, in_base=SWDIO,
               set_base=SWDIO, set_count=1, autopull=1, pull_thresh=32,
               oe_init=1 << SWCLK | 1 << SWDIO, out_init=1 << SWDIO)
    tgt = SwdTarget()
    seq = [(0, 1, 0, 0), (0, 0, 4, 0x50000000), (0, 1, 4, 0)]  # read DPIDR, power-up request, read CTRL/STAT
    words, nrx = list(SWD_LINE_RESET), []
    for ap, rnw, addr, data in seq:
        w, n = swd_xfer(ap, rnw, addr, data)
        words, nrx = words + w, nrx + [n]
    host = Host(dut, words)
    await run(dut, host, [tgt], lambda: len(host.rx) == sum(nrx), 6000)
    rx = host.rx
    assert swd_check(rx[0:3], 1) == SwdTarget.DPIDR, [hex(w) for w in rx]
    swd_check(rx[3:5], 0)
    assert swd_check(rx[5:8], 1) == 0xF0000000, hex(rx[6])  # both power-up ACKs
    assert tgt.errors == 0 and tgt.log[1] == ("W", 0, 4, 0x50000000), tgt.log
