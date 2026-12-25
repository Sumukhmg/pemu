# pemu: protocols as firmware

pemu is a protocol-emulator chip for Tiny Tapeout (IHP 130 nm, 8×4 tiles, 60 MHz). It has no
UART, no SPI block and no USB block. It has four small cycle-exact state machines, a handful of
protocol-agnostic assists, and a 16-cell LUT fabric between the state machines and the pads.
Every protocol in this repo is firmware on those parts.

**The best evidence that this works:** we froze the layout, then wrote the CAN node, the
10BASE-T transmitter, JTAG, SWD and USB device mode. Each of them passes its tests on the frozen
layout's gate-level netlist. No hardware change was needed for any of them.

| | |
|---|---|
| Protocols in firmware | UART, SPI (4 modes), I2C (stretching), JTAG, SWD, CAN 2.0A (TX + RX + ACK), 10BASE-T TX, low-speed USB host and device |
| Largest program | 64 words (the CAN receiver); most are 2–21 |
| Cells | 44,645 standard cells (3,608 flip-flops) + 4 SRAM macros; 54 % of the core |
| Timing | 60 MHz at every corner (worst setup +0.09 ns at 1.08 V, 125 °C; hold +0.11 ns) |
| Layout signoff | 0 DRC, 0 antenna, LVS clean, 3 mV worst IR drop; Tiny Tapeout precheck passes |
| Verification | cycle-by-cycle comparison against a golden model (one SM and the whole chip), protocol peers written from the specs, 3 formal proofs, gate-level runs, and 32 planted bugs, all caught ([verification.md](verification.md)) |

## 1. The idea

![pemu block diagram](fig/block.svg)

A fixed protocol block is a bet on which protocols matter. Some bets lose: a UART can't
speak CAN, and an SPI block can't do SWD's turnaround. A soft CPU can try anything, but it can't
promise to the clock cycle when a pin changes. FPGA fabric does both, but it costs far more than
our area allows.

pemu splits the job three ways:

1. **State machines own the timing.** Each SM runs a 16-bit, PIO-style instruction set where
   every instruction takes exactly one cycle plus an explicit delay. Firmware fixes every pin
   edge to the clock.
2. **Assists own the arithmetic a 60 MHz SM can't do per bit.** CRC, bit stuffing, timeouts.
   Each is generic: the CRC has a programmable width, polynomial, init value and bit order, and
   stuffing is "after N equal bits" or "after N ones". So one block serves USB, CAN, Ethernet
   and SMBus. Nothing is named after a protocol.
3. **The fabric owns the pin-level logic an instruction set has no mode for.** Examples: line
   codes (NRZI, Manchester), differential pairs, a three-state output, glitch filters, or "I
   sent recessive and read dominant". The 16 cells are registered LUT4s that the host loads at
   run time, so new pin logic is a data file, not a respin.

```
          host (RP2350) ── SPI port ──┐
                                      ▼
   ┌─────────── per SM (×4) ───────────────────────┐
   │ 64×16 SRAM program   X Y  ISR OSR  T timer    │      ┌───────────────┐
   │ 4-deep TX / RX FIFO  CRC/LFSR  stuff counter  │ ───► │ 16 × LUT4+FF  │ ───► 20 pads
   │ clock divider        IRQ flags (shared)       │ ◄─── │  pin fabric   │ ◄───
   └───────────────────────────────────────────────┘      └───────────────┘
```

The full reference is [isa.md](isa.md): the encoding, the timing rules the RTL and model agree
on, the config registers, the fabric and the host registers.

## 2. How each protocol maps onto the chip

| Protocol | Program words | SMs | Fabric cells | Assists used | Rate shown |
|---|---|---|---|---|---|
| UART TX / RX | 6 / 9 | 1 / 1 | (3: glitch filter) | timeout (break), IRQ (framing error) | 115200 baud and up |
| SPI controller, modes 0–3 | 8 | 1 | | side-set clock | up to 15 MHz (4 cycles per bit) |
| I2C controller | 21 | 1 | | open drain via pindirs, timeout (clock stretching) | 100k and 400k |
| JTAG | 7 | 1 | | side-set TCK | 8.6 MHz TCK |
| SWD | 14 | 1 | | turnaround via pindirs | |
| CAN 2.0A TX | 41 | 1 | 1 | stuffing (any/5), CRC15, timeout (bus idle) | 1 Mbit/s |
| CAN 2.0A RX | 64 | 1 | | destuffing, CRC15, `status` (stuff bit due), IRQ (own frame) | 1 Mbit/s |
| 10BASE-T TX | 40 | 1 | 2 | CRC32 | 10 Mbit/s |
| 10BASE-T TX, 64-byte frames | 40 + 20 + 20 + 35 | 4 | 8 | CRC32 (input tap) | 10 Mbit/s |
| Manchester line code | 2 | 1 | 2 | | 10 Mbit/s |
| USB low speed (host or device) | 32 + 48 | 2 | 10 | stuffing (ones/6), CRC16, CRC5 by host, timeout (EOP), IRQ (reply) | 1.5 Mbit/s |

