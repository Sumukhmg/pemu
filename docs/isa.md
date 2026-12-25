# pemu architecture and ISA

The golden model is `tools/pemu.py`; if this doc and the
model disagree, the model wins and this doc gets fixed.

## Machine overview

- 4 state machines (SM0–SM3), each with a **64 × 16-bit** instruction memory (one IHP
  `RM_IHPSG13_1P_64x16_c2` SRAM macro per SM). `jmp` reaches its 32-word page;
  `mov pc` / `out pc` reach all 64, so an SM can hold two programs and switch.
- Per SM: `X`, `Y` (32-bit scratch), `ISR`/`OSR` (32-bit shift regs + bit counters),
  4-deep TX FIFO (host→SM) and RX FIFO (SM→host), integer clock divider (1–65536),
  `T` timeout counter (16-bit), CRC/LFSR unit, bit-stuff counter.
- 8 shared IRQ flags (SM↔SM and SM→host).
- 24 GPIO indices: 20 pads + 4 internal pins (see Pins); `ui[7:5]`/`uo[7]` are the host
  SPI port (see Host interface).
- **Pin fabric**: 16 registered LUT4 cells between the SMs and the pads, readable with
  `in fab` / `wait fab`. See Pin fabric.

**Timing rules (what the RTL and ISS agree on):** an SM sees pins and IRQ flags as they
were at the start of the cycle (registered). Pin writes reach the pad registers
one cycle after the instruction issues (all pin writes alike, so output timing between
them is unaffected; an SM first sees its own write two cycles after issuing it); side-set is applied first and the instruction's own pin write overrides it; when
several SMs write the same pin, the higher-numbered SM wins. IRQ flags: clears apply,
then sets (set wins). Host FIFO pushes/pops become visible to the SM the next cycle.
Pin bases must be 0–23 and counts ≤ 24.

Every instruction takes 1 cycle (of the SM's divided clock) plus its delay, except stalls
(blocking WAIT, PUSH/PULL on full/empty, stuff-bit insertion).

## Encoding (16 bit)

```
15 13 12      8 7                    0
[op ] [dly/side] [ arguments          ]
```
`dly/side`: top `SIDESET_COUNT` bits (config, 0–2) are side-set values applied to the
side-set pins when the instruction issues; the rest are delay cycles after it.

| op | mnemonic | args [7:0] |
|---|---|---|
| 000 | `jmp cond, addr` | cond[7:5], addr[4:0] |
| 001 | `wait pol, src, idx` | pol[7], src[6:5], idx[4:0] |
| 010 | `in src, n` | src[7:5], n[4:0] (0 = 32) |
| 011 | `out dst, n` | dst[7:5], n[4:0] (0 = 32) |
| 100 | `push`/`pull` | [7]=pull, [6]=if_full/if_empty, [5]=block |
| 101 | `mov dst, op src` | dst[7:5], op[4:3], src[2:0] |
| 110 | `irq` | [6]=clear, [5]=wait, [2:0]=flag |
| 111 | `set dst, v` | dst[7:5], v[4:0] |

**jmp cond**: `always, !x, x--, !y, y--, x!=y, pin, tmo` — `tmo` jumps if the last
WAIT timed out (and clears the flag). Replaces PIO's `!osre` (use autopull instead).

**wait src**: `0 pin` (IN_BASE-relative), `1 gpio` (absolute), `2 irq`, `3 fab`
(fabric LUT output). If `T != 0` when the WAIT starts, `T` counts down each stalled
cycle; at 0 the WAIT releases and sets the `tmo` flag. One-instruction timeouts are what
I2C clock stretching, USB EOP detection and UART break detection need.

**in src**: `pins, x, y, null, fab, crc, isr, osr`.
**out dst**: `pins, x, y, null, pindirs, pc, isr` (7 reserved).
**mov dst**: `pins, x, y, t, crc, pc, isr, osr`; **op**: `none, invert, bitrev`;
**src**: `pins, x, y, null, crc, status, isr, osr`.
**status** = `{ISR bit count[13:8], RX level[6:4], TX level[3:1], stuff bit pending[0]}`.
**set dst**: `pins, x, y, pindirs` (others reserved).

Programs written for RP2040 PIO port with mechanical changes (`!osre` → autopull,
5-bit address space is the same).

## Per-SM config registers (host-written)

| reg | fields |
|---|---|
| CLKDIV | int[15:0] |
| PINCTRL | out_base, out_count, set_base, set_count, side_base, sideset_count, side_pindirs (side-set drives OE, for open drain), in_base, jmp_pin |
| SHIFTCTRL | in_shift_right, out_shift_right, autopush, autopull, push_thresh, pull_thresh |
| EXECCTRL | wrap_bottom, wrap_top |
| CRCCFG | width (1–32), poly, init, reflect, tap (off / out-pin / in-pin) |
| STUFFCFG | mode (off / ones / any), run length N (1–15), pad (0–7 extra cycles in a stuffed slot) |

Chip-level host registers also set each pad's initial value and direction (loaded at
reset), e.g. UART TX idling high.

