# SPDX-License-Identifier: Apache-2.0
"""Lockstep: pemu_sm RTL vs tools/pemu.py ISS on constrained-random programs.

Every cycle, all architectural state is compared. Env knobs:
  PROGS=<n> programs (default 100), CYCLES=<n> per program (default 400), SEED=<n>.
"""
import os
import random
import sys
from collections import Counter

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import pemu  # noqa: E402

PROGS = int(os.environ.get("PROGS", 100))
CYCLES = int(os.environ.get("CYCLES", 400))
SEED = int(os.environ.get("SEED", random.randrange(1 << 30)))


# op weights: jmp wait in out push/pull mov irq set (waits stall a lot, keep them rare)
OP_W = [3, 1, 3, 4, 2, 3, 1, 3]


def rand_instr(r):
    op = r.choices(range(8), OP_W)[0]
    n = 1 if r.random() < 0.5 else r.randrange(32)  # 1-bit shifts drive CRC/stuffing
    if op == 2:
        arg = r.choice([0, 0, 0, 1, 2, 3, 4, 5, 6, 7]) << 5 | n
    elif op == 3:  # out: dst 7 is reserved
        arg = r.choice([0, 0, 0, 1, 2, 3, 4, 5, 6]) << 5 | n
    elif op == 4:
        arg = r.randrange(8) << 5
    elif op == 5:
        arg = r.randrange(8) << 5 | r.randrange(4) << 3 | r.randrange(8)
    elif op == 6:  # irq: `wait` flag rarely, it blocks until someone clears it
        arg = r.getrandbits(1) << 6 | (r.random() < 0.15) << 5 | r.randrange(8)
    elif op == 7:
        arg = r.randrange(4) << 5 | r.randrange(32)
    else:
        arg = r.randrange(256)
    return op << 13 | r.randrange(32) << 8 | arg


def rand_prog(r):
    """64 words; sometimes splice in `set x, v / mov t, x / wait ...` to hit timeouts.
    15% are directed serial loops (`in/out pins, 1`) for stuffing and CRC."""
    if r.random() < 0.15:
        return [(2 if r.getrandbits(1) else 3) << 13 | r.randrange(4) << 8 | 1 for _ in range(64)], True
    words = []
    while len(words) < 64:
        if r.random() < 0.1 and len(words) <= 61:
            wait = 1 << 13 | r.randrange(4) << 8 | r.getrandbits(1) << 7 | r.randrange(3) << 5 | r.randrange(32)
            words += [7 << 13 | 1 << 5 | r.randint(1, 31),  # set x, v
                      5 << 13 | 3 << 5 | 1,                 # mov t, x
                      wait]
        else:
            words.append(rand_instr(r))
    return words, False


def rand_cfg(r):
    w = r.randint(1, 32)
    wb = r.randrange(64)
    return dict(
        clkdiv=r.choice([1, 1, 1, 2, 3]), out_base=r.randrange(24), out_count=r.randint(0, 24),
        set_base=r.randrange(24), set_count=r.randint(0, 5), side_base=r.randrange(24),
        side_set=r.randint(0, 2), side_pindirs=r.getrandbits(1),
        out_init=r.getrandbits(24), oe_init=r.getrandbits(24), in_base=r.randrange(24), jmp_pin=r.randrange(24),
        in_shift_right=r.getrandbits(1), out_shift_right=r.getrandbits(1),
        autopush=r.getrandbits(1), autopull=r.getrandbits(1),
        push_thresh=r.randint(1, 32), pull_thresh=r.randint(1, 32),
        wrap_bottom=wb, wrap_top=r.choice([63, r.randrange(64)]),
        crc_width=w, crc_poly=r.getrandbits(w), crc_init=r.getrandbits(w),
        crc_reflect=r.getrandbits(1), crc_tap=r.randrange(3),
        stuff_mode=r.randrange(3), stuff_n=r.choice([1, 2, 3, 5, 6, r.randint(1, 15)]), stuff_pad=r.choice([0, 0, 1, r.randrange(8)]),
    )


def iss_cfg(c):
    c = dict(c)
    c["crc_tap"] = ["off", "out", "in"][c["crc_tap"]]
    c["stuff_mode"] = ["off", "ones", "any"][c["stuff_mode"]]
    c.pop("out_init"), c.pop("oe_init")
    for k in ("in_shift_right", "out_shift_right", "autopush", "autopull", "crc_reflect", "side_pindirs"):
        c[k] = bool(c[k])
    meta = {k: c.pop(k) for k in ("side_set", "wrap_bottom", "wrap_top")}
    return meta, c