Four SMs run four of these at once (`test_four_protocols_concurrently`: UART TX into UART RX,
SPI and I2C together). Each SM has its own program memory, so the mix is free.

## 3. Four problems the generic parts had to solve

### USB device: answering inside 6.5 bit times

A low-speed USB device must start its reply within 6.5 bit times (260 clocks) after the host's
end of packet. One host register access over SPI takes about 700 clocks, so the host can't be in
the loop. The receiver SM makes the decision itself. At end of packet it compares the whole
received token (PID, address, endpoint and CRC5) with a word the host queued beforehand, using a
single `jmp x!=y`. It also checks the CRC16 residue against 0xB001, then raises IRQ 0. The
transmitter SM waits on that IRQ for a tuned delay and sends the reply the host queued, or a NAK
it built at reset. The measured gap is 3.5 bit times, the same at RTL and on gates. The
same two programs act as the USB host when two `.define`s change.

![USB device turnaround, from the simulation](fig/usb_turnaround.svg)

### CAN: arbitration in one fabric cell

On a CAN bus, a node that sends recessive but reads dominant has lost and must stop at once. An
SM could compare the two pins per bit, but the stuffing hardware inserts stuff bits on its own,
and the firmware also needs to know which bit it sent. One fabric cell computes
`lost = TXD & ~RXD` onto an internal pin. The transmit loop then needs a single `jmp pin` per
bit, at the sample point. The same signal reads the ACK slot: there the node sends recessive on
purpose, so a dominant bit means "acknowledged".

The receiver has a subtler problem. When the destuffer drops a stuff bit, the bit loop still
runs, so a counted loop would lose track of where the ACK slot is. Each receive loop therefore
reads `status`, which has a "stuff bit due" flag, before it samples. It counts only real bits,
and drives the ACK slot on the bit boundary within ±2 clocks.

![CAN arbitration, from the simulation](fig/can_arbitration.svg)

### 10BASE-T: a three-state line from two digital pins

10BASE-T needs three line states: positive, negative and off (idle). Two cells make that from
the SM's data, half-bit clock and enable pins. The firmware adds the preamble and SFD, the FCS
from the CRC unit, the TP_IDL end-of-frame signal and the link pulses a PHY needs to see "link
up".

Ethernet can't pause inside a frame, and the host SPI port carries at most about 6 Mbit/s, so
the whole frame has to be queued before it starts. One SM's 4-word FIFO holds 16 bytes; the
single-SM version (`eth_tx.pasm`) sends those and pads the rest of the 64 bytes with zeros.

The four-SM version sends a full 64-byte frame of host data, with no chip change. Each SM
queues its own slice of the frame (16 + 20 + 20 + 4 bytes), and they hand over on exact bit
boundaries without talking to each other:

- Three fabric cells divide the 60 MHz clock into a free-running 10 MHz bit clock. Every SM
  waits on it, so all four agree on where each bit starts.
- SM 0 raises a "go" pin on bit 0, sends the preamble and SFD, then its 16 bytes.
- SMs 1 and 2 count bit-clock periods from "go" until their slice starts, send it, and go
  quiet.
- SM 3 reads every data bit the others put on the shared data pin into its CRC unit
  (`crc_tap in`), so it builds the FCS without ever seeing their data. It then sends the last
  4 bytes, the FCS and TP_IDL.

Nothing in the hardware was designed for this: it uses the internal GPIOs every SM can read, the
fabric as a clock generator, and the CRC unit's input tap.

![10BASE-T frame start and end, from the simulation](fig/eth_frame.svg)

### The pin fabric: logic without a place-and-route step

16 cells is small, so the fabric was designed to need no tools. Every cell is registered, so no
configuration can form a combinational loop, and each logic level costs exactly one clock. LUT
inputs come from two half-size crossbars (GPIOs, strobes and early cells on pins 0–1; later
cells, pad inputs and internal pins on pins 2–3). That halves the multiplexer area of a
full crossbar. Because of that structure, `pemu.fabric()` compiles a text file like
`lost @0 > int = gpio8 & ~in0` straight to configuration words. It reports an error if an
expression can't be routed.

The three figures are drawn from traces the tests record (`TRACE_DIR=... make`, then
`tools/figures.py`), not by hand.

## 4. Building it

The chip went through seven local builds before it closed, and the lessons are part of the result:

- **The PDK's empty `LAYERS_RC`.** IHP's CMOS5L PDK ships no wire RC values (IHP-Open-PDK issue
  1282). Place-and-route therefore assumed nearly ideal wires, and paths that "met timing" failed
  after routing. We fitted wire RC values per layer (`src/config.json`).
