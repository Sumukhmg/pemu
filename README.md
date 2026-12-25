![](../../workflows/gds/badge.svg) ![](../../workflows/docs/badge.svg) ![](../../workflows/test/badge.svg) ![](../../workflows/formal/badge.svg)

# pemu: a programmable protocol emulator

A Tiny Tapeout chip (IHP 130 nm, 8×4 tiles, 60 MHz) that speaks protocols it was never
hard-wired for. Four small state machines run cycle-exact firmware. Between them and the pads, a
16-cell LUT fabric adds line codings and pin logic after fabrication.

Firmware in this repo: UART, SPI modes 0–3, I2C with clock stretching, JTAG, SWD, CAN 2.0A (transmit with
bitwise arbitration, receive with ACK), 10BASE-T Ethernet transmit, and low-speed USB as host or device. The USB device answers IN tokens on its own, inside USB's turnaround window.

| | |
|---|---|
| [docs/writeup.md](docs/writeup.md) | **start here**: the idea, how each protocol maps onto the chip, results, limitations |
| [docs/isa.md](docs/isa.md) | architecture, instruction set, pin fabric, host interface |
| [docs/verification.md](docs/verification.md) | how it is verified, how to rerun it, how AI was used |
| [docs/info.md](docs/info.md) | Tiny Tapeout datasheet: pins, how to test |
| [tools/pemu.py](tools/pemu.py) | golden model, assembler, fabric compiler, host library |
| [fw/](fw/) | example firmware (`.pasm`) |
| [fpga/](fpga/) | the same RTL on a Terasic DE10-Standard (Cyclone V), with build steps |
| [host/](host/) | drivers for the TT demo board (MicroPython) and for the FPGA over its USB cable (PC), and the image builder they load |
| [docs/demo/](docs/demo/) | FPGA demo video and photos |
| [test/](test/), [formal/](formal/) | cocotb tests and SymbiYosys proofs |

Team: Chandan B K, Sumukh M G, Anshul and Pramodh Krishna.

## Demo on real hardware

The same RTL runs on a Terasic DE10-Standard FPGA at 60 MHz (+3.9 ns setup slack, 16% of the
device). The PC loads firmware over the board's USB cable: a UART transmitter on one state
machine and a receiver on another, joined by one jumper wire from `uo[0]` to `ui[0]`. With the
jumper the bytes come back; without it the test fails.
[Video (54 s)](docs/demo/pemu_fpga_demo.mp4) · steps in [fpga/README.md](fpga/README.md)

![The DE10-Standard running pemu, with the jumper on the GPIO header](docs/demo/fpga_board.jpg)

![FAIL without the jumper, OK with it](docs/demo/fpga_wire_result.jpg)
