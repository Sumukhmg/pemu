# SPDX-License-Identifier: Apache-2.0
"""CAN 2.0A through the chip's pins (TXD GPIO 8 = uo[0], RXD GPIO 0 = uio[0]) on a wired-AND
bus. The other nodes are written from the CAN 2.0 spec (part A), not from the firmware: a
receiver that destuffs, checks CRC15 and drives the ACK slot, and a second transmitter."""
import cocotb
from cocotb.triggers import ClockCycles, FallingEdge

from test_fw import dump_trace, pemu  # also puts tools/ on sys.path
from test import setup

CLKDIV = 2
BIT = 30 * CLKDIV  # clk per bit: 1 Mbit/s


def bits(v, n):
    return [v >> i & 1 for i in range(n - 1, -1, -1)]


def crc15(f):
    r = 0
    for b in f:
        fb = r >> 14 ^ b
        r = r << 1 & 0x7FFF ^ (0x4599 if fb else 0)
    return r


def frame_bits(ident, data=b"", rtr=False, crc_xor=0):
    """Bits on the wire from SOF to the end of EOF, as the sender drives them (ACK slot recessive)."""
    f = [0] + bits(ident, 11) + [int(rtr), 0, 0] + bits(len(data), 4) + [b for x in data for b in bits(x, 8)]
    f += bits(crc15(f) ^ crc_xor, 15)
    out, run, last = [], 0, None
    for b in f:
        out.append(b)
        run, last = (run + 1 if b == last else 1), b
        if run == 5:
            out.append(1 - b)
            run, last = 1, 1 - b
    return out + [1, 1, 1] + [1] * 7


class Bus:
    """Wired-AND of the chip's TXD and the other nodes; dominant = 0."""

    def __init__(self, dut):
        self.dut, self.trace, self.ack_low, self.peer = dut, [], False, None
        self.chip, self.other = [], []  # the chip's TXD and the other nodes, per clock
        cocotb.start_soon(self.run())

    async def run(self):
        while True:
            await FallingEdge(self.dut.clk)
            peer = self.peer.level(len(self.trace)) if self.peer else 1  # every clock: it watches for SOF
            v = int(self.dut.uo_out.value) & 1 & peer & (not self.ack_low)
            self.chip.append(int(self.dut.uo_out.value) & 1)
            self.other.append(int(peer and not self.ack_low))
            self.dut.uio_in.value = 0xFE | v
            self.trace.append(v)

    async def at(self, i):
        while len(self.trace) <= i:
            await FallingEdge(self.dut.clk)
        return self.trace[i]

    async def sof(self, start):
        """Index of the first dominant clock after >= 11 recessive bits, searching from `start`."""
        i, ones = start, 0
        while True:
            v = await self.at(i)
            if not v and ones >= 11 * BIT:
                return i
            ones = ones + 1 if v else 0
            i += 1