- **Routing next to the SRAMs.** The full design first failed with 1 to 265 routing errors
  around the four SRAM macros. Keeping Metal4 off the macros, widening their halos and lowering
  placement density cured routing, but cost timing (−0.72 ns). Timing-driven placement fixed
  both at once: the slow SRAM-to-decode paths got short, and that untangled the wiring.
- **Area.** The first RTL spent 36 % of an SM on a flip-flop instruction memory. Moving it to the
  SRAM macro and sharing one pin-write rotator and one 64-bit funnel shifter per SM cut the
  yosys estimate by 41 %. The fabric's half crossbars later saved 30 % against a full one
  (71K µm² instead of 101K).

The worst remaining path is SM 1's instruction SRAM output (5.3 ns clock to output) through the
source multiplexer and shifter into its registers, with +0.09 ns to spare at the slow corner.
More margin would need a pipeline stage. Since the chip passes signoff at every corner, we left
the single-cycle design as it is.

**Using it.** The chip is ready to drive on day one. `host/pemu_board.py` is the MicroPython
driver for the Tiny Tapeout demo board's RP2350, and `host/mkimage.py` turns firmware into the
register writes it loads. The same RTL runs on an FPGA (`fpga/`, a Terasic DE10-Standard), where
the PC is the host over the board's programming cable: an Intel virtual JTAG node feeds a small
SPI master wired to the chip's host port. Both drivers share one class, and both run unchanged
against the RTL in the test suite, so neither was written blind. On the real DE10-Standard the
build meets 60 MHz with 3.9 ns of slack in 16% of the device, and the UART self-test passes over
the cable, both inside the chip and over real pins (a jumper from `uo[0]` to `ui[0]`; it fails
with the jumper removed). A 54-second video of the board is in [demo/](demo/pemu_fpga_demo.mp4). The board found one thing the simulation had missed: the USB-Blaster stops TCK
between scans, so each transfer starts a scan late. The test's JTAG model now behaves the same
way and fails without the driver fix.

## 5. Verification

Summary here; the full account is in [verification.md](verification.md).

- **One golden model** (`tools/pemu.py`) is the spec, the assembler and the host library.
- **The RTL is compared with the model every cycle** on constrained-random programs, with a
  coverage gate that fails the build if any opcode, stall, timeout, stuffing or CRC path goes
  unexercised. One SM is checked in depth; the whole chip (four SMs, fabric, pads, shared IRQs)
  is checked together, loaded through the real host port.
- **Firmware runs against peers written from the specs**, not from our code. Examples: an IEEE
  1149.1 TAP, an ARM debug port, a CAN receiver that drives ACK and a competing CAN transmitter, a
  USB bus model, and an 802.3 Manchester decoder whose FCS check uses zlib.
- **Formal proofs:**
  - for all time: the SM FIFOs never overflow, underflow or reorder, for any program or host
    behaviour;
  - for all time: the fabric is inert until configured;
  - bounded, over two full transfers: the host SPI port gets every write and read right.
- **Gate level.** Every chip-level test also runs on the post-layout netlist.
- **The checks are tested too.** 32 planted bugs (in the RTL, the firmware and the timing) were
  each caught by the check named against them. One planted bug revealed a blind spot in a test,
  which we fixed.

## 6. Limitations

- 10BASE-T frames are minimum size: 60 host bytes with four SMs, 16 with one. There is no
  10BASE-T receive.
- CAN: no error frames and no automatic retransmission (the host resends); DLC ≤ 8; remote
  frames must have DLC 0; the receiver syncs on SOF only, so nodes must match bit rates to about
  0.3 %.
- USB is low speed only (1.5 Mbit/s). Full speed (12 Mbit/s) leaves 5 clocks per bit, fewer
  than the receive loop needs.
- The clock divider is integer-only. Rates are whole divisions of 60 MHz (I2C "400 kHz" runs
  at 385 kHz).
- Setup margin at the slow corner is small (+0.09 ns).

## 7. Reproduce

```
export PATH=~/tools/oss-cad-suite/bin:$PATH      # Icarus, Yosys, SymbiYosys
python3 tools/pemu.py                            # model self-check
cd test && make && make sm && make fab && make fw && make chip && make fpga
cd ../formal && sby -f sm.sby && sby -f fab.sby && sby -f host.sby
tools/harden.sh                                  # local LibreLane build (Docker)
```

CI runs the tests and proofs on every push. The GDS workflow builds the chip, runs the
Tiny Tapeout precheck and repeats the tests on the gate-level netlist.

## 8. How AI was used

The RTL, firmware, tests, proofs and these documents were written with an AI coding assistant,
working from our plan and reviews. Nothing it wrote was trusted on its word. Each piece
had to pass a check written independently of it (the golden model, a spec-written peer or a
formal property), and each check was shown to catch a planted bug. Details are in
[verification.md](verification.md#how-ai-was-used).
