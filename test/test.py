# SPDX-License-Identifier: Apache-2.0
"""Chip-level tests through the real pins only: the host loads programs over the SPI port
(ui[7] CS_n, ui[6] SCK, ui[5] MOSI, uo[7] MISO), protocol peers sit on the GPIOs.
Also run on the gate-level netlist by CI (GATES=yes)."""
import os
import sys

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
sys.path.insert(0, HERE)
import pemu  # noqa: E402
from test_fw import (TCK, TDI, TDO, TMS, SWCLK, SWDIO, I2cTarget, JtagTarget, SpiTarget,  # noqa: E402
                     SwdTarget, SWD_LINE_RESET, i2c_word, jtag_cmd, swd_check, swd_xfer, tdo_bits)

HALF = 8  # SCK half period in clk cycles (60 MHz / 16 = 3.75 MHz)


class Host:
    """Bit-banged SPI host, mode 0. One transfer = command byte + 32 data bits."""

    def __init__(self, dut):
        self.dut, self.ui = dut, 0x80  # CS_n high, SCK low

    def _pins(self, cs_n, sck, mosi):
        self.ui = self.ui & 0x1F | cs_n << 7 | sck << 6 | mosi << 5
        self.dut.ui_in.value = self.ui

    async def xfer(self, rw, addr, data=0):
        bits = [rw] + [addr >> i & 1 for i in range(6, -1, -1)] + [data >> i & 1 for i in range(31, -1, -1)]
        self._pins(0, 0, 0)
        await ClockCycles(self.dut.clk, HALF)
        got = 0
        for i, b in enumerate(bits):
            self._pins(0, 0, b)
            await ClockCycles(self.dut.clk, HALF)
            if i >= 8:
                got = got << 1 | (int(self.dut.uo_out.value) >> 7 & 1)
            self._pins(0, 1, b)
            await ClockCycles(self.dut.clk, HALF)
        self._pins(0, 0, 0)
        await ClockCycles(self.dut.clk, HALF)
        self._pins(1, 0, 0)
        await ClockCycles(self.dut.clk, HALF)
        return got

    async def write(self, addr, data):
        await self.xfer(0, addr, data)

    async def read(self, addr):
        return await self.xfer(1, addr)

    async def load(self, sm, prog, defines=None, **cfg):
        """Stop the SM, load program + config. Start it with start()."""
        words, meta = pemu.assemble(open(os.path.join(HERE, "..", "fw", prog)).read(), defines)
        self.en = getattr(self, "en", 0) & ~(1 << sm)
        await self.write(pemu.REG_CTRL, self.en)
        for a, w in enumerate(words):
            await self.write(pemu.REG_SM + 8 * sm + pemu.REG_SM_IMEM, a << 16 | w)
        for k, v in enumerate(pemu.pack_cfg(meta, **cfg)):
            await self.write(pemu.REG_SM + 8 * sm + k, v)

    async def load_fabric(self, *files):
        src = "\n".join(open(os.path.join(HERE, "..", "fw", f)).read() for f in files)
        for cell, w0, lut in pemu.fabric(src):
            await self.write(pemu.REG_FAB_CELL + 2 * cell + 1, lut)
            await self.write(pemu.REG_FAB_CELL + 2 * cell, w0)

    async def start(self, mask):
        self.en = getattr(self, "en", 0) | mask
        await self.write(pemu.REG_CTRL, mask << 4 | self.en)  # restart + enable


async def setup(dut):
    cocotb.start_soon(Clock(dut.clk, 16.666, unit="ns").start())
    dut.ena.value = 1
    dut.ui_in.value = 0x80
    dut.uio_in.value = 0xFF
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 10)
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 2)
    return Host(dut)


@cocotb.test()
async def test_id_and_pads(dut):
    host = await setup(dut)
    assert await host.read(pemu.REG_ID) == pemu.ID
    await host.write(pemu.REG_PAD_OUT, 0xA5 | 0x55 << 8)
    await host.write(pemu.REG_PAD_OE, 0x0F)
    assert int(dut.uio_oe.value) == 0x0F and int(dut.uio_out.value) == 0xA5
    assert int(dut.uo_out.value) & 0x7F == 0x55
    assert await host.read(pemu.REG_PAD_OUT) == 0x55A5


