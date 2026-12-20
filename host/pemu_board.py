# SPDX-License-Identifier: Apache-2.0
"""pemu host driver in MicroPython, for the Tiny Tapeout demo board (RP2350) or a Raspberry Pi
Pico wired to the FPGA build (fpga/). Standalone: copy it and an image made by host/mkimage.py
to the board.

    import pemu_board
    p = pemu_board.on_demoboard()          # selects the project, 60 MHz clock, checks the ID
    p = pemu_board.on_pico()               # or: Pico GP2-5 to the DE10 GPIO header
    p.run_image("uart.json")               # load firmware + fabric, start the SMs
    p.push(0, 0x41)                        # SM 0 TX FIFO
    p.pull(1)                              # SM 1 RX FIFO word, or None

Host SPI port, mode 0: CS_n ui[7], SCK ui[6], MOSI ui[5], MISO uo[7]. One transfer is a
command byte (rw, 7-bit address) and 32 data bits, MSB first. The chip synchronizes the pins,
so any SCK rate up to clk/8 works; bit-banging from MicroPython is far below that.
"""
import json

REG_CTRL, REG_STATUS, REG_ID, REG_TXF, REG_RXF = 0, 1, 7, 0x08, 0x0C
ID = 0x50454D55  # "PEMU"


class Pemu:
    def __init__(self, ui_in, uo_out):
        self.ui, self.uo = ui_in, uo_out  # objects with an 8-bit .value
        self.en = 0
        self.ui.value = 0x80

    def xfer(self, rw, addr, data=0):
        word = rw << 39 | addr << 32 | data
        ui, got = self.ui, 0
        ui.value = 0x00
        for i in range(39, -1, -1):
            b = (word >> i & 1) << 5
            ui.value = b
            ui.value = b | 0x40  # SCK rises: the chip samples MOSI
            if i < 32:
                got = got << 1 | self.uo.value >> 7
        ui.value = 0x00
        ui.value = 0x80
        return got

    def write(self, addr, data):
        self.xfer(0, addr, data & 0xFFFFFFFF)

    def read(self, addr):
        return self.xfer(1, addr)

    def run_image(self, path_or_dict):
        """Stop all SMs, apply the image's writes, then restart and enable its SMs."""
        img = path_or_dict
        if not isinstance(img, dict):
            with open(img) as f:
                img = json.load(f)
        self.write(REG_CTRL, 0)
        for a, d in img["writes"]:
            self.write(a, d)
        self.en = img["start"]
        self.write(REG_CTRL, self.en << 4 | self.en)

    def tx_level(self, sm):
        return self.read(REG_STATUS) >> 6 * sm & 7  # STATUS: {rx3, tx3, ..., rx0, tx0}, 3 bits each

    def push(self, sm, word):
        self.write(REG_TXF + sm, word)

    def pull(self, sm):
        return self.read(REG_RXF + sm) if self.read(REG_STATUS) >> 6 * sm + 3 & 7 else None


def on_demoboard(project="tt_um_sumukhmg_pemu", hz=60_000_000):
    from ttboard.demoboard import DemoBoard
    from ttboard.mode import RPMode
    tt = DemoBoard.get()
    tt.mode = RPMode.ASIC_RP_CONTROL
    getattr(tt.shuttle, project).enable()
    tt.clock_project_PWM(hz)
    tt.reset_project(True)
    tt.reset_project(False)
    p = Pemu(tt.ui_in, tt.uo_out)
    assert p.read(REG_ID) == ID, "no pemu on the SPI port"
    return p


class _PicoPins:
    """ui_in / uo_out stand-ins on Pico pins: only the host-port bits are wired."""

    def __init__(self, cs, sck, mosi, miso):
        from machine import Pin
        self.o = [Pin(n, Pin.OUT, value=1) for n in (cs, sck, mosi)]
        self.miso = Pin(miso, Pin.IN)

    @property
    def value(self):
        return self.miso.value() << 7

    @value.setter
    def value(self, v):
        for k, pin in enumerate(self.o):
            pin.value(v >> 7 - k & 1)


def on_pico(cs=2, sck=3, mosi=4, miso=5):
    """Pico GPn -> DE10 GPIO header: CS_n GPIO[0], SCK GPIO[1], MOSI GPIO[2], MISO GPIO[3]."""
    io = _PicoPins(cs, sck, mosi, miso)
    p = Pemu(io, io)
    assert p.read(REG_ID) == ID, "no pemu on the SPI port"
    return p
