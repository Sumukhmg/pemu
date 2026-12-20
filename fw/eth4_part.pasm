; 10BASE-T, four SMs, part 2 of 3 (SMs 1 and 2): 20 bytes in the middle of the frame. After
; GO (bit 0) it lets bits 1 to SKIP * 32 + 31 go by on the fabric's bit clock, then sends its
; own. SM 1: SKIP 5 (bits 192-351), SM 2: SKIP 10 (bits 352-511).
; Config: out_base 20, in shift left, out shift right, autopull. Queue 5 words while it runs
; (one goes to the OSR).
.define SKIP 5
.define CLK 2
.define GO 21
.wrap_target
    set x, SKIP
    mov isr, x
    set x, 30
    in x, 5
    mov x, isr              ; x = bits to let go by - 1
    set y, 4
    mov isr, y
    set y, 31
    in y, 5
    mov y, isr              ; y = 159: our 20 bytes
    pull block
    wait 1 gpio GO
    wait 1 fab CLK
skip:
    wait 0 fab CLK
    wait 1 fab CLK
    jmp x-- skip
data:
    wait 0 fab CLK
    out pins, 1
    wait 1 fab CLK
    jmp y-- data
.wrap
