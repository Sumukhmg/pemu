## How it works

pemu is a programmable protocol emulator: small state-machine cores with an instruction
set built for driving and sampling pins with cycle-exact timing, so protocols such as UART,
SPI and I2C are implemented in firmware rather than fixed logic. See `docs/isa.md` for the
instruction set.

Current build (flow bring-up stub): continuously transmits the byte on `ui_in[7:0]` as
8N1 UART at 115200 baud on `uo_out[0]`, with a 60 MHz clock.

## How to test

Clock at 60 MHz, release reset, set a byte on `ui_in`, and read `uo_out[0]` with a USB-UART
adapter at 115200 8N1.

## External hardware

A 3.3 V USB-UART adapter on `uo_out[0]`.