## Firmware (`fw/`)

| program | words | notes |
|---|---|---|
| `uart_tx.pasm` | 6 | 8N1, 8 cycles/bit; 115200 baud at clkdiv 65 |
| `uart_rx.pasm` | 9 | mid-bit sampling, framing error → IRQ 4 |
| `spi_cpha0.pasm` / `spi_cpha1.pasm` | 8 | controller; CPOL via `.define IDLE/LEAD` → all 4 modes |
| `i2c.pasm` | 21 | controller, open drain, START/repeated START/STOP, ACK/NACK, clock stretching; `Q` sets the speed |
| `manchester_tx.pasm` + `manchester.fab` | 2 + 2 cells | 10 Mbit/s differential Manchester (the 10BASE-T line rate) |
| `usb_ls_tx.pasm`, `usb_ls_rx.pasm` + `usb_ls.fab` | 32, 48 + 10 cells | low-speed USB, host or device role: NRZI, stuffing, CRC16, EOP, clock recovery at ±1.5 %. As a device it ACKs good data and answers IN tokens for its own address and endpoint (queued packet, else NAK) 3.5 bit times after the host's EOP (spec: 2 to 6.5), with no host CPU in the loop |
| `filter.fab` | 3 cells | 3-sample majority filter in front of any receiver |
| `jtag.pasm` | 7 | JTAG controller, 2 bits (TDI, TMS) per TCK, TDO captured; 8.6 MHz TCK at clkdiv 1 |
| `swd.pasm` | 14 | ARM SWD host as a half-duplex bit engine: the host sequences request, turnaround, ACK and data, so the same program drives other one-wire synchronous buses |
| `can_tx.pasm` + `can.fab` | 41 + 1 cell | CAN 2.0A transmitter for a TXD/RXD transceiver: waits for bus idle, hardware stuffing (any/5) and CRC15, bitwise arbitration (one fabric cell flags "sent recessive, read dominant"; the SM stops driving and drops the rest of the frame), ACK check. 1 Mbit/s at clkdiv 2; host packs frames with `pemu.can_frame` |
| `can_rx.pasm` | 64 | CAN 2.0A receiver: syncs on SOF, samples at 50 %, destuffs and checks CRC15 in hardware, ACKs good frames on time, but not the chip's own (IRQ 1 from `can_tx`). Each bit loop asks `status` whether the next bit is a stuff bit, so only real bits are counted; `pemu.can_parse` decodes |
| `eth4_head.pasm`, `eth4_part.pasm` (×2), `eth4_tail.pasm` + `eth4.fab` | 40 + 20 + 35 + 8 cells | 10BASE-T with all four SMs: a full 64-byte frame from 60 host bytes (`pemu.eth_frame64`). The fabric divides the clock into a 10 MHz bit clock every SM waits on; SM 0 raises GO and sends preamble, SFD and bytes 0–15; SMs 1–2 count bits from GO and send bytes 16–55; SM 3 feeds every bit on the data pin into its CRC (`crc_tap in`), then sends bytes 56–59, the FCS and TP_IDL |
| `eth_tx.pasm` + `eth.fab` | 40 + 2 cells | 10BASE-T transmitter: link pulses (100 ns, ~16 ms) while idle, then preamble and SFD, 16 bytes from the host (`pemu.eth_frame`: addresses, EtherType, 2 data bytes), zero padding to 64 bytes, FCS from the CRC unit, TP_IDL. The fabric makes the 3-state pair (positive, negative, off). Only 16 bytes come from the host: the SPI port (~6 Mbit/s) can't feed 10 Mbit/s, and a frame can't pause |

