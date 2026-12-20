# SPDX-License-Identifier: Apache-2.0
"""The FPGA build's host path, end to end: host/pemu_jtag.py's JtagPemu (unchanged) does JTAG
DR scans, here driven on fpga/jtag_host.v's TCK-side ports in place of quartus_stp and the
virtual JTAG node; jtag_host turns them into SPI transfers to the chip RTL."""
import os
import sys

import cocotb
from cocotb._bridge import bridge, resume
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, RisingEdge, Timer

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "host"))
import mkimage  # noqa: E402
import pemu_jtag  # noqa: E402


@cocotb.test()
async def test_fpga_jtag_host(dut):
    cocotb.start_soon(Clock(dut.clk, 16.666, unit="ns").start())
    cocotb.start_soon(Clock(dut.tck, 100, unit="ns").start())  # 10 MHz, independent of clk
    dut.cdr.value = dut.sdr.value = dut.udr.value = dut.tdi.value = 0
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 10)
    dut.rst_n.value = 1

    @resume
    async def shift(v):
        """Capture-DR, 40 x Shift-DR (LSB first), Update-DR, then idle as a PC would."""
        await FallingEdge(dut.tck)
        dut.cdr.value = 1
        await FallingEdge(dut.tck)
        dut.cdr.value, dut.sdr.value, got = 0, 1, 0
        for i in range(40):
            dut.tdi.value = v >> i & 1
            got |= int(dut.tdo.value) << i
            await FallingEdge(dut.tck)
        dut.sdr.value, dut.udr.value = 0, 1
        await FallingEdge(dut.tck)
        dut.udr.value = 0
        await Timer(15, unit="us")  # a transfer takes 81 * 8 clk = 11 us
        return got

    wait = resume(lambda n: ClockCycles(dut.clk, n))

    @bridge
    def pc():
        p = pemu_jtag.JtagPemu(shift)
        assert p.read(pemu_jtag.REG_ID) == pemu_jtag.ID
        p.run_image(mkimage.image("selftest", uart_clkdiv=2))
        for b in b"pemu":
            p.push(0, b)
        wait(4 * 10 * 16 + 200)
        return bytes(p.pull(1) >> 24 for _ in range(4))

    assert await pc() == b"pemu"
    await RisingEdge(dut.clk)