STATE = ["pc", "delay", "x", "y", "isr", "osr", "isr_cnt", "osr_cnt", "t", "div",
         "waiting", "tmo", "crc", "run_bit", "run_len"]


def compare(dut, chip, sm, ctx):
    rtl = dut.sm
    for k in STATE:
        v = getattr(rtl, k).value
        assert v.is_resolvable, f"{ctx}: {k} rtl={v} (X/Z)"
        a, b = int(v), int(getattr(sm, k))
        assert a == b, f"{ctx}: {k} rtl={a:#x} iss={b:#x}"
    for k, b in (("out", chip.out), ("oe", chip.oe), ("irq", chip.irq),
                 ("strobe", sm.strobe), ("tx_level", len(sm.txf)), ("rx_level", len(sm.rxf))):
        a = int(getattr(dut, k).value)
        assert a == b, f"{ctx}: {k} rtl={a:#x} iss={b:#x}"


async def run_one(dut, r, idx):
    words, serial = rand_prog(r)
    cfg = rand_cfg(r)
    if serial:
        cfg.update(stuff_mode=r.randint(1, 2), crc_tap=r.randint(1, 2), side_set=0)
    for k, v in cfg.items():
        getattr(dut, k).value = v
    dut.rst_n.value = 0
    for a, w in enumerate(words):
        dut.imem_we.value, dut.imem_addr.value, dut.imem_wdata.value = 1, a, w
        await FallingEdge(dut.clk)
    dut.imem_we.value = 0
    dut.ext.value = dut.fab.value = 0
    dut.tx_push.value = dut.rx_pop.value = 0
    await FallingEdge(dut.clk)
    dut.rst_n.value = 1

    chip = pemu.Chip()
    chip.out, chip.oe = cfg["out_init"], cfg["oe_init"]
    meta, icfg = iss_cfg(cfg)
    sm = pemu.SM(chip, words, meta, **icfg)
    chip.sms.append(sm)
    ctx = f"seed={SEED} prog={idx}"
    compare(dut, chip, sm, ctx + " cyc=0")
    push_p, pop_p = r.choice([0.02, 0.3, 0.9]), r.choice([0.02, 0.3, 0.9])  # FIFO full/empty extremes

    for cyc in range(1, CYCLES):
        if r.random() < 0.3:  # mostly single-pin toggles: realistic runs, hits destuff
            chip.ext ^= 1 << r.randrange(24)
        elif r.random() < 0.03:
            chip.ext = r.getrandbits(24)
        if r.random() < 0.3:
            chip.fab ^= 1 << r.randrange(16)
        push = len(sm.txf) < 4 and r.random() < push_p
        pop = len(sm.rxf) > 0 and r.random() < pop_p
        data = r.getrandbits(32)
        dut.ext.value, dut.fab.value = chip.ext, chip.fab
        dut.tx_push.value, dut.tx_data.value, dut.rx_pop.value = push, data, pop
        if pop:
            assert int(dut.rx_data.value) == sm.rxf[0], f"{ctx} cyc={cyc}: rx_data"
        await FallingEdge(dut.clk)
        chip.step()
        if push:
            sm.txf.append(data)
        if pop:
            sm.rxf.pop(0)
        compare(dut, chip, sm, f"{ctx} cyc={cyc} pc={sm.pc} ins={words[sm.pc]:04x}")
    return sm.ev


@cocotb.test()
async def test_lockstep_random(dut):
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    await ClockCycles(dut.clk, 2)
    await FallingEdge(dut.clk)  # all driving happens on falling edges
    r = random.Random(SEED)
    dut._log.info(f"SEED={SEED} PROGS={PROGS} CYCLES={CYCLES}")
    cov = Counter()
    for i in range(PROGS):
        cov += await run_one(dut, r, i)
    dut._log.info("coverage: " + ", ".join(f"{k}={v}" for k, v in sorted(cov.items())))
    if PROGS >= 100:  # every feature must actually have been exercised
        need = [f"op{i}_exec" for i in range(8)] + ["op1_stall", "op4_stall", "wait_timeout",
                "stuff", "destuff", "crc_in", "crc_out", "autopush", "autopull"]
        missing = [k for k in need if cov[k] < 10]
        assert not missing, f"coverage holes: {missing}"
