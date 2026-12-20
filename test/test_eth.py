# SPDX-License-Identifier: Apache-2.0
"""10BASE-T transmit through the chip's pins (TD+ = uo[1], TD- = uo[2]). The monitor is
written from IEEE 802.3 clause 14 (Manchester, preamble, TP_IDL, link pulses); the FCS is
checked with zlib's CRC-32, not the chip's CRC unit."""
import zlib

import cocotb
from cocotb.triggers import ClockCycles, FallingEdge

from test_fw import dump_trace, pemu  # also puts tools/ on sys.path
from test import setup

POS, NEG, IDLE = (1, 0), (0, 1), (0, 0)
NLP_PERIOD = 1 * 2048 * 20  # clk, with NLP = 1


class Line:
    def __init__(self, dut):
        self.dut, self.s = dut, []
        cocotb.start_soon(self.run())

    async def run(self):
        while True:
            await FallingEdge(self.dut.clk)
            v = int(self.dut.uo_out.value)
            st = (v >> 1 & 1, v >> 2 & 1)
            assert st != (1, 1), "both wires high"
            self.s.append(st)

    def bursts(self, start=0):
        """(first, last + 1) of each run of non-idle clocks from `start`."""
        out, i, s = [], start, self.s
        while i < len(s):
            if s[i] != IDLE:
                j = i
                while j < len(s) and (s[j] != IDLE or any(x != IDLE for x in s[j:j + 12])):
                    j += 1
                out.append((i, j))
                i = j
            i += 1
        return out


def decode(s, a, b):
    """One frame on clocks [a, b): returns the bytes after the SFD; checks Manchester timing,
    preamble, SFD and TP_IDL."""
    m = next(i for i in range(a + 1, b) if s[i] != s[i - 1])  # mid-bit of the first bit
    for i in range(m - 2, b):
        if s[i] != s[i - 1]:
            assert (i - m) % 3 == 0, f"edge {i - m} clk off the half-bit grid"
    bits, k = [], 0
    while True:
        h1, h2 = s[m + 6 * k - 2], s[m + 6 * k + 1]
        if h1 == h2 or IDLE in (h1, h2):
            break
        bits.append(1 if (h1, h2) == (NEG, POS) else 0)
        k += 1
    end = m + 6 * k - 3  # end of the last bit
    hi = 0
    while s[end + hi] == POS:
        hi += 1
    assert 15 <= hi <= 22, f"TP_IDL {hi} clk"  # 250-375 ns after the last bit
    assert all(x == IDLE for x in s[end + hi:b]), "not idle after TP_IDL"
    assert bits[:64] == [1, 0] * 31 + [1, 1], f"preamble/SFD {bits[:64]}"
    data = bits[64:]
    assert len(data) % 8 == 0, f"{len(data)} bits"
    return bytes(sum(b << i for i, b in enumerate(data[j:j + 8])) for j in range(0, len(data), 8))


@cocotb.test()
async def test_eth_10baset_transmit(dut):
    host = await setup(dut)
    await host.load_fabric("eth.fab")
    await host.load(2, "eth_tx.pasm", {"NLP": 1}, clkdiv=1, **pemu.ETH_TX)
    line = Line(dut)
    await host.start(0b100)
    await ClockCycles(dut.clk, 3 * NLP_PERIOD)
    pulses = line.bursts()
    assert len(pulses) >= 2, pulses
    for a, b in pulses:
        assert b - a == 6 and all(x == POS for x in line.s[a:b]), "link pulse: 100 ns positive"
    gaps = [q[0] - p[0] for p, q in zip(pulses, pulses[1:])]
    assert all(abs(g - NLP_PERIOD) < 100 for g in gaps), gaps

    frames = [(bytes.fromhex("ffffffffffff"), bytes.fromhex("02000000beef"), 0x88B5, b"pe"),
              (bytes.fromhex("0180c2000001"), bytes.fromhex("02000000beef"), 0x8808, b"\x00\x01"),
              (bytes.fromhex("02aabbccddee"), bytes.fromhex("02ffffffffff"), 0x0800, b"\xff\xff")]
    for dst, src, et, data in frames:
        start = len(line.s)
        await host.write(pemu.REG_CTRL, host.en & ~0b100)  # pause, queue, resume
        for w in pemu.eth_frame(dst, src, et, data):
            await host.write(pemu.REG_TXF + 2, w)
        await host.write(pemu.REG_CTRL, host.en)
        await ClockCycles(dut.clk, 6 * 700)
        a, b = next((a, b) for a, b in line.bursts(start) if b - a > 100)
        f = decode(line.s, a, b)
        want = dst + src + et.to_bytes(2, "big") + data
        assert len(f) == 68 and f[:16] == want and f[16:64] == bytes(48), f.hex()
        assert int.from_bytes(f[64:], "little") == zlib.crc32(f[:64]), "FCS"
        enc = lambda seg: [{POS: 1, NEG: -1, IDLE: 0}[x] for x in seg]  # noqa: E731
        dump_trace("eth_frame", start=enc(line.s[a - 30:a + 6 * 72]), end=enc(line.s[b - 6 * 40:b + 30]))
    t_end = b
    await ClockCycles(dut.clk, NLP_PERIOD + 1000)
    nxt = [p for p in line.bursts(t_end) if p[1] - p[0] == 6]
    assert nxt and nxt[0][0] - t_end > NLP_PERIOD - 100, "no link pulse right after a frame"


@cocotb.test()
async def test_eth_four_sm_frame(dut):
    """All four SMs share one 64-byte frame: SM 0 preamble + bytes 0-15, SMs 1-2 bytes 16-55,
    SM 3 bytes 56-59 + the FCS it computes by listening to the others' bits."""
    host = await setup(dut)
    await host.load_fabric("eth4.fab")
    await host.load(0, "eth4_head.pasm", {"NLP": 1}, **pemu.ETH4_HEAD)
    await host.load(1, "eth4_part.pasm", {"SKIP": 5}, **pemu.ETH4_PART)
    await host.load(2, "eth4_part.pasm", {"SKIP": 10}, **pemu.ETH4_PART)
    await host.load(3, "eth4_tail.pasm", **pemu.ETH4_TAIL)
    line = Line(dut)
    await host.start(0b1111)
    await ClockCycles(dut.clk, NLP_PERIOD + 1000)
    assert any(b - a == 6 for a, b in line.bursts()), "no link pulse"
    rnd = __import__("random").Random(4)
    for n in range(2):
        payload = bytes(rnd.randrange(256) for _ in range(46))
        dst, src = bytes.fromhex("02aabbccddee"), bytes.fromhex("02000000beef")
        words = pemu.eth_frame64(dst, src, 0x88B5, payload)
        start = len(line.s)
        for sm in (1, 2, 3):
            for w in words[sm]:
                await host.write(pemu.REG_TXF + sm, w)
        await host.write(pemu.REG_CTRL, host.en & ~1)  # SM 0 must see all 4 words at once
        for w in words[0]:
            await host.write(pemu.REG_TXF, w)
        await host.write(pemu.REG_CTRL, host.en)
        await ClockCycles(dut.clk, 6 * 700)
        a, b = next((a, b) for a, b in line.bursts(start) if b - a > 100)
        f = decode(line.s, a, b)
        want = dst + src + (0x88B5).to_bytes(2, "big") + payload
        assert len(f) == 64 and f[:60] == want, f"frame {n}: {f.hex()}"
        assert int.from_bytes(f[60:], "little") == zlib.crc32(f[:60]), f"frame {n}: FCS"