class Receiver:
    """A receiving node: samples mid-bit, destuffs, checks stuffing, CRC and the fixed fields,
    and ACKs frames whose CRC is right. frames: (id, rtr, data, sof index)."""

    def __init__(self, bus, ack=True):
        self.bus, self.ack, self.frames = bus, ack, []
        cocotb.start_soon(self.run())

    async def run(self):
        bus, i = self.bus, 0
        while True:
            t0 = await bus.sof(i)
            k, run, last = 0, 0, None

            async def raw():
                nonlocal k
                v = await bus.at(t0 + k * BIT + BIT // 2)
                k += 1
                return v

            async def get(n):
                nonlocal run, last
                out = []
                while len(out) < n:
                    if run == 5:
                        s = await raw()
                        assert s != last, f"stuff error at bit {k}, t0={t0}: {[bus.trace[t0 + j * BIT + BIT // 2] for j in range(k)]}"
                        run, last = 1, s
                        continue
                    b = await raw()
                    run, last = (run + 1 if b == last else 1), b
                    out.append(b)
                return out

            head = await get(19)
            ident = int("".join(map(str, head[1:12])), 2)
            rtr, dlc = head[12], int("".join(map(str, head[15:19])), 2)
            body = await get(0 if rtr else 8 * min(dlc, 8))
            crc = await get(15)
            if run == 5:  # a stuff bit can follow the last CRC bit
                s = await raw()
                assert s != last, "stuff error after CRC"
            assert await raw() == 1, "CRC delimiter"
            ok = crc15(head + body) == int("".join(map(str, crc)), 2)
            if self.ack and ok:  # drive the ACK slot for one whole bit
                await bus.at(t0 + k * BIT)
                bus.ack_low = True
                await bus.at(t0 + (k + 1) * BIT)
                bus.ack_low = False
            k += 1
            for _ in range(8):
                assert await raw() == 1, "ACK delimiter / EOF"
            data = bytes(int("".join(map(str, body[j:j + 8])), 2) for j in range(0, len(body), 8))
            assert ok, f"CRC error in frame {ident:#x}"
            self.frames.append((ident, rtr, data, t0))
            i = t0 + k * BIT


class Transmitter:
    """A second transmitting node. It joins the bus on the next SOF (hard sync) and drops out
    if a recessive bit it sends reads back dominant, as the spec requires."""

    def __init__(self, bus, ident, data=b"", at=None, crc_xor=0):
        """at: start at this clock instead of joining the next SOF."""
        self.bus, self.wire, self.t0, self.lost = bus, frame_bits(ident, data, crc_xor=crc_xor), at, False
        self.acked = None
        bus.peer = self

    def done(self):
        return self.t0 is not None and len(self.bus.trace) > self.t0 + len(self.wire) * BIT

    def level(self, i):
        if self.t0 is None:
            if i and self.bus.trace[i - 1] == 0:  # someone started a frame: send ours too
                self.t0 = i - 1
            return 1
        k = (i - self.t0) // BIT
        if self.lost or k >= len(self.wire) or i < self.t0:
            return 1
        if k == len(self.wire) - 9 and (i - self.t0) % BIT == BIT // 2 + 1:
            self.acked = not self.bus.trace[i - 1]  # ACK slot, sampled mid-bit
        if (i - self.t0) % BIT == BIT // 2 + 1 and self.wire[k] and not self.bus.trace[i - 1] and k < 16:  # SOF, ID, RTR, plus room for stuff bits
            self.lost = True  # arbitration field: recessive sent, dominant read
            return 1
        return self.wire[k]


async def start_can(dut):
    host = await setup(dut)
    await host.write(pemu.REG_PAD_OUT, 1 << 8)  # TXD idles recessive
    await host.load_fabric("can.fab")
    await host.load(0, "can_tx.pasm", clkdiv=CLKDIV, out_base=8, set_base=8, **pemu.CAN_TX)
    bus = Bus(dut)
    await host.start(1)
    return host, bus


async def send(host, ident, data=b"", rtr=False):
    await host.write(pemu.REG_CTRL, host.en & ~1)  # pause, queue the whole frame, resume
    for w in pemu.can_frame(ident, data, rtr):
        await host.write(pemu.REG_TXF + 0, w)
    await host.write(pemu.REG_CTRL, host.en)


async def next_frame(dut, rx, n):
    while len(rx.frames) <= n:
        await ClockCycles(dut.clk, BIT)
    return rx.frames[n]


async def result(host):
    for _ in range(100):
        if (await host.read(pemu.REG_STATUS)) >> 3 & 7:
            return await host.read(pemu.REG_RXF + 0) & 3
    raise AssertionError("no result word")


def check_timing(bus, t0, wire):
    """Every edge of the frame sits on a bit boundary, and the bus carries `wire` (with the ACK
    slot dominant)."""
    for i in range(t0 + 1, t0 + len(wire) * BIT):
        if bus.trace[i] != bus.trace[i - 1]:
            assert abs((i - t0 + 2) % BIT - 2) <= 2, f"edge {i - t0} clk into the frame"
    got = [bus.trace[t0 + k * BIT + BIT // 2] for k in range(len(wire))]
    want = list(wire)
    want[-9] = 0  # ACK slot
    assert got == want, f"\n{got}\n{want}"


# 1-byte payload for ID 0x100 whose CRC ends in a run of 5, so a stuff bit follows the CRC
TAIL = next(bytes([b]) for b in range(256) if len(set(frame_bits(0x100, bytes([b]))[-16:-11])) == 1)


@cocotb.test()
async def test_can_transmit(dut):
    host, bus = await start_can(dut)
    rx = Receiver(bus)
    frames = [(0x123, bytes(range(1, 9)), False), (0x7FF, b"", False), (0x000, b"\x00\x00", False),
              (0x555, b"\xff\xff\xff", False), (0x0AB, b"", True), (0x100, TAIL, False)]
    for n, (ident, data, rtr) in enumerate(frames):
        await send(host, ident, data, rtr)
        assert await result(host) == 1, f"frame {ident:#x} not ACKed"
        f = await next_frame(dut, rx, n)
        assert f[:3] == (ident, int(rtr), data), f
        check_timing(bus, f[3], frame_bits(ident, data, rtr))
    rx.ack = False
    await send(host, 0x321, b"\x42")
    assert await result(host) == 0, "no ACK must be reported"


@cocotb.test()
async def test_can_arbitration(dut):
    """Two nodes start together. The lower ID wins bit by bit, and the loser stops driving."""
    host, bus = await start_can(dut)
    rx = Receiver(bus)
    peer = Transmitter(bus, 0x120, b"\x5a")      # 0x120 < 0x123: the peer wins at ID bit 1
    await send(host, 0x123, b"\x01\x02\x03\x04\x05")
    assert await result(host) == 2, "chip should report lost arbitration"
    f = await next_frame(dut, rx, 0)
    assert not peer.lost and f[:3] == (0x120, 0, b"\x5a"), f
    t0 = f[3]
    dump_trace("can_arbitration", bit=BIT, bus=bus.trace[t0 - BIT:t0 + 16 * BIT],
               chip=bus.chip[t0 - BIT:t0 + 16 * BIT], other=bus.other[t0 - BIT:t0 + 16 * BIT])
    check_timing(bus, f[3], frame_bits(0x120, b"\x5a"))
    bus.peer = None                               # the chip retries alone: the FIFO was drained
    await send(host, 0x123, b"\x01\x02\x03\x04\x05")
    assert await result(host) == 1
    f = await next_frame(dut, rx, 1)
    assert f[:3] == (0x123, 0, b"\x01\x02\x03\x04\x05"), f
    peer = Transmitter(bus, 0x124, b"\xff")       # now the chip has the lower ID
    await send(host, 0x123, b"\x07")
    assert await result(host) == 1 and peer.lost
    f = await next_frame(dut, rx, 2)
    assert f[:3] == (0x123, 0, b"\x07"), f
    check_timing(bus, f[3], frame_bits(0x123, b"\x07"))


async def start_can_rx(dut, tx=False):
    """SM 1 runs the receiver; with tx, SM 0 runs the transmitter on the same pins."""
    host = await setup(dut)
    await host.write(pemu.REG_PAD_OUT, 1 << 8)
    if tx:
        await host.load_fabric("can.fab")
        await host.load(0, "can_tx.pasm", clkdiv=CLKDIV, out_base=8, set_base=8, **pemu.CAN_TX)
    await host.load(1, "can_rx.pasm", clkdiv=CLKDIV, in_base=0, set_base=8, **pemu.CAN_RX)
    bus = Bus(dut)
    await host.start(0b11 if tx else 0b10)
    return host, bus


async def rx_words(host):
    words = []
    while (await host.read(pemu.REG_STATUS)) >> 9 & 7:
        words.append(await host.read(pemu.REG_RXF + 1))
    return words


async def peer_frame(dut, bus, ident, data=b"", crc_xor=0):
    peer = Transmitter(bus, ident, data, at=len(bus.trace) + 20 * BIT, crc_xor=crc_xor)
    while not peer.done():
        await ClockCycles(dut.clk, BIT)
    return peer


@cocotb.test()
async def test_can_receive(dut):
    """The chip as the only other node: it receives, checks the CRC and ACKs, on time."""
    host, bus = await start_can_rx(dut)
    for ident, data in [(0x123, bytes(range(1, 9))), (0x7FF, b""), (0x000, b"\x00\x00"),
                        (0x555, b"\xff\xff\xff"), (0x100, TAIL), (0x2AA, b"\x0f\xf0\x3c")]:
        peer = await peer_frame(dut, bus, ident, data)
        assert peer.acked, f"frame {ident:#x} not ACKed"
        check_timing(bus, peer.t0, peer.wire)
        assert pemu.can_parse(await rx_words(host)) == (ident, 0, data, True)
    peer = await peer_frame(dut, bus, 0x321, b"\x42", crc_xor=1)  # wrong CRC: no ACK
    assert not peer.acked
    ident, _, data, ok = pemu.can_parse(await rx_words(host))
    assert (ident, data, ok) == (0x321, b"\x42", False)
    peer = await peer_frame(dut, bus, 0x0F0, b"\x99")             # and it recovers
    assert peer.acked and pemu.can_parse(await rx_words(host)) == (0x0F0, 0, b"\x99", True)


@cocotb.test()
async def test_can_node(dut):
    """Transmitter and receiver on one chip: the receiver hears its own frames without ACKing
    them, and ACKs the frame that beat it in arbitration."""
    host, bus = await start_can_rx(dut, tx=True)
    rx = Receiver(bus, ack=False)                                 # listens only
    await send(host, 0x123, b"\x01\x02")
    assert await result(host) == 0
    t0 = (await next_frame(dut, rx, 0))[3]
    ack_slot = t0 + (len(frame_bits(0x123, b"\x01\x02")) - 9) * BIT + BIT // 2
    assert bus.trace[ack_slot] == 1, "the chip must not ACK its own frame"
    assert pemu.can_parse(await rx_words(host)) == (0x123, 0, b"\x01\x02", True)  # its own echo
    rx.ack = True
    await send(host, 0x124, b"\x03")
    assert await result(host) == 1, "another node ACKs"
    await next_frame(dut, rx, 1)
    assert pemu.can_parse(await rx_words(host)) == (0x124, 0, b"\x03", True)
    rx.ack = False
    peer = Transmitter(bus, 0x120, b"\x5a")                       # wins against 0x123
    await send(host, 0x123, b"\x05")
    assert await result(host) == 2
    while not peer.done():
        await ClockCycles(dut.clk, BIT)
    assert peer.acked, "the chip's receiver must ACK the winner"
    check_timing(bus, peer.t0, peer.wire)
    assert pemu.can_parse(await rx_words(host)) == (0x120, 0, b"\x5a", True)