async def loopback(dut, cycles, peers=(), noise=0):
    """Each cycle: wire uo[0] -> ui[0] (UART loopback); uio pads are a wired-AND bus of
    the chip's drivers and the peers (pull-ups), peers see the GPIO index space.
    noise = n inverts ui[0] for one clock out of every n."""
    ext = 0xFF
    for cyc in range(cycles):
        await FallingEdge(dut.clk)
        oe, out = int(dut.uio_oe.value), int(dut.uio_out.value)
        uo = int(dut.uo_out.value)
        bus = (out | ~oe) & ext & 0xFF | (uo & 0x7F) << 8
        ext = 0xFF
        for p in peers:
            for pin, v in p.step(bus).items():
                if not v:
                    ext &= ~(1 << pin)
        dut.uio_in.value = (out | ~oe) & ext & 0xFF
        ui = int(dut.ui_in.value)
        dut.ui_in.value = ui & ~1 | uo & 1 ^ (noise and cyc % noise == 0)


UART = dict(clkdiv=2)  # 16 clk per bit: fast for simulation


async def start_uart_pair(host, rx=15):
    # SM0: UART TX on GPIO 8 (uo[0]); SM1: UART RX on GPIO 15 (ui[0])
    await host.write(pemu.REG_PAD_OUT, 1 << 8)  # TX idles high
    await host.load(0, "uart_tx.pasm", set_base=8, out_base=8, **UART)
    await host.load(1, "uart_rx.pasm", in_base=rx, jmp_pin=rx, **UART)
    await host.start(0b0011)


@cocotb.test()
async def test_uart_loopback_two_sms(dut):
    host = await setup(dut)
    lb = cocotb.start_soon(loopback(dut, 10**7))
    await start_uart_pair(host)
    msg = b"pemu"
    for b in msg:
        await host.write(pemu.REG_TXF + 0, b)
    await ClockCycles(dut.clk, len(msg) * 10 * 16 + 200)
    got = []
    while (await host.read(pemu.REG_STATUS)) >> 9 & 7:  # SM1 RX level: STATUS = {rx3,tx3,..,rx0,tx0}, 3 bits each
        got.append(await host.read(pemu.REG_RXF + 1) >> 24)
    lb.cancel()
    assert bytes(got) == msg, got


class ManchesterMonitor:
    """Decodes a differential 10 Mbit/s Manchester pair: 6 clocks per bit, 1 = low then high."""

    def __init__(self, p, n):
        self.p, self.n, self.s, self.bad = p, n, [], 0

    def step(self, bus):
        v = bus >> self.p & 1
        self.bad += v == (bus >> self.n & 1)
        self.s.append(v)
        return {}

    def bits(self, n):
        # the first data bit is 1: the line idles high, so it starts with the first falling edge
        i = next(k for k in range(1, len(self.s)) if self.s[k - 1] == 1 and self.s[k] == 0)
        out = []
        for k in range(n):
            a, b = self.s[i + 6 * k:i + 6 * k + 3], self.s[i + 6 * k + 3:i + 6 * k + 6]
            assert a in ([0] * 3, [1] * 3) and b == [1 - a[0]] * 3, f"bit {k}: {a} {b}"
            out.append(b[0])
        return out


@cocotb.test()
async def test_fabric_manchester_and_noisy_uart(dut):
    """The fabric adds what the SMs have no mode for: Manchester line coding on a
    differential pair, and a glitch filter in front of the unmodified UART receiver."""
    host = await setup(dut)
    await host.load_fabric("manchester.fab", "filter.fab")
    man = ManchesterMonitor(9, 10)
    words = [0xD5555555, 0x12345678, 0x00FF00FF, 0xCAFEF00D]
    await host.load(2, "manchester_tx.pasm", clkdiv=1, side_base=21, out_base=20, autopull=1)
    lb = cocotb.start_soon(loopback(dut, 10**7, [man], noise=5))
    await start_uart_pair(host, rx=22)
    await host.write(pemu.REG_CTRL, 0b0100 << 4 | host.en)  # restart clears the FIFOs: do it first
    for w in words:
        await host.write(pemu.REG_TXF + 2, w)
    host.en |= 0b0100
    await host.write(pemu.REG_CTRL, host.en)  # then start with the FIFO full: no gaps
    for b in b"ok":
        await host.write(pemu.REG_TXF + 0, b)
    await ClockCycles(dut.clk, 2 * 10 * 16 + 1000)
    got = []
    while (await host.read(pemu.REG_STATUS)) >> 9 & 7:
        got.append(await host.read(pemu.REG_RXF + 1) >> 24)
        assert len(got) <= 2, f"noise received as data: {got}"
    lb.cancel()
    assert bytes(got) == b"ok", got
    sent = [w >> i & 1 for w in words for i in range(32)]
    assert man.bad == 0 and man.bits(128) == sent


