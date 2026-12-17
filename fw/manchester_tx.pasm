; Serial bits for the Manchester encoder in manchester.fab, LSB first, 6 SM cycles per bit:
; 10 Mbit/s at 60 MHz (the 10BASE-T line rate). Config: side_set 1, out_base 20,
; side_base 21, autopull 32. Data goes to internal GPIO 20, the half-bit clock to GPIO 21.
.side_set 1
.wrap_target
    out pins, 1     side 0 [2]
    nop             side 1 [2]
.wrap
