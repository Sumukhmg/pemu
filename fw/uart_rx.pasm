; UART receiver, 8N1, LSB first, 8 SM cycles per bit (same clkdiv as uart_tx).
; Config: in_base = jmp_pin = RX pin, in_shift_right. RX word: byte in bits [31:24].
; Framing error (stop bit low): raises IRQ 4, waits for the line to idle, drops the byte.
.wrap_target
start:
    wait 0 pin 0            ; falling edge of start bit
    set x, 7 [10]           ; land mid-bit in the first data bit (1.5 bits later)
bitloop:
    in pins, 1
    jmp x-- bitloop [6]
    jmp pin good_stop
    irq 4
    wait 1 pin 0
    jmp start
good_stop:
    push
.wrap
