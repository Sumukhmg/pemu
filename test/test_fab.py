# SPDX-License-Identifier: Apache-2.0
"""Lockstep: pemu_fab RTL vs tools/pemu.py Fabric on random configs and inputs."""
import os
import random
import sys

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import pemu  # noqa: E402

PROGS = int(os.environ.get("PROGS", 200))
SEED = int(os.environ.get("SEED", random.randrange(1 << 30)))


@cocotb.test()
async def test_fabric_lockstep(dut):
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    r = random.Random(SEED)
    dut._log.info(f"SEED={SEED} PROGS={PROGS}")
    drive = dict(pad_out=24, pad_oe=8, pad_in=13, strobe=4)
    sels, ones = [set() for _ in range(4)], 0
    for prog in range(PROGS):
        dut.rst_n.value, dut.we.value = 0, 0
        for k in drive:
            getattr(dut, k).value = 0
        await FallingEdge(dut.clk)
        dut.rst_n.value = 1
        m = pemu.Fabric()
        for cyc in range(200):
            # 32 config writes first, then a rare rewrite while running
            vals = {k: r.getrandbits(n) for k, n in drive.items()}
            we = cyc < 32 or r.random() < 0.03
            a, w = cyc if cyc < 32 else r.randrange(32), r.getrandbits(22)
            for k, v in vals.items():
                getattr(dut, k).value = v
            dut.we.value, dut.waddr.value, dut.wdata.value = we, a, w
            await FallingEdge(dut.clk)
            m.step(vals["pad_out"], vals["pad_in"], vals["strobe"])  # with the config before this write
            if we:
                w0, w1 = m.cfg[a >> 1]
                m.cfg[a >> 1] = (w0, w & 0xFFFF) if a & 1 else (w, w1)
                if not a & 1:
                    [s.add(w >> 5 * k & 31) for k, s in enumerate(sels)]
            got = int(dut.q.value), int(dut.gpio_out.value), int(dut.gpio_oe.value)
            want = (m.q, *m.pads(vals["pad_out"], vals["pad_oe"]))
            assert got == want, f"seed={SEED} prog={prog} cyc={cyc}: rtl={got} model={want}"
            ones |= m.q
    assert all(len(s) == 32 for s in sels) and ones == 0xFFFF, "coverage hole"
