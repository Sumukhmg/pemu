; 10BASE-T transmitter for eth.fab, 6 SM cycles per bit at clkdiv 1 (10 Mbit/s at 60 MHz).
; Idle: a 100 ns link pulse (NLP) about every 16 ms. Frame: preamble and SFD, the 16 bytes in
; the TX FIFO (destination, source, EtherType, 2 data bytes: pemu.eth_frame), zeros up to 64
; bytes, the FCS from the CRC unit, then TP_IDL (300 ns positive, then off).
; Only 16 bytes come from the host because the SPI host port (at most ~6 Mbit/s) cannot keep up
; with 10 Mbit/s, and Ethernet cannot pause inside a frame. Queue all 4 words with the SM paused.
; Config: side_set 1, out_base 20, side_base 21, set_base 22, in shift left, out shift right;
; CRC32 poly 0xEDB88320 reflected, init 0xFFFFFFFF, crc_tap out.
.side_set 1
.define NLP 23              ; link pulse period: NLP * 2048 polls of 20 cycles (23: 15.7 ms)
.wrap_target
top:
    set x, NLP      side 0
    mov isr, x      side 0
    in null, 11     side 0
    mov x, isr      side 0
poll:
    mov osr, status side 0
    out null, 1     side 0
    out y, 3        side 0  ; y = TX FIFO level
    jmp !y wait     side 0
    pull block      side 0  ; a frame is queued
    mov x, null     side 0  ; padding source: pull noblock on an empty FIFO copies X
    set y, 30       side 0
    set pins, 1     side 0  ; driver on
pre:
    mov pins, ~null side 0 [2]  ; preamble 1010...
    nop             side 1 [2]
    mov pins, null  side 0 [2]
    jmp y-- pre     side 1 [2]
    mov pins, ~null side 0 [2]  ; SFD ends 1, 1
    set y, 31       side 1      ; y = 511: 64 bytes before the FCS
    mov isr, y      side 1
    in y, 4         side 1
    mov pins, ~null side 0 [2]
    mov y, isr      side 1
    mov crc, ~null  side 1 [1]  ; the FCS covers what follows
data:
    out pins, 1     side 0 [2]
    pull ifempty noblock side 1 ; zeros once the FIFO is empty
    jmp !y last     side 1
    jmp y-- data    side 1
wait:
    jmp x-- poll    side 0 [15]
    mov pins, ~null side 1
    set pins, 1     side 1 [5]  ; link pulse, 100 ns
    set pins, 0     side 1
.wrap
last:
    mov osr, ~crc   side 1
    out pins, 1     side 0 [2]  ; FCS, LSB first
    set y, 30       side 1 [2]
fcs:
    out pins, 1     side 0 [2]
    jmp y-- fcs     side 1 [2]
    mov pins, ~null side 1 [15] ; TP_IDL: 300 ns positive
    nop             side 1 [1]
    set pins, 0     side 1      ; then off
    mov pc, null    side 0
