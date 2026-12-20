# SPDX-License-Identifier: Apache-2.0
"""Low-speed USB through the chip's pins. The peers are written from the USB 2.0 spec
(chapters 7 and 8), not from the ISS."""
import os
import random

import cocotb
from cocotb.triggers import ClockCycles, FallingEdge

from test_fw import dump_trace, pemu  # also puts tools/ on sys.path
from test import setup

BIT = 40  # clk per bit: 60 MHz / 1.5 Mbit/s
J, K, SE0 = (1, 0), (0, 1), (0, 0)  # low speed: (D-, D+)
PIDS = dict(DATA0=0xC3, DATA1=0x4B, ACK=0xD2, IN=0x69)
CRC16 = dict(crc_width=16, crc_poly=0xA001, crc_init=0xFFFF, crc_reflect=True,
             stuff_mode="ones", stuff_n=6)


def crc16(data):
    """Spec form: poly 0x8005, MSB-first register, data LSB first. Returns the two bytes sent."""
    r = 0xFFFF
    for byte in data:
        for i in range(8):
            fb = (r >> 15) ^ (byte >> i & 1)
            r = r << 1 & 0xFFFF ^ (0x8005 if fb else 0)
    r = int(f"{r ^ 0xFFFF:016b}"[::-1], 2)
    return bytes([r & 0xFF, r >> 8])


def stuffed_bits(body):
    out, ones = [], 0
    for b in [x >> i & 1 for x in b"\x80" + body for i in range(8)]:
        out.append(b)
        ones = ones + 1 if b else 0
        if ones == 6:
            out.append(0)
            ones = 0
    return out


def decode(line):
    """One packet from per-clock (D-, D+) samples starting at the first K. Returns the bytes
    after sync; checks edge placement, stuffing and EOP."""
    runs, n = [], 0
    while n < len(line):
        m = n
        while m < len(line) and line[m] == line[n]:
            m += 1
        runs.append((line[n], m - n))
        n = m
    bits = []
    for k, (s, clks) in enumerate(runs):
        if s == SE0:
            assert 1.9 * BIT <= clks <= 2.3 * BIT, f"SE0 of {clks} clk"
            assert runs[k + 1][0] == J, "SE0 not followed by J"
            break
        assert abs(clks / BIT - round(clks / BIT)) * BIT <= 4, f"run of {clks} clk is not whole bits"
        bits += [0] + [1] * (round(clks / BIT) - 1)
    else:
        raise AssertionError("no EOP")
    out, ones = [], 0
    for b in bits:
        if ones == 6:
            assert b == 0, "stuffing violation"
            ones = 0
            continue
        ones = ones + 1 if b else 0
        out.append(b)
    assert ones < 6, "missing stuff bit before EOP"
    assert len(out) % 8 == 0, f"{len(out)} bits"
    data = bytes(sum(b << i for i, b in enumerate(out[k:k + 8])) for k in range(0, len(out), 8))
    assert data[0] == 0x80, f"sync {data[0]:#x}"
    return data[1:]


