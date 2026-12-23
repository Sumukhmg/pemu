# pemu on the DE10-Standard

Needs only the board, its USB cable and a Windows or Linux PC with Quartus. The PC is the
host: it reaches the chip's SPI host port over the same USB-Blaster cable that programs the
FPGA, through an Intel virtual JTAG node (`jtag_host.v`, `spi_master.v`). `make -C test fpga`
simulates that whole path, from the PC-side driver to the chip RTL.

The chip RTL from `src/` runs unchanged on a Terasic DE10-Standard (Cyclone V SX
5CSXFC6D6F31C6N) at 60 MHz. Only the IHP SRAM macro is swapped for FPGA RAM
(`fpga_sram.v`); the full test suite also passes on that RAM model
(`make -C test SRAM_MODEL=$PWD/fpga/fpga_sram.v`).

Estimated size, from yosys `synth_intel_alm`: about 10,200 LUTs, 2,600 flip-flops and 4 M10K blocks,
roughly a quarter of the device. Quartus gives the real numbers and the 60 MHz timing.

## Build (Windows or Linux; Quartus does not run on macOS)

1. Install **Quartus Prime Lite** (free) with **Cyclone V** device support.
2. Run **DE10-Standard System Builder** from the board's System CD (Terasic website). Project
   name `pemu_de10`; tick **CLOCK**, **Button x 4**, **Switch x 10**, **LED x 10**, and
   set **GPIO Header** to **GPIO Default**; Generate. It writes the `.qpf`/`.qsf` with the correct pin assignments.
3. Replace the generated `pemu_de10.v` with this folder's `pemu_de10.v`. If the port names
   System Builder generated differ (`CLOCK_50`, `KEY`, `SW`, `LEDR`, `GPIO`), rename them
   in `pemu_de10.v` to match, without editing the `.qsf`.
4. Add the sources: **Project > Add/Remove Files**: `fpga/pemu_de10.v`, `fpga/fpga_sram.v`,
   `fpga/jtag_host.v`, `fpga/spi_master.v`, `src/project.v`, `src/pemu_host.v`, `src/pemu_sm.v`, `src/pemu_fab.v`. Do not add
   `src/sram_bb.v`.
5. Add a clock constraint: a file `pemu_de10.sdc` with
   ```
   create_clock -period 20.000 [get_ports CLOCK_50]
   create_clock -name altera_reserved_tck -period 40 [get_ports altera_reserved_tck]
   derive_pll_clocks
   derive_clock_uncertainty
   set_clock_groups -asynchronous -group [get_clocks altera_reserved_tck]
   ```
6. **Compile**. Check **Timing Analyzer > Slow 1100mV 85C Model**: setup slack on the PLL
   clock must be positive. Then **Programmer** > USB-Blaster > program the `.sof`.

After programming, LEDR[8] (PLL locked) and LEDR[9] (running) light up; KEY[0] resets.

## Pins

Protocol pins on the 40-pin GPIO header (3.3 V): `uo[0..6]` on GPIO[4..10], `ui[0..4]` on
GPIO[11..15], `uio[0..7]` on GPIO[16..23]. GPIO[3] mirrors the host port's MISO, for a logic
analyser. Check the header pin numbers against the System CD's pin table before wiring.

## First test

Keep the USB cable plugged in after programming. In a terminal where Quartus's `bin64` folder
is on PATH (or the Quartus "Nios II Command Shell"), from the repo folder:

```
python host/pemu_jtag.py selftest
```

It reads the ID register (this fails if the FPGA isn't programmed), loads a UART that loops
back inside the chip, sends `pemu` and prints `self-test: b'pemu' OK`. This passes on the board (Quartus Prime Lite
25.1, 60 MHz with +3.9 ns setup slack, 16% of the ALMs).

`python host/pemu_jtag.py wire` runs the same UART over real pins, TX on `uo[0]` (header pin 5,
GPIO 4) and RX on `ui[0]` (header pin 14, GPIO 11): connect those two pins with one jumper.
Count from the pin-1 end; pins 11/12 are 5 V/GND. It fails with the jumper removed. From Python, the same
API as the Tiny Tapeout board's driver:

```python
import sys; sys.path.insert(0, "host")
import mkimage, pemu_jtag
p = pemu_jtag.open_quartus()
p.run_image(mkimage.image("eth4"))
```

Then real peripherals: UART to a USB-UART adapter on GPIO[4] (`uo[0]`), I2C/SPI parts on
`uio`, and the scope or logic analyser on the 10BASE-T pair (`uo[1]`, `uo[2]`).
