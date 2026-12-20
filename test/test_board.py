# SPDX-License-Identifier: Apache-2.0
"""Runs the demo-board driver (host/pemu_board.py, MicroPython) unchanged against the RTL: its
pin writes go to ui_in through cocotb's bridge, a few clocks apart, as the RP2350 would."""
import os
import sys

import cocotb
from cocotb._bridge import bridge, resume
from cocotb.triggers import ClockCycles

from test import setup

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "host"))
import mkimage  # noqa: E402
import pemu_board  # noqa: E402


@cocotb.test()
async def test_board_driver_selftest(dut):
    await setup(dut)

    @resume
    async def set_ui(v):
        dut.ui_in.value = v
        await ClockCycles(dut.clk, 3)

    wait = resume(lambda n: ClockCycles(dut.clk, n))

    class UI:
        value = property(None, lambda self, v: set_ui(v))

    class UO:
        value = property(lambda self: int(dut.uo_out.value))

    @bridge
    def board():
        p = pemu_board.Pemu(UI(), UO())
        assert p.read(pemu_board.REG_ID) == pemu_board.ID
        p.run_image(mkimage.image("selftest", uart_clkdiv=2))
        for b in b"pemu":
            p.push(0, b)
        wait(4 * 10 * 16 + 200)
        got = []
        while (w := p.pull(1)) is not None:
            got.append(w >> 24)
        assert p.pull(1) is None and p.tx_level(0) == 0
        return bytes(got)

    assert await board() == b"pemu"