class Bus:
    """The two wires: the chip if it drives, else the peer, else idle J (pull-up on D-)."""

    def __init__(self, dut):
        self.dut, self.tx, self.log, self.trace, self.starts = dut, [], [], [], []  # trace: (state, chip drives)
        cocotb.start_soon(self.run())

    async def run(self):
        last = J
        while True:
            await FallingEdge(self.dut.clk)
            oe, out = int(self.dut.uio_oe.value) & 3, int(self.dut.uio_out.value) & 3
            assert oe in (0, 3), "half-driven bus"
            s = self.tx.pop(0) if self.tx else J
            if oe:
                s = (out & 1, out >> 1)
            self.dut.uio_in.value = 0xFC | s[0] | s[1] << 1
            self.trace.append((s, bool(oe)))
            if self.log and self.log[-1][-1] is not None:  # None marks a finished packet
                p = self.log[-1]
                p.append(s)
                if SE0 in p and p[-BIT // 2:] == [J] * (BIT // 2):
                    p.append(None)
            elif last == J and s == K:
                self.log.append([s])
                self.starts.append((len(self.trace) - 1, bool(oe)))
            last = s

    def packets(self):
        return [decode(p[:-1]) for p in self.log if p[-1] is None]

    def replies(self):
        """The chip's packets, each with its gap in bit times from the end of the host's EOP
        (SE0 + one J bit) to the chip's first K."""
        out = []
        for (t, chip), p in zip(self.starts, self.log):
            if chip and p[-1] is None:
                se0 = max(i for i in range(t) if self.trace[i] == (SE0, False))
                out.append((decode(p[:-1]), (t - se0 - 1 - BIT) / BIT))
        return out

    def send(self, body, rate=1.0, jitter=0, r=random):
        """Queue a packet at `rate` times the nominal speed, each edge moved by +-jitter clk."""
        level, states = 1, []
        for b in stuffed_bits(body):
            level ^= 1 - b
            states.append(J if level else K)
        states += [SE0, SE0, J]
        t, edges = 0.0, []
        for k in range(len(states)):
            t += BIT / rate
            edges.append(round(t + (r.uniform(-jitter, jitter) if k < len(states) - 3 else 0)))
        n = 0
        for s, e in zip(states, edges):
            self.tx += [s] * (e - n)
            n = e


async def start_usb(dut, device=False):
    host = await setup(dut)
    await host.load_fabric("usb_ls.fab")
    await host.load(0, "usb_ls_tx.pasm", pemu.USB_DEVICE_TX if device else None, clkdiv=5,
                    out_base=20, set_base=13, set_count=2, stuff_pad=4, crc_tap="out", **CRC16)
    await host.load(1, "usb_ls_rx.pasm", pemu.USB_DEVICE_RX if device else None, in_base=21,
                    jmp_pin=22, autopush=True, crc_tap="in", **CRC16)
    bus = Bus(dut)
    await host.start(0b11)
    return host, bus


async def send(host, pid, payload=None):
    n = 0 if payload is None else 8 * len(payload) - 1
    words = [(pid << 8 | 0x80) << 16 | n]
    body = payload or b""
    words += [int.from_bytes(body[i:i + 4], "little") for i in range(0, len(body), 4)]
    if len(body) % 4 == 0:
        words.append(0)
    await host.write(pemu.REG_CTRL, host.en & ~1)  # pause, queue the whole packet, resume
    for w in words:
        await host.write(pemu.REG_TXF + 0, w)
    await host.write(pemu.REG_CTRL, host.en)


async def receive(host):
    """Read one packet from SM 1: (bytes, CRC residue)."""
    words = []
    while (await host.read(pemu.REG_STATUS)) >> 9 & 7:
        words.append(await host.read(pemu.REG_RXF + 1))
    assert len(words) >= 2, f"no packet: {words}"
    *full, part, trailer = words
    nbits = trailer >> 24 & 63
    bits = [w >> i & 1 for w in full for i in range(32)] + [part >> (32 - nbits + i) & 1 for i in range(nbits)]
    assert len(bits) % 8 == 0, f"{len(bits)} bits"
    data = bytes(sum(b << i for i, b in enumerate(bits[k:k + 8])) for k in range(0, len(bits), 8))
    return data, trailer & 0xFFFF


# a payload whose CRC ends in six 1s, so a stuff bit goes right before the EOP
TAIL = next(bytes([a, b]) for a in range(256) for b in range(256) if crc16(bytes([a, b]))[1] >> 2 == 63)


@cocotb.test()
async def test_usb_ls_transmit(dut):
    host, bus = await start_usb(dut)
    sent = []
    for pid, data in [("DATA0", bytes.fromhex("8006000100001200")), ("ACK", None),
                      ("DATA1", b"\xff" * 8), ("DATA0", TAIL), ("DATA1", b"\x00"), ("DATA0", b"pemu")]:
        await send(host, PIDS[pid], data)
        await ClockCycles(dut.clk, BIT * (100 if data else 30) + 600)
        sent.append(bytes([PIDS[pid]]) + (data + crc16(data) if data else b""))
        assert bus.packets() == sent, (bus.packets()[-1:], sent[-1])
        got, residue = await receive(host)  # the chip's own receiver hears it too
        assert got == sent[-1] and (data is None or residue == 0xB001), (got, hex(residue))


@cocotb.test()  # ~8 minutes on the gate-level netlist
async def test_usb_ls_receive(dut):
    host, bus = await start_usb(dut)
    r = random.Random(int(os.environ.get("SEED", 1)))
    # the spec allows low-speed devices +-1.5 % on the data rate; jitter in clk (16.7 ns)
    for rate, jitter in [(1, 0), (1.015, 0), (0.985, 0), (1.015, 4), (0.985, 4), (1, 5)]:
        for data in (b"\xff" * 8, TAIL, bytes(r.randrange(256) for _ in range(8)), bytes(r.randrange(256) for _ in range(5))):
            body = bytes([PIDS["DATA1"]]) + data + crc16(data)
            bus.send(body, rate, jitter, r)
            await ClockCycles(dut.clk, 130 * BIT)
            got, residue = await receive(host)
            assert got == body and residue == 0xB001, (rate, jitter, got.hex(), body.hex(), hex(residue))
    # a corrupted bit must be visible in the residue
    bad = bytearray(body)
    bad[2] ^= 0x10
    bus.send(bytes(bad))
    await ClockCycles(dut.clk, 130 * BIT)
    got, residue = await receive(host)
    assert got == bytes(bad) and residue != 0xB001
    # keep-alive (bare EOP) is ignored, and the next packet still arrives
    bus.tx += [SE0] * 2 * BIT + [J] * 20 * BIT
    bus.send(bytes([PIDS["ACK"]]))
    await ClockCycles(dut.clk, 60 * BIT)
    got, _ = await receive(host)
    assert got == bytes([PIDS["ACK"]]), got


def token(pid, addr, endp):
    return bytes([PIDS[pid]]) + pemu.usb_token(addr, endp).to_bytes(2, "little")


@cocotb.test()
async def test_usb_ls_device_replies(dut):
    """The chip as a low-speed device: it ACKs good data and answers IN tokens for its own
    address and endpoint (with the queued packet, or a NAK) inside the spec's turnaround
    window, with no host involvement; everything else gets no reply."""
    host, bus = await start_usb(dut, device=True)
    PIDS.update(SETUP=0x2D, NAK=0x5A)
    await host.write(pemu.REG_TXF + 1, pemu.usb_in_token(0, 0))
    await send(host, PIDS["ACK"])                      # queued reply for the SETUP's data
    setup_pkt = bytes.fromhex("8006000100004000")     # GET_DESCRIPTOR(device)
    desc = bytes.fromhex("1201100100000008")
    steps = [
        (token("SETUP", 0, 0), None),
        (bytes([PIDS["DATA0"]]) + setup_pkt + crc16(setup_pkt), b"\xd2"),     # ACK
        (token("IN", 0, 0), b"\x5a"),                                         # nothing queued: NAK
        ("queue", None),
        (token("IN", 0, 0), bytes([PIDS["DATA1"]]) + desc + crc16(desc)),
        (token("IN", 5, 0), None),                                            # another device
        (token("IN", 0, 1), None),                                            # another endpoint
        (bytes([PIDS["DATA0"]]) + setup_pkt + bytes([crc16(setup_pkt)[0] ^ 1, crc16(setup_pkt)[1]]), None),
    ]
    want = []
    for body, reply in steps:
        if body == "queue":
            await send(host, PIDS["DATA1"], desc)
            continue
        bus.send(body)
        await ClockCycles(dut.clk, BIT * (8 * len(body) + 60))
        got, _ = await receive(host)                  # the host side sees every packet
        assert got == body, (got.hex(), body.hex())
        if reply:
            want.append(reply)
        replies = bus.replies()
        assert [p for p, _ in replies] == want, (body.hex(), [(p.hex(), g) for p, g in replies])
    gaps = [g for _, g in bus.replies()]
    assert all(2 <= g <= 6.5 for g in gaps), gaps
    t, _ = [st for st in bus.starts if st[1]][-1]                  # the DATA1 reply
    se0 = max(i for i in range(t) if bus.trace[i] == (SE0, False))
    seg = bus.trace[se0 - 12 * BIT:t + 12 * BIT]
    dump_trace("usb_turnaround", bit=BIT, dm=[s[0][0] for s in seg], dp=[s[0][1] for s in seg],
               chip=[int(s[1]) for s in seg], eop_end=12 * BIT + BIT + 1, reply=t - (se0 - 12 * BIT))
    dut._log.info(f"turnaround gaps (bit times): {gaps}")