`.define NAME value` in a program can be overridden at assembly time
(`pemu.assemble(src, {"Q": 12})`), which is how one source serves 100 kHz and 400 kHz, and how
the USB programs switch roles (`pemu.USB_DEVICE_TX` swaps a `wait gpio` for a `wait irq`). The
substitution is textual and whole-word, so a define must not share a name with a mnemonic.

**USB device turnaround.** A low-speed device must answer within 6.5 bit times (260 clocks);
one host register access over SPI takes about 700. So the decision is on chip: at end of
packet the receiver compares the whole partial word with the IN token the host pushed
(`pemu.usb_in_token(addr, endp)`: PID, address, endpoint and CRC5 in one `jmp x!=y`) and the
CRC residue with 0xB001, then raises IRQ 0 when the host's EOP ends; the transmitter waits
`TURN` eighths of a bit and sends whatever the host queued earlier, or a NAK it built at reset.

## Generic protocol assists

- **CRC/LFSR snoop** (in reflected mode the host writes the polynomial bit-reversed): with `tap = out`, every data bit an `out pins` drives (stuff bits
  excluded) is clocked into the LFSR; with `tap = in`, every bit `in pins` keeps (after
  destuffing). Read with `mov x, crc` / `in crc, n`; loaded with CRCCFG.init when the
  SM restarts, or at any time with `mov crc, src` (e.g. `mov crc, ~null` after the packet ID).
  Covers USB CRC5/CRC16, Ethernet CRC32, CAN CRC15, SMBus PEC, PRBS generation.
- **Bit stuffing**: `mode = ones, N = 6` is USB; `mode = any, N = 5` is CAN. On
  `out pins, 1`, after N equal data bits the SM drives one complement bit and stalls one
  slot; on `in pins, 1` the bit after a run of N is dropped (not shifted).
  A stuffed slot repeats only the `out`, not the rest of a loop, so `pad` adds the loop's other
  cycles to it. `status` bit 0 tells whether a stuff bit is still due at the end of a packet.
- **Input filter**: three fabric cells (`fw/filter.fab`), so no dedicated hardware.

## Pin fabric

16 cells, each a LUT4 plus a flop. Every cell is registered, so a configuration cannot create
a combinational loop, and each level of logic costs exactly one clock (16.7 ns). Uses: line
coding (Manchester, NRZI), differential pairs, glitch filters, edge detectors, glue logic.

Source files (`fw/*.fab`) have one line per cell and compile with `pemu.fabric(src)`; there is
no place-and-route step:

```
name [@cell] [> out|oe|int] = expression        ; ~ & ^ |, at most 4 signals
tx_p @9 > out = ~(gpio20 ^ gpio21)               ; Manchester, from fw/manchester.fab
```

Signals: `gpioN` is the value the SMs or host drive on GPIO N, `inN` a pad input, plus other
cells by name. `strobeN` pulses for one clock each time SM N executes `in pins` or `out pins`
(stuff bits included), aligned with the new pad value: a bit clock for line coders. A cell that uses its own name holds state.

| route | cell c drives |
|---|---|
| (none) | nothing; other cells and the SMs can still read it |
| `out` | the value of GPIO c (c = 0–14) |
| `oe` | the output enable of GPIO c mod 8 |
| `int` | the value of internal GPIO 20 + c mod 4, so `in pins`, `jmp pin`, CRC and destuffing see it |

Cells routed to the same target are ORed. LUT pins 0–1 select from GPIO 0–14, 20–23, cells
0–8 and the strobes; pins 2–3 from cells 0–15, the pad inputs and GPIO 20–22 (half the multiplexer area of a
full crossbar). The compiler assigns the pins and reports an error if an expression does not fit.

## Pins

| GPIO (SM view) | pad | notes |
|---|---|---|
| 0–7 | `uio[7:0]` | bidirectional; OE from `pindirs` |
| 8–14 | `uo[6:0]` | output only; reads back the driven value |
| 15–19 | `ui[4:0]` | input only |
| 20–23 | — | internal: read back the driven value (SM-to-SM signals) |

External inputs pass a 2-flop synchronizer, so SMs see them 2 cycles late.

## Host interface

SPI target, mode 0, SCK ≤ clk/8: `ui[7]` CS_n, `ui[6]` SCK, `ui[5]` MOSI, `uo[7]` MISO.
A transfer is a command byte `{rw, addr[6:0]}` followed by 32 data bits, MSB first; for
reads (rw = 1) the register is sampled after the command byte and shifted out on MISO.
CS_n may stay low for back-to-back transfers. Host code: `tools/pemu.py` (`pack_cfg`, `REG_*`).

