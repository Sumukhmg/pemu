# SPDX-License-Identifier: Apache-2.0
"""The FPGA build's host path, end to end: host/pemu_jtag.py's JtagPemu (unchanged) does JTAG
DR scans, here driven on fpga/jtag_host.v's TCK-side ports in place of quartus_stp and the
virtual JTAG node; jtag_host turns them into SPI transfers to the chip RTL."""
import os
import sys

import cocotb
from cocotb._bridge import bridge, resume
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, RisingEdge, Timer

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "host"))
import mkimage  # noqa: E402
import pemu_jtag  # noqa: E402


@cocotb.test()
async def test_fpga_jtag_host(dut):
    cocotb.start_soon(Clock(dut.clk, 16.666, unit="ns").start())
    dut.tck.value = dut.cdr.value = dut.sdr.value = dut.udr.value = dut.tdi.value = 0
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 10)
    dut.rst_n.value = 1

    async def tck():  # one 10 MHz TCK cycle
        await Timer(50, unit="ns")
        dut.tck.value = 1
        await Timer(50, unit="ns")
        dut.tck.value = 0

    @resume
    async def shift(v):
        """One DR scan as the USB-Blaster does it on the board: TCK runs only during the scan, so
        the previous scan's Update-DR (udr left high) is seen at this scan's first edge."""
        await tck()
        dut.udr.value, dut.cdr.value = 0, 1
        await tck()
        dut.cdr.value, dut.sdr.value, got = 0, 1, 0
        for i in range(40):
            dut.tdi.value = v >> i & 1
            got |= int(dut.tdo.value) << i
            await tck()
        dut.sdr.value, dut.udr.value = 0, 1   # TCK stops here, in Update-DR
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
