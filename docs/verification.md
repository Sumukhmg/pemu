# How pemu is verified

Every check below can be rerun from this repo with open-source tools (Icarus + cocotb 2.1,
SymbiYosys, LibreLane). Each check was also broken on purpose to show that it catches bugs
(see "Do the checks catch bugs?").

## 1. One golden model

`tools/pemu.py` is the specification: an instruction-set simulator (ISS) of the state machines,
a model of the pin fabric, the assembler, and the host library. `python3 tools/pemu.py` runs its
own self-check (assembler round trips, USB CRC5 vectors). If the docs and the model disagree,
the model wins.

## 2. RTL against the model, every cycle

| Test | What it compares | Size in CI |
|---|---|---|
| `test_sm.py` | One SM's RTL against the ISS on constrained-random programs. **All architectural state** (PC, X, Y, ISR/OSR and their counts, FIFOs, T, CRC, stuffing state, pins, IRQs) is compared every cycle, while the host pushes and pops FIFOs at random | 200 programs × 400 cycles, new seed each run |
| `test_fab.py` | Fabric RTL against the model on random configs, random inputs and random rewrites while running | 200 configs × 200 cycles |
| `test_chip.py` | The whole chip against the model: all four SMs, the pin fabric, pad registers, shared IRQs and input synchronizers, with programs, config and fabric loaded through the real SPI host port. All four SMs' state, the pads, IRQs and fabric are compared every cycle, while the outside pins toggle at random. Every third scenario is an "IRQ storm" (all SMs setting and clearing the same flags) | 9 scenarios × 1500 cycles |

The SM test also checks its own coverage. With 100 or more programs it fails unless every opcode,
both kinds of stall, wait timeout, bit stuffing and destuffing, CRC on IN and OUT, autopush and
autopull each happened at least 10 times. So a generator that drifts away from parts of the ISA
breaks the build.

## 3. Firmware against independent protocol peers

The peers are written from the protocol specs, not from our firmware, so the RTL, the ISS and the
firmware can't share a misreading.