@cocotb.test()
async def test_four_protocols_concurrently(dut):
    """UART TX->RX loopback, SPI (mode 3) and I2C, all four SMs running at once."""
    host = await setup(dut)
    spi = SpiTarget(1, 1, [0xC0, 0xFF, 0xEE])
    i2c = I2cTarget(0x50, stretch=40)
    lb = cocotb.start_soon(loopback(dut, 10**7, [spi, i2c]))
    await start_uart_pair(host)
    await host.write(pemu.REG_PAD_OUT, 1 << 8 | 1 << 5 | 1 << 2)  # + SPI CS_n high, SCK idle high
    await host.write(pemu.REG_PAD_OE, 1 << 2 | 1 << 3 | 1 << 5)   # SPI SCK, MOSI, CS_n driven
    await host.load(2, "spi_cpha1.pasm", {"IDLE": 1, "LEAD": 0}, clkdiv=4, side_set=1, side_base=2,
                    out_base=3, in_base=4, set_base=5, out_shift_right=0, in_shift_right=0,
                    autopull=1, pull_thresh=8, autopush=1, push_thresh=8)
    await host.load(3, "i2c.pasm", {"Q": 3}, clkdiv=2, set_base=6, out_base=6, in_base=6,
                    side_base=7, side_set=1, side_pindirs=1, out_shift_right=0, in_shift_right=0)
    await host.start(0b1100)

    for b in b"hi":
        await host.write(pemu.REG_TXF + 0, b)
    for w in [2, 0x9F << 24, 0x01 << 24, 0x02 << 24]:
        await host.write(pemu.REG_TXF + 2, w)
    for w in [i2c_word(0x50 << 1, start=1), i2c_word(0x20), i2c_word(0x77, stop=1)]:
        await host.write(pemu.REG_TXF + 3, w)
    await ClockCycles(dut.clk, 20000)

    async def drain(sm):
        out = []
        while (await host.read(pemu.REG_STATUS)) >> (6 * sm + 3) & 7:
            out.append(await host.read(pemu.REG_RXF + sm))
        return out

    uart, spi_rx, i2c_rx = await drain(1), await drain(2), await drain(3)
    lb.cancel()
    assert bytes(w >> 24 for w in uart) == b"hi", uart
    assert spi.rx == [0x9F, 0x01, 0x02] and spi_rx == [0xC0, 0xFF, 0xEE], (spi.rx, spi_rx)
    assert [w & 1 for w in i2c_rx] == [0, 0, 0] and i2c.mem[0x20] == 0x77, (i2c_rx, i2c.log)


async def stream(host, queues, nrx):
    """Feed each SM's TX FIFO without overflowing it and drain its RX FIFO, until every
    SM has returned nrx[sm] words. queues: {sm: [words]}."""
    got = {sm: [] for sm in queues}
    while any(len(got[sm]) < nrx[sm] for sm in queues):
        st = await host.read(pemu.REG_STATUS)
        for sm, q in queues.items():
            if q and (st >> 6 * sm & 7) < 4:
                await host.write(pemu.REG_TXF + sm, q.pop(0))
            if st >> (6 * sm + 3) & 7:
                got[sm].append(await host.read(pemu.REG_RXF + sm))
    return got


@cocotb.test()
async def test_jtag_and_swd_probes(dut):
    """A debug probe on two SMs at once: JTAG reads an IDCODE, SWD powers up a debug port."""
    host = await setup(dut)
    jtag, swd = JtagTarget(), SwdTarget()
    lb = cocotb.start_soon(loopback(dut, 10**8, [jtag, swd]))
    await host.write(pemu.REG_PAD_OUT, 1 << SWDIO)
    await host.write(pemu.REG_PAD_OE, 1 << TCK | 1 << TDI | 1 << TMS | 1 << SWCLK)
    await host.load(0, "jtag.pasm", side_set=1, side_base=TCK, out_base=TDI, out_count=2,
                    in_base=TDO, autopull=1, pull_thresh=32)
    await host.load(1, "swd.pasm", side_set=1, side_base=SWCLK, out_base=SWDIO, in_base=SWDIO,
                    set_base=SWDIO, set_count=1, autopull=1, pull_thresh=32)
    await host.start(0b0011)
    j = [[(1, 0)] * 5 + [(0, 0), (1, 0), (0, 0), (0, 0)], [(0, 0)] * 31 + [(1, 0)]]
    s = list(SWD_LINE_RESET)
    for ap, rnw, addr, data in [(0, 1, 0, 0), (0, 0, 4, 0x50000000), (0, 1, 4, 0)]:
        s += swd_xfer(ap, rnw, addr, data)[0]
    got = await stream(host, {0: [w for c in j for w in jtag_cmd(c)], 1: s}, {0: 2, 1: 8})
    lb.cancel()
    assert tdo_bits(got[0][1], 32) == JtagTarget.IDCODE, [hex(w) for w in got[0]]
    rx = got[1]
    assert swd_check(rx[0:3], 1) == SwdTarget.DPIDR and swd_check(rx[5:8], 1) == 0xF0000000, [hex(w) for w in rx]
    assert swd.errors == 0
