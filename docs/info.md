## How it works

pemu is a programmable protocol emulator: small state-machine cores with an instruction
set built for driving and sampling pins with cycle-exact timing, so protocols such as UART,
SPI and I2C are implemented in firmware rather than fixed logic. See `docs/isa.md` for the
instruction set.

Four state machines run firmware from their own 64-word SRAM. A host (the RP2350 on the
demo board) loads programs and config and exchanges data through FIFOs over an SPI port
on `ui[7:5]`/`uo[7]`. Example firmware: UART TX/RX, SPI modes 0-3, I2C with clock
stretching, JTAG and SWD debug probes, a CAN 2.0A node (transmit with bitwise arbitration, receive with ACK), 10BASE-T Ethernet
transmit (short frames, with link pulses), and low-speed USB as host or device (the device ACKs
and answers IN tokens on its own, inside USB's turnaround window), able to run at the same time.

Between the state machines and the pads sits a pin fabric of 16 LUT + flop cells, also loaded by
the host. It adds line coding and pin logic the instruction set has no mode for; the examples
are 10 Mbit/s differential Manchester and an input glitch filter.

## How to test

Clock at 60 MHz. On a computer, build a load image: `python3 host/mkimage.py selftest
selftest.json`. Copy it and `host/pemu_board.py` to the demo board, then in MicroPython:

```python
import pemu_board
p = pemu_board.on_demoboard()     # selects the design, 60 MHz, checks the ID register
p.run_image("selftest.json")      # UART TX looped to UART RX inside the chip, no wiring
for b in b"pemu": p.push(0, b)
print(bytes(p.pull(1) >> 24 for _ in range(4)))   # b'pemu'
```

The same driver runs unchanged against the RTL in `test/test_board.py`.

## External hardware

Pull-up resistors (e.g. 4.7k) on the I2C lines when using I2C on `uio`; a USB-UART adapter
to see UART output; for USB, D- on `uio[0]` and D+ on `uio[1]` with a 1.5k pull-up on D-
(low-speed device) and series resistors; for CAN, a transceiver (e.g. TJA1050) with TXD on
`uo[0]` and RXD on `uio[0]`; for 10BASE-T, TD+ on `uo[1]` and TD- on `uo[2]` through series resistors
and a 1:1 Ethernet transformer (magnetics).
