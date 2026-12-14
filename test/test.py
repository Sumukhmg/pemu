# SPDX-License-Identifier: Apache-2.0
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge

DIV = 521  # must match tt_um_sumukhmg_pemu.DIV


async def uart_rx(dut):
    """Sample one 8N1 frame off uo_out[0] at mid-bit."""
    while int(dut.uo_out.value) & 1:
        await FallingEdge(dut.clk)
    await ClockCycles(dut.clk, DIV // 2)
    assert int(dut.uo_out.value) & 1 == 0, "bad start bit"
    byte = 0
    for i in range(8):
        await ClockCycles(dut.clk, DIV)
        byte |= (int(dut.uo_out.value) & 1) << i
    await ClockCycles(dut.clk, DIV)
    assert int(dut.uo_out.value) & 1 == 1, "bad stop bit"
    return byte


@cocotb.test()
async def test_uart_tx(dut):
    cocotb.start_soon(Clock(dut.clk, 16.666, unit="ns").start())
    dut.ena.value = 1
    dut.uio_in.value = 0
    dut.ui_in.value = 0xA5
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 10)
    dut.rst_n.value = 1
    for b in (0xA5, 0x3C):
        dut.ui_in.value = b
        await uart_rx(dut)  # drain a frame that may have latched the old byte
        assert await uart_rx(dut) == b
