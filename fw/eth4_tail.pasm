; 10BASE-T, four SMs, part 3 of 3 (SM 3): the FCS. It reads every data bit the other SMs
; put on GPIO 20 into its CRC unit (crc_tap in), sends the last 4 bytes (reading them back
; too), then the FCS and TP_IDL.
; Config: out_base 20, in_base 20, set_base 22, set_count 2 (driver on, hold positive),
; in shift left, out shift right, autopull; CRC32 poly 0xEDB88320 reflected, init 0xFFFFFFFF,
; crc_tap in. Queue 1 word.
.define CLK 2
.define GO 21
.wrap_target
    set x, 1
    mov isr, x
    set x, 30
    in x, 5
    mov x, isr              ; x = 62: the rest of the preamble and SFD go by
    set y, 13
    mov isr, y
    set y, 31
    in y, 5
    mov y, isr              ; y = 447: the other SMs' 56 bytes
    pull block
    wait 1 gpio GO
    wait 1 fab CLK
skip:
    wait 0 fab CLK
    wait 1 fab CLK
    jmp x-- skip
    mov crc, ~null
listen:
    wait 0 fab CLK
    set x, 31               ; for later: our 32 bits
    wait 1 fab CLK
    in pins, 1              ; the bit on the data pin, into the CRC
    jmp y-- listen
own:
    wait 0 fab CLK
    out pins, 1
    set y, 31               ; for later: the FCS
    in pins, 1              ; our own bit, read back
    jmp x-- own
    mov osr, ~crc
fcs:
    wait 0 fab CLK
    out pins, 1
    wait 1 fab CLK
    jmp y-- fcs
    wait 0 fab CLK
    set pins, 3 [17]        ; TP_IDL: 300 ns positive
    set pins, 0             ; driver off
.wrap
