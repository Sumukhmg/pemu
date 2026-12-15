; UART transmitter, 8N1, LSB first. 8 SM cycles per bit: baud = clk / (8 * clkdiv).
; Config: set_base = out_base = TX pin, out_shift_right, TX pad idles high (host pad init).
; Host: push one byte per FIFO word.
.wrap_target
    pull
    set x, 7
    set pins, 0 [7]         ; start bit
bitloop:
    out pins, 1
    jmp x-- bitloop [6]     ; 8 cycles per data bit
    set pins, 1 [7]         ; stop bit
.wrap