| addr | name | access | contents |
|---|---|---|---|
| 0x00 | CTRL | rw | [3:0] SM enable; write [7:4] = 1 restarts that SM (PC, regs, FIFOs) |
| 0x01 | STATUS | r | 3-bit TX/RX FIFO levels: `{rx3, tx3, rx2, tx2, rx1, tx1, rx0, tx0}` |
| 0x02 | IRQ | r / w1c | [7:0] shared IRQ flags |
| 0x03 | PAD_OUT | rw | [23:0] pad output values (SMs and host write the same register) |
| 0x04 | PAD_OE | rw | [23:0] pad output enables |
| 0x05 | PAD_IN | r | [23:0] pin values as the SMs see them |
| 0x06 | FAB | r | [15:0] fabric cell outputs |
| 0x07 | ID | r | `0x50454D55` ("PEMU") |
| 0x08+n | TXF n | w | push to SM n's TX FIFO (dropped if full) |
| 0x0C+n | RXF n | r | pop SM n's RX FIFO |
| 0x10+8n+k | SM n config | w | k = 0 CLKDIV, 1 PINCTRL, 2 EXECCTRL, 3 SHIFT/CRC/STUFF, 4 CRC_POLY, 5 CRC_INIT (layout: `pack_cfg`) |
| 0x16+8n | SM n IMEM | w | `{addr[21:16], word[15:0]}`; only while SM n is disabled |
| 0x30+2c | FAB cell c | w | [4:0] [9:5] [14:10] [19:15] LUT pin selects, [21:20] route |
| 0x31+2c | FAB LUT c | w | [15:0] truth table, indexed by {pin3, pin2, pin1, pin0} |

Loading an SM: disable it, write IMEM and config, then write CTRL with its enable and
restart bits set. Restarting clears the FIFOs: to start with a full TX FIFO, restart with the
enable bit 0, push, then enable.

## Area (IHP CMOS5L typ lib, yosys estimate; `tools/area.sh`)

| step | one SM, std cells | notes |
|---|---|---|
| first RTL | 136.5K µm² | 32×16 IMEM in flops (36% of area is flops) |
| IMEM → 64×16 SRAM macro | 94.2K + 15.2K macro | 2× program space |
| one shared pin-write rotator | 88.6K | |
| one shared 64-bit funnel shifter | 80.5K | IN and OUT never shift in the same cycle |

These are area-optimized yosys estimates, good for comparing RTL changes but optimistic in
absolute terms. Whole chip: 380K µm² of cells by this estimate. The first LibreLane build
(PDK default `SYNTH_STRATEGY` = `DELAY 4`) measured **578K µm²** of cells, 639K with the 4
SRAM macros: 53% of the 1.21M µm² core. It failed routing (Metal3 demand 103.5%), so the
build now uses `AREA 0`. That second build routed with 0 DRC errors at 560K µm² including
macros (46%), and held 60 MHz at the typical (72 MHz) but not the slow corner (44 MHz). The PDK's empty
`LAYERS_RC` was the cause: with fitted wire values the third build passed LVS, antenna, IR drop
and hold, and missed slow-corner setup by 0.50 ns on 19 paths into the pad registers. Asking the
resizer for 1 ns of margin (fourth build) left 0.29 ns on 4 such paths, so pin write requests
are now registered ahead of the pin rotator (+0.8% cells, one cycle of output latency). The fifth
build meets 60 MHz at every corner with 0.93 ns to spare and passes the Tiny Tapeout precheck
and gate-level tests; one net is 12% over the antenna limit. The pin fabric then adds 71K µm²
to the yosys estimate (16 cells with a full 64:1 crossbar would have added 101K). The final
build, with the fabric and USB support, meets 60 MHz at every corner with +0.09 ns of setup
slack at the slow corner (+0.11 ns hold), and passes DRC, antenna, LVS and the precheck.

## Design decisions

1. **One CRC unit per SM**, not one shared: two protocols with different CRCs (USB and I2C PEC,
   say) can run at the same time.
2. **Host SPI port, not an 8-bit parallel bus on `uio`**: keeps 8 more pins for protocols.
3. **Integer clock divider only**: a fractional divider adds jitter and area. Rates are whole
   divisions of 60 MHz, so I2C "400 kHz" runs at 385 kHz, under the spec's 400 kHz maximum.
