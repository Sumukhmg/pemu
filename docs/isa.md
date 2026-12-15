# pemu ISA — draft v0

Status: **draft for team review**. Golden model is `tools/pemu.py`; if this doc and the
model disagree, the model wins and this doc gets fixed.

## Machine overview

- 4 state machines (SM0–SM3), each with a private **32 × 16-bit** instruction memory
  (flops; the IHP SRAM macro is reserved for FIFOs and the logic-analyzer buffer).
- Per SM: `X`, `Y` (32-bit scratch), `ISR`/`OSR` (32-bit shift regs + bit counters),
  4-deep TX FIFO (host→SM) and RX FIFO (SM→host), fractional clock divider,
  `T` timeout counter (16-bit), CRC/LFSR unit, bit-stuff counter.
- 8 shared IRQ flags (SM↔SM and SM→host).
- 24 pins: protocol pins are `ui[3:0]`, `uio[7:0]`, `uo[6:0]` (19 pins, mapped to a flat
  0–23 GPIO index space); `ui[7:4]`/`uo[7]` are the host SPI port (see Host interface).
- **Pin fabric** (not ISA-visible except as a WAIT/IN source): 32 LUT4s sit between SM pin
  outputs and the pads, and between pads and SM inputs. See Fabric.

**Timing rules (what the RTL and ISS agree on):** an SM sees pins and IRQ flags as they
were at the start of the cycle (registered). Pin writes take effect at the end of the
cycle; side-set is applied first and the instruction's own pin write overrides it; when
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
**out dst**: `pins, x, y, null, pindirs, pc, isr, exec`.
**mov dst**: `pins, x, y, t, exec, pc, isr, osr`; **op**: `none, invert, bitrev`;
**src**: `pins, x, y, null, crc, status, isr, osr`.
**set dst**: `pins, x, y, pindirs` (others reserved).

Programs written for RP2040 PIO port with mechanical changes (`!osre` → autopull,
5-bit address space is the same).

## Per-SM config registers (host-written)

| reg | fields |
|---|---|
| CLKDIV | int[15:0], frac[7:0] |
| PINCTRL | out_base, out_count, set_base, set_count, side_base, sideset_count, side_pindirs (side-set drives OE, for open drain), in_base, jmp_pin |
| SHIFTCTRL | in_shift_right, out_shift_right, autopush, autopull, push_thresh, pull_thresh |
| EXECCTRL | wrap_bottom, wrap_top, in_filter (off / 2-FF sync / 3-sample majority) |
| CRCCFG | width (1–32), poly, init, reflect, tap (off / out-pin / in-pin) |
| STUFFCFG | mode (off / ones / any), run length N (1–15) |

Chip-level host registers also set each pad's initial value and direction (loaded at
reset), e.g. UART TX idling high.

## Firmware (`fw/`)

| program | words | notes |
|---|---|---|
| `uart_tx.pasm` | 6 | 8N1, 8 cycles/bit; 115200 baud at clkdiv 65 |
| `uart_rx.pasm` | 9 | mid-bit sampling, framing error → IRQ 4 |
| `spi_cpha0.pasm` / `spi_cpha1.pasm` | 8 | controller; CPOL via `.define IDLE/LEAD` → all 4 modes |
| `i2c.pasm` | 21 | controller, open drain, START/repeated START/STOP, ACK/NACK, clock stretching; `Q` sets the speed |

`.define NAME value` in a program can be overridden at assembly time
(`pemu.assemble(src, {"Q": 12})`), which is how one source serves 100 kHz and 400 kHz.

## Generic protocol assists

- **CRC/LFSR snoop**: with `tap = out`, every data bit an `out pins` drives (stuff bits
  excluded) is clocked into the LFSR; with `tap = in`, every bit `in pins` keeps (after
  destuffing). Read with `mov x, crc` / `in crc, n`; reloaded with CRCCFG.init when the
  SM is enabled or by `irq clear` on a reserved flag (TBD).
  Covers USB CRC5/CRC16, Ethernet CRC32, CAN CRC15, SMBus PEC, PRBS generation.
- **Bit stuffing**: `mode = ones, N = 6` is USB; `mode = any, N = 5` is CAN. On
  `out pins, 1`, after N equal data bits the SM drives one complement bit and stalls one
  slot; on `in pins, 1` the bit after a run of N is dropped (not shifted).
- **Input filter**: 3-sample majority vote on inputs for noisy lines / clock recovery.

## Pin fabric

32 cells, each: LUT4 (16 config bits) + 4 input selects (6 bits each, from: 24 pads,
SM out/oe/side bits, other LUT outputs) + optional flop (clocked by system clock or
any SM's divided clock enable) + output route (none / pad override / SM input override).

Used for: NRZI encode/decode (LUT + flop), Manchester (LUT XOR with bit clock),
differential pairs (USB D+/D−, SE0 detection), glitch filters, edge detectors,
protocol-specific glue we didn't think of. Bitstream = 32 × ~42 bits, generated by
`tools/pemu.py` from boolean expressions — no place-and-route tool.

## Host interface (draft)

SPI target on `ui[4]=SCK, ui[5]=CS_n, ui[6]=MOSI, uo[7]=MISO`, `ui[7]=IRQ_out`? (TBD).
Commands: write IMEM, write config, write TX FIFO, read RX FIFO, read status,
enable/disable/restart SMs, read LA buffer. Host = RP2350 on the TT demo board.

Bit stuffing inserts the stuff bit by re-executing the `out` instruction for one slot
(its delay included), so stuffing protocols should be written as one-instruction bit
loops (`out pins, 1 [k]` with autopull and `.wrap`), as in the self-check.

## Open questions

0. Area: one SM synthesizes to ~9.6K generic gates (≈1K flops; the rest mostly barrel
   shifters and pin rotators). 4 SMs need trimming to fit 32 tiles: share one pin
   rotator, one shifter per SM, maybe 16-word IMEM. Measure real IHP cells in W3.

1. 32 instructions per SM enough for USB-LS RX? (PIO does it in ~2 SMs.) Option: let a
   disabled neighbour SM lend its IMEM (64-instr programs).
2. One CRC per SM vs one shared — per-SM is ~4× area; measure in W3.
3. SRAM macro choice (size/ports) for FIFOs + LA buffer.
4. Host SPI vs 8-bit parallel on uio (faster LA readout, costs 8 protocol pins).
