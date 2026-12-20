# SPDX-License-Identifier: Apache-2.0
"""Whole-chip lockstep: all four SMs, the pin fabric, the pad registers, IRQs and input
synchronizers against tools/pemu.py, cycle by cycle, on random programs, configs and fabric.
Programs and config go in through the real SPI host port. test_sm.py checks one SM in depth;
this checks what joins them: pin priority, shared IRQs, the fabric on the pin path.
RTL only (it reads internal state). Env: PROGS=<n> scenarios (default 6), CYCLES, SEED."""
import os
import random

import cocotb
from cocotb.triggers import FallingEdge

from test import setup
from test_fw import pemu
from test_sm import STATE, iss_cfg, rand_cfg, rand_prog

PROGS = int(os.environ.get("PROGS", 6))
CYCLES = int(os.environ.get("CYCLES", 1500))
SEED = int(os.environ.get("SEED", random.randrange(1 << 30)))


class ChipModel(pemu.Chip):
    """pemu.Chip with project.v's pin view: pads 0-7 and 15-19 from the synchronized inputs,
    8-14 and 20-23 from what is driven after the fabric."""

    def read(self):
        return self.pin_in


def pin_view(fab, out, oe, in_s2):
    g_out, _ = fab.pads(out, oe)
    return (g_out & 0xF07F00) | (in_s2 & 0xFF) | (in_s2 >> 8 & 31) << 15


@cocotb.test()
async def test_chip_lockstep(dut):
    host = await setup(dut)
    top = dut.user_project
    r = random.Random(SEED)
    dut._log.info(f"SEED={SEED} PROGS={PROGS} CYCLES={CYCLES}")
    for prog in range(PROGS):
        ctx = f"seed={SEED} prog={prog}"
        await host.write(pemu.REG_CTRL, 0)  # stop all four while loading
        storm = prog % 3 == 2  # every third scenario: all SMs set and clear the same two IRQ flags
        progs = [[6 << 13 | r.getrandbits(1) << 6 | r.randrange(2) for _ in range(64)] if storm
                 else rand_prog(r)[0] for _ in range(4)]
        cfgs = [rand_cfg(r) for _ in range(4)]
        for i in range(4):
            for a, w in enumerate(progs[i]):
                await host.write(pemu.REG_SM + 8 * i + pemu.REG_SM_IMEM, a << 16 | w)
            meta, c = iss_cfg(cfgs[i])
            for k, v in enumerate(pemu.pack_cfg(meta, **c)):
                await host.write(pemu.REG_SM + 8 * i + k, v)
        cells = [(c, r.getrandbits(22), r.getrandbits(16)) for c in range(16) if r.random() < 0.6]
        for c in range(16):
            w0, lut = next(((w0, lut) for cc, w0, lut in cells if cc == c), (0, 0))
            await host.write(pemu.REG_FAB_CELL + 2 * c + 1, lut)
            await host.write(pemu.REG_FAB_CELL + 2 * c, w0)
        out0, oe0 = cfgs[0]["out_init"], cfgs[0]["oe_init"] & 0xFF
        await host.write(pemu.REG_PAD_OUT, out0)
        await host.write(pemu.REG_PAD_OE, oe0)
        await host.write(pemu.REG_CTRL, 0xF0)  # restart after the config (loads CRC init, clears FIFOs)
        await host.write(pemu.REG_IRQ, 0xFF)   # IRQ flags are shared and survive a restart: clear them
        fifo = [[r.getrandbits(32) for _ in range(r.randint(0, 4))] for _ in range(4)]
        for i in range(4):
            for w in fifo[i]:
                await host.write(pemu.REG_TXF + i, w)
        en = cocotb.start_soon(host.write(pemu.REG_CTRL, 0x0F))  # enable all four in the same cycle
        while int(top.sm_en.value) != 0xF:  # first falling edge after sm_en rises: SMs still at reset
            await FallingEdge(dut.clk)

        # the model, from the state the RTL has now (the fabric and synchronizers ran while the SMs waited)
        chip, fab = ChipModel(), pemu.Fabric(cells)
        chip.out, chip.oe, fab.q = int(top.pad_out.value), int(top.pad_oe.value), int(top.fab.value)
        assert (chip.out, chip.oe) == (out0, oe0), ctx
        for i in range(4):
            meta, c = iss_cfg(cfgs[i])
            sm = pemu.SM(chip, progs[i], meta, **c)
            sm.txf = list(fifo[i])
            chip.sms.append(sm)
        in_s1, in_s2 = int(top.in_s1.value), int(top.in_s2.value)
        ext = (int(dut.ui_in.value) & 31) << 8 | int(dut.uio_in.value)
        for cyc in range(CYCLES):
            if r.random() < 0.3:  # drive the outside pins: uio[7:0], ui[4:0]
                ext ^= 1 << r.randrange(13)
            dut.uio_in.value = ext & 0xFF
            host.ui = host.ui & 0xE0 | ext >> 8
            dut.ui_in.value = host.ui
            chip.pin_in, chip.fab = pin_view(fab, chip.out, chip.oe, in_s2), fab.q
            strobe = sum(int(sm.strobe) << i for i, sm in enumerate(chip.sms))
            pad_out = chip.out
            await FallingEdge(dut.clk)
            chip.step()
            fab.step(pad_out, in_s2, strobe)
            in_s1, in_s2 = ext, in_s1
            where = f"{ctx} cyc={cyc}"
            for i, sm in enumerate(chip.sms):
                rtl = top.g_sm[i].sm
                for k in STATE:
                    v = getattr(rtl, k).value
                    assert v.is_resolvable, f"{where} sm{i}: {k} is X/Z"
                    assert int(v) == int(getattr(sm, k)), f"{where} sm{i}: {k} rtl={int(v):#x} model={int(getattr(sm, k)):#x}"
                assert int(top.txl[i].value) == len(sm.txf) and int(top.rxl[i].value) == len(sm.rxf), f"{where} sm{i}: FIFO level"
            for name, want in (("pad_out", chip.out), ("pad_oe", chip.oe), ("irq", chip.irq), ("fab", fab.q)):
                got = int(getattr(top, name).value)
                assert got == want, f"{where}: {name} rtl={got:#x} model={want:#x}"
        await en
        dut._log.info(f"{ctx}: {CYCLES} cycles match, pcs {[sm.pc for sm in chip.sms]}")
