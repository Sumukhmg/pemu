# SPDX-License-Identifier: Apache-2.0
"""Chip-level tests through the real pins only: the host loads programs over the SPI port
(ui[7] CS_n, ui[6] SCK, ui[5] MOSI, uo[7] MISO), protocol peers sit on the GPIOs.
Also run on the gate-level netlist by CI (GATES=yes); the long test is RTL only."""
import os
import sys

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
sys.path.insert(0, HERE)
import pemu  # noqa: E402
from test_fw import I2cTarget, SpiTarget, i2c_word  # noqa: E402

GL = os.environ.get("GATES") == "yes"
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


async def loopback(dut, cycles, peers=()):
    """Each cycle: wire uo[0] -> ui[0] (UART loopback); uio pads are a wired-AND bus of
    the chip's drivers and the peers (pull-ups), peers see the GPIO index space."""
    ext = 0xFF
    for _ in range(cycles):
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
        dut.ui_in.value = ui & ~1 | uo & 1


UART = dict(clkdiv=2)  # 16 clk per bit: fast for simulation


async def start_uart_pair(host):
    # SM0: UART TX on GPIO 8 (uo[0]); SM1: UART RX on GPIO 15 (ui[0])
    await host.write(pemu.REG_PAD_OUT, 1 << 8)  # TX idles high
    await host.load(0, "uart_tx.pasm", set_base=8, out_base=8, **UART)
    await host.load(1, "uart_rx.pasm", in_base=15, jmp_pin=15, **UART)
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


@cocotb.test(skip=GL)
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