| Firmware | Peer and checks |
|---|---|
| UART TX/RX | bit-timed receiver and transmitter |
| SPI, modes 0–3 | target model for every CPOL/CPHA combination |
| I2C, 100k and 400k | target with clock stretching; NACK path |
| JTAG | IEEE 1149.1 TAP state machine; reads IDCODE, then BYPASS |
| SWD | ARM DP model: line reset, DPIDR read, CTRL/STAT power-up, parity and ACK |
| CAN 2.0A, transmit and receive | wired-AND bus with a receiving node (destuffs, checks CRC15, stuffing and fixed fields, drives ACK) and a second transmitter. Transmit: frames of 0 to 8 bytes, remote frames, a stuff bit right after the CRC, no-ACK reporting, arbitration won and lost. Receive: the chip ACKs good frames and not bad-CRC ones, and decodes every frame. Both on one chip: it doesn't ACK its own frames, and ACKs the frame that beat it. Every edge, the chip's ACK included, sits on a bit boundary |
| 10BASE-T, transmit | a monitor written from IEEE 802.3 clause 14 decodes the pair: Manchester with every edge on the half-bit grid, preamble and SFD, TP_IDL (250–375 ns positive, then off), link pulses (100 ns, spacing, none right after a frame). The FCS is checked with zlib's CRC-32, not the chip's CRC unit. The four-SM version sends two back-to-back 64-byte frames of random data through the same monitor |
| USB low speed, host | NRZI, bit stuffing, CRC5/CRC16 on a D+/D− bus model |
| USB low speed, device | ACKs DATA, answers IN with DATA1 or NAK, ignores other addresses, endpoints and bad CRCs. **Turnaround measured in every reply: 3.5 bit times, inside USB's 2–6.5 window** |
| Demo-board host driver | `host/pemu_board.py` (MicroPython, for the RP2350) runs unchanged against the RTL: its pin writes reach `ui_in` through cocotb's bridge. It loads a UART self-test image and reads the bytes back |
| FPGA host path | `host/pemu_jtag.py`, the PC-side driver for the DE10-Standard build, runs unchanged: its JTAG scans drive `fpga/jtag_host.v` (the logic behind Intel's virtual JTAG node), whose SPI master loads the UART self-test into the chip RTL and reads it back (`make fpga`). The whole suite also passes with the FPGA's RAM in place of the SRAM macro. On the board itself (DE10-Standard, 60 MHz, +3.9 ns setup slack) the self-test passes over the cable. The board exposed a gap in the model: the cable stops TCK between scans, so an Update-DR is seen only at the next scan. The model now stops TCK too, and fails without the driver fix |

Chip-level tests (`test/test.py`) run the same firmware through the real host SPI port and the
pads: four protocols on four SMs at once, Manchester line coding and a glitch filter in the
fabric, and JTAG plus SWD on two SMs together, and CAN against the spec-written nodes above.

## 4. Formal proofs (`formal/`, run in CI)

| Proof | Kind | Property |
|---|---|---|
| `sm.sby` | **unbounded** (`abc pdr`, 79 s) | For any program, config and host behaviour: FIFOs never overflow or underflow, FIFO levels match their pointers, shift counts stay ≤ 32, and every word leaves a FIFO in the order it entered |
| `fab.sby` | **unbounded** (2 s) | The fabric has no effect until the host writes it, and never drives the input-only pins |
| `host.sby` | bounded, 652 cycles (both transfers end to end, < 1 s) | A mode-0 controller at the fastest supported SCK (clk/8) sends two back-to-back transfers with free command, data and register values. Every write strobes `wr_en` exactly once with the right address and data; every read strobes `rd_en` once and shifts the register out on MISO, MSB first |

The proof code is compiled only for formal runs (`ifdef FORMAL`), so it never reaches the chip.

## 5. Gate level

The Tiny Tapeout GDS workflow simulates the final post-layout netlist with the IHP cell models.
Every chip-level test runs there, including the USB device turnaround test (about 15 minutes):
the 3.5-bit gap measured on gates matches RTL.

## 6. Layout signoff

The final layout (LibreLane, IHP CMOS5L): 0 routing DRC errors, 0 antenna violations, clean LVS,
3 mV worst IR drop, and setup and hold met at 60 MHz in every corner (worst: +0.09 ns setup at
the slow corner, 1.08 V and 125 °C). It passes the Tiny Tapeout precheck.

One finding from signoff: the CMOS5L PDK ships an empty `LAYERS_RC`, so place-and-route assumed
nearly ideal wires and reported paths as meeting timing that failed after routing. We fitted wire
RC values per layer (`src/config.json`). The estimates before routing can still be optimistic by
over a nanosecond, so timing is only ever judged on the post-route signoff report.

## Do the checks catch bugs?

Each of these planted bugs was caught by the check named:

| Planted bug | Caught by |
|---|---|
| FIFO accepts a push when full (`tx_in_ok = tx_push`) | `sm.sby` |
| FIFO head reads the write pointer | `sm.sby`, order property |
| Fabric routes enabled at reset | `fab.sby` |
| Pin-write priority between SMs reversed | `test_chip.py` |
| IRQ clear wins over set | `test_chip.py` (IRQ storm) |
| One input synchronizer stage missing | `test_chip.py` |
| Host port writes on a read command too | `host.sby` |
| MISO shifts one bit early | `host.sby` |
| Host data bytes assembled in the wrong order | `host.sby` |
| JTAG low phase removed (`LO=0`) | JTAG test: IDCODE off by one bit |
| SWD high phase removed (`HI=0`) | SWD test: bad ACK |
| CAN arbitration check removed | arbitration test: the loser corrupts the winner's frame |
| CAN stuff slot too short (`stuff_pad=0`) | CAN test: receiver sees a stuff error |
| CAN CRC delimiter sent dominant | CAN test: delimiter check |
| CAN receiver counts stuff bits as data | receive test: frame not ACKed |
| CAN receiver ACKs 4 cycles early | receive test: ACK edge off the bit boundary |
| CAN receiver ACKs a bad CRC | receive test |
| CAN receiver ACKs its own frames | node test: ACK slot on the bus |
| 10BASE-T FCS not reset after the SFD | FCS check |
| 10BASE-T preamble one pair short | preamble check |
| 10BASE-T padding not zero | frame check |
| 10BASE-T half-bit one cycle short | edge-grid check |
| 4-SM Ethernet: encoder clock one cycle early | line monitor (both wires high) |
| 4-SM Ethernet: CRC not reset between frames | FCS check, second frame |
| 4-SM Ethernet: SM 1 starts one bit late | frame check |
| 4-SM Ethernet: SM 3 doesn't CRC its own bytes | FCS check |
| Board driver reads the wrong STATUS bits | board test |
| Board driver never raises SCK | board test (ID check) |
| FPGA bridge shifts JTAG data the wrong way | FPGA host test |
| FPGA SPI master samples MISO on the wrong edge | FPGA host test |
| PC driver without the follow-up scan (the bug the real board found) | FPGA host test, with TCK stopped between scans |
| USB turnaround delay removed (`TURN=0`) | device test: gaps of about 0, outside the window |

## Reproduce

```
export PATH=~/tools/oss-cad-suite/bin:$PATH
python3 tools/pemu.py                       # model self-check
cd test && make && make sm && make fab && make fw && make chip && make fpga
cd ../formal && sby -f sm.sby && sby -f fab.sby && sby -f host.sby
```

## How AI was used

The RTL, firmware, tests, proofs and these docs were written with an AI coding assistant,
working from a plan and reviews by the team. Its output was never trusted directly.
Every block of logic had to pass a check that is independent of the code it checks: the ISS, the
protocol peers or a formal property. Each of those checks was then shown to fail on a planted
bug. The protocol peers and the model were written from the specs, separately from the firmware
and RTL they test.
